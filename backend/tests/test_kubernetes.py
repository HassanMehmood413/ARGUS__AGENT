"""Tests for the Kubernetes client interface, through the fake implementation.

(The fake's cluster-shaped data and the name helpers are in
test_kubernetes_fake.py; the real client is in test_kubernetes_real.py.)

Covers:
- Read methods return fake data for watched namespaces: the four demo victims,
  each showing its own failure, plus a generic crash loop for unknown workloads.
- Namespace guard blocks reads for any namespace outside WATCHED_NAMESPACES.
- Namespace guard blocks writes for any namespace outside WATCHED_NAMESPACES.
- Writes raise DryRunError (last-resort backstop) when DRY_RUN=true.
- The fake client cannot change a cluster: with DRY_RUN=false and a watched
  namespace its writes raise ReadOnlyClusterError — they never report a fake
  success.  (The real writes are in test_kubernetes_writes.py.)

Hypothesis property test:
- For ANY namespace string not in WATCHED_NAMESPACES, every read method and
  every write method raises NamespaceNotWatchedError before doing anything else.

These tests do not touch the database.
"""

from __future__ import annotations

import dataclasses

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.config import Settings
from app.integrations.kubernetes import (
    DryRunError,
    KubernetesClient,
    NamespaceNotWatchedError,
    PodEvent,
    PodInfo,
    ReadOnlyClusterError,
    deployment_name_for,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient

# ── Fixtures ──────────────────────────────────────────────────────────────────

WATCHED = ["default", "staging"]


@pytest.fixture()
def client_dry() -> KubernetesClient:
    """Client with DRY_RUN=true watching 'default' and 'staging'."""
    return FakeKubernetesClient(Settings(dry_run=True, watched_namespaces=WATCHED))


@pytest.fixture()
def client_live() -> KubernetesClient:
    """Client with DRY_RUN=false watching 'default' and 'staging'."""
    return FakeKubernetesClient(Settings(dry_run=False, watched_namespaces=WATCHED))


# ── Read methods — happy path ─────────────────────────────────────────────────


class TestReadMethods:
    @pytest.mark.anyio
    async def test_list_pods_returns_pod_info(self, client_dry: KubernetesClient) -> None:
        pods = await client_dry.list_pods("default")
        assert len(pods) >= 1
        assert all(isinstance(p, PodInfo) for p in pods)

    @pytest.mark.anyio
    async def test_list_pods_returns_the_five_victims(self, client_dry: KubernetesClient) -> None:
        pods = await client_dry.list_pods("default")
        assert {p.labels["app"] for p in pods} == {
            "healthy-ghost",
            "memory-zombie",
            "crash-wraith",
            "cursed-release",
            "frozen-specter",
        }
        assert all(p.labels.get("argus.dev/victim") == "true" for p in pods)

    @pytest.mark.anyio
    async def test_each_victim_shows_its_own_failure(self, client_dry: KubernetesClient) -> None:
        pods = {p.labels["app"]: p for p in await client_dry.list_pods("default")}

        assert pods["healthy-ghost"].phase == "Running"
        assert pods["healthy-ghost"].restart_count == 0
        assert pods["memory-zombie"].last_termination_reason == "OOMKilled"
        assert pods["crash-wraith"].status == "CrashLoopBackOff"
        assert pods["cursed-release"].status == "ImagePullBackOff"
        frozen = pods["frozen-specter"]
        assert (frozen.status, frozen.ready, frozen.restart_count) == ("Running", False, 0)

    @pytest.mark.anyio
    async def test_victim_pod_names_look_like_deployment_pods(
        self, client_dry: KubernetesClient
    ) -> None:
        for pod in await client_dry.list_pods("default"):
            assert deployment_name_for(pod.name) == pod.labels["app"]

    @pytest.mark.anyio
    async def test_get_pod_logs_returns_string(self, client_dry: KubernetesClient) -> None:
        logs = await client_dry.get_pod_logs("crash-wraith", "default")
        assert isinstance(logs, str)
        assert len(logs) > 0

    @pytest.mark.anyio
    async def test_get_pod_logs_contains_error(self, client_dry: KubernetesClient) -> None:
        logs = await client_dry.get_pod_logs("crash-wraith", "default")
        assert "ERROR" in logs or "FATAL" in logs

    @pytest.mark.anyio
    async def test_logs_are_found_by_pod_name_or_deployment_name(
        self, client_dry: KubernetesClient
    ) -> None:
        by_deployment = await client_dry.get_pod_logs("memory-zombie", "default")
        by_pod = await client_dry.get_pod_logs("memory-zombie-6b474476c4-m7xqz", "default")
        assert by_deployment == by_pod
        assert "Loading catalogue into memory" in by_pod

    @pytest.mark.anyio
    async def test_tail_lines_limits_the_log(self, client_dry: KubernetesClient) -> None:
        logs = await client_dry.get_pod_logs("memory-zombie", "default", tail_lines=1)
        assert logs.strip().count("\n") == 0
        assert "127Mi" in logs

    @pytest.mark.anyio
    async def test_container_that_never_started_has_no_logs(
        self, client_dry: KubernetesClient
    ) -> None:
        assert await client_dry.get_pod_logs("cursed-release", "default") == ""

    @pytest.mark.anyio
    async def test_unknown_workload_reports_a_generic_crash_loop(
        self, client_dry: KubernetesClient
    ) -> None:
        logs = await client_dry.get_pod_logs("some-other-app", "default")
        events = await client_dry.get_events("default", pod_name="some-other-app")
        assert "FATAL" in logs
        assert [e.reason for e in events] == ["BackOff"]

    @pytest.mark.anyio
    async def test_get_events_for_one_workload(self, client_dry: KubernetesClient) -> None:
        events = await client_dry.get_events("default", pod_name="memory-zombie")
        assert {e.reason for e in events} == {"OOMKilling", "BackOff"}

    @pytest.mark.anyio
    async def test_get_events_returns_list(self, client_dry: KubernetesClient) -> None:
        events = await client_dry.get_events("default")
        assert isinstance(events, list)
        assert len(events) >= 1
        assert all(isinstance(e, PodEvent) for e in events)

    @pytest.mark.anyio
    async def test_get_events_contains_warning(self, client_dry: KubernetesClient) -> None:
        events = await client_dry.get_events("default")
        types = [e.type for e in events]
        assert "Warning" in types

    @pytest.mark.anyio
    async def test_reads_work_on_all_watched_namespaces(
        self, client_dry: KubernetesClient
    ) -> None:
        for ns in WATCHED:
            pods = await client_dry.list_pods(ns)
            assert isinstance(pods, list)

    @pytest.mark.anyio
    async def test_list_pods_reports_requested_namespace(
        self, client_dry: KubernetesClient
    ) -> None:
        for ns in WATCHED:
            pods = await client_dry.list_pods(ns)
            assert {p.namespace for p in pods} == {ns}

    @pytest.mark.anyio
    async def test_fake_data_cannot_be_corrupted_by_callers(
        self, client_dry: KubernetesClient
    ) -> None:
        """Each call returns fresh containers, so one caller cannot affect the next."""
        pods = await client_dry.list_pods("default")
        pods[0].labels["app"] = "tampered"
        pods.clear()
        events = await client_dry.get_events("default")
        events.clear()

        fresh_pods = await client_dry.list_pods("default")
        assert fresh_pods[0].labels["app"] == "healthy-ghost"
        assert len(await client_dry.get_events("default")) >= 1

    @pytest.mark.anyio
    async def test_pod_info_is_immutable(self, client_dry: KubernetesClient) -> None:
        pod = (await client_dry.list_pods("default"))[0]
        with pytest.raises(dataclasses.FrozenInstanceError):
            pod.phase = "Running"  # type: ignore[misc]


# ── Deployment name resolution ────────────────────────────────────────────────


class TestDeploymentNameFor:
    @pytest.mark.parametrize(
        ("target", "expected"),
        [
            # Already a Deployment / Service name (Alertmanager label): unchanged.
            ("ghost-app", "ghost-app"),
            ("web", "web"),
            ("my-svc", "my-svc"),
            # Deployment-managed pod names: generated suffixes are removed.
            ("ghost-app-7d9f8b6c5d-x2k4q", "ghost-app"),
            ("web-5d4f8c7b9-zx8kq", "web"),
            ("payments-api-6b474476c4-m7xqz", "payments-api"),
            # Looks like a pod but is not: must NOT be shortened.
            ("ghost-app-xyz", "ghost-app-xyz"),
            ("data-pipeline-worker", "data-pipeline-worker"),
        ],
    )
    def test_resolution_from_the_name_alone(self, target: str, expected: str) -> None:
        assert deployment_name_for(target) == expected

    def test_app_label_of_a_listed_pod_wins(self) -> None:
        """A pod's own `app` label beats any guess made from its name."""
        pod = PodInfo(
            name="ghost-app-xyz",
            namespace="default",
            phase="Running",
            restart_count=0,
            image="ghost-app:1.0",
            node="node-1",
            labels={"app": "ghost-app"},
        )
        assert deployment_name_for("ghost-app-xyz", [pod]) == "ghost-app"

    @pytest.mark.anyio
    async def test_other_pods_do_not_influence_the_result(
        self, client_dry: KubernetesClient
    ) -> None:
        pods = await client_dry.list_pods("default")
        assert deployment_name_for("other-app", pods) == "other-app"


# ── Namespace guard — reads ───────────────────────────────────────────────────


class TestNamespaceGuardReads:
    @pytest.mark.anyio
    async def test_list_pods_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError) as exc_info:
            await client_dry.list_pods("kube-system")
        assert "kube-system" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_get_pod_logs_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.get_pod_logs("some-pod", "prod")

    @pytest.mark.anyio
    async def test_get_events_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.get_events("monitoring")

    @pytest.mark.anyio
    async def test_list_deployments_unwatched_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.list_deployments("kube-system")


