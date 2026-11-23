"""Tests for app.integrations.kubernetes_real.

The client is exercised against the recorded cluster in ``tests.kube_fixtures``
(the official client's model objects, no network).

Covers:
- Mapping of real pod states: a crash-looping pod is ``Running`` with the
  failure in its container state; an image-pull failure is ``Pending``.
- Which container describes a multi-container pod, init containers, and a pod
  the scheduler could not place.
- Logs (current and previous run), events, Deployments and ReplicaSets.
- Every call carries the request timeout; a slow call raises
  ``KubernetesTimeoutError``; a rejected or unreachable call raises
  ``KubernetesApiError``.
- Names from alert labels are validated before they reach a selector.
- Credentials: a missing kubeconfig raises ``KubernetesConfigError``.
- Namespace guard: no API call is made for an unwatched namespace.
- The writes are in test_kubernetes_writes.py.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
import urllib3
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from kubernetes import client as k8s
from kubernetes.config.config_exception import ConfigException

from app.config import Settings
from app.integrations import kubernetes_real
from app.integrations.clients import get_kubernetes_client
from app.integrations.kubernetes import (
    DryRunError,
    KubernetesApiError,
    KubernetesConfigError,
    KubernetesTimeoutError,
    NamespaceNotWatchedError,
    PreviousLogsUnavailableError,
)
from app.integrations.kubernetes_real import RealKubernetesClient, map_event, map_pod
from tests import kube_fixtures as kf

WATCHED = ["crypt"]


def _settings(**overrides: Any) -> Settings:
    return Settings(kubernetes_mode="real", watched_namespaces=WATCHED, **overrides)


def _client(
    core: kf.FakeCoreApi | None = None,
    apps: kf.FakeAppsApi | None = None,
    **overrides: Any,
) -> tuple[RealKubernetesClient, kf.FakeCoreApi, kf.FakeAppsApi]:
    core = core or kf.FakeCoreApi()
    apps = apps or kf.FakeAppsApi()
    return RealKubernetesClient(_settings(**overrides), core_api=core, apps_api=apps), core, apps


# ── Pods ──────────────────────────────────────────────────────────────────────


class TestListPods:
    @pytest.mark.anyio
    async def test_returns_every_pod_of_the_namespace(self) -> None:
        client, core, _ = _client()
        pods = await client.list_pods("crypt")
        assert {p.name for p in pods} == {
            kf.WRAITH_POD,
            kf.ZOMBIE_POD,
            kf.CURSED_BROKEN_POD,
            kf.CURSED_HEALTHY_POD,
            kf.GHOST_POD,
            kf.SPECTER_POD,
        }
        assert core.calls[0][1] == ("crypt",)

    @pytest.mark.anyio
    async def test_crash_looping_pod_is_running_with_the_failure_in_its_container(
        self,
    ) -> None:
        client, _, _ = _client()
        pod = next(p for p in await client.list_pods("crypt") if p.name == kf.WRAITH_POD)

        assert pod.phase == "Running"
        assert pod.status == "CrashLoopBackOff"
        assert pod.state == "waiting"
        assert pod.waiting_reason == "CrashLoopBackOff"
        assert "back-off 5m0s" in (pod.waiting_message or "")
        assert pod.last_termination_reason == "Error"
        assert pod.last_exit_code == 1
        assert pod.restart_count == 13
        assert pod.ready is False
        assert pod.troubled is True

    @pytest.mark.anyio
    async def test_oom_killed_pod_reports_the_reason_and_exit_code(self) -> None:
        client, _, _ = _client()
        pod = next(p for p in await client.list_pods("crypt") if p.name == kf.ZOMBIE_POD)

        assert pod.phase == "Running"
        assert pod.last_termination_reason == "OOMKilled"
        assert pod.last_exit_code == 137
        assert pod.image == "python:3.11-alpine"  # as written in the pod spec

    @pytest.mark.anyio
    async def test_image_pull_failure_is_pending_and_never_restarted(self) -> None:
        client, _, _ = _client()
        pod = next(p for p in await client.list_pods("crypt") if p.name == kf.CURSED_BROKEN_POD)

        assert pod.phase == "Pending"
        assert pod.status == "ImagePullBackOff"
        assert pod.restart_count == 0
        assert pod.last_termination_reason is None
        assert pod.image == "busybox:2.0-cursed"
        assert pod.troubled is True

    @pytest.mark.anyio
    async def test_hung_pod_differs_from_a_healthy_one_only_in_readiness(self) -> None:
        """frozen-specter: its process is stopped.  Kubernetes still calls the
        pod Running, with a running container and no restart."""
        client, _, _ = _client()
        pods = {p.name: p for p in await client.list_pods("crypt")}
        frozen, healthy = pods[kf.SPECTER_POD], pods[kf.GHOST_POD]

        assert (frozen.phase, frozen.status, frozen.state) == ("Running", "Running", "running")
        assert (frozen.restart_count, frozen.last_termination_reason) == (0, None)
        assert frozen.troubled is False
        assert frozen.ready is False
        assert healthy.ready is True

    @pytest.mark.anyio
    async def test_healthy_pod(self) -> None:
        client, _, _ = _client()
        pod = next(p for p in await client.list_pods("crypt") if p.name == kf.GHOST_POD)

        assert (pod.phase, pod.status, pod.state) == ("Running", "Running", "running")
        assert pod.ready is True
        assert pod.troubled is False
        assert pod.container == "app"
        assert pod.node == kf.NODE
        assert pod.labels["app"] == "healthy-ghost"

    @pytest.mark.anyio
    async def test_owner_reference_names_the_replica_set(self) -> None:
        client, _, _ = _client()
        pod = next(p for p in await client.list_pods("crypt") if p.name == kf.WRAITH_POD)
        assert (pod.owner_kind, pod.owner_name) == ("ReplicaSet", "crash-wraith-84f7b6d68")


class TestMapPod:
    def test_a_running_container_carries_its_start_time(self) -> None:
        info = map_pod(
            kf.pod("web-5d4f8c7b9-zx8kq", "web", statuses=[kf.container_status(kf.running())])
        )
        assert info.started_at == datetime(2026, 11, 22, 9, 30, tzinfo=UTC)

    def test_no_start_time_unless_the_container_is_running_and_says_when(self) -> None:
        waiting = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            statuses=[kf.container_status(kf.waiting("CrashLoopBackOff"))],
        )
        unscheduled = kf.pod("web-5d4f8c7b9-zx8kq", "web", phase="Pending")
        running_since_unknown = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            statuses=[
                kf.container_status(k8s.V1ContainerState(running=k8s.V1ContainerStateRunning()))
            ],
        )
        assert map_pod(waiting).started_at is None
        assert map_pod(unscheduled).started_at is None
        info = map_pod(running_since_unknown)
        assert (info.state, info.started_at) == ("running", None)

    def test_a_pod_being_deleted_is_terminating(self) -> None:
        pod = kf.pod("web-5d4f8c7b9-zx8kq", "web", statuses=[kf.container_status(kf.running())])
        assert map_pod(pod).terminating is False
        assert pod.metadata is not None
        pod.metadata.deletion_timestamp = datetime(2026, 11, 22, 9, 35, tzinfo=UTC)
        assert map_pod(pod).terminating is True

    def test_the_failing_container_describes_a_multi_container_pod(self) -> None:
        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            containers=[kf.container("proxy"), kf.container("app", image="web:2")],
            statuses=[
                kf.container_status(kf.running(), name="proxy", ready=True),
                kf.container_status(
                    kf.waiting("CrashLoopBackOff"),
                    name="app",
                    restarts=4,
                    last_state=kf.terminated("Error", 2),
                ),
            ],
        )
        info = map_pod(pod)
        assert info.container == "app"
        assert info.image == "web:2"
        assert info.status == "CrashLoopBackOff"
        assert info.last_exit_code == 2

    def test_most_restarts_wins_when_nothing_is_waiting(self) -> None:
        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            containers=[kf.container("a"), kf.container("b")],
            statuses=[
                kf.container_status(kf.running(), name="a", restarts=1, ready=True),
                kf.container_status(
                    kf.running(), name="b", restarts=6, last_state=kf.terminated("OOMKilled", 137)
                ),
            ],
        )
        info = map_pod(pod)
        assert info.container == "b"
        assert info.state == "running"
        assert info.last_termination_reason == "OOMKilled"
        assert info.status == "Running"  # running again; the kill is in the last state

    def test_container_still_starting_is_not_trouble(self) -> None:
        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            phase="Pending",
            statuses=[kf.container_status(kf.waiting("ContainerCreating"))],
        )
        info = map_pod(pod)
        assert info.status == "ContainerCreating"
        assert info.troubled is False

    def test_terminated_container_reports_its_reason_as_status(self) -> None:
        pod = kf.pod(
            "job-5d4f8c7b9-zx8kq",
            "job",
            phase="Failed",
            statuses=[kf.container_status(kf.terminated("Error", 3))],
        )
        info = map_pod(pod)
        assert (info.state, info.status, info.last_exit_code) == ("terminated", "Error", 3)

    def test_unfinished_init_container_blocks_the_pod(self) -> None:
        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            phase="Pending",
            statuses=[kf.container_status(kf.waiting("PodInitializing"))],
            init_statuses=[kf.container_status(kf.waiting("ImagePullBackOff"), name="migrate")],
        )
        info = map_pod(pod)
        assert info.container == "migrate"
        assert info.status == "ImagePullBackOff"

    def test_finished_init_container_is_ignored(self) -> None:
        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            statuses=[kf.container_status(kf.running(), ready=True)],
            init_statuses=[
                kf.container_status(kf.terminated("Completed", 0), name="migrate", restarts=3)
            ],
        )
        assert map_pod(pod).container == "app"

    def test_unschedulable_pod_has_no_container_status(self) -> None:
        from kubernetes import client as k8s

        pod = kf.pod(
            "web-5d4f8c7b9-zx8kq",
            "web",
            phase="Pending",
            node=None,
            conditions=[
                k8s.V1PodCondition(
                    type="PodScheduled",
                    status="False",
                    reason="Unschedulable",
                    message="0/1 nodes are available: 1 Insufficient memory.",
                )
            ],
        )
        info = map_pod(pod)
        assert info.status == "Unschedulable"
        assert "Insufficient memory" in (info.waiting_message or "")
        assert info.node == ""
        assert info.container == "app"
        assert info.restart_count == 0

    def test_pod_without_owner(self) -> None:
        info = map_pod(kf.pod("lonely", "lonely", owner_name="", statuses=None))
        assert (info.owner_kind, info.owner_name) == (None, None)
        assert info.state == "unknown"
        assert info.status == "Running"


# ── Logs ──────────────────────────────────────────────────────────────────────


class TestLogs:
    @pytest.mark.anyio
    async def test_current_log_is_read_with_tail_and_container(self) -> None:
        client, core, _ = _client()
        text = await client.get_pod_logs(kf.WRAITH_POD, "crypt", tail_lines=2, container="app")

        assert text.splitlines() == [
            "ERROR Lost connection to the spirit realm",
            "FATAL Unrecoverable startup error - exiting with code 1",
        ]
        kwargs = core.called("read_namespaced_pod_log")[0]
        assert kwargs["tail_lines"] == 2
        assert kwargs["container"] == "app"
        assert kwargs["previous"] is False

    @pytest.mark.anyio
    async def test_default_tail_is_200_lines(self) -> None:
        client, core, _ = _client()
        await client.get_pod_logs(kf.WRAITH_POD, "crypt")
        kwargs = core.called("read_namespaced_pod_log")[0]
        assert kwargs["tail_lines"] == 200
        assert "container" not in kwargs

    @pytest.mark.anyio
    async def test_container_that_never_started_is_an_api_error(self) -> None:
        client, _, _ = _client()
        with pytest.raises(KubernetesApiError, match="waiting to start") as exc_info:
            await client.get_pod_logs(kf.CURSED_BROKEN_POD, "crypt")
        assert exc_info.value.status == 400

    @pytest.mark.anyio
    async def test_previous_log_is_read_with_previous_flag(self) -> None:
        core = kf.FakeCoreApi(previous_logs={kf.WRAITH_POD: "previous run\nboom\n"})
        client, _, _ = _client(core)
        assert await client.get_pod_logs_previous(kf.WRAITH_POD, "crypt") == "previous run\nboom\n"
        assert core.called("read_namespaced_pod_log")[0]["previous"] is True

    @pytest.mark.anyio
    async def test_missing_previous_log_raises_its_own_error(self) -> None:
        client, _, _ = _client()
        with pytest.raises(PreviousLogsUnavailableError, match="not found") as exc_info:
            await client.get_pod_logs_previous(kf.GHOST_POD, "crypt")
        assert exc_info.value.pod_name == kf.GHOST_POD

    @pytest.mark.anyio
    async def test_kind_failure_to_retrieve_previous_log(self) -> None:
        """Seen on kind: the runtime has dropped the old container's log."""
        core = kf.FakeCoreApi(
            previous_logs={
                kf.WRAITH_POD: kf.api_error(
                    500, "unable to retrieve container logs for containerd://x"
                )
            }
        )
        client, _, _ = _client(core)
        with pytest.raises(PreviousLogsUnavailableError, match="unable to retrieve"):
            await client.get_pod_logs_previous(kf.WRAITH_POD, "crypt")

    @pytest.mark.anyio
    @pytest.mark.parametrize("name", ["Not_A_Pod", "a b", "x,involvedObject.kind=Secret", ""])
    async def test_invalid_pod_name_is_refused_without_a_call(self, name: str) -> None:
        client, core, _ = _client()
        with pytest.raises(KubernetesApiError, match="not a valid pod name"):
            await client.get_pod_logs(name, "crypt")
        assert core.calls == []


