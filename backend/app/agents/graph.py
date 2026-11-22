"""LangGraph agent graph for Argus Agent.

Graph topology
--------------

    collect_evidence
         │
       analyze
         │
     propose_fix
         │
    ┌────┴─────────────────┐
    │                      │
  apply_fix         await_approval  ← LangGraph interrupt
    │                 │        │
    │             approved   rejected
    │                │          │
    └────────────────┘          │
         │                      │
       summarize ←──────────────┘

``propose_fix`` calls ``route_after_propose`` to decide the edge.
``await_approval`` calls ``route_after_decision`` after the interrupt resumes.
Both terminal paths end at ``summarize``.

Routing rule (single source of truth: ``route_after_propose``)
--------------------------------------------------------------
Auto-approve iff:
  - state["confidence"] >= settings.CONFIDENCE_THRESHOLD
  AND
  - EVERY action in state["proposed_actions"] has risk in AUTO_APPROVE_RISK_LEVELS

A single medium/high-risk action forces human approval.

Checkpointing
-------------
Uses ``langgraph-checkpoint-sqlite``.  ``SqliteSaver.from_conn_string`` is a
context manager that must be entered by the caller.  Use ``open_checkpointer``
to get the saver and pass it to ``build_graph``.

    with open_checkpointer(settings) as checkpointer:
        graph = build_graph(settings, checkpointer)
        graph.invoke(...)

The ``thread_id`` config key must equal ``incident_id`` when invoking.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph

from app.actions.registry import should_auto_approve
from app.agents.nodes.analyze import analyze
from app.agents.nodes.apply_fix import apply_fix
from app.agents.nodes.await_approval import await_approval
from app.agents.nodes.collect_evidence import collect_evidence
from app.agents.nodes.propose_fix import propose_fix
from app.agents.nodes.summarize import summarize
from app.agents.state import AgentState
from app.config import Settings

logger = logging.getLogger(__name__)


# ── Routing functions ─────────────────────────────────────────────────────────


def route_after_propose(state: AgentState, settings: Settings) -> str:
    """Decide the edge out of ``propose_fix``.

    Returns ``"apply_fix"`` only when EVERY proposed action passes the
    ``should_auto_approve`` check.  A single failing action forces
    ``"await_approval"``.

    Args:
        state:    Current agent state after ``propose_fix`` has run.
        settings: Application settings (thresholds and allowed risk levels).

    Returns:
        ``"apply_fix"`` or ``"await_approval"``.
    """
    actions = state.get("proposed_actions", [])
    confidence = state.get("confidence", 0.0)

    if not actions:
        logger.warning(
            "route_after_propose: no proposed_actions in state — "
            "routing to await_approval as a safe default"
        )
        return "await_approval"

    all_auto = all(
        should_auto_approve(action["risk"], confidence, settings)
        for action in actions
    )

    route = "apply_fix" if all_auto else "await_approval"
    logger.info(
        "route_after_propose: confidence=%.2f actions=%s → %s",
        confidence,
        [a["name"] for a in actions],
        route,
    )
    return route


def route_after_decision(state: AgentState) -> str:
    """Decide the edge out of ``await_approval`` after the interrupt resumes.

    Returns:
        ``"apply_fix"`` if decision is ``"approved"``, else ``"summarize"``.
    """
    decision = state.get("decision")
    if decision == "approved":
        logger.info("route_after_decision: approved → apply_fix")
        return "apply_fix"
    logger.info("route_after_decision: decision=%r → summarize", decision)
    return "summarize"


# ── Checkpointer context manager ──────────────────────────────────────────────


@asynccontextmanager
async def open_checkpointer(settings: Settings) -> AsyncIterator[AsyncSqliteSaver]:
    """Open an AsyncSqliteSaver for the given settings and yield it.

    ``AsyncSqliteSaver.from_conn_string`` is an async context manager;
    this wrapper makes it easy to use in both FastAPI lifespan and tests.

    Usage::

        async with open_checkpointer(settings) as cp:
            graph = build_graph(settings, cp)
            await graph.ainvoke(state, config={"configurable": {"thread_id": id}})
    """
    db_path = settings.database_url.removeprefix("sqlite:///")
    async with AsyncSqliteSaver.from_conn_string(db_path) as saver:
        yield saver


# ── Graph factory ─────────────────────────────────────────────────────────────


def build_graph(
    settings: Settings,
    checkpointer: BaseCheckpointSaver,
) -> StateGraph:
    """Construct and compile the Argus agent StateGraph.

    Args:
        settings:     Application settings.
        checkpointer: An already-open AsyncSqliteSaver (from ``open_checkpointer``).  The caller is responsible for
                      keeping the checkpointer alive for the duration of all
                      graph invocations.

    Returns:
        A compiled LangGraph that accepts ``AgentState`` as input.
    """
    builder = StateGraph(AgentState)

    builder.add_node("collect_evidence", collect_evidence)
    builder.add_node("analyze", analyze)
    builder.add_node("propose_fix", propose_fix)
    builder.add_node("await_approval", await_approval)
    builder.add_node("apply_fix", apply_fix)
    builder.add_node("summarize", summarize)

    builder.set_entry_point("collect_evidence")
    builder.add_edge("collect_evidence", "analyze")
    builder.add_edge("analyze", "propose_fix")

    def _route_propose(state: AgentState) -> str:
        return route_after_propose(state, settings)

    builder.add_conditional_edges(
        "propose_fix",
        _route_propose,
        {"apply_fix": "apply_fix", "await_approval": "await_approval"},
    )

    builder.add_conditional_edges(
        "await_approval",
        route_after_decision,
        {"apply_fix": "apply_fix", "summarize": "summarize"},
    )

    builder.add_edge("apply_fix", "summarize")
    builder.add_edge("summarize", END)

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=["await_approval"],
    )
