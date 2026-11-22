"""Tests for app.integrations.llm.

Covers:
- FakeLLM.analyze() returns a non-empty string.
- FakeLLM.analyze() is deterministic (same input → same output).
- FakeLLM.analyze() makes no network call (confirmed by no httpx/openai import side-effects).
- FakeLLM never raises.
- get_llm_provider(settings) returns FakeLLM when llm_provider='fake'.
- get_llm_provider(settings) raises ValueError when llm_provider='openai'
  and OPENAI_API_KEY is not set.
- OpenAIProvider raises ValueError at construction time (not at analyze()) when
  the API key is missing.
- get_llm_provider raises ValueError for an unknown provider name (defensive).
- get_llm_provider(settings) returns OpenAIProvider when a key is configured.
- OpenAIProvider.analyze() sends the prompt and configured model to the chat
  completions API and returns the reply text (API client replaced by a stub).

No test uses a real API key or makes a network call: constructing the OpenAI
client is offline, and the client is swapped for a stub before analyze() runs.
These tests do not touch the database.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.agents.diagnosis import IncidentContext
from app.agents.evidence import Evidence, PodEvidence
from app.config import Settings
from app.integrations.llm import FakeLLM, LLMProvider, OpenAIProvider, get_llm_provider

FAKE_KEY = "test-key-not-a-real-key"


class _StubCompletions:
    """Stands in for `client.chat.completions`; records calls, returns canned text."""

    def __init__(self, content: str | None) -> None:
        self._content = content
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        message = SimpleNamespace(content=self._content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _openai_provider_with_stub(content: str | None) -> tuple[OpenAIProvider, _StubCompletions]:
    settings = Settings(
        llm_provider="openai",
        openai_api_key=FAKE_KEY,  # type: ignore[arg-type]
        openai_model="test-model",
    )
    provider = OpenAIProvider(settings)
    stub = _StubCompletions(content)
    provider._client = SimpleNamespace(chat=SimpleNamespace(completions=stub))  # type: ignore[assignment]
    return provider, stub


class TestFakeLLM:
    @pytest.mark.anyio
    async def test_returns_non_empty_string(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("pod crash-wraith is crash-looping")
        assert isinstance(result, str)
        assert len(result) > 0

    @pytest.mark.anyio
    async def test_is_deterministic(self) -> None:
        llm = FakeLLM()
        r1 = await llm.analyze("some prompt")
        r2 = await llm.analyze("some prompt")
        assert r1 == r2

    @pytest.mark.anyio
    async def test_different_inputs_same_output(self) -> None:
        """FakeLLM ignores the prompt — always returns the canned response."""
        llm = FakeLLM()
        r1 = await llm.analyze("prompt A")
        r2 = await llm.analyze("prompt B")
        assert r1 == r2

    @pytest.mark.anyio
    async def test_response_mentions_the_victim(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("anything")
        assert "crash-wraith" in result

    @pytest.mark.anyio
    async def test_response_mentions_recommended_action(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("anything")
        assert "restart_deployment" in result

    @pytest.mark.anyio
    async def test_response_mentions_confidence(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("anything")
        assert "Confidence" in result

    @pytest.mark.anyio
    async def test_never_raises(self) -> None:
        llm = FakeLLM()
        # Empty prompt, very long prompt — neither should raise.
        await llm.analyze("")
        await llm.analyze("x" * 10_000)

    def test_is_llm_provider_subclass(self) -> None:
        assert issubclass(FakeLLM, LLMProvider)
        assert isinstance(FakeLLM(), LLMProvider)


def _context(evidence: Evidence, deployment: str = "web") -> IncidentContext:
    return IncidentContext(
        pod_name=deployment, deployment_name=deployment, namespace="default", evidence=evidence
    )


def _oom_evidence() -> Evidence:
    return Evidence(
        pod=PodEvidence(
            name="web-1",
            namespace="default",
            phase="CrashLoopBackOff",
            restart_count=4,
            image="web:1.0",
            node="node-1",
            last_termination_reason="OOMKilled",
        ),
        logs="allocating",
    )


class TestFakeLLMDiagnose:
    @pytest.mark.anyio
    async def test_diagnosis_follows_the_evidence(self) -> None:
        """FakeLLM is deterministic, but not blind: each scenario gets its own fix."""
        diagnosis = await FakeLLM().diagnose(_context(_oom_evidence()))

        assert diagnosis.category == "oom"
        assert diagnosis.confidence == 1.0
        assert [fix.type for fix in diagnosis.proposed_actions] == ["set_memory_limit"]
        assert "last termination reason: OOMKilled" in diagnosis.evidence_refs

    @pytest.mark.anyio
    async def test_same_evidence_same_diagnosis(self) -> None:
        llm = FakeLLM()
        first = await llm.diagnose(_context(_oom_evidence()))
        second = await llm.diagnose(_context(_oom_evidence()))
        assert first == second

    @pytest.mark.anyio
    async def test_unknown_evidence_gets_no_fix_and_zero_confidence(self) -> None:
        diagnosis = await FakeLLM().diagnose(_context(Evidence()))
        assert diagnosis.category == "unknown"
        assert diagnosis.confidence == 0.0
        assert diagnosis.proposed_actions == []


class TestGetLLMProvider:
    def test_fake_provider_returned_for_fake(self) -> None:
        s = Settings(llm_provider="fake")
        provider = get_llm_provider(s)
        assert isinstance(provider, FakeLLM)

    def test_openai_provider_raises_without_api_key(self) -> None:
        s = Settings(llm_provider="openai", openai_api_key="")
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            get_llm_provider(s)

    def test_openai_provider_construction_raises_without_key(self) -> None:
        """OpenAIProvider raises at __init__ time, not at analyze() time."""
        s = Settings(llm_provider="openai", openai_api_key="")
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIProvider(s)

    def test_unknown_provider_raises(self) -> None:
        # Bypass the settings validator by patching the field directly.
        s = Settings(llm_provider="fake")  # valid to construct
        object.__setattr__(s, "llm_provider", "anthropic")  # force unknown value
        with pytest.raises(ValueError, match="Unknown llm_provider"):
            get_llm_provider(s)

    def test_openai_provider_returned_when_key_is_set(self) -> None:
        s = Settings(llm_provider="openai", openai_api_key=FAKE_KEY)  # type: ignore[arg-type]
        provider = get_llm_provider(s)
        assert isinstance(provider, OpenAIProvider)

    def test_fake_provider_ignores_a_configured_key(self) -> None:
        """LLM_PROVIDER=fake never builds the OpenAI provider, even with a key set."""
        s = Settings(llm_provider="fake", openai_api_key=FAKE_KEY)  # type: ignore[arg-type]
        assert isinstance(get_llm_provider(s), FakeLLM)


class TestOpenAIProvider:
    def test_is_llm_provider_subclass(self) -> None:
        assert issubclass(OpenAIProvider, LLMProvider)

    @pytest.mark.anyio
    async def test_analyze_returns_reply_text(self) -> None:
        provider, _ = _openai_provider_with_stub("root cause: missing env var")
        assert await provider.analyze("pod logs here") == "root cause: missing env var"

    @pytest.mark.anyio
    async def test_analyze_sends_prompt_and_configured_model(self) -> None:
        provider, stub = _openai_provider_with_stub("ok")
        await provider.analyze("pod ghost-app-xyz is crash-looping")

        assert len(stub.calls) == 1
        call = stub.calls[0]
        assert call["model"] == "test-model"
        roles = [m["role"] for m in call["messages"]]
        assert roles == ["system", "user"]
        assert call["messages"][1]["content"] == "pod ghost-app-xyz is crash-looping"

    @pytest.mark.anyio
    async def test_system_prompt_lists_only_allowlisted_actions(self) -> None:
        provider, stub = _openai_provider_with_stub("ok")
        await provider.analyze("anything")

        system_prompt = stub.calls[0]["messages"][0]["content"]
        for action in (
            "restart_deployment",
            "rollback_deployment",
            "scale_deployment",
            "set_memory_limit",
        ):
            assert action in system_prompt
        assert "delete" not in system_prompt.lower()

    @pytest.mark.anyio
    async def test_analyze_handles_empty_reply(self) -> None:
        provider, _ = _openai_provider_with_stub(None)
        assert await provider.analyze("anything") == ""

    def test_api_key_never_logged_at_construction(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("DEBUG"):
            _openai_provider_with_stub("ok")
        assert FAKE_KEY not in caplog.text

    @pytest.mark.anyio
    async def test_diagnose_combines_patterns_with_the_llm_reply(self) -> None:
        """Free-text provider: category and actions from the rules, reasoning and
        confidence from the model's reply."""
        provider, stub = _openai_provider_with_stub("It runs out of memory. Confidence: 0.7")
        diagnosis = await provider.diagnose(_context(_oom_evidence()))

        assert diagnosis.category == "oom"
        assert [fix.type for fix in diagnosis.proposed_actions] == ["set_memory_limit"]
        assert diagnosis.reasoning == "It runs out of memory. Confidence: 0.7"
        assert diagnosis.confidence == pytest.approx(0.7)
        # The evidence was sent to the model.
        assert "last termination=OOMKilled" in stub.calls[0]["messages"][1]["content"]

    @pytest.mark.anyio
    async def test_reply_without_confidence_forces_approval(self) -> None:
        provider, _ = _openai_provider_with_stub("Probably memory.")
        diagnosis = await provider.diagnose(_context(_oom_evidence()))
        assert diagnosis.confidence == 0.0

    @pytest.mark.anyio
    async def test_empty_reply_keeps_the_rule_based_reasoning(self) -> None:
        provider, _ = _openai_provider_with_stub(None)
        diagnosis = await provider.diagnose(_context(_oom_evidence()))
        assert "OOMKilled" in diagnosis.reasoning
        assert diagnosis.confidence == 0.0
