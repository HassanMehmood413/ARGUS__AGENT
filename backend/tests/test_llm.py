"""Tests for app.integrations.llm (Phase 3: structured output).

Covers:
- FakeLLM returns the hint of the pattern rules and needs no key.
- get_llm_provider picks the provider the settings name.
- OpenAIProvider through the real OpenAI SDK, on a mock transport of the HTTP
  library the SDK is built on (httpx2).  Nothing reaches the network.
  - The request: the configured endpoint; the key only as the bearer
    credential; the model; temperature 0; the output limit; a strict JSON
    schema with no risk and no target field; the two messages of the prompt
    template, with the cluster's text fenced; no header naming the project.
  - A valid answer becomes a Diagnosis with source "llm", the model and the
    prompt version.
  - Every failure becomes an LLMUnavailableError with a kind and the HTTP
    status, never the provider's text (which can quote the key), and the SDK
    makes exactly one request (its retries are off).
- from_llm: only the parameters the LLM filled in; a confidence outside 0..1
  counts as 0.
- The key is checked against the endpoint before any client exists, and a bad
  configuration stops the application.

No test uses a real API key or opens a connection.  These tests do not touch
the database, except the startup tests.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.agents.diagnosis import IncidentContext, LLMAction, LLMDiagnosis, from_llm
from app.agents.evidence import ContainerEvidence, DeploymentEvidence, Evidence, PodEvidence
from app.agents.patterns import diagnose_from_patterns
from app.agents.prompt import DATA_OPEN, PROMPT_VERSION
from app.config import Settings
from app.integrations.llm import (
    LLM_FAILURE_KINDS,
    RETRYABLE_KINDS,
    FakeLLM,
    LLMProvider,
    LLMUnavailableError,
    OpenAIProvider,
    get_llm_provider,
    validate_llm_settings,
)
from app.main import create_app

FAKE_KEY = "test-key-not-a-real-key"
OPENROUTER_STYLE_KEY = "sk-or-not-a-real-key"
OPENROUTER_URL = "https://openrouter.ai/api/v1"
NATIVE_CONNECTIONS = [
    ("sk-ant-test", "https://api.anthropic.com/v1", "claude-sonnet-4-6"),
    (
        "AIza-test",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-3.5-flash-lite",
    ),
    ("xai-test", "https://api.x.ai/v1", "grok-4.7"),
]

Handler = Callable[[httpx2.Request], httpx2.Response]


def _openai_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "llm_provider": "openai",
        "openai_api_key": FAKE_KEY,
        "openai_model": "test-model",
        **overrides,
    }
    return Settings(**values)


def _host(provider: OpenAIProvider) -> str:
    return str(provider._client.base_url.host)


def _context() -> IncidentContext:
    """memory-zombie, as collect_evidence reports it."""
    evidence = Evidence(
        pod=PodEvidence(
            name="memory-zombie-6b474476c4-m7xqz",
            namespace="crypt",
            phase="Running",
            status="CrashLoopBackOff",
            restart_count=7,
            image="memory-zombie:1.0",
            node="node-1",
            container="app",
            last_termination_reason="OOMKilled",
            last_exit_code=137,
        ),
        deployment=DeploymentEvidence(
            name="memory-zombie",
            revision=1,
            replicas=1,
            ready_replicas=0,
            updated_replicas=1,
            containers=[
                ContainerEvidence(name="app", image="memory-zombie:1.0", memory_limit="64Mi")
            ],
        ),
        logs="Loading catalogue into memory (127Mi)\n",
    )
    return IncidentContext(
        pod_name="memory-zombie",
        deployment_name="memory-zombie",
        namespace="crypt",
        evidence=evidence,
    )


VALID_ANSWER: dict[str, Any] = {
    "root_cause": "memory-zombie is killed for using more memory than its limit.",
    "category": "oom",
    "confidence": 0.92,
    "reasoning": "The last termination reason is OOMKilled with exit code 137.",
    "evidence_refs": ["last termination reason: OOMKilled"],
    "proposed_actions": [
        {
            "type": "set_memory_limit",
            "reason": "Doubles the limit so the catalogue fits.",
            "container": "app",
            "memory_limit": "128Mi",
            "replicas": None,
            "revision": None,
        }
    ],
    "escalate": False,
    "escalation_reason": "",
}


def _completion(
    content: str | None, *, finish_reason: str = "stop", refusal: str | None = None
) -> dict[str, Any]:
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 0,
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content, "refusal": refusal},
            }
        ],
        "usage": {"prompt_tokens": 900, "completion_tokens": 120, "total_tokens": 1020},
    }


def _answering(body: dict[str, Any], status: int = 200) -> tuple[Handler, list[httpx2.Request]]:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(status, json=body)

    return handler, requests


def _provider(handler: Handler, **overrides: Any) -> OpenAIProvider:
    http_client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    provider = OpenAIProvider(_openai_settings(**overrides), http_client=http_client)
    provider.retry_delay_seconds = 0.0
    return provider


async def _diagnose(provider: OpenAIProvider) -> Any:
    context = _context()
    return await provider.diagnose(context, diagnose_from_patterns(context))


# ── FakeLLM ───────────────────────────────────────────────────────────────────


class TestFakeLLM:
    @pytest.mark.anyio
    async def test_returns_the_hint_of_the_rules(self) -> None:
        context = _context()
        hint = diagnose_from_patterns(context)
        diagnosis = await FakeLLM().diagnose(context, hint)

        assert diagnosis.category == "oom"
        assert [fix.type for fix in diagnosis.proposed_actions] == ["set_memory_limit"]
        assert diagnosis.source == "rules"
        assert (diagnosis.model, diagnosis.prompt_version) == (None, None)
        assert diagnosis.model_dump(exclude={"source"}) == hint.model_dump(exclude={"source"})

    def test_is_a_provider_named_rules(self) -> None:
        assert isinstance(FakeLLM(), LLMProvider)
        assert FakeLLM().model == "rules"


class TestGetLLMProvider:
    def test_fake_provider_returned_for_fake(self) -> None:
        assert isinstance(get_llm_provider(Settings(llm_provider="fake")), FakeLLM)

    def test_openai_provider_raises_without_api_key(self) -> None:
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            get_llm_provider(Settings(llm_provider="openai", openai_api_key=""))  # type: ignore[arg-type]

    def test_openai_provider_construction_raises_without_key(self) -> None:
        """At construction, not at the first incident."""
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIProvider(Settings(llm_provider="openai", openai_api_key=""))  # type: ignore[arg-type]

    def test_unknown_provider_raises(self) -> None:
        s = Settings(llm_provider="fake")
        object.__setattr__(s, "llm_provider", "anthropic")  # past the validator
        with pytest.raises(ValueError, match="Unknown llm_provider"):
            get_llm_provider(s)

    def test_openai_provider_returned_when_key_is_set(self) -> None:
        provider = get_llm_provider(_openai_settings())
        assert isinstance(provider, OpenAIProvider)
        assert provider.model == "test-model"

    def test_fake_provider_ignores_a_configured_key(self) -> None:
        s = Settings(llm_provider="fake", openai_api_key=FAKE_KEY)  # type: ignore[arg-type]
        assert isinstance(get_llm_provider(s), FakeLLM)


# ── The request ───────────────────────────────────────────────────────────────


class TestNativeKeyTargets:
    @pytest.mark.parametrize(("key", "url", "model"), NATIVE_CONNECTIONS)
    def test_native_keys_never_go_to_another_host(self, key: str, url: str, model: str) -> None:
        host = url.split("/")[2]
        for wrong in [
            "https://api.openai.com/v1",
            "https://elsewhere.example/v1",
            f"https://{host}.elsewhere.example/v1",
            f"https://elsewhere.example/{host}/v1",
        ]:
            with pytest.raises(ValueError) as error:
                validate_llm_settings(_openai_settings(openai_api_key=key, openai_base_url=wrong))
            assert key not in str(error.value)

    @pytest.mark.parametrize(("key", "url", "model"), NATIVE_CONNECTIONS)
    def test_native_endpoint_requires_its_own_key(self, key: str, url: str, model: str) -> None:
        with pytest.raises(ValueError, match="is not") as error:
            validate_llm_settings(_openai_settings(openai_base_url=url))
        assert FAKE_KEY not in str(error.value)


class TestRequest:
    @pytest.mark.anyio
    @pytest.mark.parametrize(("key", "url", "model"), NATIVE_CONNECTIONS)
    async def test_native_provider_sdk_contract(self, key: str, url: str, model: str) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        provider = _provider(
            handler,
            openai_api_key=key,
            openai_base_url=url,
            openai_model=model,
            anthropic_workspace_id="default",
        )
        diagnosis = await _diagnose(provider)
        assert diagnosis.source == "llm" and diagnosis.model == model
        (request,) = requests
        assert str(request.url) == url + "/chat/completions"
        assert request.headers["authorization"] == f"Bearer {key}"
        body = json.loads(request.content)
        assert body["model"] == model
        assert body["max_tokens"] == 1200
        assert "max_completion_tokens" not in body
        assert "temperature" not in body
        assert body["response_format"]["json_schema"]["strict"] is True
        assert request.headers.get("anthropic-workspace-id") == (
            "default" if model.startswith("claude-") else None
        )

    @pytest.mark.anyio
    async def test_what_is_sent(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        await _diagnose(_provider(handler))

        (request,) = requests
        body = json.loads(request.content)
        assert request.method == "POST"
        assert request.url.path == "/v1/chat/completions"
        assert body["model"] == "test-model"
        assert body["temperature"] == 0
        assert body["max_completion_tokens"] == 1200
        system, user = body["messages"]
        assert system["role"] == "system" and system["content"].startswith("You are Argus")
        assert user["role"] == "user" and user["content"].startswith(
            "Incident: Deployment memory-zombie in namespace crypt."
        )
        assert f"{DATA_OPEN} " in user["content"]
        assert "Loading catalogue into memory (127Mi)" in user["content"]

    @pytest.mark.anyio
    async def test_the_schema_is_strict_and_has_no_risk_and_no_target(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        await _diagnose(_provider(handler))

        response_format = json.loads(requests[0].content)["response_format"]
        assert response_format["type"] == "json_schema"
        schema = response_format["json_schema"]
        assert schema["strict"] is True
        text = json.dumps(schema["schema"])
        for forbidden in ("risk", "namespace", "deployment_name", "target"):
            assert f'"{forbidden}"' not in text
        action = schema["schema"]["$defs"]["LLMAction"]
        assert action["additionalProperties"] is False
        assert set(action["properties"]) == {
            "type",
            "reason",
            "container",
            "memory_limit",
            "replicas",
            "revision",
        }

    @pytest.mark.anyio
    async def test_the_key_is_only_the_bearer_credential(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        await _diagnose(_provider(handler))

        (request,) = requests
        assert request.headers["authorization"] == f"Bearer {FAKE_KEY}"
        others = {k: v for k, v in request.headers.items() if k.lower() != "authorization"}
        assert FAKE_KEY not in json.dumps(others)
        assert FAKE_KEY.encode() not in request.content

    @pytest.mark.anyio
    async def test_no_header_names_the_project(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        await _diagnose(_provider(handler))

        headers = {k.lower(): v.lower() for k, v in requests[0].headers.items()}
        assert "http-referer" not in headers and "x-title" not in headers
        assert "openai-organization" not in headers and "openai-project" not in headers
        for word in ("argus", "kiroween", "kiro"):
            assert word not in json.dumps(headers)

    @pytest.mark.anyio
    async def test_a_new_marker_for_every_request(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        provider = _provider(handler)
        await _diagnose(provider)
        await _diagnose(provider)

        markers = [
            json.loads(r.content)["messages"][1]["content"].split(f"{DATA_OPEN} ")[1][:16]
            for r in requests
        ]
        assert markers[0] != markers[1]

    def test_the_sdk_does_not_retry_on_its_own(self) -> None:
        assert _provider(_answering({})[0])._client.max_retries == 0


# ── The answer ────────────────────────────────────────────────────────────────


class TestAnswer:
    @pytest.mark.anyio
    async def test_a_valid_answer_becomes_a_diagnosis_from_the_llm(self) -> None:
        diagnosis = await _diagnose(_provider(_answering(_completion(json.dumps(VALID_ANSWER)))[0]))

        assert diagnosis.source == "llm"
        assert diagnosis.model == "test-model"
        assert diagnosis.prompt_version == PROMPT_VERSION
        assert diagnosis.category == "oom"
        assert diagnosis.confidence == pytest.approx(0.92)
        (fix,) = diagnosis.proposed_actions
        assert (fix.type, fix.parameters) == (
            "set_memory_limit",
            {"container": "app", "memory_limit": "128Mi"},
        )
        assert diagnosis.guardrail_notes == []

    @pytest.mark.anyio
    async def test_the_model_name_is_sent_and_recorded_as_configured(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        provider = _provider(
            handler,
            openai_api_key=OPENROUTER_STYLE_KEY,
            openai_base_url=OPENROUTER_URL,
            openai_model="openai/gpt-4o-mini",
        )
        diagnosis = await _diagnose(provider)

        assert requests[0].url.host == "openrouter.ai"
        assert json.loads(requests[0].content)["model"] == "openai/gpt-4o-mini"
        assert diagnosis.model == "openai/gpt-4o-mini"


# ── Failures ──────────────────────────────────────────────────────────────────

LEAKY_ERROR = {"error": {"message": f"Incorrect API key provided: {FAKE_KEY[:8]}****. Sorry."}}


class TestFailures:
    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("status", "kind"),
        [
            (400, "invalid_request"),
            (401, "auth"),
            (403, "auth"),
            (404, "invalid_request"),
            (422, "invalid_request"),
            (429, "rate_limit"),
            (500, "server_error"),
            (502, "server_error"),
            (503, "server_error"),
        ],
    )
    async def test_http_errors_become_a_kind_and_a_status(
        self, status: int, kind: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        handler, requests = _answering(LEAKY_ERROR, status=status)
        with caplog.at_level("DEBUG"), pytest.raises(LLMUnavailableError) as raised:
            await _diagnose(_provider(handler))

        assert (raised.value.kind, raised.value.status) == (kind, status)
        # One retry for a failure that may pass, none for one that cannot;
        # the SDK itself never retries.
        assert len(requests) == (2 if kind in RETRYABLE_KINDS else 1)
        # The provider's text can quote the key: it goes nowhere.
        assert "Incorrect API key" not in str(raised.value)
        assert "Incorrect API key" not in caplog.text
        assert FAKE_KEY[:8] not in str(raised.value)
        assert raised.value.__cause__ is None and raised.value.__suppress_context__

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("error", "kind"),
        [
            (httpx2.ReadTimeout("timed out"), "timeout"),
            (httpx2.ConnectTimeout("timed out"), "timeout"),
            (httpx2.ConnectError("connection refused"), "connection"),
        ],
    )
    async def test_network_errors(self, error: Exception, kind: str) -> None:
        calls = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal calls
            calls += 1
            raise error

        with pytest.raises(LLMUnavailableError) as raised:
            await _diagnose(_provider(handler))
        assert raised.value.kind == kind
        assert raised.value.status is None
        assert calls == 2  # retried once

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("body", "kind"),
        [
            (_completion(None, refusal="I can't help with that."), "refusal"),
            (_completion(json.dumps(VALID_ANSWER)[:200], finish_reason="length"), "truncated"),
            (_completion(None, finish_reason="content_filter"), "refusal"),
            (_completion("not json at all"), "invalid_output"),
            (_completion(json.dumps({"root_cause": "x"})), "invalid_output"),
            (_completion(json.dumps({**VALID_ANSWER, "risk": "low"})), "invalid_output"),
            (_completion(json.dumps({**VALID_ANSWER, "category": "fire"})), "invalid_output"),
            (_completion(json.dumps({**VALID_ANSWER, "confidence": "high"})), "invalid_output"),
            (
                {"id": "x", "object": "chat.completion", "created": 0, "model": "m", "choices": []},
                "invalid_output",
            ),
        ],
        ids=[
            "refusal",
            "cut-off",
            "content-filter",
            "not-json",
            "missing-fields",
            "extra-risk-field",
            "unknown-category",
            "confidence-as-text",
            "no-choices",
        ],
    )
    async def test_answers_that_cannot_be_used(self, body: dict[str, Any], kind: str) -> None:
        handler, requests = _answering(body)
        with pytest.raises(LLMUnavailableError) as raised:
            await _diagnose(_provider(handler))
        assert raised.value.kind == kind
        assert len(requests) == 1

    def test_an_unknown_kind_is_refused(self) -> None:
        with pytest.raises(ValueError, match="unknown LLM failure kind"):
            LLMUnavailableError("oops")

    def test_the_message_carries_the_kind_and_status_only(self) -> None:
        assert (
            str(LLMUnavailableError("auth", 401))
            == "The LLM gave no usable answer: auth (HTTP 401)."
        )
        assert str(LLMUnavailableError("timeout")) == "The LLM gave no usable answer: timeout."
        assert "budget" in LLM_FAILURE_KINDS


# ── from_llm ──────────────────────────────────────────────────────────────────


class TestFromLLM:
    def test_only_the_parameters_the_llm_filled_in(self) -> None:
        answer = LLMDiagnosis.model_validate(
            {
                **VALID_ANSWER,
                "proposed_actions": [
                    {
                        "type": "scale_deployment",
                        "reason": "r",
                        "container": None,
                        "memory_limit": None,
                        "replicas": 3,
                        "revision": None,
                    },
                    {
                        "type": "restart_deployment",
                        "reason": "r",
                        "container": None,
                        "memory_limit": None,
                        "replicas": None,
                        "revision": None,
                    },
                ],
            }
        )
        diagnosis = from_llm(answer, "m", "diagnosis.v1")
        assert [fix.parameters for fix in diagnosis.proposed_actions] == [{"replicas": 3}, {}]

    @pytest.mark.parametrize("value", [1.5, -0.2, math.nan, math.inf])
    def test_a_confidence_outside_zero_to_one_counts_as_zero(self, value: float) -> None:
        answer = LLMDiagnosis.model_validate({**VALID_ANSWER, "confidence": value})
        diagnosis = from_llm(answer, "m", "diagnosis.v1")
        assert diagnosis.confidence == 0.0
        assert diagnosis.guardrail_notes == [
            "The confidence was outside 0 to 1, so it counts as 0."
        ]

    def test_the_answer_model_refuses_unknown_fields(self) -> None:
        with pytest.raises(ValidationError):
            LLMDiagnosis.model_validate({**VALID_ANSWER, "target": "kube-system"})
        with pytest.raises(ValidationError):
            LLMAction.model_validate(
                {**VALID_ANSWER["proposed_actions"][0], "risk": "low", "namespace": "x"}
            )


# ── Endpoint ──────────────────────────────────────────────────────────────────


class TestEndpoint:
    def test_default_endpoint_is_openais_own_api(self) -> None:
        assert _host(OpenAIProvider(_openai_settings())) == "api.openai.com"

    def test_configured_endpoint_is_used(self) -> None:
        provider = OpenAIProvider(
            _openai_settings(openai_api_key=OPENROUTER_STYLE_KEY, openai_base_url=OPENROUTER_URL)
        )
        assert _host(provider) == "openrouter.ai"
        assert provider._client.base_url.path.rstrip("/") == "/api/v1"

    def test_stray_environment_variable_cannot_redirect_the_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The SDK reads OPENAI_BASE_URL from the environment when no address is
        passed; the provider always passes one."""
        settings = _openai_settings(openai_base_url="")
        monkeypatch.setenv("OPENAI_BASE_URL", "https://elsewhere.example/v1")
        assert _host(OpenAIProvider(settings)) == "api.openai.com"

    @pytest.mark.anyio
    async def test_request_and_key_go_to_the_configured_endpoint_only(self) -> None:
        handler, requests = _answering(_completion(json.dumps(VALID_ANSWER)))
        provider = _provider(
            handler, openai_api_key=OPENROUTER_STYLE_KEY, openai_base_url=OPENROUTER_URL
        )
        await _diagnose(provider)

        (request,) = requests
        assert request.url.host == "openrouter.ai"
        assert request.url.path == "/api/v1/chat/completions"
        assert request.headers["authorization"] == f"Bearer {OPENROUTER_STYLE_KEY}"

    def test_endpoint_host_is_logged_but_never_the_key(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level("DEBUG"):
            OpenAIProvider(
                _openai_settings(
                    openai_api_key=OPENROUTER_STYLE_KEY, openai_base_url=OPENROUTER_URL
                )
            )
        assert "endpoint=openrouter.ai" in caplog.text
        assert OPENROUTER_STYLE_KEY not in caplog.text


class TestKeyMatchesEndpoint:
    """A key is only ever sent to the provider that issued it."""

    def _no_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import openai

        def _must_not_be_built(**_: Any) -> Any:
            raise AssertionError("no client may be created for a refused configuration")

        monkeypatch.setattr(openai, "AsyncOpenAI", _must_not_be_built)

    def test_openrouter_key_without_openrouter_url_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The easy mistake: the key would go to OpenAI's servers."""
        self._no_client(monkeypatch)
        with pytest.raises(ValueError, match="holds an OpenRouter key") as exc_info:
            OpenAIProvider(_openai_settings(openai_api_key=OPENROUTER_STYLE_KEY))
        assert OPENROUTER_STYLE_KEY not in str(exc_info.value)
        assert "OPENAI_BASE_URL=https://openrouter.ai/api/v1" in str(exc_info.value)

    @pytest.mark.parametrize(
        "url",
        [
            "https://api.openai.com/v1",
            "https://llm.internal.example/v1",
            "https://openrouter.ai.elsewhere.example/v1",
            "https://elsewhere.example/openrouter.ai/v1",
            "https://notopenrouter.ai/api/v1",
        ],
    )
    def test_openrouter_key_with_any_other_endpoint_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, url: str
    ) -> None:
        self._no_client(monkeypatch)
        settings = _openai_settings(openai_api_key=OPENROUTER_STYLE_KEY, openai_base_url=url)
        with pytest.raises(ValueError, match="holds an OpenRouter key"):
            OpenAIProvider(settings)

    def test_other_key_with_openrouter_url_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._no_client(monkeypatch)
        with pytest.raises(ValueError, match="is not an OpenRouter key") as exc_info:
            OpenAIProvider(_openai_settings(openai_base_url=OPENROUTER_URL))
        assert FAKE_KEY not in str(exc_info.value)

    @pytest.mark.parametrize(
        ("key", "url"),
        [
            (FAKE_KEY, ""),
            (FAKE_KEY, "https://api.openai.com/v1"),
            (FAKE_KEY, "https://llm.internal.example/v1"),
            (OPENROUTER_STYLE_KEY, OPENROUTER_URL),
            (OPENROUTER_STYLE_KEY, "https://openrouter.ai/api/v1/"),
            (OPENROUTER_STYLE_KEY, "https://eu.openrouter.ai/api/v1"),
        ],
    )
    def test_matching_key_and_endpoint_are_accepted(self, key: str, url: str) -> None:
        provider = OpenAIProvider(_openai_settings(openai_api_key=key, openai_base_url=url))
        assert isinstance(provider, OpenAIProvider)

    def test_fake_provider_is_never_checked(self) -> None:
        """LLM_PROVIDER=fake sends nothing anywhere, whatever key is lying around."""
        settings = Settings(llm_provider="fake", openai_api_key=OPENROUTER_STYLE_KEY)  # type: ignore[arg-type]
        validate_llm_settings(settings)
        assert isinstance(get_llm_provider(settings), FakeLLM)

    def test_validation_opens_no_connection_and_builds_no_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._no_client(monkeypatch)
        validate_llm_settings(_openai_settings())
        validate_llm_settings(
            _openai_settings(openai_api_key=OPENROUTER_STYLE_KEY, openai_base_url=OPENROUTER_URL)
        )


