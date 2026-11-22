"""propose_fix node — turns the diagnosis into the actions Argus may take."""

from __future__ import annotations

import logging
from typing import Any

from app.actions.registry import ACTIONS
from app.agents.state import AgentState, ProposedAction
from app.integrations.kubernetes import deployment_name_for

logger = logging.getLogger(__name__)

# Parameters that decide WHERE an action runs.  They always come from the
# incident, never from the diagnosis.
_TARGET_KEYS = frozenset({"deployment_name", "namespace"})


async def propose_fix(state: AgentState) -> AgentState:
    """Build the list of proposed actions from the diagnosis.

    A diagnosis is a suggestion from an LLM or a rule engine, so nothing in it
    is trusted:

    - An action type that is not in the ACTIONS allowlist is dropped.
    - The risk recorded on each proposal is copied from the registry.
    - The target is forced to the incident's own Deployment and namespace.  A
      diagnosis cannot point a fix at another workload or namespace.

    - Every allowlisted action changes a Deployment.  When the cluster has no
      Deployment for the target, nothing is proposed at all.

    A diagnosis that proposes nothing (a healthy pod, an unknown failure) leads
    to an empty list; the graph then goes straight to ``summarize`` and no fix
    is attempted.  Unless the workload is healthy, the incident then ends
    ``escalated``: a human has to look at it.
    """
    logger.info("propose_fix: incident_id=%s", state.get("incident_id"))

    if state.get("deployment_missing"):
        logger.warning(
            "propose_fix: incident_id=%s has no Deployment to act on - proposing nothing",
            state.get("incident_id"),
        )
        return AgentState(proposed_actions=[])

    namespace = state.get("namespace", "")
    # collect_evidence resolves the owning Deployment; fall back to the same
    # rule if this node is ever run on a state without it.
    deployment_name = state.get("deployment_name") or deployment_name_for(
        state.get("pod_name", "")
    )
    diagnosis: dict[str, Any] = state.get("diagnosis") or {}

    proposed_actions: list[ProposedAction] = []
    for fix in diagnosis.get("proposed_actions", []):
        name = str(fix.get("type", ""))
        definition = ACTIONS.get(name)
        if definition is None:
            logger.warning("propose_fix: dropping action '%s' - not in the allowlist", name)
            continue
        extra = {
            key: value
            for key, value in (fix.get("parameters") or {}).items()
            if key not in _TARGET_KEYS
        }
        proposed_actions.append(
            ProposedAction(
                name=name,
                risk=definition.risk,
                params={**extra, "deployment_name": deployment_name, "namespace": namespace},
            )
        )

    logger.info(
        "propose_fix: proposed %d action(s): %s",
        len(proposed_actions),
        [a["name"] for a in proposed_actions],
    )

    return AgentState(proposed_actions=proposed_actions)
