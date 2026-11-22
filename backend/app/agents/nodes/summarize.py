"""summarize node — writes the incident report and sets the terminal status."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from app.agents.state import AgentState

logger = logging.getLogger(__name__)


def _final_status(state: AgentState) -> str:
    """Terminal status for the incident.

    - ``apply_fix`` ran           → it already set ``"resolved"``
    - a human rejected the fix    → ``"rejected"``
    - anything else (no fix was applied and nobody rejected it) → ``"failed"``;
      an incident is never reported as resolved unless a fix actually ran.
    """
    if state.get("final_status"):
        return state["final_status"]
    if state.get("decision") == "rejected":
        return "rejected"
    return "failed"


async def summarize(state: AgentState) -> AgentState:
    """Generate a markdown incident report and set the final status.

    This is the terminal node on every path (auto-approved, approved,
    rejected).  The report is minimal in this phase; a richer template
    arrives later.
    """
    logger.info("summarize: incident_id=%s", state.get("incident_id"))

    decision = state.get("decision")
    final_status = _final_status(state)

    action_lines = ""
    for result in state.get("action_results", []):
        status = result.get("status", "unknown")
        msg = result.get("message") or result.get("deployment", "")
        action_lines += f"- `{status}`: {msg}\n"
    if not action_lines:
        action_lines = "- No actions were applied.\n"

    if decision:
        decision_text = f"Human decision: {decision}"
    elif final_status == "resolved":
        decision_text = "Auto-approved (low risk, confidence above threshold)."
    else:
        decision_text = "No decision was recorded."
    if state.get("decision_reason"):
        decision_text += f"\nReason: {state.get('decision_reason')}"

    report = (
        f"# Incident Report\n\n"
        f"**Incident ID:** {state.get('incident_id', 'unknown')}  \n"
        f"**Pod:** `{state.get('pod_name', 'unknown')}` "
        f"in `{state.get('namespace', 'unknown')}`  \n"
        f"**Timestamp:** {datetime.now(UTC).isoformat()}  \n"
        f"**Final status:** {final_status}  \n\n"
        f"## Analysis\n\n"
        f"{state.get('analysis', '_No analysis available._')}\n\n"
        f"## Actions taken\n\n"
        f"{action_lines}\n"
        f"## Decision\n\n"
        f"{decision_text}\n"
    )

    logger.info("summarize: final_status=%s report_len=%d", final_status, len(report))

    return AgentState(report=report, final_status=final_status)
