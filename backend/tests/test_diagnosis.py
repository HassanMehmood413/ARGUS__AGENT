"""Tests for evidence, diagnosis and the rule-based patterns (task T15).

Covers:
- build_evidence: pod state, log tail, events, and warnings for missing data.
- find_target_pod: exact pod name first, then the Deployment's pod.
- patterns.detect: each failure category from its signature, in priority order
  (OOM and failed image pulls are checked before the generic crash loop).
- diagnose_from_patterns: root cause, cited evidence and the proposed action for
  each category; nothing proposed for a healthy or unknown workload.
- parse_confidence for free-text providers.
- The Evidence and Diagnosis models serialise to camelCase and accept both
  camelCase and snake_case.

Hypothesis property test:
- For ANY evidence, a rule-based diagnosis only ever proposes allowlisted
  actions, always cites at least one signal when it proposes something, and
  never carries target parameters.

These tests do not touch the database.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.actions.registry import ACTIONS
from app.agents.diagnosis import Diagnosis, IncidentContext, parse_confidence, render_prompt
from app.agents.evidence import (
    MAX_LOG_LINES,
    EventEvidence,
    Evidence,
    PodEvidence,
    build_evidence,
    find_target_pod,
)
from app.agents.patterns import detect, diagnose_from_patterns
from app.config import Settings
from app.integrations.kubernetes import ContainerSpec, DeploymentInfo, PodEvent, PodInfo
from app.integrations.kubernetes_fake import FakeKubernetesClient

T0 = datetime(2026, 10, 31, tzinfo=UTC)


def _pod(**overrides: object) -> PodInfo:
    base: dict[str, object] = {
        "name": "web-7d9f8b6c5d-x2k4q",
        "namespace": "default",
        "phase": "Running",
        "restart_count": 0,
        "image": "web:1.0",
        "node": "node-1",
        "labels": {"app": "web"},
    }
    base.update(overrides)
    return PodInfo(**base)  # type: ignore[arg-type]


def _event(reason: str, message: str = "", count: int = 1, type_: str = "Warning") -> PodEvent:
    return PodEvent(
        reason=reason, message=message, count=count, first_time=T0, last_time=T0, type=type_
    )


async def _victim_context(deployment: str) -> IncidentContext:
    """Evidence for one fake victim, built the way collect_evidence builds it."""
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


# ── Evidence ──────────────────────────────────────────────────────────────────


class TestBuildEvidence:
    def test_copies_pod_state_logs_and_events(self) -> None:
        pod = _pod(phase="CrashLoopBackOff", restart_count=3, last_termination_reason="Error")
        events = [_event("BackOff", "back-off", 3)]
        evidence = build_evidence("web", pod, "line 1\nline 2\n", events)

        assert evidence.pod is not None
        assert evidence.pod.phase == "CrashLoopBackOff"
        assert evidence.pod.restart_count == 3
        assert evidence.pod.last_termination_reason == "Error"
        assert evidence.logs == "line 1\nline 2"
        assert evidence.events[0].reason == "BackOff"
        assert evidence.events[0].first_time == T0.isoformat()
        assert evidence.warnings == []

    def test_missing_pod_is_recorded_as_a_warning(self) -> None:
        evidence = build_evidence("web", None, "some log\n", [])
        assert evidence.pod is None
        assert any("No pod was found for 'web'" in warning for warning in evidence.warnings)

    def test_empty_log_is_recorded_as_a_warning(self) -> None:
        evidence = build_evidence("web", _pod(), "", [])
        assert any("no log output" in warning for warning in evidence.warnings)

    def test_log_is_truncated_to_the_last_lines(self) -> None:
        logs = "\n".join(f"line {i}" for i in range(MAX_LOG_LINES + 30))
        evidence = build_evidence("web", _pod(), logs, [])
        lines = evidence.logs.splitlines()
        assert len(lines) == MAX_LOG_LINES
        assert lines[-1] == f"line {MAX_LOG_LINES + 29}"

    def test_serialises_to_camel_case_and_round_trips(self) -> None:
        evidence = build_evidence("web", _pod(last_termination_reason="OOMKilled"), "x", [])
        as_json = evidence.model_dump(by_alias=True)
        assert as_json["pod"]["restartCount"] == 0
        assert as_json["pod"]["lastTerminationReason"] == "OOMKilled"
        # Stored snake_case, read back; and camelCase from a client is accepted too.
        assert Evidence.model_validate(evidence.model_dump()) == evidence
        assert Evidence.model_validate(as_json) == evidence


class TestFindTargetPod:
    def test_exact_pod_name_wins(self) -> None:
        first, second = _pod(name="web-aaa"), _pod(name="web-bbb")
        assert find_target_pod("web-bbb", "web", [first, second]) is second

    def test_falls_back_to_a_pod_of_the_deployment(self) -> None:
        other = _pod(name="api-1", labels={"app": "api"})
        mine = _pod(name="web-1", labels={"app": "web"})
        assert find_target_pod("web", "web", [other, mine]) is mine

    def test_none_when_nothing_matches(self) -> None:
        assert find_target_pod("web", "web", [_pod(name="api-1", labels={"app": "api"})]) is None


# ── Pattern detection ─────────────────────────────────────────────────────────


class TestDetect:
    def test_oom_from_termination_reason(self) -> None:
        evidence = build_evidence("web", _pod(last_termination_reason="OOMKilled"), "x", [])
        category, signals = detect(evidence)
        assert category == "oom"
        assert "last termination reason: OOMKilled" in signals

    def test_oom_from_event_alone(self) -> None:
        evidence = build_evidence("web", None, "x", [_event("OOMKilling", "killed", 4)])
        category, signals = detect(evidence)
        assert category == "oom"
        assert signals == ["event OOMKilling x4"]

    def test_oom_wins_over_crash_loop(self) -> None:
        """An OOM-killed container also crash-loops; the specific cause must win."""
        pod = _pod(phase="CrashLoopBackOff", last_termination_reason="OOMKilled")
        evidence = build_evidence("web", pod, "x", [_event("BackOff", "back-off", 9)])
        assert detect(evidence)[0] == "oom"

    @pytest.mark.parametrize("phase", ["ImagePullBackOff", "ErrImagePull"])
    def test_bad_release_from_image_pull_phase(self, phase: str) -> None:
        evidence = build_evidence("web", _pod(phase=phase, image="web:2.0"), "", [])
        category, signals = detect(evidence)
        assert category == "bad_release"
        assert f"pod status: {phase} (image web:2.0)" in signals

    def test_bad_release_from_failed_pull_event(self) -> None:
        evidence = build_evidence(
            "web", None, "", [_event("Failed", "Failed to pull image web:2.0: not found", 3)]
        )
        assert detect(evidence)[0] == "bad_release"

    def test_crash_loop(self) -> None:
        pod = _pod(phase="CrashLoopBackOff", restart_count=12)
        evidence = build_evidence("web", pod, "boom", [_event("BackOff", "back-off", 12)])
        category, signals = detect(evidence)
        assert category == "crash_loop"
        assert "pod status: CrashLoopBackOff (12 restarts)" in signals
        assert "event BackOff x12" in signals

    def test_healthy(self) -> None:
        evidence = build_evidence(
            "web", _pod(ready=True), "ok", [_event("Started", "started", 1, "Normal")]
        )
        assert detect(evidence)[0] == "healthy"

    def test_running_pod_with_warnings_is_not_called_healthy(self) -> None:
        evidence = build_evidence(
            "web", _pod(ready=True), "ok", [_event("Unhealthy", "probe failed", 3)]
        )
        assert detect(evidence)[0] == "unknown"

    def test_running_pod_that_is_not_ready_is_not_called_healthy(self) -> None:
        """A process that hangs is still Running; "healthy" needs ready as well."""
        evidence = build_evidence("web", _pod(), "ok", [_event("Started", "started", 1, "Normal")])
        assert detect(evidence)[0] == "unknown"

    def test_unknown_when_nothing_matches(self) -> None:
        assert detect(Evidence()) == ("unknown", [])

    def test_normal_events_are_not_failure_signals(self) -> None:
        evidence = build_evidence("web", None, "x", [_event("BackOff", "", 2, "Normal")])
        assert detect(evidence)[0] == "unknown"


# ── Diagnosis from patterns: the fake victims ─────────────────────────────────


class TestVictimDiagnoses:
    @pytest.mark.anyio
    async def test_memory_zombie_needs_more_memory(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("memory-zombie"))

        assert diagnosis.category == "oom"
        assert diagnosis.confidence == 1.0
        assert "memory limit" in diagnosis.root_cause
        assert "last termination reason: OOMKilled" in diagnosis.evidence_refs
        (fix,) = diagnosis.proposed_actions
        assert fix.type == "set_memory_limit"
        # One fix at most doubles the limit: 64Mi becomes 128Mi.
        assert fix.parameters == {"container": "app", "memory_limit": "128Mi"}
        assert "from 64Mi to 128Mi" in fix.reason

    @pytest.mark.anyio
    async def test_cursed_release_needs_a_rollback(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("cursed-release"))

        assert diagnosis.category == "bad_release"
        assert [fix.type for fix in diagnosis.proposed_actions] == ["rollback_deployment"]
        assert any("ImagePullBackOff" in ref for ref in diagnosis.evidence_refs)

    @pytest.mark.anyio
    async def test_crash_wraith_is_handed_to_a_human(self) -> None:
        """It exits with code 1 by itself; Kubernetes already restarts it."""
        diagnosis = diagnose_from_patterns(await _victim_context("crash-wraith"))

        assert diagnosis.category == "crash_loop"
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalate is True
        assert diagnosis.escalation_reason.startswith(
            "crash-wraith exits by itself with code 1; a restart cannot help."
        )
        assert any("CrashLoopBackOff (42 restarts)" in ref for ref in diagnosis.evidence_refs)

    @pytest.mark.anyio
    async def test_healthy_ghost_needs_nothing(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("healthy-ghost"))

        assert diagnosis.category == "healthy"
        assert diagnosis.proposed_actions == []
        assert "No problem found" in diagnosis.root_cause

    def test_unknown_evidence_proposes_nothing_with_zero_confidence(self) -> None:
        context = IncidentContext(
            pod_name="web", deployment_name="web", namespace="default", evidence=Evidence()
        )
        diagnosis = diagnose_from_patterns(context)

        assert diagnosis.category == "unknown"
        assert diagnosis.confidence == 0.0
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalate is True
        assert "a human has to find the cause" in diagnosis.escalation_reason

    def test_diagnosis_serialises_to_camel_case(self) -> None:
        context = IncidentContext(
            pod_name="web",
            deployment_name="web",
            namespace="default",
            evidence=build_evidence(
                "web",
                _pod(last_termination_reason="OOMKilled", container="app"),
                "x",
                [],
                deployment=DeploymentInfo(
                    name="web",
                    namespace="default",
                    revision=1,
                    replicas=1,
                    ready_replicas=0,
                    updated_replicas=1,
                    containers=(ContainerSpec(name="app", image="web:1.0", memory_limit="128Mi"),),
                ),
            ),
        )
        as_json = diagnose_from_patterns(context).model_dump(by_alias=True)

        assert set(as_json) == {
            "rootCause",
            "category",
            "confidence",
            "reasoning",
            "evidenceRefs",
            "proposedActions",
            "escalate",
            "escalationReason",
            "guardrailNotes",
        }
        # Action parameters are passed through untouched (snake_case).
        assert as_json["proposedActions"][0]["parameters"]["memory_limit"] == "256Mi"
        assert as_json["escalate"] is False
        assert Diagnosis.model_validate(as_json).category == "oom"


# ── Free-text helpers ─────────────────────────────────────────────────────────


class TestParseConfidence:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Root cause found. Confidence: 0.85", 0.85),
            ("confidence: 1.0", 1.0),
            ("Confidence: 0", 0.0),
            ("Confidence: .5", 0.5),
            ("Confidence: 0.2 at first. Later: Confidence: 0.9", 0.9),
        ],
    )
    def test_reads_the_last_valid_score(self, text: str, expected: float) -> None:
        assert parse_confidence(text) == pytest.approx(expected)

    @pytest.mark.parametrize(
        "text",
        ["", "no score here", "Confidence: high", "Confidence: 95", "Confidence: 1.5"],
    )
    def test_missing_or_out_of_range_is_zero(self, text: str) -> None:
        """0.0 always forces human approval; a bad score is never rounded up."""
        assert parse_confidence(text) == 0.0


class TestRenderPrompt:
    @pytest.mark.anyio
    async def test_prompt_contains_the_evidence(self) -> None:
        prompt = render_prompt(await _victim_context("memory-zombie"))

        assert "Deployment: memory-zombie in namespace default" in prompt
        assert "last termination=OOMKilled" in prompt
        assert "OOMKilling x7" in prompt
        assert "Loading catalogue into memory" in prompt

    def test_prompt_says_when_pod_state_is_unknown(self) -> None:
        context = IncidentContext(
            pod_name="web", deployment_name="web", namespace="default", evidence=Evidence()
        )
        assert "Pod state: unknown" in render_prompt(context)


# ── Hypothesis: a rule-based diagnosis is always safe to hand on ──────────────

_phases = st.sampled_from(
    ["Running", "Pending", "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "Failed"]
)
_terminations = st.sampled_from([None, "OOMKilled", "Error", "Completed"])
_reasons = st.sampled_from(["BackOff", "OOMKilling", "Failed", "Unhealthy", "Started", "Pulled"])
_messages = st.sampled_from(["", "Failed to pull image x", "Back-off restarting", "probe failed"])

_pod_evidence = st.one_of(
    st.none(),
    st.builds(
        PodEvidence,
        name=st.just("web-1"),
        namespace=st.just("default"),
        phase=_phases,
        restart_count=st.integers(min_value=0, max_value=500),
        image=st.just("web:1.0"),
        node=st.just("node-1"),
        last_termination_reason=_terminations,
    ),
)
_event_evidence = st.builds(
    EventEvidence,
    reason=_reasons,
    message=_messages,
    count=st.integers(min_value=1, max_value=100),
    type=st.sampled_from(["Normal", "Warning"]),
    first_time=st.just(T0.isoformat()),
    last_time=st.just(T0.isoformat()),
)


@given(
    pod=_pod_evidence,
    logs=st.text(max_size=200),
    events=st.lists(_event_evidence, max_size=6),
)
def test_pattern_diagnosis_is_always_well_formed(
    pod: PodEvidence | None, logs: str, events: list[EventEvidence]
) -> None:
    """For ANY evidence the rule-based diagnosis proposes only allowlisted
    actions, backs every proposal with at least one cited signal, and never
    tries to choose the target itself."""
    context = IncidentContext(
        pod_name="web",
        deployment_name="web",
        namespace="default",
        evidence=Evidence(pod=pod, logs=logs, events=events),
    )
    diagnosis = diagnose_from_patterns(context)

    assert 0.0 <= diagnosis.confidence <= 1.0
    assert diagnosis.root_cause
    for fix in diagnosis.proposed_actions:
        assert fix.type in ACTIONS
        assert not {"namespace", "deployment_name"} & set(fix.parameters)
    if diagnosis.proposed_actions:
        assert diagnosis.evidence_refs, "a proposed fix must cite the evidence behind it"
    if diagnosis.category in {"healthy", "unknown"}:
        assert diagnosis.proposed_actions == []
