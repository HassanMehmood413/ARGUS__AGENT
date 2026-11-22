"""analyze node — calls the LLM to produce a root-cause analysis."""

from __future__ import annotations

import logging
import re

from app.agents.state import AgentState
from app.config import get_settings
from app.integrations.llm import get_llm_provider

logger = logging.getLogger(__name__)

# FakeLLM always ends with "Confidence: 1.0"; real LLMs should follow the same
# format.  If the string is absent we default to 0.0 (safe: forces approval).
_CONFIDENCE_RE = re.compile(r"Confidence:\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)


async def analyze(state: AgentState) -> AgentState:
    """Call the LLM provider and extract confidence from the response."""
    logger.info("analyze: incident_id=%s", state.get("incident_id"))

    settings = get_settings()
    llm = get_llm_provider(settings)

    prompt = (
        f"Pod: {state.get('pod_name')} in namespace {state.get('namespace')}\n\n"
        f"Logs:\n{state.get('logs', '')}\n\n"
        f"Events:\n{state.get('events', [])}\n\n"
        "Analyse the root cause and recommend a fix."
    )

    analysis = await llm.analyze(prompt)
    logger.debug("analyze: response length=%d", len(analysis))

    # Extract confidence from the last "Confidence: X.X" line.
    match = _CONFIDENCE_RE.search(analysis)
    confidence = float(match.group(1)) if match else 0.0
    confidence = max(0.0, min(1.0, confidence))

    return AgentState(analysis=analysis, confidence=confidence)  # type: ignore[return-value]
