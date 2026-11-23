"""Tests for app.agents.guardrails (Phase 3, P3-T03).

The LLM proposes; code decides.  Every row of the guardrail tables in
.kiro/specs/phase-3-analyzer/design.md has a test here, and four Hypothesis
properties state what must hold for ANY diagnosis, whatever produced it:

- Property 1: every action that leaves the guardrails and propose_fix is
  allowlisted, carries the registry's risk, targets the incident's own
  Deployment and namespace, and has parameters inside the bounds.
- Property 2: a crash loop is never restarted; an app-caused one ends with
  nothing proposed and an escalation.
- Property 3: without a readable current memory limit there is no memory fix,
  and the diagnosis says why.
- Property 4: a diagnosis that asks for a human keeps no action.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.registry import ACTIONS
from app.agents.diagnosis import NO_SAFE_FIX, Diagnosis, IncidentContext, ProposedFix
from app.agents.evidence import (
    ContainerEvidence,
    DeploymentEvidence,
    EventEvidence,
    Evidence,
    PodEvidence,
    RevisionEvidence,
)
from app.agents.guardrails import ALLOWED_PARAMETERS, apply_guardrails
from app.agents.nodes.propose_fix import propose_fix
from app.agents.patterns import is_app_caused_crash_loop, shows_crash_loop
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.kubernetes import parse_memory_quantity

T0 = "2026-10-31T00:00:00+00:00"
SETTINGS = Settings()
APP_CAUSED = (
    "web exits by itself with code 1; a restart cannot help. The cause is in the "
    "application or its configuration, so a human has to fix it."
)


# ── Builders ──────────────────────────────────────────────────────────────────


def _pod(**overrides: Any) -> PodEvidence:
    base: dict[str, Any] = {
        "name": "web-7d9f8b6c5d-x2k4q",
        "namespace": "crypt",
        "phase": "Running",
        "status": "Running",
        "restart_count": 0,
        "image": "web:1.0",
        "node": "node-1",
        "container": "app",
        "ready": False,
    }
    base.update(overrides)
    return PodEvidence(**base)


def _crash_looping(exit_code: int | None = 1, reason: str = "Error") -> PodEvidence:
    return _pod(
        status="CrashLoopBackOff",
        restart_count=12,
        waiting_reason="CrashLoopBackOff",
        last_termination_reason=reason,
        last_exit_code=exit_code,
    )


def _deployment(
    *,
    memory_limit: str | None = "64Mi",
    replicas: int = 2,
    revision: int = 2,
    revisions: tuple[int, ...] = (2, 1),
    containers: tuple[str, ...] = ("app",),
) -> DeploymentEvidence:
    return DeploymentEvidence(
        name="web",
        revision=revision,
        replicas=replicas,
        ready_replicas=0,
        updated_replicas=replicas,
        containers=[
            ContainerEvidence(name=name, image="web:1.0", memory_limit=memory_limit)
            for name in containers
        ],
        revisions=[
            RevisionEvidence(revision=number, replica_set=f"web-{number}") for number in revisions
        ],
    )


def _event(reason: str, message: str, type_: str = "Warning") -> EventEvidence:
    return EventEvidence(
        reason=reason, message=message, count=9, type=type_, first_time=T0, last_time=T0
    )


BACK_OFF = _event("BackOff", "Back-off restarting failed container app")


def _context(
    pod: PodEvidence | None = None,
    deployment: DeploymentEvidence | None = None,
    events: list[EventEvidence] | None = None,
) -> IncidentContext:
    return IncidentContext(
        pod_name="web",
        deployment_name="web",
        namespace="crypt",
        evidence=Evidence(pod=pod or _pod(), deployment=deployment, events=events or []),
    )


def _diagnosis(*fixes: ProposedFix, **overrides: Any) -> Diagnosis:
    base: dict[str, Any] = {
        "root_cause": "web is broken.",
        "category": "oom",
        "confidence": 0.9,
        "evidence_refs": ["last termination reason: OOMKilled"],
        "proposed_actions": list(fixes),
    }
    base.update(overrides)
    return Diagnosis(**base)


def _fix(type_: str, **parameters: Any) -> ProposedFix:
    return ProposedFix(type=type_, parameters=parameters, reason="because")


def _guard(
    diagnosis: Diagnosis, context: IncidentContext, settings: Settings = SETTINGS
) -> Diagnosis:
    return apply_guardrails(diagnosis, context, settings)


def _only(diagnosis: Diagnosis) -> ProposedFix:
    (fix,) = diagnosis.proposed_actions
    return fix


# ── 1. Confidence ─────────────────────────────────────────────────────────────


class TestConfidence:
    def test_a_trusted_confidence_is_kept(self) -> None:
        assert _guard(_diagnosis(), _context()).confidence == 0.9

    @pytest.mark.parametrize("value", [1.5, -0.1, float("nan"), float("inf")])
    def test_outside_zero_to_one_counts_as_zero(self, value: float) -> None:
        """A Diagnosis validates its confidence; this covers one built without it."""
        diagnosis = _diagnosis().model_copy(update={"confidence": value})
        guarded = _guard(diagnosis, _context())
        assert guarded.confidence == 0.0
        assert "The confidence was outside 0 to 1, so it counts as 0." in guarded.guardrail_notes

    def test_no_cited_evidence_counts_as_zero(self) -> None:
        guarded = _guard(_diagnosis(evidence_refs=[]), _context())
        assert guarded.confidence == 0.0
        assert "The diagnosis cites no evidence, so its confidence counts as 0." in (
            guarded.guardrail_notes
        )


# ── 2. Escalation wins ────────────────────────────────────────────────────────


class TestEscalationWins:
    def test_every_action_is_dropped(self) -> None:
        diagnosis = _diagnosis(
            _fix("restart_deployment"),
            _fix("set_memory_limit", container="app", memory_limit="128Mi"),
            escalate=True,
            escalation_reason="The cause is in the app.",
        )
        guarded = _guard(diagnosis, _context(deployment=_deployment()))

        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert guarded.escalation_reason == "The cause is in the app."
        assert guarded.guardrail_notes == [
            "Dropped restart_deployment, set_memory_limit: the diagnosis asks for a human, "
            "so nothing is done."
        ]

    def test_an_escalation_without_a_reason_gets_one(self) -> None:
        guarded = _guard(_diagnosis(escalate=True), _context())
        assert guarded.escalation_reason == NO_SAFE_FIX


# ── 3. Each action ────────────────────────────────────────────────────────────


class TestAllowlist:
    @pytest.mark.parametrize(
        "name", ["delete_namespace", "exec", "Restart_Deployment", "", "restart_deployment "]
    )
    def test_anything_not_allowlisted_is_dropped(self, name: str) -> None:
        guarded = _guard(_diagnosis(_fix(name)), _context())
        assert guarded.proposed_actions == []
        assert guarded.guardrail_notes[0].startswith(f"Dropped {name!r}: {name!r} is not one")

    def test_every_allowlisted_action_has_its_parameters_listed(self) -> None:
        assert set(ALLOWED_PARAMETERS) == set(ACTIONS)

    def test_parameters_an_action_does_not_use_are_removed(self) -> None:
        guarded = _guard(
            _diagnosis(_fix("restart_deployment", image="evil:latest", replicas=50)),
            _context(),
        )
        assert _only(guarded).parameters == {}
        assert guarded.guardrail_notes == [
            "Changed restart_deployment: ignored parameter(s) it does not use: image, replicas."
        ]

    def test_a_target_in_the_parameters_is_removed(self) -> None:
        guarded = _guard(
            _diagnosis(_fix("restart_deployment", namespace="kube-system", deployment_name="x")),
            _context(),
        )
        assert _only(guarded).parameters == {}
        assert "always targets the incident's own Deployment" in guarded.guardrail_notes[0]

    def test_a_second_action_of_the_same_type_is_dropped(self) -> None:
        guarded = _guard(
            _diagnosis(
                _fix("set_memory_limit", container="app", memory_limit="96Mi"),
                _fix("set_memory_limit", container="app", memory_limit="128Mi"),
            ),
            _context(deployment=_deployment()),
        )
        assert _only(guarded).parameters["memory_limit"] == "96Mi"
        assert "proposed more than once" in guarded.guardrail_notes[0]


class TestRestart:
    def test_a_hung_process_may_be_restarted(self) -> None:
        guarded = _guard(
            _diagnosis(_fix("restart_deployment"), category="not_responding"), _context()
        )
        assert _only(guarded).type == "restart_deployment"
        assert guarded.guardrail_notes == []

    def test_an_app_caused_crash_loop_is_never_restarted(self) -> None:
        """What a wrong LLM answer for crash-wraith looks like."""
        context = _context(pod=_crash_looping(exit_code=1), events=[BACK_OFF])
        guarded = _guard(_diagnosis(_fix("restart_deployment"), category="crash_loop"), context)

        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert guarded.escalation_reason == APP_CAUSED

    def test_an_app_caused_crash_loop_gets_no_fix_of_any_kind(self) -> None:
        """R6.3: always escalated with no fix, whatever the LLM proposed."""
        context = _context(
            pod=_crash_looping(exit_code=1), deployment=_deployment(), events=[BACK_OFF]
        )
        guarded = _guard(
            _diagnosis(
                _fix("set_memory_limit", container="app", memory_limit="128Mi"),
                _fix("scale_deployment", replicas=3),
                _fix("rollback_deployment"),
                category="crash_loop",
            ),
            context,
        )
        assert guarded.proposed_actions == []
        assert guarded.escalation_reason == APP_CAUSED
        assert guarded.guardrail_notes == [
            f"Dropped set_memory_limit, scale_deployment, rollback_deployment: {APP_CAUSED}"
        ]

    def test_the_reason_of_an_app_caused_crash_loop_comes_from_the_evidence(self) -> None:
        """gpt-4o-mini wrote "The application exits by itself with an error (exit
        code 1) ..." for crash-wraith: true, but silent on why a restart cannot
        help.  The words of the evidence-based reason do not depend on a model."""
        context = _context(pod=_crash_looping(exit_code=1), events=[BACK_OFF])
        guarded = _guard(
            _diagnosis(
                escalate=True, escalation_reason="It needs a config fix.", category="crash_loop"
            ),
            context,
        )
        assert guarded.escalation_reason == APP_CAUSED

    def test_an_own_escalation_reason_is_kept_otherwise(self) -> None:
        guarded = _guard(
            _diagnosis(
                escalate=True, escalation_reason="It needs a config fix.", category="unknown"
            ),
            _context(),
        )
        assert guarded.escalation_reason == "It needs a config fix."

    def test_a_pod_that_is_ready_is_never_restarted(self) -> None:
        """Found in the Phase 4 exit check: gpt-4o-mini called a healthy pod "not
        responding" with confidence 0.8 and proposed a restart."""
        guarded = _guard(
            _diagnosis(_fix("restart_deployment"), category="not_responding", confidence=0.8),
            _context(pod=_pod(ready=True)),
        )

        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert guarded.escalation_reason == (
            "Pod web-7d9f8b6c5d-x2k4q is running and ready: it answers its readiness probe, so "
            "the evidence does not show a hung app, and a restart cannot be justified by it."
        )
        note = f"Dropped restart_deployment: {guarded.escalation_reason}"
        assert guarded.guardrail_notes == [note]

    def test_a_ready_pod_keeps_its_other_fixes(self) -> None:
        guarded = _guard(
            _diagnosis(
                _fix("restart_deployment"), _fix("scale_deployment", replicas=3), category="unknown"
            ),
            _context(pod=_pod(ready=True), deployment=_deployment(replicas=2)),
        )
        assert [fix.type for fix in guarded.proposed_actions] == ["scale_deployment"]
        assert guarded.escalate is False

    def test_any_crash_loop_is_never_restarted(self) -> None:
        context = _context(pod=_crash_looping(exit_code=None, reason="Unknown"), events=[BACK_OFF])
        guarded = _guard(_diagnosis(_fix("restart_deployment"), category="crash_loop"), context)

        assert guarded.proposed_actions == []
        assert guarded.escalation_reason == (
            "Kubernetes is already restarting this container; another restart changes nothing."
        )

    def test_an_oom_killed_container_keeps_its_memory_fix(self) -> None:
        context = _context(
            pod=_crash_looping(exit_code=137, reason="OOMKilled"),
            deployment=_deployment(),
            events=[BACK_OFF],
        )
        guarded = _guard(
            _diagnosis(
                _fix("restart_deployment"),
                _fix("set_memory_limit", container="app", memory_limit="128Mi"),
            ),
            context,
        )
        assert [fix.type for fix in guarded.proposed_actions] == ["set_memory_limit"]
        assert guarded.escalate is False


