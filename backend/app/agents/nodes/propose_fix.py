"""propose_fix node — selects the remediation action(s) for this incident."""

from __future__ import annotations

import logging

from app.agents.state import AgentState, ProposedAction

logger = logging.getLogger(__name__)


async def propose_fix(state: AgentState) -> AgentState:
    """Propose one or more remediation actions based on the analysis.

    In this phase always proposes a single low-risk ``restart_deployment``
    so the default auto-approve path resolves without human intervention.
    Real action selection (parsing the LLM response, multi-action proposals)
    arrives in a later phase.
    """
    logger.info("propose_fix: incident_id=%s", state.get("incident_id"))

    namespace = state.get("namespace", "default")
    pod_name = state.get("pod_name", "unknown")
    # Derive deployment name from pod name: strip the last two dash-delimited
    # segments (replica-set hash + pod hash).
    parts = pod_name.rsplit("-", 2)
    deployment_name = parts[0] if len(parts) > 1 else pod_name

    proposed_actions: list[ProposedAction] = [
        ProposedAction(
            name="restart_deployment",
            risk="low",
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

    return AgentState(proposed_actions=proposed_actions)  # type: ignore[return-value]