# ── Events ────────────────────────────────────────────────────────────────────


class TestEvents:
    @pytest.mark.anyio
    async def test_events_of_one_pod_are_selected_by_name(self) -> None:
        client, core, _ = _client()
        events = await client.get_events("crypt", pod_name=kf.CURSED_BROKEN_POD)

        assert core.called("list_namespaced_event")[0]["field_selector"] == (
            f"involvedObject.name={kf.CURSED_BROKEN_POD}"
        )
        assert [e.reason for e in events] == ["Pulling", "Failed", "Failed", "BackOff", "Failed"]
        assert events[-1].message == "Error: ImagePullBackOff"
        assert events[-1].count == 196
        assert events[-1].type == "Warning"

    @pytest.mark.anyio
    async def test_events_are_ordered_oldest_first(self) -> None:
        client, _, _ = _client()
        events = await client.get_events("crypt")
        times = [e.last_time for e in events]
        assert times == sorted(times)
        assert len(events) == len(kf.victim_events())

    @pytest.mark.anyio
    async def test_extra_field_selector_is_combined(self) -> None:
        client, core, _ = _client()
        await client.get_events("crypt", field_selector="type=Warning", pod_name=kf.ZOMBIE_POD)
        assert core.called("list_namespaced_event")[0]["field_selector"] == (
            f"type=Warning,involvedObject.name={kf.ZOMBIE_POD}"
        )

    @pytest.mark.anyio
    async def test_invalid_object_name_never_reaches_the_selector(self) -> None:
        client, core, _ = _client()
        with pytest.raises(KubernetesApiError, match="not a valid object name"):
            await client.get_events("crypt", pod_name="x,metadata.namespace=kube-system")
        assert core.calls == []

    def test_event_without_legacy_timestamps_uses_event_time_and_series(self) -> None:
        from datetime import UTC, datetime

        from kubernetes import client as k8s

        when = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)
        later = datetime(2026, 11, 22, 10, 5, tzinfo=UTC)
        raw = k8s.CoreV1Event(
            metadata=k8s.V1ObjectMeta(name="e1", namespace="crypt"),
            involved_object=k8s.V1ObjectReference(name="web"),
            reason="BackOff",
            message="Back-off restarting failed container",
            type="Warning",
            event_time=when,
            series=k8s.CoreV1EventSeries(count=7, last_observed_time=later),
        )
        mapped = map_event(raw)
        assert (mapped.first_time, mapped.last_time, mapped.count) == (when, later, 7)

    def test_event_with_nothing_but_a_reason_still_maps(self) -> None:
        from kubernetes import client as k8s

        raw = k8s.CoreV1Event(
            metadata=k8s.V1ObjectMeta(name="e1", namespace="crypt"),
            involved_object=k8s.V1ObjectReference(name="web"),
            reason="Killing",
        )
        mapped = map_event(raw)
        assert (mapped.reason, mapped.message, mapped.count, mapped.type) == (
            "Killing",
            "",
            1,
            "Normal",
        )
        assert mapped.last_time.tzinfo is not None


