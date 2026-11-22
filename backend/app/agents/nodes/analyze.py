"""analyze node — asks the LLM provider for a diagnosis, then applies the guardrails."""

from __future__ import annotations

import logging

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import Evidence
from app.agents.guardrails import apply_guardrails
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.llm import get_llm_provider

logger = logging.getLogger(__name__)


async def analyze(state: AgentState, settings: Settings) -> AgentState:
    """Diagnose the incident from its evidence.

    The provider returns a ``Diagnosis``: root cause, category, confidence,
    the evidence it rests on and suggested actions.  The guardrails then decide
    which of those actions may be proposed at all, and bound their parameters;
    whatever the provider said, the diagnosis that leaves this node is one
    Argus may act on.  ``propose_fix`` decides the rest (risk and target).
    """
    logger.info("analyze: incident_id=%s", state.get("incident_id"))

    target = state.get("pod_name", "")
    context = IncidentContext(
        pod_name=target,
        deployment_name=state.get("deployment_name") or target,
        namespace=state.get("namespace", ""),
        evidence=Evidence.model_validate(state.get("evidence") or {}),
    )

    proposed = await get_llm_provider(settings).diagnose(context)
    diagnosis = apply_guardrails(proposed, context, settings)
    logger.info(
        "analyze: category=%s confidence=%.2f actions=%s escalate=%s",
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
