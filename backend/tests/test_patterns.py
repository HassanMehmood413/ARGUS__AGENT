"""Tests for the pattern rules added in Phase 3 (app.agents.patterns).

Covers:
- ``not_responding``: a container that is running, not ready and has never
  restarted, with a failing readiness probe.  Each of the four conditions is
  needed; without one of them the rule does not match.
- A running pod is only called healthy when it is also ready.
- frozen-specter, the built-in demo app for this failure, is diagnosed as a hung
  process and gets a restart.

The rules for the other categories are covered in ``tests/test_diagnosis.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import Evidence, build_evidence, find_target_pod
from app.agents.patterns import detect, diagnose_from_patterns
from app.config import Settings
from app.integrations.kubernetes import PodEvent, PodInfo
from app.integrations.kubernetes_fake import FakeKubernetesClient

T0 = datetime(2026, 10, 31, tzinfo=UTC)

READINESS_FAILED = (
    'Readiness probe failed: Get "http://10.244.0.21:8080/": context deadline exceeded '
    "(Client.Timeout exceeded while awaiting headers)"
)


def _pod(**overrides: object) -> PodInfo:
    base: dict[str, object] = {
        "name": "web-7d9f8b6c5d-x2k4q",
        "namespace": "default",
        "phase": "Running",
        "restart_count": 0,
        "image": "web:1.0",
        "node": "node-1",
        "labels": {"app": "web"},
        "container": "app",
        "state": "running",
        "ready": False,
    }
    base.update(overrides)
    return PodInfo(**base)  # type: ignore[arg-type]


def _event(reason: str, message: str = "", count: int = 1, type_: str = "Warning") -> PodEvent:
    return PodEvent(
        reason=reason, message=message, count=count, first_time=T0, last_time=T0, type=type_
    )


def _evidence(pod: PodInfo | None, events: list[PodEvent]) -> Evidence:
    return build_evidence("web", pod, "Listening on :8080\n", events)


async def _victim_context(deployment: str) -> IncidentContext:
    """Evidence for one built-in victim, built the way collect_evidence builds it."""
    client = FakeKubernetesClient(Settings())
    pods = await client.list_pods("default")
    pod = find_target_pod(deployment, deployment, pods)
    assert pod is not None
    evidence = build_evidence(
        deployment,
        pod,
        await client.get_pod_logs(pod.name, "default"),
        await client.get_events("default", pod_name=pod.name),
        deployment=await client.get_deployment(deployment, "default"),
        replicasets=await client.get_replicasets("default", deployment),
    )
    return IncidentContext(
        pod_name=deployment, deployment_name=deployment, namespace="default", evidence=evidence
    )


# ── not_responding ────────────────────────────────────────────────────────────


class TestNotResponding:
    def test_running_not_ready_never_restarted_with_a_failing_readiness_probe(self) -> None:
        evidence = _evidence(_pod(), [_event("Unhealthy", READINESS_FAILED, 24)])
        category, signals = detect(evidence)

        assert category == "not_responding"
        assert signals[0] == "pod status: Running, not ready (0 restarts)"
        assert signals[1] == f"event Unhealthy x24: {READINESS_FAILED}"

    def test_a_ready_pod_is_not_hung(self) -> None:
        """One old probe failure on a pod that answers again is not a hang."""
        evidence = _evidence(_pod(ready=True), [_event("Unhealthy", READINESS_FAILED, 1)])
        assert detect(evidence)[0] == "unknown"

    def test_a_pod_that_restarted_is_not_called_hung(self) -> None:
        """Running for a moment between two crashes is a crash loop, not a hang."""
        evidence = _evidence(_pod(restart_count=3), [_event("Unhealthy", READINESS_FAILED, 5)])
        assert detect(evidence)[0] == "unknown"

    def test_not_ready_without_a_failing_probe_may_still_be_starting(self) -> None:
        evidence = _evidence(_pod(), [_event("Started", "Container started", 1, "Normal")])
        assert detect(evidence)[0] == "unknown"

    @pytest.mark.parametrize(
        "event",
        [
            _event("Unhealthy", "Liveness probe failed: HTTP probe failed with statuscode: 500", 3),
            _event("Unhealthy", "Startup probe failed: dial tcp 10.244.0.9:8080: refused", 3),
            _event("Unhealthy", READINESS_FAILED, 3, "Normal"),
            _event("FailedScheduling", "0/1 nodes are available: readiness probe", 3),
        ],
    )
    def test_only_a_failing_readiness_probe_counts(self, event: PodEvent) -> None:
        assert detect(_evidence(_pod(), [event]))[0] == "unknown"

    def test_a_waiting_container_is_not_hung(self) -> None:
        pod = _pod(state="waiting", waiting_reason="ContainerCreating", phase="Pending")
        assert detect(_evidence(pod, [_event("Unhealthy", READINESS_FAILED, 2)]))[0] == "unknown"

    def test_no_pod_no_match(self) -> None:
        assert detect(_evidence(None, [_event("Unhealthy", READINESS_FAILED, 9)]))[0] == "unknown"

    def test_crash_loop_wins_over_a_failing_readiness_probe(self) -> None:
        """A crash-looping container fails its readiness probe too."""
        pod = _pod(state="waiting", waiting_reason="CrashLoopBackOff", restart_count=7)
        events = [_event("BackOff", "Back-off restarting failed container", 7)]
        events.append(_event("Unhealthy", READINESS_FAILED, 4))
        assert detect(_evidence(pod, events))[0] == "crash_loop"

    def test_oom_wins_over_a_failing_readiness_probe(self) -> None:
        pod = _pod(last_termination_reason="OOMKilled", restart_count=2)
        assert detect(_evidence(pod, [_event("Unhealthy", READINESS_FAILED, 4)]))[0] == "oom"

    def test_diagnosis_proposes_a_restart_and_cites_the_probe(self) -> None:
        context = IncidentContext(
            pod_name="web",
            deployment_name="web",
            namespace="default",
            evidence=_evidence(_pod(), [_event("Unhealthy", READINESS_FAILED, 24)]),
        )
        diagnosis = diagnose_from_patterns(context)

        assert diagnosis.category == "not_responding"
        assert diagnosis.root_cause == "web is running but has stopped responding."
        assert [fix.type for fix in diagnosis.proposed_actions] == ["restart_deployment"]
        assert diagnosis.proposed_actions[0].parameters == {}
        assert any("Readiness probe failed" in ref for ref in diagnosis.evidence_refs)
        assert "liveness probe" in diagnosis.reasoning


# ── healthy needs ready ───────────────────────────────────────────────────────


class TestHealthyNeedsReady:
    def test_running_and_ready_without_warnings_is_healthy(self) -> None:
        category, signals = detect(_evidence(_pod(ready=True), []))
        assert category == "healthy"
        assert signals == ["pod status: Running and ready (0 restarts, no warnings)"]

    def test_running_and_not_ready_is_never_healthy(self) -> None:
        """Without this a hung app whose events could not be read would be
        reported as "no problem found"."""
        assert detect(_evidence(_pod(), []))[0] == "unknown"


# ── The built-in victim ───────────────────────────────────────────────────────


class TestFrozenSpecter:
    @pytest.mark.anyio
    async def test_is_diagnosed_as_a_hung_process_and_gets_a_restart(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("frozen-specter"))

        assert diagnosis.category == "not_responding"
        assert diagnosis.confidence == 1.0
        assert [fix.type for fix in diagnosis.proposed_actions] == ["restart_deployment"]
        assert "pod status: Running, not ready (0 restarts)" in diagnosis.evidence_refs

    @pytest.mark.anyio
    async def test_healthy_ghost_is_still_healthy(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("healthy-ghost"))
        assert diagnosis.category == "healthy"
        assert diagnosis.proposed_actions == []
