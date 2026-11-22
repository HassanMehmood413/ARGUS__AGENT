"""LLM provider interface and implementations.

Defines:
    LLMProvider   — abstract base class all implementations must satisfy.
    FakeLLM       — deterministic stub, no network call, safe for tests.
    OpenAIProvider — calls OpenAI chat completions; only instantiated when
                     LLM_PROVIDER=openai and OPENAI_API_KEY is set.

Usage:
    from app.integrations.llm import get_llm_provider

    llm = get_llm_provider(settings)
    diagnosis = await llm.diagnose(context)   # structured; what the agent uses
    text = await llm.analyze("pod crash-wraith is crash-looping")   # free text
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod

from app.agents.diagnosis import Diagnosis, IncidentContext, parse_confidence, render_prompt
from app.agents.patterns import diagnose_from_patterns
from app.config import Settings

logger = logging.getLogger(__name__)

# Canned response returned by FakeLLM.analyze — deterministic so tests can assert on it.
_FAKE_ANALYSIS = (
    "FAKE ANALYSIS: pod crash-wraith is in CrashLoopBackOff. "
    "The container exits immediately with code 1. "
    "Likely cause: application misconfiguration or missing dependency. "
    "Recommended action: restart_deployment to clear transient state. "
    "Confidence: 1.0"
)


class LLMProvider(ABC):
    """Abstract interface every LLM backend must implement."""

    @abstractmethod
    async def analyze(self, prompt: str) -> str:
        """Analyse the given prompt and return a free-text diagnosis.

        Args:
            prompt: Kubernetes context assembled by the agent (logs, events,
                    pod description, etc.).

        Returns:
            A free-text string containing the root-cause analysis and
            recommendation.  Format is provider-dependent; callers must not
            parse it structurally.
        """

    async def diagnose(self, context: IncidentContext) -> Diagnosis:
        """Return a structured Diagnosis for the incident in *context*.

        Default for providers that only produce free text: the category, the
        cited evidence and the proposed actions come from the rule-based
        patterns; the provider contributes its reasoning and its confidence.
        A reply without a usable ``Confidence:`` marker counts as 0.0, which
        forces human approval.  Providers with structured output override this.
        """
        text = await self.analyze(render_prompt(context))
        base = diagnose_from_patterns(context)
        return base.model_copy(
            update={"reasoning": text or base.reasoning, "confidence": parse_confidence(text)}
        )


class FakeLLM(LLMProvider):
    """Deterministic stub — no network call, safe for tests and offline demos.

    ``analyze`` returns a fixed string.  ``diagnose`` returns the rule-based
    diagnosis for the evidence it is given, so each fake scenario (crash loop,
    OOM, bad release) leads to its own root cause and fix.
    """

    async def analyze(self, prompt: str) -> str:  # noqa: ARG002
        logger.debug("FakeLLM.analyze called (returning canned response)")
        return _FAKE_ANALYSIS

    async def diagnose(self, context: IncidentContext) -> Diagnosis:
        logger.debug("FakeLLM.diagnose called for deployment=%s", context.deployment_name)
        return diagnose_from_patterns(context)


class OpenAIProvider(LLMProvider):
    """Calls the OpenAI chat completions API.

    Only instantiated when LLM_PROVIDER=openai.  Raises ValueError at
    construction time if OPENAI_API_KEY is not set, so misconfiguration
    fails fast at startup rather than at the first analysis call.
    """

    def __init__(self, settings: Settings) -> None:
        api_key = settings.openai_api_key.get_secret_value()
        if not api_key:
            raise ValueError(
                "OPENAI_API_KEY must be set when LLM_PROVIDER=openai. "
                "Set it in the environment or .env file."
            )
        # Import lazily so the openai package is only loaded when actually used.
        import openai  # noqa: PLC0415

        # The key is handed to the client and never logged or stored elsewhere.
        self._client = openai.AsyncOpenAI(api_key=api_key)
        self._model = settings.openai_model
        logger.info("OpenAIProvider initialised with model=%s", self._model)

    async def analyze(self, prompt: str) -> str:
        logger.debug("OpenAIProvider.analyze called, model=%s", self._model)
        response = await self._client.chat.completions.create(
            model=self._model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an expert Kubernetes SRE. "
                        "Analyse the provided pod evidence and return a concise "
                        "root-cause analysis followed by a recommended remediation "
                        "action from this allowlist: restart_deployment, "
                        "rollback_deployment, scale_deployment, set_memory_limit. "
                        "End your response with 'Confidence: <0.0-1.0>'."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        )
        content = response.choices[0].message.content or ""
        logger.debug("OpenAIProvider received response length=%d", len(content))
        return content


def get_llm_provider(settings: Settings) -> LLMProvider:
    """Factory: return the LLMProvider implementation specified by settings.

    Args:
        settings: Application settings.  Reads ``llm_provider`` field.

    Returns:
        A ready-to-use LLMProvider instance.

    Raises:
        ValueError: If llm_provider=openai but OPENAI_API_KEY is not set.
        ValueError: If llm_provider is an unrecognised value (defensive; the
                    settings validator should catch this first).
    """
    provider = settings.llm_provider.lower()
    if provider == "fake":
        logger.info("Using FakeLLM provider")
        return FakeLLM()
    if provider == "openai":
        logger.info("Using OpenAIProvider")
        return OpenAIProvider(settings)
    raise ValueError(
        f"Unknown llm_provider '{provider}'. Supported values: 'fake', 'openai'."
    )