# ── Namespace guard — writes ──────────────────────────────────────────────────


class TestNamespaceGuardWrites:
    @pytest.mark.anyio
    async def test_restart_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.restart_deployment("my-app", "prod")

    @pytest.mark.anyio
    async def test_rollback_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.rollback_deployment("my-app", "prod", 1)

    @pytest.mark.anyio
    async def test_scale_deployment_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.scale_deployment("my-app", "prod", replicas=3)

    @pytest.mark.anyio
    async def test_set_memory_limit_unwatched_raises(
        self, client_live: KubernetesClient
    ) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.set_memory_limit("my-app", "prod", "app", "256Mi")

    @pytest.mark.anyio
    async def test_namespace_guard_checked_before_dry_run(
        self, client_dry: KubernetesClient
    ) -> None:
        """NamespaceNotWatchedError must be raised even when DRY_RUN=true,
        confirming the guard runs before the DryRunError backstop."""
        with pytest.raises(NamespaceNotWatchedError):
            await client_dry.restart_deployment("my-app", "prod")


# ── DryRunError backstop — writes ─────────────────────────────────────────────


class TestDryRunBackstop:
    @pytest.mark.anyio
    async def test_restart_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError) as exc_info:
            await client_dry.restart_deployment("ghost-app", "default")
        assert "restart_deployment" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_rollback_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError):
            await client_dry.rollback_deployment("ghost-app", "default", 1)

    @pytest.mark.anyio
    async def test_scale_dry_run_raises(self, client_dry: KubernetesClient) -> None:
        with pytest.raises(DryRunError):
            await client_dry.scale_deployment("ghost-app", "default", replicas=2)

    @pytest.mark.anyio
    async def test_set_memory_limit_dry_run_raises(
        self, client_dry: KubernetesClient
    ) -> None:
        with pytest.raises(DryRunError):
            await client_dry.set_memory_limit(
                "ghost-app", "default", "app", "512Mi"
            )


