"""Tests for the collect_evidence node.

Covers:
- Fake mode: the evidence of each demo victim, by Deployment name and by pod
  name, and of a workload the fake does not know.
- Which log is read: the current run, the previous run, or none.
- Failure policy: the pod list is required; every other read that fails
  becomes a warning and the investigation continues.
- A target that is not a Deployment gets no fix.
- The node uses the clients it is given.

Hypothesis property:
- For ANY combination of failing optional reads, the node returns evidence
  with a warning for each failure and does not raise.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.agents.nodes.collect_evidence import collect_evidence
from app.agents.nodes.propose_fix import propose_fix
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, build_clients
from app.integrations.kubernetes import (
    ContainerSpec,
    DeploymentInfo,
    KubernetesApiError,
    KubernetesClient,
    KubernetesTimeoutError,
    NamespaceNotWatchedError,
    PodEvent,
    PodInfo,
    PreviousLogsUnavailableError,
    ReplicaSetInfo,
)
from app.integrations.prometheus import MetricsClient, MetricsResult, WorkloadMetrics

NAMESPACE = "crypt"
POD = "web-7d9f8b6c5d-x2k4q"
_T0 = datetime(2026, 11, 22, 9, 0, tzinfo=UTC)

OPTIONAL_READS = ("get_replicasets", "get_deployment", "get_pod_logs", "get_events")


def _settings(**overrides: Any) -> Settings:
    return Settings(watched_namespaces=[NAMESPACE], **overrides)


def _state(target: str = POD, namespace: str = NAMESPACE) -> AgentState:
    return AgentState(incident_id="inc-1", pod_name=target, namespace=namespace)


def _pod(**overrides: Any) -> PodInfo:
    values: dict[str, Any] = {
        "name": POD,
        "namespace": NAMESPACE,
        "phase": "Running",
        "restart_count": 5,
        "image": "web:1.0",
        "node": "node-1",
        "labels": {"app": "web"},
        "container": "app",
        "state": "waiting",
        "waiting_reason": "CrashLoopBackOff",
        "last_termination_reason": "Error",
        "last_exit_code": 1,
        "owner_kind": "ReplicaSet",
        "owner_name": "web-7d9f8b6c5d",
    }
    values.update(overrides)
    return PodInfo(**values)


_DEPLOYMENT = DeploymentInfo(
    name="web",
    namespace=NAMESPACE,
    revision=1,
    replicas=1,
    ready_replicas=0,
    updated_replicas=1,
    containers=(ContainerSpec(name="app", image="web:1.0", memory_limit="64Mi"),),
)
_REPLICASET = ReplicaSetInfo(
    name="web-7d9f8b6c5d", namespace=NAMESPACE, revision=1, owner_deployment="web"
)
_EVENT = PodEvent(
    reason="BackOff",
    message="Back-off restarting failed container",
    count=5,
    first_time=_T0,
    last_time=_T0,
    type="Warning",
)


class StubKubernetes(KubernetesClient):
    """A cluster with one Deployment, scripted per test.

    ``fail`` maps a read to the exception it raises; ``calls`` records every
    read that reached the client.
    """

    def __init__(self, settings: Settings, pod: PodInfo | None = None) -> None:
        super().__init__(settings)
        self.pods: list[PodInfo] = [pod or _pod()]
        self.logs = "current run\nboom\n"
        self.previous_logs: str | None = None
        self.events: list[PodEvent] = [_EVENT]
        self.deployment: DeploymentInfo | None = _DEPLOYMENT
        self.replicasets: list[ReplicaSetInfo] = [_REPLICASET]
        self.fail: dict[str, Exception] = {}
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def _hit(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))
        if name in self.fail:
            raise self.fail[name]

    def called(self, name: str) -> list[tuple[Any, ...]]:
        return [args for call, args in self.calls if call == name]

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        self._hit("list_pods", namespace)
        return list(self.pods)

    async def _get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        self._hit("get_pod_logs", pod_name, container)
        return self.logs

    async def _get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        self._hit("get_pod_logs_previous", pod_name, container)
        if self.previous_logs is None:
            raise PreviousLogsUnavailableError(pod_name, "unable to retrieve container logs")
        return self.previous_logs

    async def _get_events(
        self, namespace: str, field_selector: str | None, pod_name: str | None
    ) -> list[PodEvent]:
        self._hit("get_events", pod_name)
        return list(self.events)

    async def _get_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo | None:
        self._hit("get_deployment", deployment_name)
        return self.deployment

    async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]:
        self._hit("get_replicasets", namespace)
        return list(self.replicasets)


class StubMetrics(MetricsClient):
    def __init__(self, settings: Settings, result: MetricsResult | None = None) -> None:
        super().__init__(settings)
        self.result = result or MetricsResult(metrics=WorkloadMetrics(cpu_usage_millicores=3.0))
        self.calls: list[tuple[str, str, list[str]]] = []

    async def _get_metrics(
        self, deployment_name: str, namespace: str, pod_names: Sequence[str]
    ) -> MetricsResult:
        self.calls.append((deployment_name, namespace, list(pod_names)))
        return self.result


def _stubs(
    pod: PodInfo | None = None, metrics: MetricsResult | None = None, **overrides: Any
) -> tuple[Settings, Clients, StubKubernetes, StubMetrics]:
    settings = _settings(**overrides)
    kubernetes = StubKubernetes(settings, pod)
    prometheus = StubMetrics(settings, metrics)
    return settings, Clients(kubernetes=kubernetes, metrics=prometheus), kubernetes, prometheus


# ── Fake mode: the demo victims ───────────────────────────────────────────────


class TestFakeMode:
    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("target", "deployment", "pod", "status"),
        [
            (
                "memory-zombie",
                "memory-zombie",
                "memory-zombie-6b474476c4-m7xqz",
                "CrashLoopBackOff",
            ),
            (
                "crash-wraith-7d9f8b6c5d-x2k4q",
                "crash-wraith",
                "crash-wraith-7d9f8b6c5d-x2k4q",
                "CrashLoopBackOff",
            ),
            (
                "cursed-release",
                "cursed-release",
                "cursed-release-8c9d7f6b5-q4w2n",
                "ImagePullBackOff",
            ),
            ("healthy-ghost", "healthy-ghost", "healthy-ghost-5d4f8c7b9-zx8kq", "Running"),
        ],
    )
    async def test_each_victim(self, target: str, deployment: str, pod: str, status: str) -> None:
        state = await collect_evidence(_state(target), _settings())
        evidence = state["evidence"]

        assert state["deployment_name"] == deployment
        assert state["deployment_missing"] is False
        assert evidence["pod"]["name"] == pod
        assert evidence["pod"]["status"] == status
        assert evidence["deployment"]["name"] == deployment
        assert evidence["metrics"]["memory_limit_bytes"] > 0

    @pytest.mark.anyio
    async def test_cursed_release_by_deployment_name_is_the_broken_pod(self) -> None:
        """The Deployment also has a healthy pod from revision 1; it is not the story."""
        evidence = (await collect_evidence(_state("cursed-release"), _settings()))["evidence"]

        assert evidence["pod"]["image"] == "cursed-release:2.0-cursed"
        assert (evidence["logs"], evidence["log_source"]) == ("", "none")
        assert evidence["warnings"] == [
            "The container has not started (ImagePullBackOff), so it has no log."
        ]
        assert [r["revision"] for r in evidence["deployment"]["revisions"]] == [2, 1]

    @pytest.mark.anyio
    async def test_cursed_release_by_its_healthy_pod_name_is_that_pod(self) -> None:
        state = await collect_evidence(_state("cursed-release-5f6d8c7b4-h2j5k"), _settings())
        assert state["deployment_name"] == "cursed-release"
        assert state["evidence"]["pod"]["status"] == "Running"
        assert "Listening on :8080" in state["evidence"]["logs"]

    @pytest.mark.anyio
    async def test_victims_with_logs_have_no_warnings(self) -> None:
        for target in ("memory-zombie", "crash-wraith", "healthy-ghost"):
            evidence = (await collect_evidence(_state(target), _settings()))["evidence"]
            assert evidence["warnings"] == []
            assert evidence["log_source"] == "current"

    @pytest.mark.anyio
    async def test_unknown_workload(self) -> None:
        state = await collect_evidence(_state("some-other-app"), _settings())
        evidence = state["evidence"]

        assert state["deployment_name"] == "some-other-app"
        assert state["deployment_missing"] is False
        assert evidence["pod"] is None
        assert evidence["metrics"] is None
        assert "FATAL" in evidence["logs"]
        assert len(evidence["warnings"]) == 1
        assert evidence["warnings"][0].startswith("No pod was found for 'some-other-app'")

    @pytest.mark.anyio
    async def test_unwatched_namespace_stops_the_run(self) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await collect_evidence(_state("memory-zombie", "kube-system"), _settings())


# ── Which log is read ─────────────────────────────────────────────────────────


class TestLogSelection:
    @pytest.mark.anyio
    async def test_waiting_container_is_explained_by_its_current_log(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert evidence["logs"] == "current run\nboom"
        assert evidence["log_source"] == "current"
        assert kubernetes.called("get_pod_logs") == [(POD, "app")]
        assert kubernetes.called("get_pod_logs_previous") == []

    @pytest.mark.anyio
    async def test_container_running_again_is_explained_by_its_previous_log(self) -> None:
        settings, clients, kubernetes, _ = _stubs(_pod(state="running", waiting_reason=None))
        kubernetes.previous_logs = "previous run\nkilled\n"
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert evidence["logs"] == "previous run\nkilled"
        assert evidence["log_source"] == "previous"
        assert evidence["warnings"] == []
        assert kubernetes.called("get_pod_logs") == []

    @pytest.mark.anyio
    async def test_unreadable_previous_log_falls_back_to_the_current_one(self) -> None:
        """Happens on kind: the runtime has already dropped the old container's log."""
        settings, clients, kubernetes, _ = _stubs(_pod(state="running", waiting_reason=None))
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert evidence["logs"] == "current run\nboom"
        assert evidence["log_source"] == "current"
        assert evidence["warnings"] == [
            "The log of the container run that crashed could not be read; "
            "the log shown is from the current run."
        ]
        assert len(kubernetes.called("get_pod_logs_previous")) == 1

    @pytest.mark.anyio
    async def test_empty_previous_log_falls_back_without_a_warning(self) -> None:
        settings, clients, kubernetes, _ = _stubs(_pod(state="running", waiting_reason=None))
        kubernetes.previous_logs = "\n"
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]
        assert (evidence["logs"], evidence["warnings"]) == ("current run\nboom", [])

    @pytest.mark.anyio
    async def test_empty_current_log_of_a_restarted_container_tries_the_previous_one(
        self,
    ) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.logs = ""
        kubernetes.previous_logs = "the run before\n"
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]
        assert (evidence["logs"], evidence["log_source"]) == ("the run before", "previous")

    @pytest.mark.anyio
    async def test_no_log_anywhere_is_reported_once(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.logs = ""
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert (evidence["logs"], evidence["log_source"]) == ("", "none")
        assert evidence["warnings"] == ["The container produced no log output."]

    @pytest.mark.anyio
    async def test_container_that_never_started_is_not_asked_for_a_log(self) -> None:
        pod = _pod(
            phase="Pending",
            restart_count=0,
            waiting_reason="ErrImagePull",
            last_termination_reason=None,
            last_exit_code=None,
        )
        settings, clients, kubernetes, _ = _stubs(pod)
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert kubernetes.called("get_pod_logs") == []
        assert kubernetes.called("get_pod_logs_previous") == []
        assert evidence["warnings"] == [
            "The container has not started (ErrImagePull), so it has no log."
        ]

    @pytest.mark.anyio
    async def test_log_that_cannot_be_read_is_a_warning(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_pod_logs"] = KubernetesTimeoutError("get_pod_logs", 10)
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert (evidence["logs"], evidence["log_source"]) == ("", "none")
        assert evidence["warnings"] == [
            "The container log could not be read: Kubernetes call 'get_pod_logs' "
            "timed out after 10 s."
        ]

    @pytest.mark.anyio
    async def test_no_pod_and_no_log_is_reported_once(self) -> None:
        """A target with no pod: "pod not found" from the log read adds nothing."""
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.pods = []
        kubernetes.fail["get_pod_logs"] = KubernetesApiError(
            "get_pod_logs", 'pods "no-such-app" not found', status=404
        )
        evidence = (await collect_evidence(_state("no-such-app"), settings, clients))["evidence"]

        assert evidence["pod"] is None
        assert len(evidence["warnings"]) == 1
        assert evidence["warnings"][0].startswith("No pod was found for 'no-such-app'")

    @pytest.mark.anyio
    async def test_secrets_in_the_log_never_reach_the_evidence(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.logs = "connecting with API_KEY=sk-live-abcdefghijklmnopqrstuvwx\nboom\n"
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]
        assert "abcdefghijklmnopqrstuvwx" not in evidence["logs"]
        assert "API_KEY=[REDACTED]" in evidence["logs"]


# ── Failure policy ────────────────────────────────────────────────────────────


class TestFailurePolicy:
    @pytest.mark.anyio
    async def test_everything_readable_means_no_warnings(self) -> None:
        settings, clients, _, _ = _stubs()
        state = await collect_evidence(_state(), settings, clients)
        assert state["evidence"]["warnings"] == []
        assert state["deployment_name"] == "web"
        assert state["evidence"]["metrics"]["cpu_usage_millicores"] == 3.0

    @pytest.mark.anyio
    async def test_pod_list_is_required(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["list_pods"] = KubernetesApiError(
            "list_pods", "the cluster could not be reached"
        )
        with pytest.raises(KubernetesApiError, match="could not be reached"):
            await collect_evidence(_state(), settings, clients)

    @pytest.mark.anyio
    async def test_unreadable_events_are_a_warning(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_events"] = KubernetesApiError("get_events", "forbidden", status=403)
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert evidence["events"] == []
        assert evidence["warnings"] == [
            "Events could not be read: Kubernetes call 'get_events' failed (HTTP 403): forbidden"
        ]
        assert evidence["logs"] == "current run\nboom"

    @pytest.mark.anyio
    async def test_unreadable_deployment_is_a_warning_not_a_missing_deployment(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_deployment"] = KubernetesTimeoutError("get_deployment", 10)
        state = await collect_evidence(_state(), settings, clients)

        assert state["deployment_missing"] is False
        assert state["evidence"]["deployment"] is None
        assert state["evidence"]["warnings"] == [
            "The Deployment could not be read: Kubernetes call 'get_deployment' "
            "timed out after 10 s."
        ]

    @pytest.mark.anyio
    async def test_unreadable_revision_history_falls_back_to_the_label(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_replicasets"] = KubernetesApiError("get_replicasets", "boom", 500)
        state = await collect_evidence(_state(), settings, clients)

        assert state["deployment_name"] == "web"  # from the pod's app label
        assert state["evidence"]["deployment"]["revisions"] == []
        assert state["evidence"]["warnings"][0].startswith(
            "The revision history could not be read:"
        )

    @pytest.mark.anyio
    async def test_unexpected_error_in_an_optional_read_is_a_warning(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_events"] = ValueError("a bug in the mapping")
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]
        assert evidence["warnings"] == ["Events could not be read: unexpected error (ValueError)."]

    @pytest.mark.anyio
    async def test_namespace_guard_is_never_downgraded_to_a_warning(self) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.fail["get_events"] = NamespaceNotWatchedError("other", [NAMESPACE])
        with pytest.raises(NamespaceNotWatchedError):
            await collect_evidence(_state(), settings, clients)

    @pytest.mark.anyio
    async def test_metrics_warnings_are_carried_into_the_evidence(self) -> None:
        unavailable = MetricsResult(warnings=("Prometheus is unavailable (the query timed out).",))
        settings, clients, _, _ = _stubs(metrics=unavailable)
        evidence = (await collect_evidence(_state(), settings, clients))["evidence"]

        assert evidence["metrics"] is None
        assert evidence["warnings"] == ["Prometheus is unavailable (the query timed out)."]
        assert evidence["pod"]["status"] == "CrashLoopBackOff"  # Kubernetes data is intact

    @pytest.mark.anyio
    async def test_metrics_are_asked_for_the_pods_of_the_deployment(self) -> None:
        settings, clients, kubernetes, prometheus = _stubs()
        kubernetes.pods.append(
            _pod(name="api-5d4f8c7b9-zx8kq", owner_name="api-5d4f8c7b9", labels={"app": "api"})
        )
        await collect_evidence(_state(), settings, clients)
        assert prometheus.calls == [("web", NAMESPACE, [POD])]

    @pytest.mark.anyio
    async def test_events_are_read_for_the_pod_and_the_deployment_by_its_resolved_name(
        self,
    ) -> None:
        settings, clients, kubernetes, _ = _stubs()
        kubernetes.replicasets = [
            ReplicaSetInfo(
                name="web-7d9f8b6c5d",
                namespace=NAMESPACE,
                revision=1,
                owner_deployment="storefront",
            )
        ]
        state = await collect_evidence(_state(), settings, clients)

        assert state["deployment_name"] == "storefront"  # owner reference beats the label
        assert kubernetes.called("get_deployment") == [("storefront",)]
        assert kubernetes.called("get_events") == [(POD,)]


@h_settings(max_examples=40, deadline=None)
@given(failing=st.sets(st.sampled_from(OPTIONAL_READS)), timeout=st.booleans())
def test_any_combination_of_failing_optional_reads_still_yields_evidence(
    failing: set[str], timeout: bool
) -> None:
    """For ANY set of optional reads that fail, the node returns evidence, with at
    least one warning per failed read, and never raises."""
    settings, clients, kubernetes, _ = _stubs()
    for read in failing:
        kubernetes.fail[read] = (
            KubernetesTimeoutError(read, 10) if timeout else KubernetesApiError(read, "boom", 500)
        )

    state = asyncio.run(collect_evidence(_state(), settings, clients))

    assert state["deployment_name"] == "web"
    assert state["deployment_missing"] is False
    assert len(state["evidence"]["warnings"]) >= len(failing)
    assert state["evidence"]["pod"]["name"] == POD
    if not failing:
        assert state["evidence"]["warnings"] == []


# ── A target that is not a Deployment ─────────────────────────────────────────


class TestTargetWithoutDeployment:
    @pytest.mark.anyio
    async def test_missing_deployment_is_flagged_and_explained(self) -> None:
        settings, clients, kubernetes, _ = _stubs(_pod(owner_kind="StatefulSet", owner_name="web"))
        kubernetes.deployment = None
        state = await collect_evidence(_state(), settings, clients)

        assert state["deployment_missing"] is True
        assert state["evidence"]["deployment"] is None
        assert state["evidence"]["warnings"] == [
            "No Deployment named 'web' exists in namespace 'crypt'. "
            "Argus only changes Deployments, so no fix can be proposed."
        ]

    @pytest.mark.anyio
    async def test_no_fix_is_proposed_for_it(self) -> None:
        state = AgentState(
            incident_id="inc-1",
            pod_name="web-0",
            namespace=NAMESPACE,
            deployment_name="web",
            deployment_missing=True,
            diagnosis={"proposed_actions": [{"type": "restart_deployment", "parameters": {}}]},
        )
        assert (await propose_fix(state, Settings()))["proposed_actions"] == []

    @pytest.mark.anyio
    async def test_same_diagnosis_with_a_deployment_is_proposed(self) -> None:
        state = AgentState(
            incident_id="inc-1",
            pod_name="web-0",
            namespace=NAMESPACE,
            deployment_name="web",
            deployment_missing=False,
            diagnosis={"proposed_actions": [{"type": "restart_deployment", "parameters": {}}]},
        )
        (action,) = (await propose_fix(state, Settings()))["proposed_actions"]
        assert action["name"] == "restart_deployment"


# ── Clients are passed in ─────────────────────────────────────────────────────


class TestClients:
    @pytest.mark.anyio
    async def test_given_clients_are_used_whatever_the_mode_says(self) -> None:
        """With KUBERNETES_MODE=real a node that built its own client would need a cluster."""
        settings, clients, kubernetes, prometheus = _stubs(kubernetes_mode="real")
        await collect_evidence(_state(), settings, clients)
        assert kubernetes.calls and prometheus.calls

    @pytest.mark.anyio
    async def test_without_clients_the_node_builds_them_from_the_settings(self) -> None:
        state = await collect_evidence(_state("healthy-ghost"), _settings())
        assert state["evidence"]["pod"]["name"] == "healthy-ghost-5d4f8c7b9-zx8kq"

    def test_build_clients_shares_the_settings(self) -> None:
        settings = _settings()
        clients = build_clients(settings)
        assert clients.kubernetes._settings is settings
        assert clients.metrics._settings is settings