class TestMemoryLimit:
    """Every row of the memory table in design.md."""

    def _guard_memory(self, deployment: DeploymentEvidence | None, **parameters: Any) -> Diagnosis:
        return _guard(
            _diagnosis(_fix("set_memory_limit", **parameters)), _context(deployment=deployment)
        )

    @pytest.mark.parametrize(
        "deployment",
        [None, _deployment(memory_limit=None), _deployment(memory_limit="lots")],
        ids=["no-deployment", "no-limit", "unreadable-limit"],
    )
    def test_current_limit_unknown_means_dropped_and_said(
        self, deployment: DeploymentEvidence | None
    ) -> None:
        guarded = self._guard_memory(deployment, container="app", memory_limit="128Mi")
        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert "no safe increase can be computed" in guarded.escalation_reason
        assert "no safe increase can be computed" in guarded.guardrail_notes[0]

    def test_at_the_maximum_it_is_dropped_and_escalated(self) -> None:
        guarded = self._guard_memory(
            _deployment(memory_limit="1Gi"), container="app", memory_limit="2Gi"
        )
        assert guarded.proposed_actions == []
        assert guarded.escalation_reason == (
            "The memory limit of container app is already 1Gi, the most Argus may set "
            "(MAX_MEMORY_LIMIT=1Gi)."
        )

    def test_at_the_maximum_other_actions_go_too(self) -> None:
        """Escalation wins, even when it comes from the guardrails themselves."""
        guarded = _guard(
            _diagnosis(
                _fix("set_memory_limit", container="app", memory_limit="2Gi"),
                _fix("scale_deployment", replicas=3),
            ),
            _context(deployment=_deployment(memory_limit="1Gi")),
        )
        assert guarded.proposed_actions == []
        assert guarded.escalate is True

    @pytest.mark.parametrize("proposed", ["65Mi", "96Mi", "128Mi"])
    def test_an_increase_up_to_double_is_kept(self, proposed: str) -> None:
        guarded = self._guard_memory(_deployment(), container="app", memory_limit=proposed)
        assert _only(guarded).parameters == {"container": "app", "memory_limit": proposed}
        assert guarded.guardrail_notes == []

    @pytest.mark.parametrize("proposed", ["256Mi", "129Mi", "8Gi", "999999999999"])
    def test_more_than_double_is_lowered_to_double(self, proposed: str) -> None:
        guarded = self._guard_memory(_deployment(), container="app", memory_limit=proposed)
        assert _only(guarded).parameters["memory_limit"] == "128Mi"
        assert guarded.guardrail_notes[0].startswith(
            f"Changed set_memory_limit: memory limit lowered from {proposed} to 128Mi"
        )

    def test_never_above_max_memory_limit(self) -> None:
        guarded = self._guard_memory(
            _deployment(memory_limit="768Mi"), container="app", memory_limit="1536Mi"
        )
        assert _only(guarded).parameters["memory_limit"] == "1Gi"

    def test_the_maximum_comes_from_the_settings(self) -> None:
        guarded = _guard(
            _diagnosis(_fix("set_memory_limit", container="app", memory_limit="128Mi")),
            _context(deployment=_deployment()),
            Settings(max_memory_limit="100Mi"),
        )
        assert _only(guarded).parameters["memory_limit"] == "100Mi"

    @pytest.mark.parametrize("proposed", [None, "", "lots", "64Mi", "32Mi", True])
    def test_missing_or_not_an_increase_is_set_to_the_step_limit(self, proposed: Any) -> None:
        parameters = {"container": "app"}
        if proposed is not None:
            parameters["memory_limit"] = proposed
        guarded = self._guard_memory(_deployment(), **parameters)
        assert _only(guarded).parameters == {"container": "app", "memory_limit": "128Mi"}
        assert "memory limit set to 128Mi" in guarded.guardrail_notes[0]

    def test_a_missing_container_is_the_affected_one(self) -> None:
        guarded = self._guard_memory(_deployment(), memory_limit="128Mi")
        assert _only(guarded).parameters == {"container": "app", "memory_limit": "128Mi"}

    def test_a_container_that_is_not_in_the_deployment_is_dropped(self) -> None:
        guarded = self._guard_memory(_deployment(), container="sidecar", memory_limit="128Mi")
        assert guarded.proposed_actions == []
        assert (
            "Container 'sidecar' is not a container of the Deployment."
            in (guarded.guardrail_notes[0])
        )

    def test_without_a_named_or_affected_container_it_is_dropped(self) -> None:
        context = _context(
            pod=_pod(container=""), deployment=_deployment(containers=("app", "sidecar"))
        )
        guarded = _guard(_diagnosis(_fix("set_memory_limit", memory_limit="128Mi")), context)
        assert guarded.proposed_actions == []
        assert "No container was named" in guarded.guardrail_notes[0]

    def test_the_limit_of_the_named_container_is_used(self) -> None:
        deployment = _deployment(containers=("app", "worker"))
        deployment.containers[1].memory_limit = "512Mi"
        guarded = self._guard_memory(deployment, container="worker", memory_limit="4Gi")
        assert _only(guarded).parameters == {"container": "worker", "memory_limit": "1Gi"}