# ── DRY_RUN=false — the fake client cannot change a cluster ────────────────────


class TestLiveWritesOnTheFake:
    """With DRY_RUN=false the fake must refuse loudly, never fake a success."""

    MESSAGE = "FakeKubernetesClient cannot change a cluster"

    @pytest.mark.anyio
    async def test_restart_is_refused(self, client_live: KubernetesClient) -> None:
        with pytest.raises(ReadOnlyClusterError, match=self.MESSAGE) as exc_info:
            await client_live.restart_deployment("ghost-app", "default")
        assert "restart_deployment" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_rollback_is_refused(self, client_live: KubernetesClient) -> None:
        with pytest.raises(ReadOnlyClusterError, match=self.MESSAGE) as exc_info:
            await client_live.rollback_deployment("ghost-app", "default", 1)
        assert "rollback_deployment" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_scale_is_refused(self, client_live: KubernetesClient) -> None:
        with pytest.raises(ReadOnlyClusterError, match=self.MESSAGE) as exc_info:
            await client_live.scale_deployment("ghost-app", "default", replicas=2)
        assert "scale_deployment" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_set_memory_limit_is_refused(self, client_live: KubernetesClient) -> None:
        with pytest.raises(ReadOnlyClusterError, match=self.MESSAGE) as exc_info:
            await client_live.set_memory_limit("ghost-app", "default", "app", "512Mi")
        assert "set_memory_limit" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_refusal_applies_in_every_watched_namespace(
        self, client_live: KubernetesClient
    ) -> None:
        for ns in WATCHED:
            with pytest.raises(ReadOnlyClusterError, match=self.MESSAGE):
                await client_live.restart_deployment("ghost-app", ns)

    @pytest.mark.anyio
    async def test_namespace_guard_checked_before_the_refusal(
        self, client_live: KubernetesClient
    ) -> None:
        """An unwatched namespace is refused as such, not as a read-only cluster."""
        with pytest.raises(NamespaceNotWatchedError):
            await client_live.scale_deployment("ghost-app", "prod", replicas=2)

    @pytest.mark.anyio
    async def test_dry_run_backstop_checked_before_the_refusal(
        self, client_dry: KubernetesClient
    ) -> None:
        """DRY_RUN=true still raises DryRunError, not ReadOnlyClusterError."""
        with pytest.raises(DryRunError):
            await client_dry.set_memory_limit("ghost-app", "default", "app", "512Mi")


