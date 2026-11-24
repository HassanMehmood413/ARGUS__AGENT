"""analyze node — the rules give a hint, the LLM diagnoses, the guardrails decide."""

from __future__ import annotations

import asyncio
import logging

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.evidence import Evidence
from app.agents.guardrails import apply_guardrails
from app.agents.patterns import alert_already_over, diagnose_from_patterns
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, build_clients
from app.integrations.llm import FakeLLM, LLMCall, LLMUnavailableError
from app.integrations.llm_budget import budget_reached

logger = logging.getLogger(__name__)


def fallback(hint: Diagnosis, failure: LLMUnavailableError) -> Diagnosis:
    """The rules' diagnosis, standing in for an LLM that gave no usable answer.

    Marked ``fallback``: whatever it proposes waits for a human
    (``may_auto_apply``), and the diagnosis says why.
    """
    status = f", HTTP {failure.status}" if failure.status is not None else ""
    why = (
        "Today's LLM budget (LLM_DAILY_TOKEN_BUDGET) is used up"
        if failure.kind == "daily_limit"
        else f"The LLM gave no usable answer ({failure.kind}{status})"
    )
    return hint.model_copy(
        update={
            "source": "fallback",
            "model": None,
            "prompt_version": None,
            "reasoning": (
                f"{why}, so the built-in rules diagnosed this incident; any fix they "
                f"propose waits for a human. {hint.reasoning}"
            ).strip(),
        }
    )


async def analyze(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Diagnose the incident from its evidence.

    0. An alert whose cause is already gone (``alert_already_over``) is
       healthy, and the model is not asked.
    1. The pattern rules give a hint (no network).
    2. The application's LLM provider (``clients.llm``) diagnoses the incident,
       with the hint as a head start it may overrule.  ``FakeLLM`` returns the
       hint itself.  When the LLM gives no usable answer, the hint stands in
       as a ``fallback``: the incident never fails because the LLM did.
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

    calls: list[LLMCall] = []
    over = alert_already_over(context)
    if over is not None:
        # Nothing is wrong now: the model is not asked (and cannot invent a fix).
        logger.info(
            "analyze: incident_id=%s the alert is already over: %s",
            state.get("incident_id"),
            over.root_cause,
        )
        proposed = over
    else:
        llm = (clients or build_clients(settings)).llm
        hint = diagnose_from_patterns(context, settings)
        # The rules cost nothing; a model is asked only while today's budget lasts.
        over_budget = not isinstance(llm, FakeLLM) and await asyncio.to_thread(
            budget_reached, settings
        )
        try:
            if over_budget:
                raise LLMUnavailableError("daily_limit")
            proposed = await llm.diagnose(context, hint, calls)
        except LLMUnavailableError as failure:
            logger.warning(
                "analyze: incident_id=%s LLM unavailable (%s); the rules stand in",
                state.get("incident_id"),
                failure.kind,
            )
            proposed = fallback(hint, failure)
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
        llm_calls=[call.as_event() for call in calls],
    )
