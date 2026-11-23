"""analyze node — the rules give a hint, the LLM diagnoses, the guardrails decide."""

from __future__ import annotations

import logging

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import Evidence
from app.agents.guardrails import apply_guardrails
from app.agents.patterns import diagnose_from_patterns
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, build_clients

logger = logging.getLogger(__name__)


async def analyze(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Diagnose the incident from its evidence.

    1. The pattern rules give a hint (no network).
    2. The application's LLM provider (``clients.llm``) diagnoses the incident,
       with the hint as a head start it may overrule.  ``FakeLLM`` returns the
       hint itself.
    3. The guardrails decide which of the proposed actions may be proposed at
       all, and bound their parameters.  Whatever the provider said, the
       diagnosis that leaves this node is one Argus may act on.

    ``propose_fix`` decides the rest (risk and target).
    """
    logger.info("analyze: incident_id=%s", state.get("incident_id"))

    target = state.get("pod_name", "")
    context = IncidentContext(
        pod_name=target,
        deployment_name=state.get("deployment_name") or target,
        namespace=state.get("namespace", ""),
        evidence=Evidence.model_validate(state.get("evidence") or {}),
    )

    llm = (clients or build_clients(settings)).llm
    hint = diagnose_from_patterns(context, settings)
    proposed = await llm.diagnose(context, hint)
    diagnosis = apply_guardrails(proposed, context, settings)
    logger.info(
        "analyze: source=%s category=%s confidence=%.2f actions=%s escalate=%s",
        diagnosis.source,
        diagnosis.category,
        diagnosis.confidence,
        [fix.type for fix in diagnosis.proposed_actions],
        diagnosis.escalate,
    )

    return AgentState(
        analysis=f"{diagnosis.root_cause}\n\n{diagnosis.reasoning}".strip(),
        confidence=diagnosis.confidence,
        diagnosis=diagnosis.model_dump(),
    )