# ── Hypothesis: namespace guard applies to any unwatched namespace ─────────────


# Strategy: any string that is NOT in WATCHED.
_unwatched_namespaces = st.text(
    alphabet=st.characters(categories=("Ll", "Lu", "Nd"), include_characters="-"),
    min_size=1,
).filter(lambda ns: ns not in WATCHED and ns.strip() != "")


@h_settings(max_examples=50)
@given(namespace=_unwatched_namespaces)
def test_any_unwatched_namespace_refused_reads(namespace: str) -> None:
    """For any namespace not in WATCHED_NAMESPACES every read raises NamespaceNotWatchedError."""
    import asyncio

    client = FakeKubernetesClient(Settings(dry_run=True, watched_namespaces=WATCHED))

    async def _run() -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client.list_pods(namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_pod_logs("any-pod", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_events(namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_pod_logs_previous("any-pod", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_deployment("any-app", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_replicasets(namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.list_deployments(namespace)

    asyncio.run(_run())


@h_settings(max_examples=50)
@given(namespace=_unwatched_namespaces)
def test_any_unwatched_namespace_refused_writes(namespace: str) -> None:
    """For any namespace not in WATCHED_NAMESPACES every write raises NamespaceNotWatchedError."""
    import asyncio

    # DRY_RUN=false so we confirm the namespace guard fires before the write attempt.
    client = FakeKubernetesClient(Settings(dry_run=False, watched_namespaces=WATCHED))

    async def _run() -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await client.restart_deployment("app", namespace)
        with pytest.raises(NamespaceNotWatchedError):
            await client.rollback_deployment("app", namespace, 1)
        with pytest.raises(NamespaceNotWatchedError):
            await client.scale_deployment("app", namespace, replicas=1)
        with pytest.raises(NamespaceNotWatchedError):
            await client.set_memory_limit("app", namespace, "app", "256Mi")

    asyncio.run(_run())
