"""analyze node — calls the LLM to produce a root-cause analysis."""

from __future__ import annotations

import logging
import re

from app.agents.state import AgentState
from app.config import Settings
from app.integrations.llm import get_llm_provider

logger = logging.getLogger(__name__)

# FakeLLM always ends with "Confidence: 1.0"; real LLMs are prompted to follow
# the same format.
_CONFIDENCE_RE = re.compile(r"Confidence:\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)


def parse_confidence(analysis: str) -> float:
    """Extract the confidence score from the last ``Confidence: X`` in *analysis*.

    Returns 0.0 — which always forces human approval — when the marker is
    missing or the value is outside [0, 1].  An out-of-range value such as
    ``Confidence: 95`` is treated as unusable rather than rounded up to 1.0.
    """
    matches = _CONFIDENCE_RE.findall(analysis)
    if not matches:
        return 0.0
    value = float(matches[-1])
    return value if 0.0 <= value <= 1.0 else 0.0


async def analyze(state: AgentState, settings: Settings) -> AgentState:
    """Call the LLM provider and extract confidence from the response."""
    logger.info("analyze: incident_id=%s", state.get("incident_id"))

    llm = get_llm_provider(settings)

    prompt = (
        f"Pod: {state.get('pod_name')} in namespace {state.get('namespace')}\n\n"
        f"Logs:\n{state.get('logs', '')}\n\n"
        f"Events:\n{state.get('events', [])}\n\n"
        "Analyse the root cause and recommend a fix."
    )

    analysis = await llm.analyze(prompt)
    logger.debug("analyze: response length=%d", len(analysis))

    return AgentState(analysis=analysis, confidence=parse_confidence(analysis))