# ── Deployments and ReplicaSets ───────────────────────────────────────────────


class TestDeployments:
    @pytest.mark.anyio
    async def test_deployment_with_resources_and_revision(self) -> None:
        client, _, _ = _client()
        deployment = await client.get_deployment("memory-zombie", "crypt")

        assert deployment is not None
        assert (deployment.name, deployment.namespace, deployment.revision) == (
            "memory-zombie",
            "crypt",
            1,
        )
        assert (deployment.replicas, deployment.ready_replicas, deployment.updated_replicas) == (
            1,
            0,
            1,
        )
        (app,) = deployment.containers
        assert (app.name, app.image, app.memory_limit, app.memory_request, app.cpu_request) == (
            "app",
            "python:3.11-alpine",
            "64Mi",
            "32Mi",
            "10m",
        )
        assert app.cpu_limit is None

    @pytest.mark.anyio
    async def test_every_deployment_of_the_namespace_in_one_call(self) -> None:
        client, core, apps = _client()
        deployments = await client.list_deployments("crypt")

        assert [d.name for d in deployments] == [
            "crash-wraith",
            "cursed-release",
            "frozen-specter",
            "healthy-ghost",
            "memory-zombie",
        ]
        assert {d.namespace for d in deployments} == {"crypt"}
        zombie = deployments[-1]
        assert (zombie.ready_replicas, zombie.containers[0].memory_limit) == (0, "64Mi")
        assert zombie.labels["argus.dev/victim"] == "true"
        (call,) = apps.called("list_namespaced_deployment")
        assert call["limit"] == kubernetes_real._LIST_LIMIT
        assert len(apps.calls) == 1
        assert core.calls == []

    @pytest.mark.anyio
    async def test_deployments_are_listed_by_name_from_the_namespace_asked(self) -> None:
        apps = kf.FakeAppsApi(
            deployments=[
                kf.deployment("web"),
                kf.deployment("api"),
                kf.deployment("cache", namespace="other"),
            ]
        )
        client, _, _ = _client(apps=apps)
        assert [d.name for d in await client.list_deployments("crypt")] == ["api", "web"]

    @pytest.mark.anyio
    async def test_a_forbidden_list_of_deployments_is_raised(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls["list_namespaced_deployment"] = kf.api_error(
            403, 'deployments.apps is forbidden: User "argus" cannot list', reason="Forbidden"
        )
        client, _, _ = _client(apps=apps)
        with pytest.raises(KubernetesApiError) as exc_info:
            await client.list_deployments("crypt")
        assert exc_info.value.status == 403

    @pytest.mark.anyio
    async def test_missing_deployment_is_none(self) -> None:
        client, _, _ = _client()
        assert await client.get_deployment("no-such-app", "crypt") is None

    @pytest.mark.anyio
    async def test_invalid_deployment_name_is_none_without_a_call(self) -> None:
        client, _, apps = _client()
        assert await client.get_deployment("Not A Name", "crypt") is None
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_other_api_errors_are_raised(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls["read_namespaced_deployment"] = kf.api_error(
            403, 'deployments.apps "x" is forbidden', reason="Forbidden"
        )
        client, _, _ = _client(apps=apps)
        with pytest.raises(KubernetesApiError, match="forbidden") as exc_info:
            await client.get_deployment("memory-zombie", "crypt")
        assert exc_info.value.status == 403

    @pytest.mark.anyio
    async def test_deployment_without_status_counts_as_zero(self) -> None:
        apps = kf.FakeAppsApi(deployments=[kf.deployment("web", ready=None, updated=None)])
        client, _, _ = _client(apps=apps)
        deployment = await client.get_deployment("web", "crypt")
        assert deployment is not None
        assert (deployment.ready_replicas, deployment.updated_replicas) == (0, 0)

    @pytest.mark.anyio
    async def test_replica_sets_carry_revision_owner_and_image(self) -> None:
        client, _, _ = _client()
        history = await client.get_replicasets("crypt", "cursed-release")

        assert [(rs.revision, rs.name) for rs in history] == [
            (2, "cursed-release-65cc7879c5"),
            (1, "cursed-release-78f65f8f47"),
        ]
        assert history[0].images == ("busybox:2.0-cursed",)
        assert (history[0].ready_replicas, history[1].ready_replicas) == (0, 1)
        assert {rs.owner_deployment for rs in history} == {"cursed-release"}

    @pytest.mark.anyio
    async def test_all_replica_sets_of_the_namespace(self) -> None:
        client, _, _ = _client()
        assert len(await client.get_replicasets("crypt")) == 6

    @pytest.mark.anyio
    async def test_replica_set_without_a_deployment_has_no_owner(self) -> None:
        apps = kf.FakeAppsApi(replica_sets=[kf.replica_set("standalone", None)])
        client, _, _ = _client(apps=apps)
        (only,) = await client.get_replicasets("crypt")
        assert only.owner_deployment is None
        assert await client.get_replicasets("crypt", "standalone") == []


# ── Timeouts and errors ───────────────────────────────────────────────────────


class TestTimeoutsAndErrors:
    @pytest.mark.anyio
    async def test_every_call_carries_the_request_timeout(self) -> None:
        client, core, apps = _client(kubernetes_timeout_seconds=7)
        await client.list_pods("crypt")
        await client.get_pod_logs(kf.WRAITH_POD, "crypt")
        await client.get_events("crypt")
        await client.get_deployment("memory-zombie", "crypt")
        await client.get_replicasets("crypt")
        await client.list_deployments("crypt")

        timeouts = [kwargs["_request_timeout"] for _, _, kwargs in core.calls + apps.calls]
        assert timeouts == [7.0] * 6

    @pytest.mark.anyio
    async def test_slow_call_raises_timeout_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = kf.FakeCoreApi()
        core.delay = 0.5
        client, _, _ = _client(core)
        monkeypatch.setattr(client, "_timeout", 0.05)
        monkeypatch.setattr(kubernetes_real, "_AWAIT_MARGIN_SECONDS", 0.0)

        with pytest.raises(KubernetesTimeoutError, match="list_pods") as exc_info:
            await client.list_pods("crypt")
        assert exc_info.value.operation == "list_pods"
        await asyncio.sleep(0.6)  # let the worker thread finish before the loop closes

    @pytest.mark.anyio
    async def test_http_client_timeout_is_a_timeout_error(self) -> None:
        core = kf.FakeCoreApi()
        core.failure = urllib3.exceptions.ReadTimeoutError(None, "/api", "read timed out")  # type: ignore[arg-type]
        client, _, _ = _client(core)
        with pytest.raises(KubernetesTimeoutError):
            await client.list_pods("crypt")

    @pytest.mark.anyio
    async def test_connect_timeout_wrapped_in_max_retry_is_a_timeout_error(self) -> None:
        core = kf.FakeCoreApi()
        cause = urllib3.exceptions.ConnectTimeoutError(None, "connect timed out")
        core.failure = urllib3.exceptions.MaxRetryError(None, "/api", cause)  # type: ignore[arg-type]
        client, _, _ = _client(core)
        with pytest.raises(KubernetesTimeoutError):
            await client.get_events("crypt")

    @pytest.mark.anyio
    async def test_unreachable_cluster_is_an_api_error(self) -> None:
        core = kf.FakeCoreApi()
        cause = urllib3.exceptions.NewConnectionError(None, "connection refused")  # type: ignore[arg-type]
        core.failure = urllib3.exceptions.MaxRetryError(None, "/api", cause)  # type: ignore[arg-type]
        client, _, _ = _client(core)
        with pytest.raises(KubernetesApiError, match="could not be reached") as exc_info:
            await client.list_pods("crypt")
        assert exc_info.value.status is None

    @pytest.mark.anyio
    async def test_api_error_without_a_json_body_uses_the_reason(self) -> None:
        from kubernetes.client.exceptions import ApiException

        core = kf.FakeCoreApi()
        core.failure = ApiException(status=503, reason="Service Unavailable")
        client, _, _ = _client(core)
        with pytest.raises(KubernetesApiError, match="Service Unavailable") as exc_info:
            await client.list_pods("crypt")
        assert exc_info.value.status == 503


# ── Credentials ───────────────────────────────────────────────────────────────


class TestCredentials:
    def test_no_credentials_raises_config_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _no_cluster(**_: Any) -> None:
            raise ConfigException("Service host/port is not set.")

        def _no_kubeconfig(**_: Any) -> None:
            raise ConfigException("Invalid kube-config file. No configuration found.")

        monkeypatch.setattr(kubernetes_real.k8s_config, "load_incluster_config", _no_cluster)
        monkeypatch.setattr(kubernetes_real.k8s_config, "load_kube_config", _no_kubeconfig)

        with pytest.raises(KubernetesConfigError, match="KUBERNETES_MODE=real") as exc_info:
            RealKubernetesClient(_settings())
        assert "the current context" in str(exc_info.value)

    def test_configured_context_is_used_and_named_in_the_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: dict[str, Any] = {}

        def _no_cluster(**_: Any) -> None:
            raise ConfigException("not in a cluster")

        def _wrong_context(**kwargs: Any) -> None:
            seen.update(kwargs)
            raise ConfigException("context not found")

        monkeypatch.setattr(kubernetes_real.k8s_config, "load_incluster_config", _no_cluster)
        monkeypatch.setattr(kubernetes_real.k8s_config, "load_kube_config", _wrong_context)

        with pytest.raises(KubernetesConfigError, match="context 'kind-argus'"):
            RealKubernetesClient(_settings(kubernetes_context="kind-argus"))
        assert seen["context"] == "kind-argus"

    def test_in_cluster_credentials_win_and_retries_are_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def _in_cluster(client_configuration: Any) -> None:
            client_configuration.host = "https://10.96.0.1:443"
            captured["configuration"] = client_configuration

        def _must_not_be_called(**_: Any) -> None:
            raise AssertionError("kubeconfig must not be read inside a cluster")

        monkeypatch.setattr(kubernetes_real.k8s_config, "load_incluster_config", _in_cluster)
        monkeypatch.setattr(kubernetes_real.k8s_config, "load_kube_config", _must_not_be_called)

        RealKubernetesClient(_settings())
        assert captured["configuration"].retries == 0

    def test_factory_builds_the_real_client_in_real_mode(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(kubernetes_real, "load_api_client", lambda settings: object())
        assert isinstance(get_kubernetes_client(_settings()), RealKubernetesClient)

    def test_injected_api_objects_need_no_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _must_not_be_called(settings: Settings) -> Any:
            raise AssertionError("credentials must not be loaded")

        monkeypatch.setattr(kubernetes_real, "load_api_client", _must_not_be_called)
        _client()


# ── Guards ────────────────────────────────────────────────────────────────────


class TestGuards:
    @pytest.mark.anyio
    async def test_unwatched_namespace_makes_no_api_call(self) -> None:
        client, core, apps = _client()
        with pytest.raises(NamespaceNotWatchedError):
            await client.list_pods("kube-system")
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_pod_logs(kf.WRAITH_POD, "default")
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_pod_logs_previous(kf.WRAITH_POD, "default")
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_events("monitoring")
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_deployment("memory-zombie", "default")
        with pytest.raises(NamespaceNotWatchedError):
            await client.get_replicasets("default")
        with pytest.raises(NamespaceNotWatchedError):
            await client.list_deployments("default")
        assert core.calls == []
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_a_dry_run_write_makes_no_api_call(self) -> None:
        dry, core, apps = _client()
        with pytest.raises(DryRunError):
            await dry.restart_deployment("memory-zombie", "crypt")
        assert core.calls == []
        assert apps.calls == []


_unwatched = st.text(
    alphabet=st.characters(categories=("Ll", "Lu", "Nd"), include_characters="-."),
    min_size=1,
).filter(lambda ns: ns not in WATCHED)


@h_settings(max_examples=50, deadline=None)
@given(namespace=_unwatched)
def test_any_unwatched_namespace_is_refused_before_any_api_call(namespace: str) -> None:
    """For ANY namespace outside WATCHED_NAMESPACES, no read reaches the cluster."""
    core, apps = kf.FakeCoreApi(), kf.FakeAppsApi()
    client = RealKubernetesClient(_settings(), core_api=core, apps_api=apps)

    async def _run() -> None:
        reads = [
            client.list_pods(namespace),
            client.get_pod_logs("any-pod", namespace),
            client.get_pod_logs_previous("any-pod", namespace),
            client.get_events(namespace),
            client.get_deployment("any-app", namespace),
            client.get_replicasets(namespace),
            client.list_deployments(namespace),
        ]
        for read in reads:
            with pytest.raises(NamespaceNotWatchedError):
                await read

    asyncio.run(_run())
    assert core.calls == []
    assert apps.calls == []
