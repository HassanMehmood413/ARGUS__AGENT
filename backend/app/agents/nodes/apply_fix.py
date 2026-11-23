"""apply_fix node — runs the proposed remediation actions, one record each."""

from __future__ import annotations

import logging

from app.actions.records import ActionRecord
from app.actions.registry import ApprovalRequiredError, execute_action, may_auto_apply
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients

logger = logging.getLogger(__name__)

_DONE = frozenset({"dry_run", "applied"})
"""Record statuses after which the next action of the fix may run."""


async def apply_fix(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Run every proposed action through the actions registry.

    Writes go to the Kubernetes client the graph was built with; without one
    ``execute_action`` builds the client for *settings*.

    Approval is re-checked here, independently of graph routing: the node
    refuses to run unless a human approved the fix or every proposed action
    qualifies for auto-approval.  This keeps the rule "medium and high risk
    always require human approval" true even if an edge is ever wired wrongly.

    ``execute_action`` returns a record for each action (``dry_run``,
    ``applied``, ``refused``, ``failed`` or ``uncertain``).  The node stops at
    the first action that was neither dry-run nor applied: a fix is one unit,
    and its next step is not run on a Deployment that did not take the
    previous one.  It sets ``action_results`` (the records) and
    ``fix_outcome`` (the status of the last record); ``summarize`` turns the
    outcome into the final status.  An exception from ``execute_action`` (a
    programming error, never a state of the cluster) fails the run.
    """
    logger.info("apply_fix: incident_id=%s", state.get("incident_id"))

    proposed_actions = state.get("proposed_actions", [])
    approved_by_human = state.get("decision") == "approved"
    source = (state.get("diagnosis") or {}).get("source")
    if not approved_by_human and not may_auto_apply(
        proposed_actions, state.get("confidence", 0.0), settings, source
    ):
        raise ApprovalRequiredError([action["name"] for action in proposed_actions])

    records: list[ActionRecord] = []
    for action in proposed_actions:
        logger.info("apply_fix: executing %s", action["name"])
        record = await execute_action(
            action["name"],
            action["params"],
            settings,
            client=clients.kubernetes if clients is not None else None,
        )
        records.append(record)
        if record.status not in _DONE:
            break

    result = AgentState(action_results=[r.model_dump(mode="json") for r in records])
    if records:
        result["fix_outcome"] = records[-1].status
    logger.info("apply_fix: outcome=%s", result.get("fix_outcome"))
    return result