class TestStartup:
    """The application refuses to start instead of failing the first incident."""

    def test_missing_key_stops_the_application(
        self, db_engine: Any, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(update={"llm_provider": "openai"})
        with (
            pytest.raises(ValueError, match="OPENAI_API_KEY must be set"),
            TestClient(create_app(settings)),
        ):
            pass  # pragma: no cover - startup must fail before this line

    def test_openrouter_key_without_its_url_stops_the_application(
        self, db_engine: Any, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(
            update={"llm_provider": "openai", "openai_api_key": SecretStr(OPENROUTER_STYLE_KEY)}
        )
        with (
            pytest.raises(ValueError, match="holds an OpenRouter key"),
            TestClient(create_app(settings)),
        ):
            pass  # pragma: no cover - startup must fail before this line

    def test_openrouter_settings_start_and_report_no_key(
        self, db_engine: Any, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(
            update={
                "llm_provider": "openai",
                "openai_api_key": SecretStr(OPENROUTER_STYLE_KEY),
                "openai_base_url": OPENROUTER_URL,
                "openai_model": "openai/gpt-4o-mini",
            }
        )
        with TestClient(create_app(settings)) as started:
            health = started.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["llmProvider"] == "openai"
        assert OPENROUTER_STYLE_KEY not in health.text

    def test_default_settings_start_without_any_key(self, client: TestClient) -> None:
        assert client.get("/api/v1/health").json()["llmProvider"] == "fake"
