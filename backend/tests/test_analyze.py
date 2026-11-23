"""Tests for the analyze node and the reliability rules of Phase 3 (P3-T05).

Covers:
- The analyze node: the rules' hint, the provider, the guardrails, and the
  record of every LLM call.
- Fallback: when the LLM gives no usable answer, the rules stand in, marked
  ``fallback``, and the diagnosis says why.  The incident does not fail.
- Retry and budget: one retry for a timeout, a connection error, a 429 or a
  5xx; none for anything else; never more than MAX_LLM_CALLS_PER_INCIDENT
  calls.  Each call is recorded with its model, prompt version, attempt,
  duration, tokens and outcome, and nothing else.
- Through the application: ``llm_called`` events in the timeline, and a
  fallback fix that waits for a human although it is low risk and certain.
- Property 5: a fallback is never routed to apply_fix, for any threshold.
- Property 7: for any sequence of answers and any budget, the calls never
  exceed the budget and the run ends with a diagnosis.

The real OpenAI SDK runs on a mock transport (httpx2, the library it is built
on).  Nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.registry import ACTIONS, ApprovalRequiredError, may_auto_apply
from app.agents.graph import route_after_propose
from app.agents.nodes.analyze import analyze
from app.agents.nodes.apply_fix import apply_fix
from app.agents.nodes.collect_evidence import collect_evidence
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.integrations import llm as llm_module
from app.integrations.clients import build_clients
from app.integrations.llm import FakeLLM, LLMProvider, OpenAIProvider

FAKE_KEY = "test-key-not-a-real-key"
EVENT_FIELDS = {
    "model",
    "prompt_version",
    "attempt",
    "duration_ms",
    "input_tokens",
    "output_tokens",
    "outcome",
}

# What a good model answers for frozen-specter.
RESTART_ANSWER: dict[str, Any] = {
    "root_cause": "frozen-specter is running but no longer answers.",
    "category": "not_responding",
    "confidence": 0.95,
    "reasoning": "Running, not ready, no restarts, the readiness probe fails.",
    "evidence_refs": ["pod status: Running, not ready (0 restarts)"],
    "proposed_actions": [
        {
            "type": "restart_deployment",
            "reason": "A fresh process answers again.",
            "container": None,
            "memory_limit": None,
            "replicas": None,
            "revision": None,
        }
    ],
    "escalate": False,
    "escalation_reason": "",
}

OUTCOMES = [
    "ok",
    "invalid",
    "refusal",
    "401",
    "403",
    "400",
    "429",
    "500",
    "503",
    "timeout",
    "connect",
]


def _completion(content: str | None, refusal: str | None = None) -> dict[str, Any]:
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 0,
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content, "refusal": refusal},
            }
        ],
        "usage": {"prompt_tokens": 900, "completion_tokens": 120, "total_tokens": 1020},
    }


def _scripted(outcomes: list[str]) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[str]]:
    """A transport that answers each request with the next outcome (the last repeats)."""
    seen: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        outcome = outcomes[min(len(seen), len(outcomes) - 1)]
        seen.append(outcome)
        if outcome == "timeout":
            raise httpx2.ReadTimeout("timed out")
        if outcome == "connect":
            raise httpx2.ConnectError("connection refused")
        if outcome.isdigit():
            leaky = {"error": {"message": f"Incorrect API key provided: {FAKE_KEY[:8]}..."}}
            return httpx2.Response(int(outcome), json=leaky)
        if outcome == "invalid":
            return httpx2.Response(200, json=_completion("this is not json"))
        if outcome == "refusal":
            return httpx2.Response(200, json=_completion(None, refusal="I can't help."))
        return httpx2.Response(200, json=_completion(json.dumps(RESTART_ANSWER)))

    return handler, seen


def _provider(outcomes: list[str], max_calls: int = 2) -> tuple[OpenAIProvider, list[str]]:
    handler, seen = _scripted(outcomes)
    settings = Settings(
        llm_provider="openai",
        openai_api_key=FAKE_KEY,  # type: ignore[arg-type]
        openai_model="test-model",
        max_llm_calls_per_incident=max_calls,
    )
    provider = OpenAIProvider(
        settings, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    )
    provider.retry_delay_seconds = 0.0
    return provider, seen


async def _analyze(llm: LLMProvider, target: str = "frozen-specter") -> AgentState:
    """collect_evidence, then analyze, on the built-in data."""
    settings = Settings()
    clients = dataclasses.replace(build_clients(settings), llm=llm)
    state = AgentState(incident_id="inc-1", pod_name=target, namespace="default")
    state.update(await collect_evidence(state, settings, clients))
    return await analyze(state, settings, clients)


# ── The analyze node ──────────────────────────────────────────────────────────


class TestAnalyze:
    @pytest.mark.anyio
    async def test_the_rules_diagnose_with_fake_llm_and_no_call_is_made(self) -> None:
        result = await _analyze(FakeLLM())
        assert result["diagnosis"]["source"] == "rules"
        assert result["llm_calls"] == []

    @pytest.mark.anyio
    async def test_an_answer_from_the_llm(self) -> None:
        provider, seen = _provider(["ok"])
        result = await _analyze(provider)

        diagnosis = result["diagnosis"]
        assert diagnosis["source"] == "llm"
        assert (diagnosis["model"], diagnosis["prompt_version"]) == ("test-model", "diagnosis.v4")
        assert [fix["type"] for fix in diagnosis["proposed_actions"]] == ["restart_deployment"]
        (call,) = result["llm_calls"]
        assert set(call) == EVENT_FIELDS
        assert (call["attempt"], call["outcome"]) == (1, "ok")
        assert (call["input_tokens"], call["output_tokens"]) == (900, 120)
        assert call["duration_ms"] >= 0
        assert seen == ["ok"]

    @pytest.mark.anyio
    async def test_no_usable_answer_means_the_rules_stand_in(self) -> None:
        provider, _ = _provider(["401"])
        result = await _analyze(provider)

        diagnosis = result["diagnosis"]
        assert diagnosis["source"] == "fallback"
        assert diagnosis["model"] is None
        assert diagnosis["reasoning"].startswith(
            "The LLM gave no usable answer (auth, HTTP 401), so the built-in rules diagnosed "
            "this incident; any fix they propose waits for a human."
        )
        assert [fix["type"] for fix in diagnosis["proposed_actions"]] == ["restart_deployment"]
        assert [call["outcome"] for call in result["llm_calls"]] == ["auth"]

    @pytest.mark.anyio
    async def test_a_fallback_for_crash_wraith_still_escalates(self) -> None:
        provider, _ = _provider(["timeout"])
        result = await _analyze(provider, target="crash-wraith")

        diagnosis = result["diagnosis"]
        assert diagnosis["source"] == "fallback"
        assert diagnosis["proposed_actions"] == []
        assert diagnosis["escalate"] is True
        assert [call["outcome"] for call in result["llm_calls"]] == ["timeout", "timeout"]


# ── Retry and budget ──────────────────────────────────────────────────────────


class TestRetry:
    @pytest.mark.anyio
    @pytest.mark.parametrize("first", ["500", "503", "429", "timeout", "connect"])
    async def test_a_failure_that_may_pass_is_retried_once(self, first: str) -> None:
        provider, seen = _provider([first, "ok"])
        result = await _analyze(provider)

        assert seen == [first, "ok"]
        assert result["diagnosis"]["source"] == "llm"
        calls = result["llm_calls"]
        assert [call["attempt"] for call in calls] == [1, 2]
        assert calls[1]["outcome"] == "ok"
        assert (calls[0]["input_tokens"], calls[0]["output_tokens"]) == (None, None)

    @pytest.mark.anyio
    @pytest.mark.parametrize("first", ["401", "403", "400", "invalid", "refusal"])
    async def test_a_failure_that_would_repeat_is_not_retried(self, first: str) -> None:
        provider, seen = _provider([first, "ok"])
        result = await _analyze(provider)

        assert seen == [first]
        assert result["diagnosis"]["source"] == "fallback"

    @pytest.mark.anyio
    async def test_at_most_one_retry_whatever_the_budget(self) -> None:
        provider, seen = _provider(["500"], max_calls=5)
        result = await _analyze(provider)
        assert seen == ["500", "500"]
        assert result["diagnosis"]["source"] == "fallback"

    @pytest.mark.anyio
    async def test_a_budget_of_one_means_no_retry(self) -> None:
        provider, seen = _provider(["500", "ok"], max_calls=1)
        result = await _analyze(provider)
        assert seen == ["500"]
        assert result["diagnosis"]["source"] == "fallback"

    @pytest.mark.anyio
    async def test_the_retry_waits_first(self, monkeypatch: pytest.MonkeyPatch) -> None:
        waits: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            waits.append(seconds)

        monkeypatch.setattr(llm_module.asyncio, "sleep", fake_sleep)
        provider, _ = _provider(["429", "ok"])
        provider.retry_delay_seconds = 1.0
        await _analyze(provider)
        assert waits == [1.0]


# ── Through the application ───────────────────────────────────────────────────


def _summon(client: TestClient, scenario: str = "not_responding") -> dict[str, Any]:
    created = client.post("/api/v1/incidents", json={"scenario": scenario}).json()
    incident: dict[str, Any] = client.get(f"/api/v1/incidents/{created['id']}").json()
    return incident


def _timeline(client: TestClient, incident_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = client.get(f"/api/v1/incidents/{incident_id}/events").json()
    return events


class TestThroughTheApplication:
    def test_a_good_answer_restarts_frozen_specter_by_itself(
        self, client: TestClient, use_llm: Callable[[LLMProvider], None]
    ) -> None:
        provider, _ = _provider(["ok"])
        use_llm(provider)
        incident = _summon(client)

        assert incident["status"] == "resolved"
        assert incident["diagnosis"]["source"] == "llm"
        types = [event["type"] for event in _timeline(client, incident["id"])]
        assert types.index("llm_called") < types.index("analysis_complete")

    def test_a_fallback_fix_waits_for_a_human(
        self, client: TestClient, use_llm: Callable[[LLMProvider], None]
    ) -> None:
        """Low risk and certain, so the rules alone would restart it.  As a
        fallback it waits for approval (R5.5)."""
        provider, _ = _provider(["401"])
        use_llm(provider)
        incident = _summon(client)

        assert incident["status"] == "awaiting_approval"
        assert (incident["proposedAction"], incident["risk"]) == ("restart_deployment", "low")
        assert incident["confidence"] == 1.0
        assert incident["diagnosis"]["source"] == "fallback"

        decided = client.post(
            f"/api/v1/incidents/{incident['id']}/decision",
            json={"approved": True, "approver": "Ada"},
        )
        assert decided.status_code == 200
        done = client.get(f"/api/v1/incidents/{incident['id']}").json()
        assert done["status"] == "resolved"
        assert "The LLM gave no usable answer (auth, HTTP 401)" in done["report"]

    def test_every_call_is_in_the_timeline_and_no_text_is(
        self, client: TestClient, use_llm: Callable[[LLMProvider], None]
    ) -> None:
        provider, _ = _provider(["500", "ok"])
        use_llm(provider)
        incident = _summon(client)

        events = _timeline(client, incident["id"])
        calls = [event["payload"] for event in events if event["type"] == "llm_called"]
        assert [(call["attempt"], call["outcome"]) for call in calls] == [
            (1, "server_error"),
            (2, "ok"),
        ]
        assert all(set(call) == EVENT_FIELDS for call in calls)
        everything = json.dumps(events)
        assert "Incorrect API key" not in everything
        assert FAKE_KEY not in everything
        assert "Readiness probe" not in json.dumps(calls)


# ── Property 5: a fallback is never applied by itself ─────────────────────────

_names = st.sampled_from(sorted(ACTIONS))


@h_settings(max_examples=300, deadline=None)
@given(
    names=st.lists(_names, min_size=1, max_size=4),
    confidence=st.floats(min_value=0.0, max_value=1.0),
    threshold=st.floats(min_value=0.0, max_value=1.0),
)
def test_property_5_a_fallback_is_never_applied_by_itself(
    names: list[str], confidence: float, threshold: float
) -> None:
    settings = Settings(confidence_threshold=threshold)
    actions = [
        ProposedAction(
            name=name,
            risk=ACTIONS[name].risk,
            params={"deployment_name": "web", "namespace": "default"},
        )
        for name in names
    ]
    state = AgentState(
        proposed_actions=actions,
        confidence=confidence,
        diagnosis={"root_cause": "x", "source": "fallback"},
        namespace="default",
    )

    assert route_after_propose(state, settings) != "apply_fix"
    assert may_auto_apply(actions, confidence, settings, "fallback") is False
    with pytest.raises(ApprovalRequiredError):
        asyncio.run(apply_fix(state, settings))


def test_the_same_fix_from_the_llm_is_applied_by_itself() -> None:
    """The counterpart: only the source differs."""
    settings = Settings(confidence_threshold=0.0)
    action = ProposedAction(
        name="restart_deployment",
        risk="low",
        params={"deployment_name": "web", "namespace": "default"},
    )
    state = AgentState(proposed_actions=[action], confidence=1.0, diagnosis={"source": "llm"})
    assert route_after_propose(state, settings) == "apply_fix"


# ── Property 7: the call budget holds ─────────────────────────────────────────


@h_settings(max_examples=150, deadline=None)
@given(
    outcomes=st.lists(st.sampled_from(OUTCOMES), min_size=1, max_size=6),
    budget=st.integers(min_value=1, max_value=5),
)
def test_property_7_the_call_budget_holds(outcomes: list[str], budget: int) -> None:
    provider, seen = _provider(outcomes, max_calls=budget)
    result = asyncio.run(_analyze(provider))

    assert len(seen) <= min(budget, 2)
    assert len(result["llm_calls"]) == len(seen)
    assert [call["attempt"] for call in result["llm_calls"]] == list(range(1, len(seen) + 1))
    # The run always ends with a diagnosis, from the LLM or from the rules.
    diagnosis = result["diagnosis"]
    assert diagnosis["source"] in {"llm", "fallback"}
    assert (diagnosis["source"] == "llm") == (result["llm_calls"][-1]["outcome"] == "ok")
