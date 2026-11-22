"""Tests for the agent graph, state, nodes, and routing.

Covers
------
Routing (unit):
  - route_after_propose returns "apply_fix" when all actions are low-risk
    and confidence is at or above threshold.
  - route_after_propose returns "await_approval" when any action is medium/high
    risk, unknown, or mislabelled as low; when confidence is below threshold;
    and when proposed_actions is empty.
  - route_after_decision returns "apply_fix" only on "approved".

Hypothesis property test (calls the REAL routing function from graph.py):
  - For ANY list of proposed actions where at least one has risk "medium" or
    "high", route_after_propose always returns "await_approval".

Nodes (unit):
  - parse_confidence, propose_fix, apply_fix (approval re-check), summarize.

Full graph integration:
  - Low-risk auto-approve path: every node visited in order, report written,
    final status "resolved", the fix targets the right Deployment.
  - Human-approval path: the graph REALLY pauses before await_approval (a
    medium-risk action is proposed), nothing is applied while paused, and
    resuming with a decision leads to "resolved" or "rejected".
  - Checkpoint survival: a paused run is resumed by a brand-new graph and
    checkpointer, simulating a server restart.
  - Failure paths: unwatched namespace, DRY_RUN=false, low confidence.

All graph tests use a temporary SQLite database (via tmp_settings fixture).
No real LLM or Kubernetes calls are made.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

from app.actions.registry import ACTIONS, ApprovalRequiredError
from app.agents.graph import (
    build_graph,
    open_checkpointer,
    route_after_decision,
    route_after_propose,
)
from app.agents.nodes.analyze import parse_confidence
from app.agents.nodes.apply_fix import apply_fix
from app.agents.nodes.propose_fix import propose_fix
from app.agents.nodes.summarize import summarize
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.integrations.kubernetes import NamespaceNotWatchedError
from app.integrations.llm import LLMProvider

Graph = CompiledStateGraph[Any, Any, Any, Any]

# ── Helpers ───────────────────────────────────────────────────────────────────


def _action(name: str, risk: str, ns: str = "default") -> ProposedAction:
    return ProposedAction(name=name, risk=risk, params={"deployment_name": "app", "namespace": ns})


def _low_action(name: str = "restart_deployment") -> ProposedAction:
    return _action(name, "low")


def _medium_action(name: str = "rollback_deployment") -> ProposedAction:
    return _action(name, "medium")


def _high_action(name: str = "set_memory_limit") -> ProposedAction:
    return _action(name, "high")


def _default_settings(**kwargs: Any) -> Settings:
    base: dict[str, Any] = {
        "dry_run": True,
        "watched_namespaces": ["default"],
        "confidence_threshold": 0.8,
        "auto_approve_risk_levels": ["low"],
    }
    base.update(kwargs)
    return Settings(**base)


def _initial_state(incident_id: str, **kwargs: Any) -> AgentState:
    base: dict[str, Any] = {
        "incident_id": incident_id,
        "pod_name": "ghost-app-xyz",
        "namespace": "default",
    }
    base.update(kwargs)
    return AgentState(**base)  # type: ignore[typeddict-item]


def _config(incident_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": incident_id}}


async def _run(graph: Graph, graph_input: AgentState | None, config: RunnableConfig) -> list[str]:
    """Drive the graph and return the real nodes that ran, in order."""
    visited: list[str] = []
    async for chunk in graph.astream(graph_input, config=config, stream_mode="updates"):
        visited.extend(name for name in chunk if not name.startswith("__"))
    return visited


# ── Routing unit tests ────────────────────────────────────────────────────────


class TestRouteAfterPropose:
    def test_all_low_risk_high_confidence_routes_to_apply_fix(self) -> None:
        s = _default_settings()
        state = AgentState(
            proposed_actions=[_low_action(), _low_action("scale_deployment")],
            confidence=1.0,
        )
        assert route_after_propose(state, s) == "apply_fix"

    def test_confidence_at_threshold_routes_to_apply_fix(self) -> None:
        s = _default_settings(confidence_threshold=0.8)
        state = AgentState(proposed_actions=[_low_action()], confidence=0.8)
        assert route_after_propose(state, s) == "apply_fix"

    def test_confidence_just_below_threshold_routes_to_approval(self) -> None:
        s = _default_settings(confidence_threshold=0.8)
        state = AgentState(proposed_actions=[_low_action()], confidence=0.799)
        assert route_after_propose(state, s) == "await_approval"

    def test_single_medium_action_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_medium_action()], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_single_high_action_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_high_action()], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_mixed_low_and_medium_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_low_action(), _medium_action()], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_mixed_low_and_high_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_low_action(), _high_action()], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_empty_proposed_actions_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_missing_confidence_routes_to_approval(self) -> None:
        s = _default_settings()
        # No confidence key — state.get("confidence", 0.0) → 0.0 < 0.8
        state = AgentState(proposed_actions=[_low_action()])
        assert route_after_propose(state, s) == "await_approval"

    def test_medium_action_mislabelled_low_routes_to_approval(self) -> None:
        """Risk comes from the registry: a wrong label cannot skip the human."""
        s = _default_settings()
        state = AgentState(
            proposed_actions=[_action("rollback_deployment", "low")], confidence=1.0
        )
        assert route_after_propose(state, s) == "await_approval"

    def test_unknown_action_routes_to_approval(self) -> None:
        s = _default_settings()
        state = AgentState(proposed_actions=[_action("delete_namespace", "low")], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"

    def test_auto_approve_disabled_routes_everything_to_approval(self) -> None:
        s = _default_settings(auto_approve_risk_levels=[])
        state = AgentState(proposed_actions=[_low_action()], confidence=1.0)
        assert route_after_propose(state, s) == "await_approval"


class TestRouteAfterDecision:
    def test_approved_routes_to_apply_fix(self) -> None:
        assert route_after_decision(AgentState(decision="approved")) == "apply_fix"

    def test_rejected_routes_to_summarize(self) -> None:
        assert route_after_decision(AgentState(decision="rejected")) == "summarize"

    def test_none_decision_routes_to_summarize(self) -> None:
        assert route_after_decision(AgentState()) == "summarize"

    def test_unexpected_value_routes_to_summarize(self) -> None:
        assert route_after_decision(AgentState(decision="maybe")) == "summarize"


# ── Hypothesis: any medium/high risk forces approval ─────────────────────────


_risk_choices = st.sampled_from(["low", "medium", "high"])
_action_name = st.sampled_from(sorted(ACTIONS))


@h_settings(max_examples=300)
@given(
    action_specs=st.lists(st.tuples(_action_name, _risk_choices), min_size=1, max_size=6),
    confidence=st.floats(min_value=0.0, max_value=1.0, allow_nan=False),
)
def test_any_medium_or_high_risk_forces_human_approval(
    action_specs: list[tuple[str, str]], confidence: float
) -> None:
    """Property: for ANY list of actions where at least one has risk 'medium' or
    'high' — declared on the proposal or defined by the registry —
    route_after_propose (the REAL graph routing function) always returns
    'await_approval', regardless of confidence."""
    has_risky = any(
        risk in {"medium", "high"} or ACTIONS[name].risk != "low" for name, risk in action_specs
    )
    if not has_risky:
        return  # only test the property we care about

    s = _default_settings()
    actions = [_action(name, risk) for name, risk in action_specs]
    state = AgentState(proposed_actions=actions, confidence=confidence)

    result = route_after_propose(state, s)
    assert result == "await_approval", (
        f"Expected 'await_approval' for actions {action_specs!r} but got {result!r}"
    )


# ── Node unit tests ───────────────────────────────────────────────────────────


class TestParseConfidence:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Root cause found. Confidence: 0.85", 0.85),
            ("confidence: 1.0", 1.0),
            ("Confidence: 0", 0.0),
            ("Confidence: .5", 0.5),
            ("Confidence: 0.2 at first. Later: Confidence: 0.9", 0.9),
        ],
    )
    def test_reads_the_last_valid_score(self, text: str, expected: float) -> None:
        assert parse_confidence(text) == pytest.approx(expected)

    @pytest.mark.parametrize(
        "text",
        ["", "no score here", "Confidence: high", "Confidence: 95", "Confidence: 1.5"],
    )
    def test_missing_or_out_of_range_is_zero(self, text: str) -> None:
        """0.0 always forces human approval; a bad score is never rounded up."""
        assert parse_confidence(text) == 0.0


class TestProposeFix:
    @pytest.mark.anyio
    async def test_proposes_restart_with_registry_risk(self) -> None:
        state = AgentState(
            pod_name="ghost-app-xyz", namespace="default", deployment_name="ghost-app"
        )
        result = await propose_fix(state)
        (action,) = result["proposed_actions"]
        assert action["name"] == "restart_deployment"
        assert action["risk"] == ACTIONS["restart_deployment"].risk
        assert action["params"] == {"deployment_name": "ghost-app", "namespace": "default"}

    @pytest.mark.anyio
    async def test_falls_back_to_pod_name_rule_without_deployment_name(self) -> None:
        state = AgentState(pod_name="web-7d9f8b6c5d-x2k4q", namespace="default")
        result = await propose_fix(state)
        assert result["proposed_actions"][0]["params"]["deployment_name"] == "web"


class TestApplyFix:
    @pytest.mark.anyio
    async def test_low_risk_high_confidence_runs_without_decision(self) -> None:
        state = AgentState(proposed_actions=[_low_action()], confidence=1.0)
        result = await apply_fix(state, _default_settings())
        assert result["final_status"] == "resolved"
        assert result["action_results"] == [
            {"status": "dry_run", "message": "would restart_deployment app in default"}
        ]

    @pytest.mark.anyio
    async def test_medium_risk_without_approval_is_refused(self) -> None:
        """Defence in depth: the node re-checks approval, independent of routing."""
        state = AgentState(proposed_actions=[_medium_action()], confidence=1.0)
        with pytest.raises(ApprovalRequiredError, match="rollback_deployment"):
            await apply_fix(state, _default_settings())

    @pytest.mark.anyio
    async def test_rejected_decision_is_refused(self) -> None:
        state = AgentState(
            proposed_actions=[_medium_action()], confidence=1.0, decision="rejected"
        )
        with pytest.raises(ApprovalRequiredError):
            await apply_fix(state, _default_settings())

    @pytest.mark.anyio
    async def test_low_risk_low_confidence_without_approval_is_refused(self) -> None:
        state = AgentState(proposed_actions=[_low_action()], confidence=0.1)
        with pytest.raises(ApprovalRequiredError):
            await apply_fix(state, _default_settings())

    @pytest.mark.anyio
    async def test_medium_risk_runs_after_human_approval(self) -> None:
        state = AgentState(
            proposed_actions=[_medium_action()], confidence=1.0, decision="approved"
        )
        result = await apply_fix(state, _default_settings())
        assert result["final_status"] == "resolved"
        assert result["action_results"][0]["status"] == "dry_run"

    @pytest.mark.anyio
    async def test_approval_does_not_bypass_the_namespace_guard(self) -> None:
        state = AgentState(
            proposed_actions=[_action("rollback_deployment", "medium", ns="kube-system")],
            confidence=1.0,
            decision="approved",
        )
        with pytest.raises(NamespaceNotWatchedError):
            await apply_fix(state, _default_settings())


class TestSummarize:
    @pytest.mark.anyio
    async def test_resolved_after_fix(self) -> None:
        state = AgentState(
            incident_id="inc-1",
            final_status="resolved",
            action_results=[{"status": "dry_run", "message": "would restart_deployment app"}],
        )
        result = await summarize(state)
        assert result["final_status"] == "resolved"
        assert "would restart_deployment app" in result["report"]
        assert "Auto-approved" in result["report"]

    @pytest.mark.anyio
    async def test_rejected_by_human(self) -> None:
        state = AgentState(incident_id="inc-1", decision="rejected", decision_reason="too risky")
        result = await summarize(state)
        assert result["final_status"] == "rejected"
        assert "Human decision: rejected" in result["report"]
        assert "too risky" in result["report"]
        assert "No actions were applied." in result["report"]

    @pytest.mark.anyio
    async def test_never_resolved_when_no_fix_ran(self) -> None:
        """No fix and no rejection must not be reported as a resolved incident."""
        result = await summarize(AgentState(incident_id="inc-1"))
        assert result["final_status"] == "failed"
        assert "Auto-approved" not in result["report"]


# ── Full graph integration tests ──────────────────────────────────────────────


class TestLowRiskPath:
    @pytest.mark.anyio
    async def test_runs_every_node_in_order_and_resolves(self, tmp_settings: Settings) -> None:
        """Low-risk + high-confidence path resolves without human intervention."""
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            visited = await _run(graph, _initial_state(incident_id), config)
            snapshot = await graph.aget_state(config)

        assert visited == [
            "collect_evidence",
            "analyze",
            "propose_fix",
            "apply_fix",
            "summarize",
        ]
        assert snapshot.next == ()
        final = snapshot.values
        assert final["final_status"] == "resolved"
        assert incident_id in final["report"]
        assert "decision" not in final or final["decision"] is None

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "target",
        ["ghost-app-xyz", "ghost-app", "ghost-app-7d9f8b6c5d-x2k4q"],
        ids=["fake-pod", "deployment-label", "real-pod-name"],
    )
    async def test_fix_targets_the_owning_deployment(
        self, tmp_settings: Settings, target: str
    ) -> None:
        incident_id = str(uuid.uuid4())
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            final = await graph.ainvoke(
                _initial_state(incident_id, pod_name=target), config=_config(incident_id)
            )

        assert final["deployment_name"] == "ghost-app"
        assert final["action_results"] == [
            {"status": "dry_run", "message": "would restart_deployment ghost-app in default"}
        ]

    @pytest.mark.anyio
    async def test_evidence_comes_from_the_kubernetes_client(self, tmp_settings: Settings) -> None:
        incident_id = str(uuid.uuid4())
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            final = await graph.ainvoke(_initial_state(incident_id), config=_config(incident_id))

        assert "GHOST_SECRET" in final["logs"]
        assert {event["reason"] for event in final["events"]} == {"BackOff", "Pulled"}
        assert final["confidence"] == 1.0


class TestApprovalPath:
    """A medium-risk fix: the graph must stop and wait for a human."""

    @pytest.mark.anyio
    async def test_pauses_before_await_approval_and_applies_nothing(
        self, tmp_settings: Settings, medium_risk_proposal: None
    ) -> None:
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            visited = await _run(graph, _initial_state(incident_id), config)
            snapshot = await graph.aget_state(config)

        assert visited == ["collect_evidence", "analyze", "propose_fix"]
        assert snapshot.next == ("await_approval",)
        assert "action_results" not in snapshot.values
        assert "report" not in snapshot.values
        assert "final_status" not in snapshot.values
        assert snapshot.values.get("decision") is None

    @pytest.mark.anyio
    async def test_approve_applies_fix_and_resolves(
        self, tmp_settings: Settings, medium_risk_proposal: None
    ) -> None:
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            await _run(graph, _initial_state(incident_id), config)

            await graph.aupdate_state(
                config, {"decision": "approved", "decision_reason": "Looks safe to me."}
            )
            visited = await _run(graph, None, config)
            snapshot = await graph.aget_state(config)

        assert visited == ["await_approval", "apply_fix", "summarize"]
        assert snapshot.next == ()
        final = snapshot.values
        assert final["final_status"] == "resolved"
        assert final["action_results"] == [
            {"status": "dry_run", "message": "would rollback_deployment ghost-app in default"}
        ]
        assert "Human decision: approved" in final["report"]
        assert "Looks safe to me." in final["report"]

    @pytest.mark.anyio
    async def test_reject_skips_apply_fix_and_ends_rejected(
        self, tmp_settings: Settings, medium_risk_proposal: None
    ) -> None:
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            await _run(graph, _initial_state(incident_id), config)

            await graph.aupdate_state(
                config, {"decision": "rejected", "decision_reason": "Too risky right now."}
            )
            visited = await _run(graph, None, config)
            snapshot = await graph.aget_state(config)

        assert visited == ["await_approval", "summarize"]
        final = snapshot.values
        assert final["final_status"] == "rejected"
        assert "action_results" not in final
        assert "Too risky right now." in final["report"]
        assert "No actions were applied." in final["report"]

    @pytest.mark.anyio
    async def test_paused_run_survives_a_restart(
        self, tmp_settings: Settings, medium_risk_proposal: None
    ) -> None:
        """A paused run is resumed by a new graph and a new checkpointer."""
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)

        # --- First server "run": investigate and pause ---
        async with open_checkpointer(tmp_settings) as cp:
            graph_v1 = build_graph(tmp_settings, cp)
            await _run(graph_v1, _initial_state(incident_id), config)

        # --- Simulate restart: everything rebuilt from the SQLite file ---
        async with open_checkpointer(tmp_settings) as cp2:
            graph_v2 = build_graph(tmp_settings, cp2)
            restored = await graph_v2.aget_state(config)
            assert restored.next == ("await_approval",)
            assert restored.values["proposed_actions"][0]["name"] == "rollback_deployment"

            await graph_v2.aupdate_state(config, {"decision": "approved"})
            visited = await _run(graph_v2, None, config)
            final = (await graph_v2.aget_state(config)).values

        # Evidence was not collected again: the run continued, it did not restart.
        assert visited == ["await_approval", "apply_fix", "summarize"]
        assert final["final_status"] == "resolved"
        assert final["report"]

    @pytest.mark.anyio
    async def test_low_confidence_pauses_even_for_a_low_risk_fix(
        self, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _UnsureLLM(LLMProvider):
            async def analyze(self, prompt: str) -> str:
                return "Could be a config problem. Confidence: 0.4"

        monkeypatch.setattr(
            "app.agents.nodes.analyze.get_llm_provider", lambda settings: _UnsureLLM()
        )
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            visited = await _run(graph, _initial_state(incident_id), config)
            snapshot = await graph.aget_state(config)

        assert "apply_fix" not in visited
        assert snapshot.next == ("await_approval",)
        assert snapshot.values["confidence"] == pytest.approx(0.4)


class TestFailurePaths:
    @pytest.mark.anyio
    async def test_unwatched_namespace_is_refused_before_any_evidence_is_read(
        self, tmp_settings: Settings
    ) -> None:
        incident_id = str(uuid.uuid4())
        async with open_checkpointer(tmp_settings) as cp:
            graph = build_graph(tmp_settings, cp)
            with pytest.raises(NamespaceNotWatchedError, match="kube-system"):
                await graph.ainvoke(
                    _initial_state(incident_id, namespace="kube-system"),
                    config=_config(incident_id),
                )

    @pytest.mark.anyio
    async def test_dry_run_off_fails_instead_of_faking_a_fix(self, tmp_settings: Settings) -> None:
        """Until Phase 4 a live run must fail, never report 'resolved'."""
        live = tmp_settings.model_copy(update={"dry_run": False})
        incident_id = str(uuid.uuid4())
        config = _config(incident_id)
        async with open_checkpointer(live) as cp:
            graph = build_graph(live, cp)
            with pytest.raises(NotImplementedError, match="real writes arrive in Phase 4"):
                await graph.ainvoke(_initial_state(incident_id), config=config)
            snapshot = await graph.aget_state(config)

        assert snapshot.values.get("final_status") is None
        assert snapshot.values.get("report") is None

    @pytest.mark.anyio
    async def test_nodes_use_the_settings_given_to_build_graph(
        self, tmp_settings: Settings
    ) -> None:
        """The graph must not re-read the environment: one Settings per run."""
        staging_only = tmp_settings.model_copy(update={"watched_namespaces": ["staging"]})
        incident_id = str(uuid.uuid4())
        async with open_checkpointer(staging_only) as cp:
            graph = build_graph(staging_only, cp)
            final = await graph.ainvoke(
                _initial_state(incident_id, namespace="staging"), config=_config(incident_id)
            )

        assert final["final_status"] == "resolved"
        assert final["action_results"][0]["message"].endswith("in staging")
