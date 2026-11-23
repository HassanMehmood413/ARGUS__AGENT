"""summarize node — writes the incident report and sets the terminal status."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.actions.registry import effective_risk
from app.agents.diagnosis import NO_SAFE_FIX
from app.agents.state import AgentState

logger = logging.getLogger(__name__)

__all__ = ["NOT_A_DEPLOYMENT", "NO_SAFE_FIX", "summarize"]

NOT_A_DEPLOYMENT = "The target is not a Deployment, and Argus only changes Deployments."


_NOT_FIXED = frozenset({"refused", "uncertain"})


def _recovered(state: AgentState) -> bool:
    return (state.get("verification") or {}).get("outcome") == "healthy"


def _final_status(state: AgentState) -> str:
    """Terminal status for the incident.

    - a dry run of the fix                              → ``"resolved"``
    - the fix was applied and the app recovered         → ``"resolved"``
    - the fix was applied and the app did not recover   → ``"escalated"``
    - it was refused against the live Deployment, or got no answer
                                                        → ``"escalated"``
    - the cluster rejected it                           → ``"failed"``
    - a human rejected the fix                          → ``"rejected"``
    - the evidence shows a healthy workload             → ``"resolved"``; nothing
                                                          needed fixing
    - anything else: nothing was proposed, or the diagnosis asks for a human
                                                        → ``"escalated"``

    An incident is never reported as resolved because of a fix unless that fix
    actually ran, and, when it changed the cluster, the app was seen healthy
    afterwards.
    """
    outcome = state.get("fix_outcome")
    if outcome == "dry_run":
        return "resolved"
    if outcome == "applied":
        return "resolved" if _recovered(state) else "escalated"
    if outcome in _NOT_FIXED:
        return "escalated"
    if outcome == "failed":
        return "failed"
    if state.get("decision") == "rejected":
        return "rejected"
    diagnosis = state.get("diagnosis") or {}
    if diagnosis.get("category") == "healthy" and not diagnosis.get("escalate"):
        return "resolved"
    return "escalated"


def _last_message(state: AgentState) -> str:
    """The message of the record that ended the fix."""
    records = state.get("action_results") or []
    return str(records[-1].get("message") or "").strip() if records else ""


def _not_recovered_reason(state: AgentState) -> str:
    verification = state.get("verification")
    if not verification:
        return "The fix was applied, but it was not verified, so a human has to check the app."
    reason = (
        "The fix was applied, but the app did not recover within "
        f"{float(verification.get('seconds', 0)):g} seconds"
    )
    detail = str(verification.get("detail") or "").strip()
    return f"{reason}: {detail}" if detail else f"{reason}."


def _escalation_reason(state: AgentState, diagnosis: dict[str, Any]) -> str:
    """Why Argus did not act: the most specific reason that is known."""
    if state.get("fix_outcome") == "applied":
        return _not_recovered_reason(state)
    if state.get("fix_outcome") in _NOT_FIXED and _last_message(state):
        return _last_message(state)
    if state.get("deployment_missing"):
        return NOT_A_DEPLOYMENT
    return str(diagnosis.get("escalation_reason") or "").strip() or NO_SAFE_FIX


def _elapsed(started_at: str | None, now: datetime) -> str | None:
    """Human-readable time since the run started, or None if unknown."""
    if not started_at:
        return None
    try:
        seconds = (now - datetime.fromisoformat(started_at)).total_seconds()
    except ValueError:
        return None
    if seconds < 0:
        return None
    if seconds < 90:
        return f"{seconds:.1f} s"
    return f"{seconds / 60:.1f} min"


def _bullets(lines: list[str], empty: str) -> str:
    return "".join(f"- {line}\n" for line in lines) if lines else f"- {empty}\n"


def _fix_lines(state: AgentState, diagnosis: dict[str, Any]) -> list[str]:
    """One line per proposed action: what, how risky, and why."""
    reasons = {
        str(fix.get("type")): str(fix.get("reason") or "")
        for fix in diagnosis.get("proposed_actions", [])
    }
    lines: list[str] = []
    for action in state.get("proposed_actions", []):
        name = action["name"]
        risk = effective_risk(name, action.get("risk")) or "high"
        reason = reasons.get(name, "")
        lines.append(f"`{name}` ({risk} risk)" + (f" — {reason}" if reason else ""))
    return lines


def _no_fix_text(state: AgentState) -> str:
    if state.get("deployment_missing"):
        return (
            "No fix was proposed: the target is not a Deployment, and Argus only "
            "changes Deployments."
        )
    return "No fix was proposed."


def _outcome_lines(state: AgentState) -> list[str]:
    """One line per action that ran, and under it each field it changed."""
    lines: list[str] = []
    for result in state.get("action_results", []):
        status = result.get("status", "unknown")
        message = result.get("message") or result.get("deployment", "")
        line = f"`{status}`: {message}"
        for change in result.get("changes") or []:
            before = change.get("before") or "(none)"
            after = change.get("after") or "(none)"
            line += f"\n  - {change.get('field')}: {before} → {after}"
        lines.append(line)
    return lines


def _verification_text(state: AgentState) -> str:
    """The verification after an applied fix, as a report section (or nothing)."""
    verification = state.get("verification")
    if not verification:
        return ""
    seconds = float(verification.get("seconds", 0))
    if verification.get("outcome") == "healthy":
        headline = f"The app was seen healthy and stable {seconds:g} seconds after the fix."
    else:
        headline = f"The app had not recovered {seconds:g} seconds after the fix."
    return f"\n## Verification\n\n{headline}\nLast look: {verification.get('detail', '')}\n"


def _decision_text(state: AgentState, final_status: str) -> str:
    decision = state.get("decision")
    held_back = state.get("held_back")
    if decision:
        approver = state.get("approver")
        text = f"Human decision: {decision}" + (f" by {approver}" if approver else "")
        if held_back:
            text = f"{held_back.get('note', '')}\n{text}"
    elif state.get("action_results"):
        text = "Auto-approved (low risk, confidence above threshold)."
    elif final_status == "resolved":
        text = "No decision was needed."
    elif final_status == "escalated":
        text = (
            "No fix was proposed, so there was nothing to approve. "
            "A human has to take it from here."
        )
    else:
        text = "No decision was recorded."
    if state.get("decision_reason"):
        text += f"\nReason: {state.get('decision_reason')}"
    return text


async def summarize(state: AgentState) -> AgentState:
    """Generate the markdown incident report and set the final status.

    This is the terminal node on every path.  The report is written for the
    engineer who was not woken up: what broke, the evidence for it, what was
    done about it, who decided, and how long it took.  When Argus did not act,
    the report says why first, because that is what the person who is paged
    needs to know.

    An escalated incident also gets the reason on its diagnosis
    (``escalate``, ``escalation_reason``), so the case file can show it.
    """
    logger.info("summarize: incident_id=%s", state.get("incident_id"))

    now = datetime.now(UTC)
    final_status = _final_status(state)
    diagnosis: dict[str, Any] = state.get("diagnosis") or {}
    target = state.get("deployment_name") or state.get("pod_name", "unknown")
    elapsed = _elapsed(state.get("started_at"), now)
    escalation_reason = (
        _escalation_reason(state, diagnosis) if final_status == "escalated" else ""
    )
    failure = _last_message(state) if final_status == "failed" else ""

    root_cause = diagnosis.get("root_cause") or state.get("analysis") or "_No analysis available._"
    reasoning = diagnosis.get("reasoning") or ""

    report = (
        f"# Incident Report\n\n"
        f"**Incident ID:** {state.get('incident_id', 'unknown')}  \n"
        f"**Target:** `{target}` in `{state.get('namespace', 'unknown')}`  \n"
        f"**Final status:** {final_status}  \n"
        + (f"**Time to resolution:** {elapsed}  \n" if elapsed else "")
        + f"**Timestamp:** {now.isoformat()}  \n\n"
        + (
            f"## Why Argus did not act\n\n{escalation_reason}\n\n"
            if escalation_reason
            else ""
        )
        + (f"## What went wrong\n\n{failure}\n\n" if failure else "")
        + f"## Root cause\n\n"
        f"{root_cause}\n\n"
        + (f"{reasoning}\n\n" if reasoning else "")
        + "### Evidence\n\n"
        + _bullets(list(diagnosis.get("evidence_refs", [])), "No specific signal was identified.")
        + "\n## Proposed fix\n\n"
        + _bullets(_fix_lines(state, diagnosis), _no_fix_text(state))
        + "\n## Actions taken\n\n"
        + _bullets(_outcome_lines(state), "No actions were applied.")
        + _verification_text(state)
        + "\n## Decision\n\n"
        + f"{_decision_text(state, final_status)}\n"
    )

    logger.info("summarize: final_status=%s report_len=%d", final_status, len(report))

    if not escalation_reason:
        return AgentState(report=report, final_status=final_status)
    result = AgentState(
        report=report, final_status=final_status, escalation_reason=escalation_reason
    )
    # Only a complete diagnosis is extended: a fragment would not load as one.
    if diagnosis.get("root_cause"):
        result["diagnosis"] = {
            **diagnosis,
            "escalate": True,
            "escalation_reason": escalation_reason,
        }
    return result
