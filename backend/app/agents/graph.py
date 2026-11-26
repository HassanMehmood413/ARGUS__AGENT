"""LangGraph agent graph for Argus Agent.

Graph topology
--------------

    collect_evidence
         │
       analyze
         │
     propose_fix ──── nothing proposed ────────────┐
         │                                         │
    ┌────┴─────────────────┐                       │
    │                      │                       │
  apply_fix         await_approval  ← LangGraph interrupt
    │                 │        │                   │
    │             approved   rejected              │
    │                │          │                  │
    └────────────────┘          │                  │
         │                      │                  │
       verify                   │                  │
         │                      │                  │
       summarize ←──────────────┴──────────────────┘

``propose_fix`` calls ``route_after_propose`` to decide the edge.
``await_approval`` calls ``route_after_decision`` after the interrupt resumes.
``verify`` watches the app after an applied fix (it returns at once when
nothing was applied).  Every path ends at ``summarize``.

Routing rule (single source of truth: ``app.actions.registry.may_auto_apply``)
----------------------------------------------------------------------------
Auto-approve iff:
  - the Deployment was not fixed within FIX_COOLDOWN_MINUTES (``held_back``)
  AND
  - the diagnosis is not a fallback (the LLM failed; the rules stood in)
  AND
  - state["confidence"] >= settings.CONFIDENCE_THRESHOLD
  AND
  - EVERY action in state["proposed_actions"] is allowlisted and its risk —
    taken from the ACTIONS registry, not from the proposal — is "low" and in
    AUTO_APPROVE_RISK_LEVELS.

A single medium/high-risk or unknown action forces human approval.
When nothing is proposed the run goes straight to ``summarize``, which ends
it ``escalated`` (a human has to look) unless the workload is healthy.

Pausing and resuming
--------------------
The graph is compiled with ``interrupt_before=["await_approval"]``.  When
routing picks ``await_approval`` the run stops and the state is checkpointed.
To continue after a human decision::

    await graph.aupdate_state(config, {"decision": "approved", "decision_reason": "..."})
    async for chunk in graph.astream(None, config, stream_mode="updates"):
        ...

The input MUST be ``None``.  Passing a state dict starts a brand-new run from
``collect_evidence`` and the graph pauses again without applying anything.

Checkpointing
-------------
Uses ``langgraph-checkpoint-sqlite``.  ``open_checkpointer`` is an async
context manager; keep it open for as long as the compiled graph is used::

    async with open_checkpointer(settings) as checkpointer:
        graph = build_graph(settings, checkpointer)
        await graph.ainvoke(initial_state, config)

The ``thread_id`` config key must equal ``incident_id`` when invoking.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from sqlalchemy import make_url

from app.actions.registry import may_auto_apply
from app.agents.nodes.analyze import analyze
from app.agents.nodes.apply_fix import apply_fix
from app.agents.nodes.await_approval import await_approval
from app.agents.nodes.collect_evidence import collect_evidence
from app.agents.nodes.propose_fix import propose_fix
from app.agents.nodes.summarize import summarize
from app.agents.nodes.verify import verify
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, build_clients

logger = logging.getLogger(__name__)

APPROVAL_NODE = "await_approval"
"""Node the graph pauses before when a human decision is required."""


# ── Routing functions ─────────────────────────────────────────────────────────


def route_after_propose(state: AgentState, settings: Settings) -> str:
    """Decide the edge out of ``propose_fix``.

    - No proposed action → ``"summarize"``.  There is nothing to apply and
      nothing for a human to approve, so the run ends without a fix.
    - ``may_auto_apply`` accepts EVERY proposed action → ``"apply_fix"``.
    - Anything else → ``"await_approval"``.

    Args:
        state:    Current agent state after ``propose_fix`` has run.
        settings: Application settings (thresholds and allowed risk levels).

    Returns:
        ``"summarize"``, ``"apply_fix"`` or ``"await_approval"``.
    """
    actions = state.get("proposed_actions", [])
    confidence = state.get("confidence", 0.0)

    if not actions:
        logger.info("route_after_propose: no fix proposed -> summarize")
        return "summarize"

    source = (state.get("diagnosis") or {}).get("source")
    held_back = bool(state.get("held_back"))
    auto = may_auto_apply(actions, confidence, settings, source, held_back)
    route = "apply_fix" if auto else APPROVAL_NODE
    logger.info(
        # Log text is kept ASCII: a Windows console cannot encode an arrow.
        "route_after_propose: confidence=%.2f actions=%s -> %s",
        confidence,
        [a.get("name") for a in actions],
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
        logger.info("route_after_decision: approved -> apply_fix")
        return "apply_fix"
    logger.info("route_after_decision: decision=%r -> summarize", decision)
    return "summarize"


# ── Checkpointer context manager ──────────────────────────────────────────────


@asynccontextmanager
async def open_checkpointer(
    settings: Settings,
) -> AsyncIterator[AsyncSqliteSaver | AsyncPostgresSaver]:
    """Open the LangGraph saver on the same database as the incident records."""
    url = make_url(settings.database_url)
    if url.drivername in {"postgres", "postgresql", "postgresql+psycopg"}:
        dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
        async with await AsyncConnection.connect(
            dsn, autocommit=True, prepare_threshold=None, row_factory=dict_row, connect_timeout=10
        ) as connection:
            yield AsyncPostgresSaver(connection)
        return
    db_path = settings.database_url.removeprefix("sqlite:///")
    async with AsyncSqliteSaver.from_conn_string(db_path) as saver:
        yield saver


async def prepare_postgres_checkpointer(settings: Settings) -> None:
    if make_url(settings.database_url).get_backend_name() in {"postgres", "postgresql"}:
        async with open_checkpointer(settings) as saver:
            if isinstance(saver, AsyncPostgresSaver):
                await saver.setup()


# ── Graph factory ─────────────────────────────────────────────────────────────


def build_graph(
    settings: Settings,
    checkpointer: BaseCheckpointSaver[str],
    clients: Clients | None = None,
) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Construct and compile the Argus agent StateGraph.

    Every node that needs configuration receives *settings* from here, and
    every node that touches the cluster receives *clients*, so one run uses one
    consistent Settings object and one set of clients for routing, evidence
    collection, analysis and fix execution.

    Args:
        settings:     Application settings.
        checkpointer: An already-open AsyncSqliteSaver (from
                      ``open_checkpointer``).  The caller is responsible for
                      keeping it alive for the duration of all graph
                      invocations.
        clients:      The application's Kubernetes, metrics and LLM clients.
                      Built from *settings* when omitted.

    Returns:
        A compiled LangGraph that accepts ``AgentState`` as input.
    """
    resolved_clients = clients or build_clients(settings)
    builder = StateGraph(AgentState)

    builder.add_node(
        "collect_evidence",
        partial(collect_evidence, settings=settings, clients=resolved_clients),
    )
    builder.add_node("analyze", partial(analyze, settings=settings, clients=resolved_clients))
    builder.add_node("propose_fix", partial(propose_fix, settings=settings))
    builder.add_node(APPROVAL_NODE, await_approval)
    builder.add_node("apply_fix", partial(apply_fix, settings=settings, clients=resolved_clients))
    builder.add_node("verify", partial(verify, settings=settings, clients=resolved_clients))
    builder.add_node("summarize", summarize)

    builder.set_entry_point("collect_evidence")
    builder.add_edge("collect_evidence", "analyze")
    builder.add_edge("analyze", "propose_fix")

    def _route_propose(state: AgentState) -> str:
        return route_after_propose(state, settings)

    builder.add_conditional_edges(
        "propose_fix",
        _route_propose,
        {"apply_fix": "apply_fix", APPROVAL_NODE: APPROVAL_NODE, "summarize": "summarize"},
    )

    builder.add_conditional_edges(
        APPROVAL_NODE,
        route_after_decision,
        {"apply_fix": "apply_fix", "summarize": "summarize"},
    )

    builder.add_edge("apply_fix", "verify")
    builder.add_edge("verify", "summarize")
    builder.add_edge("summarize", END)

    return builder.compile(
        checkpointer=checkpointer,
        interrupt_before=[APPROVAL_NODE],
    )
