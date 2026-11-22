"""apply_fix node — executes the proposed remediation actions."""

from __future__ import annotations

import logging
from typing import Any

from app.agents.state import AgentState
from app.actions.registry import execute_action
from app.config import get_settings

logger = logging.getLogger(__name__)


async def apply_fix(state: AgentState) -> AgentState:
    """Execute every proposed action via the actions registry.

    When DRY_RUN=true, ``execute_action`` returns a dry-run result dict
    without calling the Kubernetes client.  The node treats any result dict
    as success and sets ``final_status="resolved"``.
    """
    logger.info("apply_fix: incident_id=%s", state.get("incident_id"))

    settings = get_settings()
    proposed_actions = state.get("proposed_actions", [])
    results: list[dict[str, Any]] = []

    for action in proposed_actions:
        logger.info("apply_fix: executing %s", action["name"])
        result = execute_action(action["name"], action["params"], settings)
        results.append(result)
        logger.info("apply_fix: result=%s", result)

    return AgentState(  # type: ignore[return-value]
        action_results=results,
        final_status="resolved",
    )