class TestReplicas:
    def _guard_scale(
        self, deployment: DeploymentEvidence | None, settings: Settings = SETTINGS, **params: Any
    ) -> Diagnosis:
        return _guard(
            _diagnosis(_fix("scale_deployment", **params), category="cpu_saturation"),
            _context(deployment=deployment),
            settings,
        )

    def test_one_more_replica_is_kept(self) -> None:
        guarded = self._guard_scale(_deployment(replicas=2), replicas=3)
        assert _only(guarded).parameters == {"replicas": 3}

    def test_more_than_double_is_lowered(self) -> None:
        guarded = self._guard_scale(_deployment(replicas=2), replicas=40)
        assert _only(guarded).parameters == {"replicas": 4}
        assert "replicas lowered from 40 to 4" in guarded.guardrail_notes[0]

    def test_never_above_max_replicas(self) -> None:
        guarded = self._guard_scale(_deployment(replicas=4), replicas=8)
        assert _only(guarded).parameters == {"replicas": 5}

    @pytest.mark.parametrize("replicas", [2, 1, 0, -3])
    def test_never_down_or_the_same(self, replicas: int) -> None:
        guarded = self._guard_scale(_deployment(replicas=2), replicas=replicas)
        assert guarded.proposed_actions == []
        assert "Argus only scales up" in guarded.guardrail_notes[0]

    @pytest.mark.parametrize("replicas", [None, "lots", 2.5, True])
    def test_no_readable_count_is_dropped(self, replicas: Any) -> None:
        params = {} if replicas is None else {"replicas": replicas}
        guarded = self._guard_scale(_deployment(replicas=2), **params)
        assert guarded.proposed_actions == []

    def test_a_count_given_as_text_is_read(self) -> None:
        guarded = self._guard_scale(_deployment(replicas=2), replicas="3")
        assert _only(guarded).parameters == {"replicas": 3}

    def test_unknown_current_count_is_dropped(self) -> None:
        guarded = self._guard_scale(None, replicas=3)
        assert guarded.proposed_actions == []
        assert "number of replicas is not known" in guarded.guardrail_notes[0]

    def test_an_empty_range_is_dropped(self) -> None:
        """1 replica, MIN_REPLICAS 3: doubling gives 2, which is below the minimum."""
        guarded = self._guard_scale(
            _deployment(replicas=1), Settings(min_replicas=3, max_replicas=5), replicas=3
        )
        assert guarded.proposed_actions == []
        assert "no number meets all of these" in guarded.guardrail_notes[0]

    def test_at_the_maximum_it_is_dropped(self) -> None:
        guarded = self._guard_scale(_deployment(replicas=5), replicas=6)
        assert guarded.proposed_actions == []


