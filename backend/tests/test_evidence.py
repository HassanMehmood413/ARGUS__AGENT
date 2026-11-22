"""Tests for the Phase 2 parts of app.agents.evidence and app.agents.patterns.

(The Phase 1 behaviour of both modules is covered in test_diagnosis.py.)

Covers:
- Logs: redaction before truncation, the 200-line and character limits.
- Pod, Deployment, revision and metrics evidence; event ordering and limit.
- Which pod of a Deployment an incident is about.
- Pattern rules on pods shaped as a real cluster reports them.
- The memory limit that is proposed, and when a rollback is not possible.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import (
    MAX_EVENTS,
    MAX_LOG_CHARS,
    MAX_LOG_LINES,
    MAX_MESSAGE_CHARS,
    MAX_REVISIONS,
    Evidence,
    build_evidence,
    clean_log,
    find_target_pod,
)
from app.agents.patterns import (
    detect,
    diagnose_from_patterns,
    pod_status,
    suggest_memory_limit,
)
from app.integrations.kubernetes import (
    ContainerSpec,
    DeploymentInfo,
    PodEvent,
    PodInfo,
    ReplicaSetInfo,
)
from app.integrations.prometheus import WorkloadMetrics

MIB = 1024 * 1024
_T0 = datetime(2026, 11, 22, 9, 0, tzinfo=UTC)


def _pod(**overrides: Any) -> PodInfo:
    values: dict[str, Any] = {
        "name": "web-7d9f8b6c5d-x2k4q",
        "namespace": "crypt",
        "phase": "Running",
        "restart_count": 0,
        "image": "web:1.0",
        "node": "node-1",
        "labels": {"app": "web"},
        "container": "app",
        "ready": True,
        "state": "running",
    }
    values.update(overrides)
    return PodInfo(**values)


def _crash_looping(**overrides: Any) -> PodInfo:
    """A crash-looping pod exactly as a real cluster reports it."""
    values: dict[str, Any] = {
        "ready": False,
        "state": "waiting",
        "waiting_reason": "CrashLoopBackOff",
        "restart_count": 13,
        "last_termination_reason": "Error",
        "last_exit_code": 1,
        **overrides,
    }
    return _pod(**values)


def _event(reason: str, message: str = "", minutes: int = 0, type_: str = "Warning") -> PodEvent:
    when = _T0 + timedelta(minutes=minutes)
    return PodEvent(
        reason=reason, message=message, count=1, first_time=_T0, last_time=when, type=type_
    )


def _deployment(revision: int = 1, memory_limit: str | None = "64Mi") -> DeploymentInfo:
    return DeploymentInfo(
        name="web",
        namespace="crypt",
        revision=revision,
        replicas=1,
        ready_replicas=0,
        updated_replicas=1,
        containers=(
            ContainerSpec(
                name="app", image="web:1.0", memory_limit=memory_limit, cpu_request="10m"
            ),
        ),
    )


def _rs(
    revision: int, image: str = "web:1.0", ready: int = 0, owner: str = "web"
) -> ReplicaSetInfo:
    return ReplicaSetInfo(
        name=f"web-rs{revision}",
        namespace="crypt",
        revision=revision,
        owner_deployment=owner,
        images=(image,),
        replicas=1,
        ready_replicas=ready,
    )


def _context(evidence: Evidence) -> IncidentContext:
    return IncidentContext(
        pod_name="web-7d9f8b6c5d-x2k4q", deployment_name="web", namespace="crypt", evidence=evidence
    )


# ── Logs ──────────────────────────────────────────────────────────────────────


class TestLogs:
    def test_log_is_cut_to_the_last_200_lines(self) -> None:
        logs = "\n".join(f"line {i}" for i in range(300))
        lines = build_evidence("web", _pod(), logs, []).logs.splitlines()

        assert MAX_LOG_LINES == 200
        assert len(lines) == 200
        assert (lines[0], lines[-1]) == ("line 100", "line 299")

    def test_secret_in_the_kept_part_is_redacted(self) -> None:
        logs = "starting\nDB_PASSWORD=hunter2\nready\n"
        evidence = build_evidence("web", _pod(), logs, [])
        assert "hunter2" not in evidence.logs
        assert "DB_PASSWORD=[REDACTED]" in evidence.logs

    def test_redaction_runs_before_truncation(self) -> None:
        """A private key that begins before the cut must not leave its tail behind."""
        key_body = [f"MIIEvQIBADANBgkqhkiG9w0BAQEFAASC{i:04d}" for i in range(150)]
        logs = "\n".join(
            [*(f"line {i}" for i in range(100)), "-----BEGIN PRIVATE KEY-----", *key_body]
            + ["-----END PRIVATE KEY-----", "after the key"]
        )
        kept = build_evidence("web", _pod(), logs, []).logs

        assert "MIIEvQIBADANBgkqhkiG9w0B" not in kept
        assert kept.endswith("after the key")

    def test_character_limit_keeps_the_end_of_the_log(self) -> None:
        logs = "\n".join(f"{i:03d} " + "x" * 500 for i in range(100))
        kept = clean_log(logs)

        assert len(kept) <= MAX_LOG_CHARS
        assert kept.splitlines()[-1].startswith("099 ")
        assert kept.splitlines()[0].startswith(("068 ", "069 "))

    def test_one_enormous_line_is_cut_from_the_front(self) -> None:
        kept = clean_log("a" * 50_000 + "THE-END")
        assert len(kept) < MAX_LOG_CHARS
        assert kept.endswith("THE-END")

    def test_empty_log_and_limits_of_zero(self) -> None:
        assert clean_log("") == ""
        assert clean_log("a\nb\n", max_lines=1) == "b"

    def test_log_source_is_recorded(self) -> None:
        current = build_evidence("web", _pod(), "boom", [])
        previous = build_evidence("web", _pod(), "boom", [], log_source="previous")
        assert (current.log_source, previous.log_source) == ("current", "previous")

    def test_empty_log_has_no_source_and_a_warning(self) -> None:
        evidence = build_evidence("web", _pod(), "  \n", [])
        assert evidence.log_source == "none"
        assert evidence.warnings == ["The container produced no log output."]

    def test_no_second_warning_when_the_collector_already_explained(self) -> None:
        why = "The container has not started (ImagePullBackOff), so it has no log."
        evidence = build_evidence("web", _pod(), "", [], None, [why], log_source="none")
        assert evidence.warnings == [why]


# ── Pod, Deployment, metrics, events ──────────────────────────────────────────


class TestBuildEvidence:
    def test_real_shaped_pod_keeps_phase_and_gains_status(self) -> None:
        pod = build_evidence("web", _crash_looping(), "x", []).pod
        assert pod is not None
        assert (pod.phase, pod.status) == ("Running", "CrashLoopBackOff")
        assert (pod.waiting_reason, pod.last_exit_code, pod.container, pod.ready) == (
            "CrashLoopBackOff",
            1,
            "app",
            False,
        )

    def test_waiting_message_is_redacted_and_bounded(self) -> None:
        message = "pull failed: token=abc123secret " + "y" * 2000
        pod = build_evidence("web", _pod(waiting_message=message), "x", []).pod
        assert pod is not None and pod.waiting_message is not None
        assert "abc123secret" not in pod.waiting_message
        assert len(pod.waiting_message) == MAX_MESSAGE_CHARS
        assert pod.waiting_message.endswith("...")

    def test_metrics_are_passed_through(self) -> None:
        metrics = WorkloadMetrics(
            cpu_usage_millicores=12.5, memory_usage_bytes=61 * MIB, memory_limit_bytes=64 * MIB
        )
        evidence = build_evidence("web", _pod(), "x", [], metrics)
        assert evidence.metrics is not None
        assert evidence.metrics.memory_usage_bytes == 61 * MIB
        assert evidence.metrics.restart_rate_per_minute is None

    def test_no_metrics_is_none(self) -> None:
        assert build_evidence("web", _pod(), "x", []).metrics is None

    def test_extra_warnings_follow_the_builders_own(self) -> None:
        evidence = build_evidence("web", None, "x", [], None, ["Prometheus is unavailable."])
        assert len(evidence.warnings) == 2
        assert evidence.warnings[0].startswith("No pod was found for 'web'")
        assert evidence.warnings[1] == "Prometheus is unavailable."

    def test_deployment_with_revision_history_newest_first(self) -> None:
        replicasets = [_rs(1, ready=1), _rs(3, "web:3.0"), _rs(2, "web:2.0"), _rs(9, owner="other")]
        evidence = build_evidence(
            "web", _pod(), "x", [], deployment=_deployment(revision=3), replicasets=replicasets
        )
        deployment = evidence.deployment

        assert deployment is not None
        assert (deployment.name, deployment.revision, deployment.ready_replicas) == ("web", 3, 0)
        assert deployment.containers[0].memory_limit == "64Mi"
        assert [(r.revision, r.images) for r in deployment.revisions] == [
            (3, ["web:3.0"]),
            (2, ["web:2.0"]),
            (1, ["web:1.0"]),
        ]

    def test_revision_history_is_limited(self) -> None:
        replicasets = [_rs(n) for n in range(1, 12)]
        evidence = build_evidence(
            "web", _pod(), "x", [], deployment=_deployment(11), replicasets=replicasets
        )
        assert evidence.deployment is not None
        assert [r.revision for r in evidence.deployment.revisions] == [11, 10, 9, 8, 7]
        assert MAX_REVISIONS == 5

    def test_no_deployment_is_none(self) -> None:
        assert build_evidence("web", _pod(), "x", []).deployment is None

    def test_events_are_ordered_and_limited_to_the_newest(self) -> None:
        events = [_event(f"R{i}", minutes=i) for i in reversed(range(30))]
        kept = build_evidence("web", _pod(), "x", events).events

        assert len(kept) == MAX_EVENTS
        assert [e.reason for e in kept] == [f"R{i}" for i in range(10, 30)]

    def test_event_messages_are_redacted(self) -> None:
        events = [_event("Failed", "pull with password=hunter2 failed")]
        (kept,) = build_evidence("web", _pod(), "x", events).events
        assert kept.message == "pull with password=[REDACTED] failed"

    def test_camel_case_on_the_wire(self) -> None:
        evidence = build_evidence(
            "web",
            _crash_looping(),
            "x",
            [],
            WorkloadMetrics(memory_limit_bytes=1.0),
            deployment=_deployment(),
            replicasets=[_rs(1)],
        )
        wire = evidence.model_dump(by_alias=True)

        assert {"logSource", "deployment", "metrics"} <= set(wire)
        assert {"waitingReason", "lastExitCode", "restartCount"} <= set(wire["pod"])
        assert {"readyReplicas", "updatedReplicas"} <= set(wire["deployment"])
        assert "memoryLimit" in wire["deployment"]["containers"][0]
        assert "replicaSet" in wire["deployment"]["revisions"][0]
        assert "memoryLimitBytes" in wire["metrics"]

    def test_evidence_stored_before_phase_2_still_loads(self) -> None:
        old = {
            "pod": {
                "name": "web-1",
                "namespace": "default",
                "phase": "CrashLoopBackOff",
                "restartCount": 3,
                "image": "web:1",
                "node": "n",
            },
            "logs": "boom",
            "events": [],
            "warnings": [],
        }
        evidence = Evidence.model_validate(old)
        assert evidence.pod is not None
        assert pod_status(evidence.pod) == "CrashLoopBackOff"
        assert (evidence.deployment, evidence.metrics, evidence.log_source) == (
            None,
            None,
            "current",
        )


# ── Which pod is the incident about ───────────────────────────────────────────


class TestFindTargetPod:
    def test_the_troubled_pod_of_a_failed_rollout_is_chosen(self) -> None:
        """The healthy pod of the old revision comes first in the list, and explains nothing."""
        healthy = _pod(name="web-old-aaaaa", owner_kind="ReplicaSet", owner_name="web-rs1")
        broken = _pod(
            name="web-new-bbbbb",
            phase="Pending",
            ready=False,
            state="waiting",
            waiting_reason="ImagePullBackOff",
            owner_kind="ReplicaSet",
            owner_name="web-rs2",
        )
        replicasets = [_rs(1, ready=1), _rs(2)]
        assert find_target_pod("web", "web", [healthy, broken], replicasets) is broken

    def test_exact_pod_name_wins_even_when_that_pod_is_healthy(self) -> None:
        healthy = _pod(name="web-old-aaaaa")
        broken = _crash_looping(name="web-new-bbbbb")
        assert find_target_pod("web-old-aaaaa", "web", [healthy, broken]) is healthy

    def test_most_restarts_breaks_a_tie_between_troubled_pods(self) -> None:
        few = _crash_looping(name="web-a", restart_count=2)
        many = _crash_looping(name="web-b", restart_count=40)
        assert find_target_pod("web", "web", [few, many]) is many

    def test_first_pod_when_all_are_healthy(self) -> None:
        first, second = _pod(name="web-a"), _pod(name="web-b")
        assert find_target_pod("web", "web", [first, second]) is first

    def test_pod_of_another_deployment_is_never_chosen(self) -> None:
        other = _crash_looping(name="api-a", labels={"app": "api"})
        assert find_target_pod("web", "web", [other]) is None


# ── Pattern rules on real-shaped evidence ─────────────────────────────────────


class TestPatternsOnRealShapes:
    def test_crash_loop_is_recognised_although_the_phase_is_running(self) -> None:
        evidence = build_evidence("web", _crash_looping(), "boom", [])
        category, signals = detect(evidence)

        assert category == "crash_loop"
        assert signals == ["pod status: CrashLoopBackOff (13 restarts)", "last exit code: 1"]

    def test_oom_kill_is_recognised_without_any_event(self) -> None:
        """A real cluster records no OOMKilling event on the pod."""
        pod = _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137)
        evidence = build_evidence("web", pod, "x", [], deployment=_deployment(memory_limit="64Mi"))
        category, signals = detect(evidence)

        assert category == "oom"
        assert signals == [
            "last termination reason: OOMKilled",
            "memory limit of container app: 64Mi",
        ]

    def test_image_pull_failure_is_recognised_although_the_phase_is_pending(self) -> None:
        pod = _pod(
            phase="Pending",
            ready=False,
            state="waiting",
            waiting_reason="ImagePullBackOff",
            image="busybox:2.0-cursed",
        )
        category, signals = detect(build_evidence("web", pod, "", []))
        assert category == "bad_release"
        assert signals == ["pod status: ImagePullBackOff (image busybox:2.0-cursed)"]

    def test_image_pull_back_off_event_alone_is_not_a_crash_loop(self) -> None:
        """Its reason is BackOff too, but it is a Normal event about pulling."""
        events = [_event("BackOff", 'Back-off pulling image "x"', type_="Normal")]
        assert detect(build_evidence("web", None, "x", events))[0] == "unknown"

    def test_container_running_again_after_a_kill_is_still_oom(self) -> None:
        pod = _pod(restart_count=4, last_termination_reason="OOMKilled", last_exit_code=137)
        assert detect(build_evidence("web", pod, "x", []))[0] == "oom"

    def test_memory_close_to_the_limit_without_a_kill(self) -> None:
        metrics = WorkloadMetrics(memory_usage_bytes=60 * MIB, memory_limit_bytes=64 * MIB)
        evidence = build_evidence("web", _pod(), "ok", [], metrics, deployment=_deployment())
        diagnosis = diagnose_from_patterns(_context(evidence))

        assert diagnosis.category == "oom"
        assert diagnosis.evidence_refs == ["memory usage: 60Mi of 64Mi limit (94%)"]
        assert "about to be killed" in diagnosis.root_cause
        assert [fix.type for fix in diagnosis.proposed_actions] == ["set_memory_limit"]

    def test_memory_well_below_the_limit_is_healthy(self) -> None:
        metrics = WorkloadMetrics(memory_usage_bytes=20 * MIB, memory_limit_bytes=64 * MIB)
        evidence = build_evidence("web", _pod(), "ok", [], metrics)
        assert detect(evidence)[0] == "healthy"

    @pytest.mark.parametrize(
        "metrics",
        [
            WorkloadMetrics(memory_usage_bytes=60 * MIB),
            WorkloadMetrics(memory_limit_bytes=64 * MIB),
            WorkloadMetrics(memory_usage_bytes=60 * MIB, memory_limit_bytes=0.0),
        ],
    )
    def test_incomplete_memory_metrics_prove_nothing(self, metrics: WorkloadMetrics) -> None:
        assert detect(build_evidence("web", _pod(), "ok", [], metrics))[0] == "healthy"


class TestMemoryLimitProposal:
    """Phase 3: one fix at most doubles the limit and never exceeds MAX_MEMORY_LIMIT.
    The 256Mi floor of Phase 2 is gone: 64Mi becomes 128Mi, not 256Mi."""

    @pytest.mark.parametrize(
        ("current", "proposed"),
        [
            ("64Mi", "128Mi"),
            ("128Mi", "256Mi"),
            ("256Mi", "512Mi"),
            ("400Mi", "800Mi"),
            ("512Mi", "1Gi"),  # exactly the maximum
            ("600Mi", "1Gi"),  # doubling would pass the maximum: the maximum
            ("300M", "600000000"),  # decimal units are kept exact, never rounded up
            ("1.5Mi", "3Mi"),
        ],
    )
    def test_twice_the_current_limit_up_to_the_maximum(
        self, current: str, proposed: str
    ) -> None:
        assert suggest_memory_limit(current) == proposed

    @pytest.mark.parametrize("current", [None, "", "unreadable", "1e9", "0", "1Gi", "2Gi"])
    def test_no_proposal_without_a_known_limit_or_at_the_maximum(
        self, current: str | None
    ) -> None:
        assert suggest_memory_limit(current) is None

    def test_the_maximum_is_a_parameter(self) -> None:
        assert suggest_memory_limit("64Mi", "100Mi") == "100Mi"
        assert suggest_memory_limit("100Mi", "100Mi") is None
        assert suggest_memory_limit("2Gi", "8Gi") == "4Gi"

    def test_fix_names_the_container_and_a_larger_limit(self) -> None:
        pod = _crash_looping(
            container="worker", last_termination_reason="OOMKilled", last_exit_code=137
        )
        deployment = DeploymentInfo(
            name="web",
            namespace="crypt",
            revision=1,
            replicas=1,
            ready_replicas=0,
            updated_replicas=1,
            containers=(
                ContainerSpec(name="proxy", image="p:1", memory_limit="32Mi"),
                ContainerSpec(name="worker", image="w:1", memory_limit="384Mi"),
            ),
        )
        evidence = build_evidence("web", pod, "x", [], deployment=deployment)
        (fix,) = diagnose_from_patterns(_context(evidence)).proposed_actions

        assert fix.parameters == {"container": "worker", "memory_limit": "768Mi"}
        assert "from 384Mi to 768Mi" in fix.reason


class TestRollbackProposal:
    def _bad_release(self, revision: int, replicasets: list[ReplicaSetInfo]) -> Evidence:
        pod = _pod(phase="Pending", ready=False, state="waiting", waiting_reason="ErrImagePull")
        return build_evidence(
            "web", pod, "", [], deployment=_deployment(revision), replicasets=replicasets
        )

    def test_rollback_names_the_revision_it_returns_to(self) -> None:
        evidence = self._bad_release(2, [_rs(2, "web:2.0"), _rs(1, "web:1.0", ready=1)])
        diagnosis = diagnose_from_patterns(_context(evidence))

        assert [fix.type for fix in diagnosis.proposed_actions] == ["rollback_deployment"]
        assert "previous revision 1: image web:1.0, 1 ready replica(s)" in diagnosis.evidence_refs

    def test_first_release_has_nothing_to_roll_back_to(self) -> None:
        evidence = self._bad_release(1, [_rs(1, "web:1.0")])
        diagnosis = diagnose_from_patterns(_context(evidence))

        assert diagnosis.category == "bad_release"
        assert diagnosis.proposed_actions == []
        assert "no earlier revision" in diagnosis.reasoning
        assert "only release" in diagnosis.root_cause

    def test_unknown_history_still_proposes_a_rollback_for_a_human_to_judge(self) -> None:
        pod = _pod(phase="Pending", ready=False, state="waiting", waiting_reason="ErrImagePull")
        diagnosis = diagnose_from_patterns(_context(build_evidence("web", pod, "", [])))
        assert [fix.type for fix in diagnosis.proposed_actions] == ["rollback_deployment"]
