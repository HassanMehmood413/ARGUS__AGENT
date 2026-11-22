"""summarize node — writes the incident report and sets the terminal status."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.agents.state import AgentState

logger = logging.getLogger(__name__)


async def summarize(state: AgentState) -> AgentState:
    """Generate a markdown incident report and set the final status.

    This is the terminal node on every path:
      - auto-approve path  → final_status already "resolved" from apply_fix
      - approved path      → same
      - rejected path      → final_status becomes "rejected" here

    The report is minimal in this phase; a richer template arrives later.
    """
    logger.info("summarize: incident_id=%s", state.get("incident_id"))

    decision = state.get("decision")
    final_status = state.get("final_status") or (
        "rejected" if decision == "rejected" else "resolved"
    )

    action_lines = ""
    for result in state.get("action_results", []):
        status = result.get("status", "unknown")
        msg = result.get("message") or result.get("deployment", "")
        action_lines += f"- `{status}`: {msg}\n"
    if not action_lines:
        action_lines = "- No actions were applied.\n"

    report = (
        f"# Incident Report\n\n"
        f"**Incident ID:** {state.get('incident_id', 'unknown')}  \n"
        f"**Pod:** `{state.get('pod_name', 'unknown')}` "
        f"in `{state.get('namespace', 'unknown')}`  \n"
        f"**Timestamp:** {datetime.now(timezone.utc).isoformat()}  \n"
        f"**Final status:** {final_status}  \n\n"
        f"## Analysis\n\n"
        f"{state.get('analysis', '_No analysis available._')}\n\n"
        f"## Actions taken\n\n"
        f"{action_lines}\n"
        f"## Decision\n\n"
        f"{'Human decision: ' + decision if decision else 'Auto-approved.'}"
        + (
            f"\nReason: {state.get('decision_reason')}"
            if state.get("decision_reason")
            else ""
        )
        + "\n"
    )

    logger.info("summarize: final_status=%s report_len=%d", final_status, len(report))

    return AgentState(report=report, final_status=final_status)  # type: ignore[return-value]