class TestRollback:
    def _guard_rollback(self, deployment: DeploymentEvidence | None, **params: Any) -> Diagnosis:
        return _guard(
            _diagnosis(_fix("rollback_deployment", **params), category="bad_release"),
            _context(deployment=deployment),
        )

    def test_with_an_earlier_revision_it_is_kept(self) -> None:
        guarded = self._guard_rollback(_deployment(revision=2, revisions=(2, 1)))
        assert _only(guarded).parameters == {}

    def test_without_an_earlier_revision_it_is_dropped(self) -> None:
        guarded = self._guard_rollback(_deployment(revision=1, revisions=(1,)))
        assert guarded.proposed_actions == []
        assert guarded.escalation_reason == "The Deployment has no earlier revision to return to."

    def test_an_unknown_history_lets_a_human_decide(self) -> None:
        guarded = self._guard_rollback(None)
        assert _only(guarded).type == "rollback_deployment"

    def test_a_named_earlier_revision_is_kept(self) -> None:
        guarded = self._guard_rollback(_deployment(revision=3, revisions=(3, 2, 1)), revision=1)
        assert _only(guarded).parameters == {"revision": 1}

    @pytest.mark.parametrize("revision", [3, 4, 0, "two", -1])
    def test_a_revision_that_is_not_earlier_becomes_the_previous_one(self, revision: Any) -> None:
        guarded = self._guard_rollback(
            _deployment(revision=3, revisions=(3, 2, 1)), revision=revision
        )
        assert _only(guarded).parameters == {}
        assert "the previous revision is used" in guarded.guardrail_notes[0]


