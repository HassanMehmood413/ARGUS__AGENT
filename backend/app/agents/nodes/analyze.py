"""analyze node — asks the LLM provider for a structured diagnosis."""

from __future__ import annotations

import logging

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import Evidence
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.llm import get_llm_provider

logger = logging.getLogger(__name__)


async def analyze(state: AgentState, settings: Settings) -> AgentState:
    """Diagnose the incident from its evidence.

    The provider returns a ``Diagnosis``: root cause, category, confidence,
    the evidence it rests on and suggested actions.  The diagnosis is stored in
    the state as plain data; ``propose_fix`` decides what, if anything, may be
    done about it.
    """
    logger.info("analyze: incident_id=%s", state.get("incident_id"))

    target = state.get("pod_name", "")
    context = IncidentContext(
        pod_name=target,
        deployment_name=state.get("deployment_name") or target,
        namespace=state.get("namespace", ""),
        evidence=Evidence.model_validate(state.get("evidence") or {}),
    )

    diagnosis = await get_llm_provider(settings).diagnose(context)
    logger.info(
        "analyze: category=%s confidence=%.2f actions=%s",
        diagnosis.category,
        diagnosis.confidence,
        [fix.type for fix in diagnosis.proposed_actions],
    )

    return AgentState(
        analysis=f"{diagnosis.root_cause}\n\n{diagnosis.reasoning}".strip(),
        confidence=diagnosis.confidence,
        diagnosis=diagnosis.model_dump(),
    )
