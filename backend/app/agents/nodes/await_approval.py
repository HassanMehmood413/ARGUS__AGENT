"""await_approval node — human-in-the-loop interrupt point.

LangGraph pauses execution *before* this node via
``interrupt_before=["await_approval"]`` in graph.py, and the paused state is
checkpointed.  The graph continues only when the ``/decision`` endpoint
resumes it (see ``app.api.agent.resume_agent``):

    1. ``graph.aupdate_state(config, {"decision": ..., "decision_reason": ...})``
    2. ``graph.astream(None, config)``  — ``None`` means "continue from the
       checkpoint".  Passing a state dict instead would restart the whole
       investigation from ``collect_evidence``.

So this node body runs only after a human has decided.
"""

from __future__ import annotations

import logging

from app.agents.state import AgentState

logger = logging.getLogger(__name__)


async def await_approval(state: AgentState) -> AgentState:
    """Log the recorded decision and hand over to ``route_after_decision``.

    The node changes nothing in the state.  The edge out of it is chosen by
    ``route_after_decision`` in graph.py, which reads ``state["decision"]``.
    """
    logger.info(
        "await_approval: incident_id=%s decision=%s",
        state.get("incident_id"),
        state.get("decision"),
    )
    return AgentState()
