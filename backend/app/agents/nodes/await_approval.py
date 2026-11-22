"""await_approval node — human-in-the-loop interrupt point.

LangGraph pauses execution here via ``interrupt_before=["await_approval"]``
in graph.py.  The node body itself only logs and sets the incident status;
it does not block.  The graph is resumed by the ``/decision`` endpoint,
which injects ``decision`` and ``decision_reason`` into the state before
calling ``graph.invoke`` again.
"""

from __future__ import annotations

import logging

from app.agents.state import AgentState

logger = logging.getLogger(__name__)


async def await_approval(state: AgentState) -> AgentState:
    """Mark the incident as awaiting approval.

    Because LangGraph interrupts *before* this node when
    ``interrupt_before=["await_approval"]`` is set, this body runs only
    after the graph is resumed by the /decision endpoint.  On first pass
    the graph pauses before entering here; the node body executes on the
    second invocation (resume).

    The node itself is a no-op stub — it returns the state unchanged.
    The routing decision after this node is made by ``route_after_decision``
    in graph.py, which reads ``state["decision"]``.
    """
    logger.info(
        "await_approval: incident_id=%s decision=%s",
        state.get("incident_id"),
        state.get("decision"),
    )
    return AgentState()  # type: ignore[return-value]