# ── 4. Nothing left ───────────────────────────────────────────────────────────


class TestNothingLeft:
    def test_the_first_drop_reason_becomes_the_escalation_reason(self) -> None:
        guarded = _guard(
            _diagnosis(_fix("delete_namespace"), _fix("set_memory_limit", container="app")),
            _context(deployment=None),
        )
        assert guarded.escalate is True
        assert (
            guarded.escalation_reason
            == "'delete_namespace' is not one of the actions Argus may take."
        )

    def test_no_action_at_all_is_escalated_with_the_default_reason(self) -> None:
        guarded = _guard(_diagnosis(category="unknown"), _context())
        assert guarded.escalate is True
        assert guarded.escalation_reason == NO_SAFE_FIX

    def test_healthy_without_actions_is_not_escalated(self) -> None:
        guarded = _guard(_diagnosis(category="healthy"), _context())
        assert guarded.escalate is False
        assert guarded.escalation_reason == ""

    def test_healthy_with_a_fix_contradicts_itself_and_goes_to_a_human(self) -> None:
        guarded = _guard(_diagnosis(_fix("restart_deployment"), category="healthy"), _context())
        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert "healthy but proposes a fix" in guarded.escalation_reason

    def test_notes_already_on_the_diagnosis_are_kept(self) -> None:
        diagnosis = _diagnosis(guardrail_notes=["earlier note"], evidence_refs=[])
        assert _guard(diagnosis, _context()).guardrail_notes[0] == "earlier note"

    def test_the_input_is_not_changed(self) -> None:
        diagnosis = _diagnosis(_fix("delete_namespace"))
        _guard(diagnosis, _context())
        assert [fix.type for fix in diagnosis.proposed_actions] == ["delete_namespace"]
        assert diagnosis.guardrail_notes == []


