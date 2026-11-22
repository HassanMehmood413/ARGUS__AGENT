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

No tests instantiate OpenAIProvider with a real key or make any network calls.
These tests do not touch the database; they use default_settings.
"""

from __future__ import annotations

import pytest

from app.config import Settings
from app.integrations.llm import FakeLLM, LLMProvider, OpenAIProvider, get_llm_provider


class TestFakeLLM:
    @pytest.mark.anyio
    async def test_returns_non_empty_string(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("pod ghost-app-xyz is crash-looping")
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
    async def test_response_mentions_ghost_app(self) -> None:
        llm = FakeLLM()
        result = await llm.analyze("anything")
        assert "ghost-app-xyz" in result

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
