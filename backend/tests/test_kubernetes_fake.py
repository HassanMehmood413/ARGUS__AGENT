"""Tests for the fake cluster's data and the helpers of app.integrations.kubernetes.

Covers:
- The fake reports pods the way a real cluster does (phase, container state,
  owner references) and serves Deployments, revisions and previous logs.
- Deployment resolution through owner references, and the pods of a Deployment.
- Object-name validation and memory quantities.
- The client interface cannot be instantiated without its read methods.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.integrations.kubernetes import (
    DeploymentInfo,
    KubernetesClient,
    PodEvent,
    PodInfo,
    PreviousLogsUnavailableError,
    ReplicaSetInfo,
    deployment_name_for,
    is_valid_object_name,
    parse_memory_quantity,
    pods_of_deployment,
    resolve_deployment,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient

WATCHED = ["default", "staging"]


@pytest.fixture()
def fake() -> KubernetesClient:
    return FakeKubernetesClient(Settings(watched_namespaces=WATCHED))


# ── The fake looks like a real cluster ────────────────────────────────────────


class TestFakeMirrorsARealCluster:
    @pytest.mark.anyio
    async def test_the_five_demo_apps_in_the_namespace_asked_for(
        self, fake: KubernetesClient
    ) -> None:
        deployments = await fake.list_deployments("staging")
        assert [d.name for d in deployments] == [
            "crash-wraith",
            "cursed-release",
            "frozen-specter",
            "healthy-ghost",
            "memory-zombie",
        ]
        assert {d.namespace for d in deployments} == {"staging"}
        assert all(d.labels["argus.dev/victim"] == "true" for d in deployments)
        healthy = {d.name: d.ready_replicas for d in deployments}
        assert healthy == {
            "crash-wraith": 0,
            "cursed-release": 1,
            "frozen-specter": 0,
            "healthy-ghost": 1,
            "memory-zombie": 0,
        }

    @pytest.mark.anyio
    async def test_listed_deployments_are_copies(self, fake: KubernetesClient) -> None:
        first = await fake.list_deployments("default")
        first[0].labels["argus.dev/victim"] = "false"
        again = await fake.list_deployments("default")
        assert again[0].labels["argus.dev/victim"] == "true"

    @pytest.mark.anyio
    async def test_crash_looping_pods_are_running_with_a_waiting_container(
        self, fake: KubernetesClient
    ) -> None:
        pods = {p.name: p for p in await fake.list_pods("default")}
        for name in ("memory-zombie-6b474476c4-m7xqz", "crash-wraith-7d9f8b6c5d-x2k4q"):
            pod = pods[name]
            assert (pod.phase, pod.state, pod.waiting_reason) == (
                "Running",
                "waiting",
                "CrashLoopBackOff",
            )
            assert pod.ready is False
            assert pod.troubled is True
        assert pods["memory-zombie-6b474476c4-m7xqz"].last_exit_code == 137
        assert pods["crash-wraith-7d9f8b6c5d-x2k4q"].last_exit_code == 1

    @pytest.mark.anyio
    async def test_cursed_release_has_a_healthy_old_pod_and_a_broken_new_one(
        self, fake: KubernetesClient
    ) -> None:
        pods = [p for p in await fake.list_pods("default") if p.labels["app"] == "cursed-release"]
        by_status = {p.status: p for p in pods}

        assert set(by_status) == {"Running", "ImagePullBackOff"}
        assert by_status["Running"].ready is True
        assert by_status["Running"].image == "cursed-release:1.0"
        broken = by_status["ImagePullBackOff"]
        assert (broken.phase, broken.restart_count) == ("Pending", 0)
        assert broken.image == "cursed-release:2.0-cursed"

    @pytest.mark.anyio
    async def test_frozen_specter_is_running_and_not_ready_without_a_restart(
        self, fake: KubernetesClient
    ) -> None:
        """A stopped process: nothing in the container state says it is broken.
        Only the readiness probe does."""
        pods = {p.labels["app"]: p for p in await fake.list_pods("default")}
        frozen = pods["frozen-specter"]

        assert (frozen.phase, frozen.state, frozen.status) == ("Running", "running", "Running")
        assert (frozen.ready, frozen.restart_count) == (False, 0)
        assert frozen.waiting_reason is None and frozen.last_termination_reason is None
        assert frozen.troubled is False

        events = await fake.get_events("default", pod_name=frozen.name)
        unhealthy = [e for e in events if e.reason == "Unhealthy"]
        assert unhealthy and unhealthy[0].type == "Warning"
        assert unhealthy[0].message.startswith("Readiness probe failed")

        assert "stops answering" in await fake.get_pod_logs(frozen.name, "default")
        with pytest.raises(PreviousLogsUnavailableError, match="has not restarted"):
            await fake.get_pod_logs_previous(frozen.name, "default")

    @pytest.mark.anyio
    async def test_every_pod_is_owned_by_a_replica_set_of_its_deployment(
        self, fake: KubernetesClient
    ) -> None:
        pods = await fake.list_pods("default")
        replicasets = {rs.name: rs for rs in await fake.get_replicasets("default")}
        for pod in pods:
            assert pod.owner_kind == "ReplicaSet"
            assert pod.owner_name is not None
            assert replicasets[pod.owner_name].owner_deployment == pod.labels["app"]
            assert pod.container == "app"

    @pytest.mark.anyio
    async def test_deployments_carry_resources_and_revision(self, fake: KubernetesClient) -> None:
        zombie = await fake.get_deployment("memory-zombie", "default")
        cursed = await fake.get_deployment("cursed-release", "staging")

        assert zombie is not None and cursed is not None
        assert zombie.containers[0].memory_limit == "64Mi"
        assert (zombie.revision, zombie.ready_replicas) == (1, 0)
        assert (cursed.revision, cursed.ready_replicas, cursed.namespace) == (2, 1, "staging")
        assert cursed.containers[0].image == "cursed-release:2.0-cursed"

    @pytest.mark.anyio
    async def test_unknown_workload_is_a_plain_deployment(self, fake: KubernetesClient) -> None:
        """Matches the generic crash loop its logs and events describe."""
        deployment = await fake.get_deployment("some-other-app", "default")
        assert deployment is not None
        assert (deployment.name, deployment.revision, deployment.replicas) == (
            "some-other-app",
            1,
            1,
        )
        assert await fake.get_replicasets("default", "some-other-app") == []

    @pytest.mark.anyio
    async def test_revision_history_is_newest_first(self, fake: KubernetesClient) -> None:
        history = await fake.get_replicasets("default", "cursed-release")
        assert [(rs.revision, rs.ready_replicas) for rs in history] == [(2, 0), (1, 1)]
        assert history[1].images == ("cursed-release:1.0",)
        assert {rs.namespace for rs in history} == {"default"}

    @pytest.mark.anyio
    async def test_all_replica_sets(self, fake: KubernetesClient) -> None:
        """One per victim, and two for cursed-release."""
        assert len(await fake.get_replicasets("default")) == 6

    @pytest.mark.anyio
    async def test_previous_log_exists_only_for_a_container_that_restarted(
        self, fake: KubernetesClient
    ) -> None:
        assert "FATAL" in await fake.get_pod_logs_previous("crash-wraith", "default")

        with pytest.raises(PreviousLogsUnavailableError, match="has not restarted"):
            await fake.get_pod_logs_previous("healthy-ghost", "default")
        with pytest.raises(PreviousLogsUnavailableError):
            await fake.get_pod_logs_previous("cursed-release", "default")

    @pytest.mark.anyio
    async def test_logs_of_each_cursed_release_pod(self, fake: KubernetesClient) -> None:
        healthy = await fake.get_pod_logs("cursed-release-5f6d8c7b4-h2j5k", "default")
        broken = await fake.get_pod_logs("cursed-release-8c9d7f6b5-q4w2n", "default")
        assert "Listening on :8080" in healthy
        assert broken == ""

    @pytest.mark.anyio
    async def test_zero_tail_lines_is_an_empty_log(self, fake: KubernetesClient) -> None:
        assert await fake.get_pod_logs("crash-wraith", "default", tail_lines=0) == ""

    @pytest.mark.anyio
    async def test_returned_deployment_cannot_corrupt_the_shared_data(
        self, fake: KubernetesClient
    ) -> None:
        first = await fake.get_deployment("memory-zombie", "default")
        assert first is not None
        first.labels["app"] = "tampered"
        again = await fake.get_deployment("memory-zombie", "default")
        assert again is not None and again.labels["app"] == "memory-zombie"


class TestInterface:
    def test_base_class_cannot_be_instantiated(self) -> None:
        with pytest.raises(TypeError, match="abstract"):
            KubernetesClient(Settings())  # type: ignore[abstract]

    def test_an_implementation_must_provide_every_read(self) -> None:
        class Partial(KubernetesClient):
            async def _list_pods(self, namespace: str) -> list[PodInfo]:
                return []

        with pytest.raises(TypeError, match="abstract"):
            Partial(Settings())  # type: ignore[abstract]

    @pytest.mark.anyio
    async def test_by_default_the_deployments_come_from_the_replica_sets(self) -> None:
        """An implementation without its own list (a test double) still lists
        its Deployments: each owner of a ReplicaSet once, read one by one."""
        read: list[str] = []

        class ReadsOnly(KubernetesClient):
            async def _list_pods(self, namespace: str) -> list[PodInfo]:
                return []

            async def _get_pod_logs(
                self, pod_name: str, namespace: str, tail_lines: int, container: str | None
            ) -> str:
                return ""

            async def _get_pod_logs_previous(
                self, pod_name: str, namespace: str, tail_lines: int, container: str | None
            ) -> str:
                return ""

            async def _get_events(
                self, namespace: str, field_selector: str | None, pod_name: str | None
            ) -> list[PodEvent]:
                return []

            async def _get_deployment(
                self, deployment_name: str, namespace: str
            ) -> DeploymentInfo | None:
                read.append(deployment_name)
                if deployment_name == "gone":
                    return None
                return DeploymentInfo(
                    name=deployment_name,
                    namespace=namespace,
                    revision=1,
                    replicas=1,
                    ready_replicas=1,
                    updated_replicas=1,
                )

            async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]:
                return [
                    _rs("web-2", "web", revision=2),
                    _rs("web-1", "web", revision=1),
                    _rs("api-1", "api"),
                    _rs("gone-1", "gone"),
                    _rs("standalone", None),
                ]

        client = ReadsOnly(Settings(watched_namespaces=WATCHED))
        deployments = await client.list_deployments("default")
        assert [d.name for d in deployments] == ["api", "web"]
        assert sorted(read) == ["api", "gone", "web"]


# ── Deployment resolution through owner references ────────────────────────────


def _owned_pod(name: str, replica_set: str | None, app: str | None = None) -> PodInfo:
    return PodInfo(
        name=name,
        namespace="default",
        phase="Running",
        restart_count=0,
        image="x:1",
        node="n",
        labels={"app": app} if app else {},
        owner_kind="ReplicaSet" if replica_set else None,
        owner_name=replica_set,
    )


def _rs(name: str, deployment: str | None, revision: int = 1) -> ReplicaSetInfo:
    return ReplicaSetInfo(
        name=name, namespace="default", revision=revision, owner_deployment=deployment
    )


class TestResolveDeployment:
    def test_follows_pod_to_replica_set_to_deployment(self) -> None:
        """The names share nothing; only the owner references connect them."""
        pods = [_owned_pod("pod-a", "rs-one", app="misleading-label")]
        assert resolve_deployment("pod-a", pods, [_rs("rs-one", "checkout")]) == "checkout"

    def test_falls_back_to_the_app_label_without_replica_sets(self) -> None:
        pods = [_owned_pod("pod-a", "rs-one", app="checkout")]
        assert resolve_deployment("pod-a", pods, []) == "checkout"

    def test_falls_back_to_the_name_when_nothing_else_is_known(self) -> None:
        assert resolve_deployment("web-7d9f8b6c5d-x2k4q", [], []) == "web"

    def test_replica_set_without_a_deployment_falls_back(self) -> None:
        pods = [_owned_pod("web-7d9f8b6c5d-x2k4q", "web-7d9f8b6c5d")]
        replicasets = [_rs("web-7d9f8b6c5d", None)]
        assert resolve_deployment("web-7d9f8b6c5d-x2k4q", pods, replicasets) == "web"

    def test_deployment_name_is_returned_unchanged(self) -> None:
        pods = [_owned_pod("pod-a", "rs-one")]
        assert resolve_deployment("checkout", pods, [_rs("rs-one", "checkout")]) == "checkout"

    @pytest.mark.anyio
    async def test_every_fake_pod_resolves_to_its_deployment(self, fake: KubernetesClient) -> None:
        pods = await fake.list_pods("default")
        replicasets = await fake.get_replicasets("default")
        for pod in pods:
            assert resolve_deployment(pod.name, pods, replicasets) == pod.labels["app"]


class TestPodsOfDeployment:
    def test_members_are_found_through_their_replica_sets(self) -> None:
        pods = [
            _owned_pod("a", "rs-new"),
            _owned_pod("b", "rs-old"),
            _owned_pod("c", "rs-other"),
        ]
        replicasets = [_rs("rs-new", "web", 2), _rs("rs-old", "web", 1), _rs("rs-other", "api")]
        assert [p.name for p in pods_of_deployment("web", pods, replicasets)] == ["a", "b"]

    def test_label_does_not_override_a_known_owner(self) -> None:
        """A pod that claims the label but belongs to another Deployment is not a member."""
        pods = [_owned_pod("a", "rs-other", app="web")]
        assert pods_of_deployment("web", pods, [_rs("rs-other", "api")]) == []

    def test_label_is_used_when_ownership_is_unknown(self) -> None:
        pods = [_owned_pod("a", None, app="web"), _owned_pod("b", "rs-gone", app="web")]
        assert [p.name for p in pods_of_deployment("web", pods, [])] == ["a", "b"]


# ── Names and quantities ──────────────────────────────────────────────────────


class TestObjectNames:
    @pytest.mark.parametrize(
        "name",
        ["web", "memory-zombie", "web-7d9f8b6c5d-x2k4q", "a", "my.app", "a1", "0abc", "x" * 253],
    )
    def test_valid(self, name: str) -> None:
        assert is_valid_object_name(name) is True

    @pytest.mark.parametrize(
        "name",
        [
            "",
            "Web",
            "web_1",
            "-web",
            "web-",
            "web ",
            "web\n",
            "web\x00",
            "a b",
            "x" * 254,
            'web"}',
            "x,involvedObject.kind=Secret",
            "a/b",
        ],
    )
    def test_invalid(self, name: str) -> None:
        assert is_valid_object_name(name) is False

    def test_trailing_newline_does_not_pass_as_a_pod_name(self) -> None:
        """A regular expression ending in "$" would let this through."""
        assert deployment_name_for("web-7d9f8b6c5d-x2k4q\n") == "web-7d9f8b6c5d-x2k4q\n"


class TestMemoryQuantities:
    @pytest.mark.parametrize(
        ("quantity", "expected"),
        [
            ("64Mi", 64 * 1024**2),
            ("1Gi", 1024**3),
            ("512Ki", 512 * 1024),
            ("128M", 128 * 1000**2),
            ("1G", 1000**3),
            ("1.5Gi", int(1.5 * 1024**3)),
            ("134217728", 134217728),
            (" 64Mi ", 64 * 1024**2),
        ],
    )
    def test_readable(self, quantity: str, expected: int) -> None:
        assert parse_memory_quantity(quantity) == expected

    @pytest.mark.parametrize("quantity", [None, "", "lots", "64MiB", "1e9", "100m", "-64Mi"])
    def test_unreadable_is_none(self, quantity: str | None) -> None:
        assert parse_memory_quantity(quantity) is None