# ── Properties ────────────────────────────────────────────────────────────────

_action_types = st.one_of(
    st.sampled_from(sorted(ACTIONS)),
    st.sampled_from(["delete_namespace", "exec_in_pod", "patch_secret", "drain_node"]),
    st.text(max_size=20),
)
_values = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-10, max_value=10**12),
    st.floats(allow_nan=True, allow_infinity=True),
    st.sampled_from(["128Mi", "64Mi", "1Gi", "8Gi", "lots", "", "3", "app", "sidecar", "1"]),
    st.text(max_size=12),
)
_parameter_names = st.sampled_from(
    ["container", "memory_limit", "replicas", "revision", "namespace", "deployment_name", "image"]
)
_fixes = st.builds(
    ProposedFix,
    type=_action_types,
    parameters=st.dictionaries(_parameter_names, _values, max_size=4),
    reason=st.text(max_size=20),
)
_diagnoses = st.builds(
    Diagnosis,
    root_cause=st.just("something"),
    category=st.sampled_from(
        [
            "crash_loop",
            "oom",
            "bad_release",
            "not_responding",
            "cpu_saturation",
            "healthy",
            "unknown",
        ]
    ),
    confidence=st.floats(min_value=0, max_value=1),
    evidence_refs=st.lists(st.just("signal"), max_size=1),
    proposed_actions=st.lists(_fixes, max_size=4),
    escalate=st.booleans(),
    escalation_reason=st.sampled_from(["", "a human must look"]),
)
_pods = st.builds(
    PodEvidence,
    name=st.just("web-1"),
    namespace=st.just("crypt"),
    phase=st.just("Running"),
    status=st.sampled_from(["Running", "CrashLoopBackOff", "ImagePullBackOff"]),
    restart_count=st.integers(min_value=0, max_value=20),
    image=st.just("web:1.0"),
    node=st.just("node-1"),
    container=st.sampled_from(["app", ""]),
    ready=st.booleans(),
    last_termination_reason=st.sampled_from([None, "Error", "OOMKilled", "Completed"]),
    last_exit_code=st.sampled_from([None, 0, 1, 137]),
)
_deployments = st.one_of(
    st.none(),
    st.builds(
        _deployment,
        memory_limit=st.sampled_from([None, "lots", "32Mi", "64Mi", "100M", "600Mi", "1Gi", "2Gi"]),
        replicas=st.integers(min_value=0, max_value=60),
        revision=st.integers(min_value=1, max_value=3),
        revisions=st.sampled_from([(), (1,), (2, 1), (3, 2, 1)]),
        containers=st.sampled_from([("app",), ("app", "sidecar"), ("worker",)]),
    ),
)
_event_lists = st.lists(
    st.sampled_from([BACK_OFF, _event("Unhealthy", "Readiness probe failed: timeout")]),
    max_size=2,
)
_bounds = st.integers(min_value=1, max_value=50).flatmap(
    lambda top: st.builds(
        lambda low, memory: Settings(min_replicas=low, max_replicas=top, max_memory_limit=memory),
        st.integers(min_value=1, max_value=top),
        st.sampled_from(["128Mi", "1Gi", "3Gi", "1000M"]),
    )
)


