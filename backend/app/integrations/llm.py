"""LLM provider interface and implementations.

Defines:
    LLMProvider   — abstract base class all implementations must satisfy.
    FakeLLM       — deterministic stub, no network call, safe for tests.
    OpenAIProvider — calls the chat completions API of OpenAI or of an
                     OpenAI-compatible endpoint such as OpenRouter
                     (OPENAI_BASE_URL); only instantiated when
                     LLM_PROVIDER=openai and OPENAI_API_KEY is set.

The API key is sent to the configured endpoint and to no other; a key and an
endpoint that do not belong together are refused before any request is made
(``check_key_matches_endpoint``).

Usage:
    from app.integrations.llm import get_llm_provider

    llm = get_llm_provider(settings)
    diagnosis = await llm.diagnose(context)   # structured; what the agent uses
    text = await llm.analyze("pod crash-wraith is crash-looping")   # free text
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from urllib.parse import urlsplit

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


OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
"""Where the key goes when OPENAI_BASE_URL is empty."""

_OPENROUTER_HOST = "openrouter.ai"
_OPENROUTER_KEY_PREFIX = "sk-or-"


def _endpoint_host(base_url: str) -> str:
    return (urlsplit(base_url).hostname or "").lower()


def _is_openrouter(host: str) -> bool:
    return host == _OPENROUTER_HOST or host.endswith("." + _OPENROUTER_HOST)


def check_key_matches_endpoint(api_key: str, base_url: str) -> None:
    """Refuse a key and an endpoint that do not belong together.

    An API key must only ever be sent to the provider that issued it.  The one
    mistake this catches is easy to make: an OpenRouter key stored as
    ``OPENAI_API_KEY`` while ``OPENAI_BASE_URL`` is empty would be sent to
    OpenAI's servers.  OpenRouter keys are recognisable by their prefix, so a
    key of that form is accepted only for OpenRouter's endpoint, and
    OpenRouter's endpoint only with a key of that form.

    Raises ValueError.  The message names the two settings and never contains
    any part of the key.
    """
    endpoint_is_openrouter = _is_openrouter(_endpoint_host(base_url))
    key_is_openrouter = api_key.startswith(_OPENROUTER_KEY_PREFIX)
    if key_is_openrouter and not endpoint_is_openrouter:
        raise ValueError(
            "OPENAI_API_KEY holds an OpenRouter key, but OPENAI_BASE_URL does not point "
            "at OpenRouter. Refusing to continue: the key would be sent to another "
            "provider. Set OPENAI_BASE_URL=https://openrouter.ai/api/v1."
        )
    if endpoint_is_openrouter and not key_is_openrouter:
        raise ValueError(
            "OPENAI_BASE_URL points at OpenRouter, but OPENAI_API_KEY is not an "
            "OpenRouter key. Refusing to continue: the key would be sent to another "
            "provider. Use an OpenRouter key, or clear OPENAI_BASE_URL."
        )


def validate_llm_settings(settings: Settings) -> None:
    """Check the LLM settings without creating a client or opening a connection.

    Called once at startup, so that a missing key, or a key that does not
    belong to the configured endpoint, stops the application before it serves
    a request instead of failing the first incident.  Does nothing for
    ``LLM_PROVIDER=fake``.

    Raises ValueError.
    """
    if settings.llm_provider.lower() != "openai":
        return
    api_key = settings.openai_api_key.get_secret_value()
    if not api_key:
        raise ValueError(
            "OPENAI_API_KEY must be set when LLM_PROVIDER=openai. "
            "Set it in the environment or .env file."
        )
    check_key_matches_endpoint(api_key, settings.openai_base_url or OPENAI_DEFAULT_BASE_URL)


class OpenAIProvider(LLMProvider):
    """Calls the chat completions API of OpenAI or of an OpenAI-compatible endpoint.

    Only instantiated when LLM_PROVIDER=openai.  The endpoint is
    ``OPENAI_BASE_URL``; empty means OpenAI's own API.  With
    ``https://openrouter.ai/api/v1`` the same code talks to OpenRouter.

    Raises ValueError at construction time if OPENAI_API_KEY is not set or does
    not belong to the endpoint, so misconfiguration never reaches the network.
    """

    def __init__(self, settings: Settings) -> None:
        validate_llm_settings(settings)
        api_key = settings.openai_api_key.get_secret_value()
        # Always passed explicitly.  Left out, the SDK would take the address
        # from the OPENAI_BASE_URL environment variable on its own, and a stray
        # variable could redirect the key.
        base_url = settings.openai_base_url or OPENAI_DEFAULT_BASE_URL

        # Import lazily so the openai package is only loaded when actually used.
        import openai  # noqa: PLC0415

        # The key is handed to the client and never logged or stored elsewhere.
        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)
        self._model = settings.openai_model
        # Only the host: a URL can carry credentials.
        logger.info(
            "OpenAIProvider initialised with model=%s endpoint=%s",
            self._model,
            _endpoint_host(base_url),
        )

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
