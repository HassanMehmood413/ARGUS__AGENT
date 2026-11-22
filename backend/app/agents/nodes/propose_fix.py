"""propose_fix node — selects the remediation action(s) for this incident."""

from __future__ import annotations

import logging

from app.actions.registry import ACTIONS
from app.agents.state import AgentState, ProposedAction
from app.integrations.kubernetes import deployment_name_for

logger = logging.getLogger(__name__)

# The only action proposed in this phase.
_DEFAULT_ACTION = "restart_deployment"


async def propose_fix(state: AgentState) -> AgentState:
    """Propose one or more remediation actions based on the analysis.

    In this phase always proposes a single low-risk ``restart_deployment``
    so the default auto-approve path resolves without human intervention.
    Real action selection (parsing the LLM response, multi-action proposals)
    arrives in a later phase.

    The risk recorded on each proposal is copied from the ACTIONS registry,
    never invented here.
    """
    logger.info("propose_fix: incident_id=%s", state.get("incident_id"))

    namespace = state.get("namespace", "")
    # collect_evidence resolves the owning Deployment; fall back to the same
    # rule if this node is ever run on a state without it.
    deployment_name = state.get("deployment_name") or deployment_name_for(
        state.get("pod_name", "")
    )

    proposed_actions: list[ProposedAction] = [
        ProposedAction(
            name=_DEFAULT_ACTION,
            risk=ACTIONS[_DEFAULT_ACTION].risk,
            params={
                "deployment_name": deployment_name,
                "namespace": namespace,
            },
        )
    ]

    logger.info(
        "propose_fix: proposed %d action(s): %s",
        len(proposed_actions),
        [a["name"] for a in proposed_actions],
    )

    return AgentState(proposed_actions=proposed_actions)