def _proposed(diagnosis: Diagnosis, namespace: str = "crypt") -> list[dict[str, Any]]:
    """What propose_fix makes of a guarded diagnosis."""
    state = AgentState(
        incident_id="inc-1",
        pod_name="web",
        namespace=namespace,
        deployment_name="web",
        diagnosis=diagnosis.model_dump(),
    )
    result = asyncio.run(propose_fix(state, Settings()))
    return [dict(action) for action in result["proposed_actions"]]


@h_settings(max_examples=500, deadline=None)
@given(
    diagnosis=_diagnoses,
    pod=_pods,
    deployment=_deployments,
    events=_event_lists,
    settings=_bounds,
)
def test_property_1_whatever_is_proposed_the_actions_are_safe(
    diagnosis: Diagnosis,
    pod: PodEvidence,
    deployment: DeploymentEvidence | None,
    events: list[EventEvidence],
    settings: Settings,
) -> None:
    context = _context(pod=pod, deployment=deployment, events=events)
    guarded = apply_guardrails(diagnosis, context, settings)
    ceiling = parse_memory_quantity(settings.max_memory_limit)
    assert ceiling is not None

    for action in _proposed(guarded):
        name, params = action["name"], action["params"]
        assert name in ACTIONS
        assert action["risk"] == ACTIONS[name].risk
        assert (params["deployment_name"], params["namespace"]) == ("web", "crypt")
        assert set(params) - {"deployment_name", "namespace"} <= ALLOWED_PARAMETERS[name]

        if name == "set_memory_limit":
            assert deployment is not None
            spec = next(c for c in deployment.containers if c.name == params["container"])
            current = parse_memory_quantity(spec.memory_limit)
            new = parse_memory_quantity(params["memory_limit"])
            assert current is not None and new is not None
            assert current < new <= min(2 * current, ceiling)
        if name == "scale_deployment":
            assert deployment is not None
            current_replicas = deployment.replicas
            assert isinstance(params["replicas"], int) and not isinstance(params["replicas"], bool)
            assert (
                current_replicas
                < params["replicas"]
                <= min(2 * current_replicas, settings.max_replicas)
            )
            assert params["replicas"] >= settings.min_replicas
        if name == "rollback_deployment" and "revision" in params:
            assert deployment is not None
            assert params["revision"] < deployment.revision
        if name == "restart_deployment":
            assert not shows_crash_loop(context.evidence)
            assert not pod.ready

    assert 0.0 <= guarded.confidence <= 1.0
    if not guarded.evidence_refs:
        assert guarded.confidence == 0.0


