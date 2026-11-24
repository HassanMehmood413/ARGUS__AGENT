"""LLM providers: they turn the evidence of one incident into a Diagnosis.

Defines:
    LLMProvider          the interface: ``diagnose(context, hint)`` returns a
                         Diagnosis or raises ``LLMUnavailableError``.
    FakeLLM              returns the hint of the pattern rules.  No network, no
                         key; the default (``LLM_PROVIDER=fake``).
    OpenAIProvider       asks OpenAI's API, or an OpenAI-compatible endpoint such
                         as OpenRouter (``OPENAI_BASE_URL``), for a diagnosis in a
                         fixed structure (``LLMDiagnosis``).
    LLMUnavailableError  a call that gave no usable answer, as a kind and an HTTP
                         status.  The provider's own error text is never kept: it
                         can quote part of the API key.

The provider is built once at startup (``app.integrations.clients``) and handed
to every run.  The API key is sent to the configured endpoint and to no other;
a key and an endpoint that do not belong together are refused before any
request is made (``check_key_matches_endpoint``).

Usage:
    llm = get_llm_provider(settings)
    diagnosis = await llm.diagnose(context, hint)
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from app.agents.diagnosis import Diagnosis, IncidentContext, LLMDiagnosis, from_llm
from app.agents.prompt import RenderedPrompt, new_marker, render_prompt
from app.config import Settings

if TYPE_CHECKING:
    # The HTTP library the OpenAI SDK is built on (a dependency of the SDK).
    import httpx2

logger = logging.getLogger(__name__)

LLM_FAILURE_KINDS = frozenset(
    {
        "timeout",
        "connection",
        "rate_limit",
        "server_error",
        "auth",
        "invalid_request",
        "refusal",
        "truncated",
        "invalid_output",
        "budget",
        "daily_limit",
    }
)


RETRYABLE_KINDS = frozenset({"timeout", "connection", "rate_limit", "server_error"})
"""Failures that may pass by themselves.  Everything else would fail the same
way again (a bad key, a refused or invalid answer), so it is not retried."""

MAX_ATTEMPTS = 2
"""One call and at most one retry, within MAX_LLM_CALLS_PER_INCIDENT."""


@dataclass(frozen=True)
class LLMCall:
    """One call to the LLM, as the incident's timeline records it.

    No prompt and no response text: only what it cost and how it ended.
    """

    model: str
    prompt_version: str
    attempt: int
    duration_ms: int
    input_tokens: int | None
    output_tokens: int | None
    outcome: str
    """``ok``, or the kind of failure (see ``LLM_FAILURE_KINDS``)."""

    def as_event(self) -> dict[str, Any]:
        return asdict(self)


class LLMUnavailableError(Exception):
    """An LLM call that gave no usable diagnosis.

    Carries the kind of failure and the HTTP status, if there was one, and
    nothing else: the text of a provider's error can contain part of the key.
    """

    def __init__(self, kind: str, status: int | None = None) -> None:
        if kind not in LLM_FAILURE_KINDS:
            raise ValueError(f"unknown LLM failure kind: {kind!r}")
        self.kind = kind
        self.status = status
        suffix = f" (HTTP {status})" if status is not None else ""
        super().__init__(f"The LLM gave no usable answer: {kind}{suffix}.")


class LLMProvider(ABC):
    """Every way of producing a Diagnosis implements this."""

    model: str = "rules"
    """The model that answers; ``rules`` for FakeLLM."""

    @abstractmethod
    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        """Diagnose the incident in *context*.

        *hint* is the diagnosis of the pattern rules: a head start, which the
        provider may overrule.  Returns a complete Diagnosis or raises
        ``LLMUnavailableError``; never a partly valid answer.  The guardrails
        run on the result in any case.

        Every call made to a model is appended to *calls*, failed ones too.
        """


class FakeLLM(LLMProvider):
    """The pattern rules as a provider: no network call, no key.

    Returns the hint itself, so each built-in scenario (crash loop, OOM, bad
    release, hung process) leads to its own diagnosis, and the offline demo
    and the tests go through the same guardrails as a real answer.
    """

    model = "rules"

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        logger.debug("FakeLLM.diagnose for deployment=%s", context.deployment_name)
        return hint.model_copy(update={"source": "rules", "model": None, "prompt_version": None})


OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
"""Where the key goes when OPENAI_BASE_URL is empty."""

_OPENROUTER_HOST = "openrouter.ai"

_PROVIDER_ENDPOINTS = (
    ("OpenRouter", "sk-or-", "openrouter.ai", "https://openrouter.ai/api/v1"),
    ("Anthropic", "sk-ant-", "api.anthropic.com", "https://api.anthropic.com/v1"),
    (
        "Google Gemini",
        "AIza",
        "generativelanguage.googleapis.com",
        "https://generativelanguage.googleapis.com/v1beta/openai",
    ),
    ("xAI", "xai-", "api.x.ai", "https://api.x.ai/v1"),
)
_COMPATIBILITY_HOSTS = frozenset(
    {"api.anthropic.com", "generativelanguage.googleapis.com", "api.x.ai"}
)


def _endpoint_host(base_url: str) -> str:
    return (urlsplit(base_url).hostname or "").lower()


def _is_openrouter(host: str) -> bool:
    return host == _OPENROUTER_HOST or host.endswith("." + _OPENROUTER_HOST)


def check_key_matches_endpoint(api_key: str, base_url: str) -> None:
    """Refuse a key and an endpoint that do not belong together.

    Recognisable OpenRouter, Anthropic, Gemini and xAI keys must use their
    provider's endpoint. Those endpoints also require the matching key prefix.
    This catches a provider key stored as ``OPENAI_API_KEY`` with an empty or
    unrelated ``OPENAI_BASE_URL`` before the SDK can send it elsewhere.

    Raises ValueError.  The message names the two settings and never contains
    any part of the key.
    """
    host = _endpoint_host(base_url)
    for provider, prefix, expected_host, url in _PROVIDER_ENDPOINTS:
        endpoint_matches = host == expected_host or (
            provider == "OpenRouter" and _is_openrouter(host)
        )
        key_matches = api_key.startswith(prefix)
        article = "an" if provider in {"OpenRouter", "Anthropic", "xAI"} else "a"
        if key_matches and not endpoint_matches:
            raise ValueError(
                f"OPENAI_API_KEY holds {article} {provider} key, but OPENAI_BASE_URL "
                f"does not point at {provider}. Refusing to continue: the key would "
                f"be sent to another provider. Set OPENAI_BASE_URL={url}."
            )
        if endpoint_matches and not key_matches:
            raise ValueError(
                f"OPENAI_BASE_URL points at {provider}, but OPENAI_API_KEY is not "
                f"{article} {provider} key. Refusing to continue: the key would be "
                f"sent to another provider. Use {article} {provider} key."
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
    """Structured output from OpenAI's API or an OpenAI-compatible endpoint.

    Only built when LLM_PROVIDER=openai.  The endpoint is ``OPENAI_BASE_URL``;
    empty means OpenAI's own API, ``https://openrouter.ai/api/v1`` means
    OpenRouter.  The model must support a JSON schema as response format; an
    answer that does not match the schema is a failed call.

    Raises ValueError at construction time if OPENAI_API_KEY is not set or does
    not belong to the endpoint, so misconfiguration never reaches the network.

    Each diagnosis makes at most ``min(2, MAX_LLM_CALLS_PER_INCIDENT)``
    calls: a call that timed out, could not connect, was rate-limited or met a
    server error is retried once, after ``retry_delay_seconds``.  Nothing else
    is retried.

    *http_client* replaces the network in tests.
    """

    retry_delay_seconds = 1.0

    def __init__(self, settings: Settings, http_client: httpx2.AsyncClient | None = None) -> None:
        validate_llm_settings(settings)
        api_key = settings.openai_api_key.get_secret_value()
        # Always passed explicitly.  Left out, the SDK would take the address
        # from the OPENAI_BASE_URL environment variable on its own, and a stray
        # variable could redirect the key.
        base_url = settings.openai_base_url or OPENAI_DEFAULT_BASE_URL
        host = _endpoint_host(base_url)
        self._compatibility_defaults = host in _COMPATIBILITY_HOSTS
        headers = {}
        if host == "api.anthropic.com" and settings.anthropic_workspace_id:
            headers["anthropic-workspace-id"] = settings.anthropic_workspace_id

        # Imported here so the openai package is only loaded when it is used.
        import openai  # noqa: PLC0415

        # The key is handed to the client and kept nowhere else.  The SDK's own
        # retries are off: the limits of this application are the only ones.
        self._client = openai.AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,
            timeout=float(settings.llm_timeout_seconds),
            http_client=http_client,
            default_headers=headers,
        )
        self.model = settings.openai_model
        self._timeout = float(settings.llm_timeout_seconds)
        self._max_output_tokens = settings.llm_max_output_tokens
        self._max_attempts = min(MAX_ATTEMPTS, settings.max_llm_calls_per_incident)
        # Only the host: a URL can carry credentials.
        logger.info(
            "OpenAIProvider initialised with model=%s endpoint=%s",
            self.model,
            _endpoint_host(base_url),
        )

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        prompt = render_prompt(context, hint, new_marker())
        record = calls if calls is not None else []
        for attempt in range(1, self._max_attempts + 1):
            started = time.perf_counter()
            try:
                answer, tokens = await self._ask(prompt)
            except LLMUnavailableError as exc:
                record.append(self._call(prompt, attempt, started, (None, None), exc.kind))
                if exc.kind in RETRYABLE_KINDS and attempt < self._max_attempts:
                    await asyncio.sleep(self.retry_delay_seconds)
                    continue
                raise
            record.append(self._call(prompt, attempt, started, tokens, "ok"))
            return from_llm(answer, self.model, prompt.version)
        raise LLMUnavailableError("budget")  # pragma: no cover - the loop always returns

    def _call(
        self,
        prompt: RenderedPrompt,
        attempt: int,
        started: float,
        tokens: tuple[int | None, int | None],
        outcome: str,
    ) -> LLMCall:
        return LLMCall(
            model=self.model,
            prompt_version=prompt.version,
            attempt=attempt,
            duration_ms=round((time.perf_counter() - started) * 1000),
            input_tokens=tokens[0],
            output_tokens=tokens[1],
            outcome=outcome,
        )

    async def _ask(
        self, prompt: RenderedPrompt
    ) -> tuple[LLMDiagnosis, tuple[int | None, int | None]]:
        """One call.  Every failure becomes an ``LLMUnavailableError``.

        ``from None`` everywhere: the original exception, whose text can quote
        part of the key, must not travel on as the cause.
        """
        import openai  # noqa: PLC0415

        try:
            completion = await self._client.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": prompt.system},
                    {"role": "user", "content": prompt.user},
                ],
                response_format=LLMDiagnosis,
                # Native compatibility endpoints differ in sampling and token
                # controls. Keep their model defaults and use max_tokens;
                # OpenAI/OpenRouter retain the existing request contract.
                temperature=openai.omit if self._compatibility_defaults else 0,
                max_completion_tokens=(
                    openai.omit if self._compatibility_defaults else self._max_output_tokens
                ),
                max_tokens=self._max_output_tokens if self._compatibility_defaults else openai.omit,
                timeout=self._timeout,
            )
        except openai.LengthFinishReasonError:
            raise _failed("truncated") from None
        except openai.ContentFilterFinishReasonError:
            raise _failed("refusal") from None
        except openai.APITimeoutError:  # before APIConnectionError: it is one
            raise _failed("timeout") from None
        except openai.APIConnectionError:
            raise _failed("connection") from None
        except openai.RateLimitError as exc:
            raise _failed("rate_limit", exc.status_code) from None
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise _failed("auth", exc.status_code) from None
        except openai.APIStatusError as exc:
            kind = "server_error" if exc.status_code >= 500 else "invalid_request"
            raise _failed(kind, exc.status_code) from None
        except (openai.OpenAIError, ValidationError, ValueError):
            # The answer is not the JSON the schema asks for.
            raise _failed("invalid_output") from None

        choice = completion.choices[0] if completion.choices else None
        if choice is None:
            raise _failed("invalid_output")
        if choice.message.refusal:
            raise _failed("refusal")
        if choice.finish_reason == "length":
            raise _failed("truncated")
        if choice.message.parsed is None:
            raise _failed("invalid_output")
        usage = completion.usage
        tokens = (usage.prompt_tokens, usage.completion_tokens) if usage else (None, None)
        return choice.message.parsed, tokens


def _failed(kind: str, status: int | None = None) -> LLMUnavailableError:
    logger.warning("LLM call failed: kind=%s status=%s", kind, status)
    return LLMUnavailableError(kind, status)


def get_llm_provider(settings: Settings) -> LLMProvider:
    """Return the LLMProvider that ``settings.llm_provider`` names.

    Raises ValueError for ``openai`` without a usable key, and for an unknown
    provider (defensive; the settings validator rejects it first).
    """
    provider = settings.llm_provider.lower()
    if provider == "fake":
        logger.info("Using FakeLLM provider")
        return FakeLLM()
    if provider == "openai":
        logger.info("Using OpenAIProvider")
        return OpenAIProvider(settings)
    raise ValueError(f"Unknown llm_provider '{provider}'. Supported values: 'fake', 'openai'.")
