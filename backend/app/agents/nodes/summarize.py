"""summarize node — writes the incident report and sets the terminal status."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.actions.registry import effective_risk
from app.agents.state import AgentState

logger = logging.getLogger(__name__)


def _final_status(state: AgentState) -> str:
    """Terminal status for the incident.

    - ``apply_fix`` ran                      → it already set ``"resolved"``
    - a human rejected the fix               → ``"rejected"``
    - the evidence shows a healthy workload  → ``"resolved"``; nothing needed fixing
    - anything else (no fix, no rejection)   → ``"failed"``

    An incident is never reported as resolved because of a fix unless that fix
    actually ran.
    """
    if state.get("final_status"):
        return state["final_status"]
    if state.get("decision") == "rejected":
        return "rejected"
    if (state.get("diagnosis") or {}).get("category") == "healthy":
        return "resolved"
    return "failed"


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
    lines: list[str] = []
    for result in state.get("action_results", []):
        status = result.get("status", "unknown")
        message = result.get("message") or result.get("deployment", "")
        lines.append(f"`{status}`: {message}")
    return lines


def _decision_text(state: AgentState, final_status: str) -> str:
    decision = state.get("decision")
    if decision:
        text = f"Human decision: {decision}"
    elif state.get("action_results"):
        text = "Auto-approved (low risk, confidence above threshold)."
    elif final_status == "resolved":
        text = "No decision was needed."
    else:
        text = "No decision was recorded."
    if state.get("decision_reason"):
        text += f"\nReason: {state.get('decision_reason')}"
    return text


async def summarize(state: AgentState) -> AgentState:
    """Generate the markdown incident report and set the final status.

    This is the terminal node on every path.  The report is written for the
    engineer who was not woken up: what broke, the evidence for it, what was
    done about it, who decided, and how long it took.
    """
    logger.info("summarize: incident_id=%s", state.get("incident_id"))

    now = datetime.now(UTC)
    final_status = _final_status(state)
    diagnosis: dict[str, Any] = state.get("diagnosis") or {}
    target = state.get("deployment_name") or state.get("pod_name", "unknown")
    elapsed = _elapsed(state.get("started_at"), now)

    root_cause = diagnosis.get("root_cause") or state.get("analysis") or "_No analysis available._"
    reasoning = diagnosis.get("reasoning") or ""

    report = (
        f"# Incident Report\n\n"
        f"**Incident ID:** {state.get('incident_id', 'unknown')}  \n"
        f"**Target:** `{target}` in `{state.get('namespace', 'unknown')}`  \n"
        f"**Final status:** {final_status}  \n"
        + (f"**Time to resolution:** {elapsed}  \n" if elapsed else "")
        + f"**Timestamp:** {now.isoformat()}  \n\n"
        f"## Root cause\n\n"
        f"{root_cause}\n\n"
        + (f"{reasoning}\n\n" if reasoning else "")
        + "### Evidence\n\n"
        + _bullets(list(diagnosis.get("evidence_refs", [])), "No specific signal was identified.")
        + "\n## Proposed fix\n\n"
        + _bullets(_fix_lines(state, diagnosis), _no_fix_text(state))
        + "\n## Actions taken\n\n"
        + _bullets(_outcome_lines(state), "No actions were applied.")
        + "\n## Decision\n\n"
        + f"{_decision_text(state, final_status)}\n"
    )

    logger.info("summarize: final_status=%s report_len=%d", final_status, len(report))

    return AgentState(report=report, final_status=final_status)