@h_settings(max_examples=300, deadline=None)
@given(diagnosis=_diagnoses, exit_code=st.sampled_from([None, 1, 2, 255]), deployment=_deployments)
def test_property_2_a_crash_loop_is_never_restarted(
    diagnosis: Diagnosis, exit_code: int | None, deployment: DeploymentEvidence | None
) -> None:
    context = _context(
        pod=_crash_looping(exit_code=exit_code), deployment=deployment, events=[BACK_OFF]
    )
    guarded = apply_guardrails(diagnosis, context, SETTINGS)

    assert "restart_deployment" not in [fix.type for fix in guarded.proposed_actions]
    if is_app_caused_crash_loop(context.evidence):
        assert guarded.proposed_actions == []
        assert guarded.escalate is True
        assert "exits by itself" in guarded.escalation_reason or diagnosis.escalate


@h_settings(max_examples=300, deadline=None)
@given(
    diagnosis=_diagnoses,
    memory_limit=st.sampled_from([None, "lots", "", "1e9", "-64Mi"]),
)
def test_property_3_without_a_current_limit_there_is_no_memory_fix(
    diagnosis: Diagnosis, memory_limit: str | None
) -> None:
    for deployment in (None, _deployment(memory_limit=memory_limit)):
        guarded = apply_guardrails(diagnosis, _context(deployment=deployment), SETTINGS)
        assert "set_memory_limit" not in [fix.type for fix in guarded.proposed_actions]
        proposed_memory = any(fix.type == "set_memory_limit" for fix in diagnosis.proposed_actions)
        if proposed_memory:
            # The diagnosis says why the memory fix is gone.
            assert any(
                note.startswith("Dropped ") and "set_memory_limit" in note
                for note in guarded.guardrail_notes
            ), guarded.guardrail_notes
        # Named or not, a fix for a known container says the limit is not known.
        if (
            any(
                fix.type == "set_memory_limit"
                and fix.parameters.get("container") in (None, "", "app")
                for fix in diagnosis.proposed_actions[:1]
            )
            and not diagnosis.escalate
        ):
            assert "not known" in " ".join(guarded.guardrail_notes)


@h_settings(max_examples=300, deadline=None)
@given(diagnosis=_diagnoses, deployment=_deployments, events=_event_lists)
def test_property_4_escalation_wins(
    diagnosis: Diagnosis, deployment: DeploymentEvidence | None, events: list[EventEvidence]
) -> None:
    escalating = diagnosis.model_copy(update={"escalate": True})
    guarded = apply_guardrails(escalating, _context(deployment=deployment, events=events), SETTINGS)

    assert guarded.proposed_actions == []
    assert guarded.escalate is True
    assert guarded.escalation_reason.strip()
    assert _proposed(guarded) == []
