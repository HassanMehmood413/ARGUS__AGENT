"""Tests for the ``escalated`` status (Phase 3, P3-T06).

An incident ends ``escalated`` when Argus does not act: nothing safe was
proposed and the workload is not healthy, or the diagnosis asks for a human.
``failed`` is left for a run that broke.

Covers:
- summarize: the final status, the reason (most specific first), the report
  section "Why Argus did not act", and the reason on the diagnosis.
- Hypothesis: for any combination of diagnosis, decision and outcome, the
  status is ``escalated`` exactly when nothing was done and nothing is healthy,
  and an escalated report always says why.
- Through the application: status, stored diagnosis, the ``escalated`` event
  in the timeline and on the stream, and a repeat of the same alert that is
  not investigated again.  An exception still ends ``failed``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.nodes.summarize import NO_SAFE_FIX, NOT_A_DEPLOYMENT, summarize
from app.agents.state import AgentState
from app.api.stream import AgentEvent
from app.integrations.llm import LLMCall, LLMProvider

# What the guardrails write for crash-wraith, whose crash loop is app-caused
# (any reason a diagnosis gives for it is replaced by this one).
REASON = (
    "crash-wraith exits by itself with code 1; a restart cannot help. The cause is in "
    "the application or its configuration, so a human has to fix it."
)


def _diagnosis(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "root_cause": "crash-wraith exits shortly after starting.",
        "category": "crash_loop",
        "confidence": 1.0,
        "reasoning": "The container exits with code 1 on every start.",
        "evidence_refs": ["last exit code: 1"],
        "proposed_actions": [],
    }
    base.update(overrides)
    return base


# ── summarize ─────────────────────────────────────────────────────────────────


class TestSummarize:
    @pytest.mark.anyio
    async def test_nothing_proposed_for_a_broken_workload_is_escalated(self) -> None:
        result = await summarize(AgentState(incident_id="inc-1", diagnosis=_diagnosis()))

        assert result["final_status"] == "escalated"
        assert result["escalation_reason"] == NO_SAFE_FIX
        report = result["report"]
        assert "**Final status:** escalated" in report
        assert f"## Why Argus did not act\n\n{NO_SAFE_FIX}" in report
        assert "A human has to take it from here." in report
        assert "No actions were applied." in report

    @pytest.mark.anyio
    async def test_the_reason_comes_first_in_the_report(self) -> None:
        """The person who is paged reads why before anything else."""
        report = (await summarize(AgentState(diagnosis=_diagnosis())))["report"]
        assert report.index("## Why Argus did not act") < report.index("## Root cause")

    @pytest.mark.anyio
    async def test_the_diagnosis_reason_is_used(self) -> None:
        state = AgentState(diagnosis=_diagnosis(escalate=True, escalation_reason=REASON))
        result = await summarize(state)

        assert result["escalation_reason"] == REASON
        assert f"## Why Argus did not act\n\n{REASON}" in result["report"]

    @pytest.mark.anyio
    async def test_a_target_that_is_not_a_deployment_says_so(self) -> None:
        state = AgentState(
            deployment_missing=True, diagnosis=_diagnosis(escalation_reason="something else")
        )
        result = await summarize(state)

        assert result["final_status"] == "escalated"
        assert result["escalation_reason"] == NOT_A_DEPLOYMENT

    @pytest.mark.anyio
    async def test_the_reason_is_written_onto_the_diagnosis(self) -> None:
        """So the case file can show it without parsing the report."""
        result = await summarize(AgentState(diagnosis=_diagnosis()))
        diagnosis = Diagnosis.model_validate(result["diagnosis"])

        assert diagnosis.escalate is True
        assert diagnosis.escalation_reason == NO_SAFE_FIX
        assert diagnosis.root_cause == "crash-wraith exits shortly after starting."

    @pytest.mark.anyio
    async def test_an_incomplete_diagnosis_is_not_extended(self) -> None:
        """A fragment would not load as a Diagnosis and would break the API."""
        result = await summarize(AgentState(incident_id="inc-1"))
        assert result["final_status"] == "escalated"
        assert "diagnosis" not in result

    @pytest.mark.anyio
    async def test_a_healthy_workload_is_resolved_not_escalated(self) -> None:
        result = await summarize(AgentState(diagnosis=_diagnosis(category="healthy")))

        assert result["final_status"] == "resolved"
        assert "Why Argus did not act" not in result["report"]
        assert "diagnosis" not in result
        assert "escalation_reason" not in result

    @pytest.mark.anyio
    async def test_a_healthy_diagnosis_that_asks_for_a_human_is_escalated(self) -> None:
        state = AgentState(
            diagnosis=_diagnosis(category="healthy", escalate=True, escalation_reason=REASON)
        )
        assert (await summarize(state))["final_status"] == "escalated"

    @pytest.mark.anyio
    async def test_a_rejected_fix_is_rejected_not_escalated(self) -> None:
        state = AgentState(decision="rejected", diagnosis=_diagnosis())
        result = await summarize(state)
        assert result["final_status"] == "rejected"
        assert "Why Argus did not act" not in result["report"]

    @pytest.mark.anyio
    async def test_an_applied_fix_that_worked_is_resolved_not_escalated(self) -> None:
        state = AgentState(
            fix_outcome="applied",
            action_results=[_record("applied", "Started a rolling restart of web in crypt.")],
            verification=_verification("healthy"),
            diagnosis=_diagnosis(escalate=True),
        )
        result = await summarize(state)

        assert result["final_status"] == "resolved"
        assert "## Verification\n\nThe app was seen healthy and stable 25 seconds" in result[
            "report"
        ]

    @pytest.mark.anyio
    async def test_an_applied_fix_after_which_the_app_did_not_recover_is_escalated(
        self,
    ) -> None:
        state = AgentState(
            fix_outcome="applied",
            action_results=[_record("applied", "Started a rolling restart of web in crypt.")],
            verification=_verification("not_recovered"),
            diagnosis=_diagnosis(),
        )
        result = await summarize(state)

        assert result["final_status"] == "escalated"
        assert result["escalation_reason"] == (
            "The fix was applied, but the app did not recover within 25 seconds: "
            "1 of 1 replicas updated, 0 ready"
        )
        assert "The app had not recovered 25 seconds after the fix." in result["report"]

    @pytest.mark.anyio
    async def test_an_applied_fix_is_never_resolved_without_a_verification(self) -> None:
        state = AgentState(
            fix_outcome="applied",
            action_results=[_record("applied", "Started a rolling restart of web in crypt.")],
            diagnosis=_diagnosis(),
        )
        result = await summarize(state)

        assert result["final_status"] == "escalated"
        assert "it was not verified" in result["escalation_reason"]

    @pytest.mark.anyio
    async def test_the_report_lists_each_change_field_by_field(self) -> None:
        record = {
            **_record("applied", "Raised the memory limit of container app of web in crypt."),
            "changes": [
                {"field": "container app memory limit", "before": "64Mi", "after": "128Mi"},
                {"field": "restarted at", "before": None, "after": "2026-11-23T10:42:00Z"},
            ],
        }
        state = AgentState(
            fix_outcome="applied", action_results=[record], diagnosis=_diagnosis()
        )
        report = (await summarize(state))["report"]

        assert (
            "- `applied`: Raised the memory limit of container app of web in crypt.\n"
            "  - container app memory limit: 64Mi → 128Mi\n"
            "  - restarted at: (none) → 2026-11-23T10:42:00Z\n"
        ) in report

    @pytest.mark.anyio
    @pytest.mark.parametrize("outcome", ["refused", "uncertain"])
    async def test_a_fix_that_could_not_be_made_is_escalated_with_its_reason(
        self, outcome: str
    ) -> None:
        message = "The memory limit of container app of web is already 128Mi. Nothing was changed."
        state = AgentState(
            fix_outcome=outcome,
            action_results=[_record(outcome, message)],
            diagnosis=_diagnosis(),
        )
        result = await summarize(state)

        assert result["final_status"] == "escalated"
        assert result["escalation_reason"] == message
        assert f"## Why Argus did not act\n\n{message}" in result["report"]
        assert result["diagnosis"]["escalation_reason"] == message

    @pytest.mark.anyio
    async def test_a_write_the_cluster_rejected_has_failed_and_says_why(self) -> None:
        message = "set_memory_limit was not applied: Kubernetes call failed (HTTP 422): invalid"
        state = AgentState(
            fix_outcome="failed",
            action_results=[_record("failed", message)],
            diagnosis=_diagnosis(),
        )
        result = await summarize(state)

        assert result["final_status"] == "failed"
        assert f"## What went wrong\n\n{message}" in result["report"]
        assert "Why Argus did not act" not in result["report"]
        assert f"`failed`: {message}" in result["report"]


def _verification(outcome: str) -> dict[str, Any]:
    healthy = outcome == "healthy"
    detail = "every pod running and ready" if healthy else "1 of 1 replicas updated, 0 ready"
    return {"outcome": outcome, "seconds": 25.0, "detail": detail}


def _record(status: str, message: str) -> dict[str, Any]:
    """An action record as apply_fix stores it (only what summarize reads)."""
    return {"name": "set_memory_limit", "status": status, "message": message}


# ── Hypothesis: the final status follows what Argus did ───────────────────────

_categories = st.sampled_from(
    ["crash_loop", "oom", "bad_release", "not_responding", "healthy", "unknown"]
)


@given(
    category=_categories,
    escalate=st.booleans(),
    reason=st.sampled_from(["", "  ", REASON]),
    decision=st.sampled_from([None, "approved", "rejected"]),
    outcome=st.sampled_from([None, "dry_run", "applied", "refused", "failed", "uncertain"]),
    verified=st.sampled_from([None, "healthy", "not_recovered"]),
    deployment_missing=st.booleans(),
)
@pytest.mark.anyio
async def test_the_final_status_follows_what_argus_did(
    category: str,
    escalate: bool,
    reason: str,
    decision: str | None,
    outcome: str | None,
    verified: str | None,
    deployment_missing: bool,
) -> None:
    """Resolved when a dry run ran, when an applied fix was seen to work, or
    when nothing needed one; escalated when Argus could not act or the app did
    not recover, with a reason; failed only when the cluster rejected the
    write; rejected when a human said no."""
    state = AgentState(
        diagnosis=_diagnosis(category=category, escalate=escalate, escalation_reason=reason),
        decision=decision,
        deployment_missing=deployment_missing,
    )
    if outcome is not None:
        state["fix_outcome"] = outcome
        state["action_results"] = [_record(outcome, f"What the {outcome} write said.")]
    if verified is not None:
        state["verification"] = _verification(verified)
    result = await summarize(state)

    fixed = outcome == "dry_run" or (outcome == "applied" and verified == "healthy")
    stopped = outcome in {"refused", "uncertain"} or (outcome == "applied" and not fixed)
    nothing_done = outcome is None and decision != "rejected"
    healthy = category == "healthy" and not escalate
    expected_escalated = stopped or (nothing_done and not healthy)
    assert (result["final_status"] == "escalated") == expected_escalated
    assert (result["final_status"] == "failed") == (outcome == "failed")
    if fixed:
        assert result["final_status"] == "resolved"
    if outcome in {"refused", "uncertain"}:
        assert result["escalation_reason"] == f"What the {outcome} write said."
    if outcome == "applied" and not fixed:
        assert result["escalation_reason"].startswith("The fix was applied, but")
    if expected_escalated:
        assert result["escalation_reason"].strip()
        assert f"## Why Argus did not act\n\n{result['escalation_reason']}" in result["report"]
        assert result["diagnosis"]["escalate"] is True
    else:
        assert "Why Argus did not act" not in result["report"]


# ── Through the application ───────────────────────────────────────────────────


class _EscalatingLLM(LLMProvider):
    """Diagnoses every incident as one Argus must not touch."""

    async def diagnose(
        self,
        context: IncidentContext,
        hint: Diagnosis,
        calls: list[LLMCall] | None = None,
    ) -> Diagnosis:
        return Diagnosis.model_validate(_diagnosis(escalate=True, escalation_reason=REASON))


class _BrokenLLM(LLMProvider):
    async def diagnose(
        self,
        context: IncidentContext,
        hint: Diagnosis,
        calls: list[LLMCall] | None = None,
    ) -> Diagnosis:
        raise RuntimeError("the provider broke")


@pytest.fixture()
def escalating_llm(use_llm: Callable[[LLMProvider], None]) -> None:
    use_llm(_EscalatingLLM())


def _summon(client: TestClient) -> dict[str, Any]:
    resp = client.post("/api/v1/incidents", json={"scenario": "crash_loop"})
    assert resp.status_code == 201, resp.text
    incident: dict[str, Any] = client.get(f"/api/v1/incidents/{resp.json()['id']}").json()
    return incident


def _alert(fingerprint: str = "fp-wraith") -> dict[str, Any]:
    return {
        "version": "4",
        "status": "firing",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": "ArgusContainerCrashLooping",
                    "namespace": "default",
                    "pod": "crash-wraith-7d9f8b6c5d-x2k4q",
                    "severity": "critical",
                },
                "annotations": {},
                "startsAt": "2026-11-22T10:20:00.000Z",
                "fingerprint": fingerprint,
            }
        ],
    }


class TestThroughTheApplication:
    def test_status_report_and_diagnosis(self, client: TestClient, escalating_llm: None) -> None:
        incident = _summon(client)

        assert incident["status"] == "escalated"
        assert incident["proposedAction"] is None
        assert incident["risk"] is None
        assert incident["decision"] is None
        assert incident["diagnosis"]["escalate"] is True
        assert incident["diagnosis"]["escalationReason"] == REASON
        assert f"## Why Argus did not act\n\n{REASON}" in incident["report"]

    def test_timeline_records_why(self, client: TestClient, escalating_llm: None) -> None:
        incident = _summon(client)
        events = client.get(f"/api/v1/incidents/{incident['id']}/events").json()
        types = [event["type"] for event in events]

        assert types[-2:] == ["escalated", "report_written"]
        assert events[-2]["payload"] == {"reason": REASON}
        assert events[-1]["payload"]["status"] == "escalated"
        analysis = next(event for event in events if event["type"] == "analysis_complete")
        assert analysis["payload"]["escalate"] is True
        assert "awaiting_approval" not in types
        assert "fix_applied" not in types

    def test_the_stream_announces_it(
        self,
        client: TestClient,
        escalating_llm: None,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        incident = _summon(client)
        escalated = [
            event
            for event in published_events()
            if event.type == "escalated" and event.incident_id == incident["id"]
        ]
        assert [event.payload for event in escalated] == [{"reason": REASON}]

    def test_a_repeat_of_the_same_alert_is_not_investigated_again(
        self, client: TestClient, escalating_llm: None
    ) -> None:
        """Alertmanager repeats a firing alert every hour.  Escalated means
        handled: a human has it, and Argus must not page them again."""
        first = client.post("/api/v1/webhooks/alertmanager", json=_alert()).json()
        (incident_id,) = first["created"]
        assert client.get(f"/api/v1/incidents/{incident_id}").json()["status"] == "escalated"

        repeat = client.post("/api/v1/webhooks/alertmanager", json=_alert()).json()
        assert repeat["created"] == []
        assert repeat["duplicates"] == 1
        assert len(client.get("/api/v1/incidents").json()) == 1

    def test_a_wrong_answer_that_restarts_crash_wraith_is_overruled(
        self, client: TestClient, use_llm: Callable[[LLMProvider], None]
    ) -> None:
        """The LLM proposes a restart and a memory change, with full confidence.
        The evidence shows an app that exits by itself: the guardrails drop both,
        and the incident goes to a human."""
        wrong = Diagnosis.model_validate(
            _diagnosis(
                confidence=1.0,
                proposed_actions=[
                    {"type": "restart_deployment", "parameters": {}},
                    {"type": "set_memory_limit", "parameters": {"memory_limit": "64Mi"}},
                ],
            )
        )

        class _WrongLLM(LLMProvider):
            async def diagnose(
                self,
                context: IncidentContext,
                hint: Diagnosis,
                calls: list[LLMCall] | None = None,
            ) -> Diagnosis:
                return wrong

        use_llm(_WrongLLM())
        incident = _summon(client)

        assert incident["status"] == "escalated"
        assert incident["proposedAction"] is None
        assert incident["diagnosis"]["proposedActions"] == []
        assert incident["diagnosis"]["escalationReason"].startswith(
            "crash-wraith exits by itself with code 1; a restart cannot help."
        )
        assert incident["diagnosis"]["guardrailNotes"] == [
            "Dropped restart_deployment, set_memory_limit: "
            + incident["diagnosis"]["escalationReason"]
        ]
        assert "would restart_deployment" not in incident["report"]

    def test_a_run_that_breaks_is_still_failed(
        self, client: TestClient, use_llm: Callable[[LLMProvider], None]
    ) -> None:
        use_llm(_BrokenLLM())
        incident = _summon(client)
        events = client.get(f"/api/v1/incidents/{incident['id']}/events").json()

        assert incident["status"] == "failed"
        assert "escalated" not in [event["type"] for event in events]
        assert events[-1]["type"] == "error"
