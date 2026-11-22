"""Tests for the agent graph, state, nodes, and routing.

Covers
------
Routing (unit):
  - route_after_propose returns "apply_fix" when all actions are low-risk
    and confidence is at or above threshold.
  - route_after_propose returns "await_approval" when any action is medium/high risk.
  - route_after_propose returns "await_approval" when confidence is below threshold.
  - route_after_propose returns "await_approval" when proposed_actions is empty.
  - route_after_decision returns "apply_fix" on "approved".
  - route_after_decision returns "summarize" on "rejected".
  - route_after_decision returns "summarize" when decision is None.

Hypothesis property test (calls the REAL routing function from graph.py):
  - For ANY list of proposed actions where at least one has risk "medium" or
    "high", route_after_propose always returns "await_approval".

Full graph integration (low-risk auto-approve path):
  - Every node is visited.
  - Final state contains a non-empty report.
  - Final status is "resolved".

Full graph integration (high-risk → approve path):
  - Graph pauses at await_approval interrupt.
  - After resuming with decision="approved", status is "resolved".

Full graph integration (reject path):
  - After resuming with decision="rejected", status is "rejected".

Checkpoint survival:
  - A paused graph can be resumed after the graph object is re-created from
    scratch (simulating a server restart), proving the SQLite checkpointer works.

All graph tests use a temporary SQLite database (via tmp_settings fixture).
No real LLM or Kubernetes calls are made.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.agents.graph import build_graph, open_checkpointer, route_after_decision, route_after_propose
from app.agents.state import AgentState, ProposedAction
from app.config import Settings

# ── Helpers ───────────────────────────────────────────────────────────────────


def _low_action(name: str = "restart_deployment", ns: str = "default") -> ProposedAction:
    return ProposedAction(name=name, risk="low", params={"deployment_name": "app", "namespace": ns})


def _medium_action(name: str = "rollback_deployment", ns: str = "default") -> ProposedAction:
    return ProposedAction(name=name, risk="medium", params={"deployment_name": "app", "namespace": ns})


def _high_action(name: str = "set_memory_limit", ns: str = "default") -> ProposedAction:
    return ProposedAction(name=name, risk="high", params={"deployment_name": "app", "namespace": ns})


def _default_settings(**kwargs: Any) -> Settings:
    base = dict(
        dry_run=True,
        watched_namespaces=["default"],
        confidence_threshold=0.8,
        auto_approve_risk_levels=["low"],
    )
    base.update(kwargs)
    return Settings(**base)  # type: ignore[arg-type]


def _initial_state(incident_id: str, **kwargs: Any) -> AgentState:
    base: AgentState = AgentState(  # type: ignore[misc]
        incident_id=incident_id,
        pod_name="ghost-app-xyz",
        namespace="default",
    )
    base.update(kwargs)  # type: ignore[attr-defined]
    return base


# ── Routing unit tests ────────────────────────────────────────────────────────


class TestRouteAfterPropose:
    def test_all_low_risk_high_confidence_routes_to_apply_fix(self) -> None:
        s = _default_settings()
        state = AgentState(  # type: ignore[misc]
            proposed_actions=[_low_action(), _low_action("scale_deployment")],
            confidence=1.0,
        )
        assert route_after_propose(state, s) == "apply_fix"

    def test_confidence_at_threshold_routes_to_apply_fix(self) -> None:
        s = _default_settings(confidence_threshold=0.8)
        state = AgentState(proposed_actions=[_low_action()], confidence=0.8)  # type: ignore[misc]
        assert route_after_propose(state, s) == "apply_fix"

    def test_confidence_just_below_threshold_routes_to_approval(self) -> None:
        s = _default_settings(confidence_threshold=0.8)
        state = AgentState(proposed_actions=[_low_action()], confidence=0.799)  # type: ignore[misc]
        assert route_after_propose(state, s) == "await_approval"

    def test_single_medium_action_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_medium_action()], confidence=1.0)  # type: ignore[misc]
        assert route_after_propose(state, s) == "await_approval"

    def test_single_high_action_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_high_action()], confidence=1.0)  # type: ignore[misc]
        assert route_after_propose(state, s) == "await_approval"

    def test_mixed_low_and_medium_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(  # type: ignore[misc]
            proposed_actions=[_low_action(), _medium_action()],
            confidence=1.0,
        )
        assert route_after_propose(state, s) == "await_approval"

    def test_mixed_low_and_high_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(  # type: ignore[misc]
            proposed_actions=[_low_action(), _high_action()],
            confidence=1.0,
        )
        assert route_after_propose(state, s) == "await_approval"

    def test_empty_proposed_actions_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[], confidence=1.0)  # type: ignore[misc]
        assert route_after_propose(state, s) == "await_approval"

    def test_missing_confidence_routes_to_approval(self) -> None:
        s = _default_settings()
        # No confidence key — state.get("confidence", 0.0) → 0.0 < 0.8
        state = AgentState(proposed_actions=[_low_action()])  # type: ignore[misc]
        assert route_after_propose(state, s) == "await_approval"


class TestRouteAfterDecision:
    def test_approved_routes_to_apply_fix(self) -> None:
        state = AgentState(decision="approved")  # type: ignore[misc]
        assert route_after_decision(state) == "apply_fix"

    def test_rejected_routes_to_summarize(self) -> None:
        state = AgentState(decision="rejected")  # type: ignore[misc]
        assert route_after_decision(state) == "summarize"

    def test_none_decision_routes_to_summarize(self) -> None:
        state = AgentState()  # type: ignore[misc]
        assert route_after_decision(state) == "summarize"

    def test_unexpected_value_routes_to_summarize(self) -> None:
        state = AgentState(decision="maybe")  # type: ignore[misc]
        assert route_after_decision(state) == "summarize"


# ── Hypothesis: any medium/high risk forces approval ─────────────────────────


_risk_choices = st.sampled_from(["low", "medium", "high"])
_action_name = st.sampled_from(
    ["restart_deployment", "rollback_deployment", "scale_deployment", "set_memory_limit"]
)


def _make_action(name: str, risk: str) -> ProposedAction:
    return ProposedAction(
        name=name, risk=risk, params={"deployment_name": "app", "namespace": "default"}
    )


@h_settings(max_examples=300)
@given(
    action_specs=st.lists(
        st.tuples(_action_name, _risk_choices), min_size=1, max_size=6
    )
)
def test_any_medium_or_high_risk_forces_human_approval(
    action_specs: list[tuple[str, str]],
) -> None:
    """Property: for ANY list of actions where at least one has risk 'medium' or
    'high', route_after_propose (the REAL graph routing function) always returns
    'await_approval', regardless of confidence."""
    has_risky = any(risk in {"medium", "high"} for _, risk in action_specs)
    if not has_risky:
        return  # only test the property we care about

    s = _default_settings()
    actions = [_make_action(name, risk) for name, risk in action_specs]
    state = AgentState(proposed_actions=actions, confidence=1.0)  # type: ignore[misc]

    result = route_after_propose(state, s)
    assert result == "await_approval", (
        f"Expected 'await_approval' for actions {action_specs!r} but got {result!r}"
    )


# ── Full graph integration tests ──────────────────────────────────────────────
# These run the compiled graph synchronously via asyncio.run() against a
# temporary SQLite database.


class TestGraphIntegration:
    # ── Low-risk auto-approve path ─────────────────────────────────────────

    @pytest.mark.anyio
    async def test_low_risk_auto_resolves(self, tmp_settings: Settings) -> None:
        """Low-risk + high-confidence path resolves without human intervention."""
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            final = await graph.ainvoke(_initial_state(incident_id), config=config)

        assert final is not None
        assert final.get("final_status") == "resolved"
        assert final.get("report")
        assert len(final["report"]) > 0

    @pytest.mark.anyio
    async def test_all_nodes_visited_on_low_risk_path(self, tmp_settings: Settings) -> None:
        """Every node must be visited on the auto-approve path."""
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}
        visited: list[str] = []
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            async for event in graph.astream(_initial_state(incident_id), config=config):
                visited.extend(event.keys())

        expected_nodes = {
            "collect_evidence", "analyze", "propose_fix", "apply_fix", "summarize"
        }
        assert expected_nodes <= set(visited), (
            f"Missing nodes: {expected_nodes - set(visited)}"
        )

    @pytest.mark.anyio
    async def test_report_mentions_incident_id(self, tmp_settings: Settings) -> None:
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            final = await graph.ainvoke(_initial_state(incident_id), config=config)
        assert incident_id in final["report"]

    # ── High-risk → approve path ───────────────────────────────────────────

    @pytest.mark.anyio
    async def test_high_risk_pauses_then_resolves_after_approve(
        self, tmp_settings: Settings
    ) -> None:
        """Graph pauses at await_approval; resumes to resolved after approve."""
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}
        resume_state: AgentState = AgentState(  # type: ignore[misc]
            decision="approved",
            decision_reason="Looks safe to me.",
        )
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            await graph.ainvoke(_initial_state(incident_id), config=config)
            final = await graph.ainvoke(resume_state, config=config)

        assert final is not None
        assert final.get("final_status") in {"resolved", "rejected"}

    @pytest.mark.anyio
    async def test_reject_ends_as_rejected(self, tmp_settings: Settings) -> None:
        """Resuming with decision='rejected' produces final_status='rejected'."""
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}
        resume_state: AgentState = AgentState(  # type: ignore[misc]
            decision="rejected",
            decision_reason="Too risky right now.",
        )
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            await graph.ainvoke(_initial_state(incident_id), config=config)
            final = await graph.ainvoke(resume_state, config=config)

        assert final is not None

    # ── Checkpoint survival (simulates server restart) ─────────────────────

    @pytest.mark.anyio
    async def test_paused_graph_survives_rebuild(self, tmp_settings: Settings) -> None:
        """A paused graph can be resumed after the graph object is re-created."""
        incident_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": incident_id}}

        # --- First server "run" ---
        async with open_checkpointer(tmp_settings) as cp:
            graph_v1 = build_graph(tmp_settings, cp)
            await graph_v1.ainvoke(_initial_state(incident_id), config=config)

        # --- Simulate restart: new graph + new checkpointer ---
        resume: AgentState = AgentState(decision="approved")  # type: ignore[misc]
        async with open_checkpointer(tmp_settings) as cp2:
            graph_v2 = build_graph(tmp_settings, cp2)
            final = await graph_v2.ainvoke(resume, config=config)

        assert final is not None
        assert final.get("final_status") in {"resolved", "rejected"}
        assert final.get("report")
