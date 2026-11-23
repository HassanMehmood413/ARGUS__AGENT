"""apply_fix node — executes the proposed remediation actions."""

from __future__ import annotations

import logging
from typing import Any

from app.actions.registry import ApprovalRequiredError, execute_action, may_auto_apply
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients

logger = logging.getLogger(__name__)


async def apply_fix(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Execute every proposed action via the actions registry.

    Writes go to the Kubernetes client the graph was built with; without one
    ``execute_action`` builds the client for *settings*.

    Approval is re-checked here, independently of graph routing: the node
    refuses to run unless a human approved the fix or every proposed action
    qualifies for auto-approval.  This keeps the rule "medium and high risk
    always require human approval" true even if an edge is ever wired wrongly.

    When DRY_RUN=true, ``execute_action`` returns a dry-run result dict
    without calling the Kubernetes client; the node treats it as success and
    sets ``final_status="resolved"``.  Any exception from ``execute_action``
    propagates, which fails the run (incident status ``failed``).
    """
    logger.info("apply_fix: incident_id=%s", state.get("incident_id"))

    proposed_actions = state.get("proposed_actions", [])
    approved_by_human = state.get("decision") == "approved"
    source = (state.get("diagnosis") or {}).get("source")
    if not approved_by_human and not may_auto_apply(
        proposed_actions, state.get("confidence", 0.0), settings, source
    ):
        raise ApprovalRequiredError([action["name"] for action in proposed_actions])

    results: list[dict[str, Any]] = []
    for action in proposed_actions:
        logger.info("apply_fix: executing %s", action["name"])
        result = await execute_action(
            action["name"],
            action["params"],
            settings,
            client=clients.kubernetes if clients is not None else None,
        )
        results.append(result)
        logger.info("apply_fix: result=%s", result)

    return AgentState(action_results=results, final_status="resolved")
