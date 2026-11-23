"""Tests for GET /api/v1/health/components: the Summoning Circle.

Covers:
- In fake mode: each watched namespace with its apps, the demo metrics, the
  built-in rules, no channel, and the Alertmanager configuration to copy.
- The model is never called to check it; the line says where the last
  diagnosis came from instead.
- Prometheus answering, refusing, timing out: each in words, never with the
  URL or its credentials.
- A namespace Argus may not read is named with what to do about it.
- The answer is kept for 10 seconds.
- Nothing secret is ever in the answer.

Hypothesis property test (Property 3 of spec phase-5-haunted-ui):
- For any WEBHOOK_TOKEN the configuration is the same, with a placeholder where
  the token goes: the token never appears in it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.api.status import (
    CACHE_SECONDS,
    TOKEN_PLACEHOLDER,
    ComponentChecks,
    alertmanager_snippet,
    last_diagnosis_source,
    llm_check,
    without_credentials,
)
from app.config import Settings
from app.db.models import Incident
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesApiError, PodInfo
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.llm import LLMCall, LLMProvider
from app.integrations.notify import Notifier
from app.integrations.prometheus import (
    FakeMetricsClient,
    MetricsCheck,
    PrometheusClient,
)
from app.main import create_app

DEMO_APPS = ["crash-wraith", "cursed-release", "frozen-specter", "healthy-ghost", "memory-zombie"]

SLACK = "https://hooks.slack.com/services/T000/B000/slack-secret-part"
WEBHOOK = "https://notify.example.com/hook?key=webhook-secret-part"
TELEGRAM = "123456789:AAEhBP0av28Rb0J4Yk6cC0vQ8telegram-secret"
WEBHOOK_TOKEN = "webhook-token-9f8e7d6c5b4a"
ACCESS = "access-code-secret-value"


class NeverCalled(LLMProvider):
    """A model that must not be asked: checking it would cost money."""

    model = "openai/gpt-4o-mini"

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        raise AssertionError("the Summoning Circle called the model")


class CountingMetrics(FakeMetricsClient):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.checks = 0

    async def check(self) -> MetricsCheck:
        self.checks += 1
        return await super().check()


class RefusingCluster(FakeKubernetesClient):
    """The fake cluster, except a namespace that answers 403."""

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        if namespace == "payments":
            raise KubernetesApiError("list_pods", "pods is forbidden", status=403)
        return await super()._list_pods(namespace)


def _components(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/v1/health/components")
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture()
def make_client(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[Callable[..., tuple[TestClient, Clients]], None, None]:
    """An app for settings changed by **overrides**, on fake clients."""
    import app.db.session as db_session_module

    opened: list[TestClient] = []

    def _make(**overrides: Any) -> tuple[TestClient, Clients]:
        settings = tmp_settings.model_copy(update=overrides)
        clients = Clients(
            kubernetes=RefusingCluster(settings),
            metrics=CountingMetrics(settings),
            llm=NeverCalled(),
            notifier=Notifier(settings),
        )
        monkeypatch.setattr("app.main.build_clients", lambda _settings: clients)
        # The checks read the settings; no Telegram poller may reach the network.
        monkeypatch.setattr("app.main.start_telegram_approvals", lambda *_args: None)
        test_client = TestClient(create_app(settings))
        test_client.__enter__()
        opened.append(test_client)
        return test_client, clients

    yield _make
    for test_client in opened:
        test_client.__exit__(None, None, None)
    if db_session_module.engine is not db_engine:
        db_session_module.engine.dispose()


# ── The checks ────────────────────────────────────────────────────────────────


class TestComponents:
    def test_the_demo_in_fake_mode(self, client: TestClient) -> None:
        body = _components(client)

        assert body["kubernetes"] == {
            "mode": "fake",
            "ok": True,
            "namespaces": [
                {"namespace": "default", "ok": True, "message": "5 apps", "apps": DEMO_APPS}
            ],
        }
        assert body["prometheus"] == {
            "ok": True,
            "message": "Built-in demo metrics: no Prometheus is read.",
            "address": None,
        }
        assert body["llm"] == {
            "ok": True,
            "provider": "fake",
            "model": None,
            "message": "Diagnosis by the built-in rules: no model is called.",
        }
        assert body["notifications"] == {
            "slack": False,
            "webhook": False,
            "telegram": False,
            "telegramApprovals": False,
        }
        snippet = body["alertmanagerSnippet"]
        assert "url: http://localhost:5173/api/v1/webhooks/alertmanager" in snippet
        assert 'namespace =~ "default"' in snippet
        assert "http_config" not in snippet
        assert datetime.fromisoformat(body["checkedAt"]).tzinfo is not None

    def test_a_namespace_argus_may_not_read_is_named_with_what_to_do(
        self, make_client: Callable[..., tuple[TestClient, Clients]]
    ) -> None:
        client, _ = make_client(watched_namespaces=["crypt", "payments"])
        kubernetes = _components(client)["kubernetes"]

        assert kubernetes["ok"] is False
        crypt, payments = kubernetes["namespaces"]
        assert (crypt["namespace"], crypt["ok"], crypt["apps"]) == ("crypt", True, DEMO_APPS)
        assert payments == {
            "namespace": "payments",
            "ok": False,
            "message": (
                "Argus may not read this namespace. Bind the argus-agent ClusterRole there "
                "with a RoleBinding (see deploy/argus-rbac.yaml)."
            ),
            "apps": [],
        }

    def test_the_model_is_never_called(
        self, make_client: Callable[..., tuple[TestClient, Clients]]
    ) -> None:
        # NeverCalled raises if it is asked anything; the check must not ask.
        client, _ = make_client(watched_namespaces=["crypt"])
        assert _components(client)["llm"]["provider"] == "fake"

    def test_the_answer_is_kept_for_ten_seconds(
        self, make_client: Callable[..., tuple[TestClient, Clients]]
    ) -> None:
        client, clients = make_client(watched_namespaces=["crypt"])
        now = [50.0]
        client.app.state.component_checks = ComponentChecks(clock=lambda: now[0])  # type: ignore[attr-defined]
        metrics = clients.metrics
        assert isinstance(metrics, CountingMetrics)

        first = _components(client)
        now[0] += CACHE_SECONDS - 1
        assert _components(client) == first
        assert metrics.checks == 1

        now[0] += 1
        assert _components(client)["checkedAt"] != first["checkedAt"]
        assert metrics.checks == 2

    def test_nothing_secret_is_ever_in_the_answer(
        self, make_client: Callable[..., tuple[TestClient, Clients]]
    ) -> None:
        client, _ = make_client(
            watched_namespaces=["crypt"],
            notify_slack_webhook_url=SecretStr(SLACK),
            notify_webhook_url=SecretStr(WEBHOOK),
            telegram_bot_token=SecretStr(TELEGRAM),
            telegram_chat_id="2036107016",
            webhook_token=SecretStr(WEBHOOK_TOKEN),
            access_code=SecretStr(ACCESS),
        )
        body = _components(client)
        text = json.dumps(body)

        for secret in (SLACK, WEBHOOK, TELEGRAM, WEBHOOK_TOKEN, ACCESS, "secret-part"):
            assert secret not in text
        assert body["notifications"] == {
            "slack": True,
            "webhook": True,
            "telegram": True,
            "telegramApprovals": True,
        }
        assert f"credentials: {TOKEN_PLACEHOLDER}" in body["alertmanagerSnippet"]

    def test_503_until_the_clients_exist(self, client: TestClient) -> None:
        client.app.state.clients = None  # type: ignore[attr-defined]
        assert client.get("/api/v1/health/components").status_code == 503


# ── How diagnoses are made ────────────────────────────────────────────────────


def _diagnosed(session: Session, source: str, age: timedelta) -> None:
    session.add(
        Incident(
            id=str(uuid.uuid4()),
            pod_name="memory-zombie",
            namespace="crypt",
            diagnosis=json.dumps({"root_cause": "x", "source": source}),
            updated_at=datetime.now(UTC) - age,
        )
    )
    session.commit()


class TestModel:
    @pytest.mark.parametrize(
        ("source", "ok", "message"),
        [
            ("llm", True, "The last diagnosis came from the model."),
            (
                "fallback",
                False,
                "The last diagnosis fell back to the built-in rules: the model did not answer.",
            ),
            ("rules", True, "The last diagnosis came from the built-in rules."),
            (None, True, "No diagnosis yet: the model is asked about the next incident."),
        ],
    )
    def test_where_the_last_diagnosis_came_from(
        self, source: str | None, ok: bool, message: str
    ) -> None:
        settings = Settings(llm_provider="openai", openai_model="openai/gpt-4o-mini")
        check = llm_check(settings, source)
        assert (check.ok, check.provider, check.model, check.message) == (
            ok,
            "openai",
            "openai/gpt-4o-mini",
            message,
        )

    def test_the_newest_diagnosis_counts(self, db_session: Session) -> None:
        assert last_diagnosis_source(db_session) is None
        _diagnosed(db_session, "llm", timedelta(hours=1))
        _diagnosed(db_session, "fallback", timedelta(minutes=1))
        assert last_diagnosis_source(db_session) == "fallback"

    def test_an_unreadable_diagnosis_says_nothing(self, db_session: Session) -> None:
        db_session.add(Incident(pod_name="x", namespace="crypt", diagnosis="not json"))
        db_session.commit()
        assert last_diagnosis_source(db_session) is None


# ── Prometheus ────────────────────────────────────────────────────────────────

PROMETHEUS = "http://argus:p4ss-secret@prometheus.monitoring:9090/prom/?token=q-secret"


def _prometheus(handler: Callable[[httpx.Request], httpx.Response]) -> PrometheusClient:
    settings = Settings(kubernetes_mode="real", prometheus_url=PROMETHEUS)
    return PrometheusClient(settings, transport=httpx.MockTransport(handler))


class TestPrometheus:
    @pytest.mark.anyio
    async def test_an_answer_is_timed(self) -> None:
        asked: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.params["query"])
            return httpx.Response(
                200,
                json={"status": "success", "data": {"result": [{"value": [0, "1"]}]}},
            )

        check = await _prometheus(answer).check()
        assert check.ok is True
        assert check.message.startswith("Answered in ")
        assert check.message.endswith(" ms.")
        assert asked == ["vector(1)"]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("failure", "why"),
        [
            (httpx.ReadTimeout("slow"), "no answer within 3 s"),
            (httpx.ConnectError("refused"), "it could not be reached"),
        ],
    )
    async def test_a_failure_in_words(self, failure: Exception, why: str) -> None:
        def fail(request: httpx.Request) -> httpx.Response:
            raise failure

        check = await _prometheus(fail).check()
        assert (check.ok, check.message) == (False, f"Prometheus did not answer: {why}.")

    @pytest.mark.anyio
    async def test_an_error_status_and_a_bad_answer(self) -> None:
        unavailable = await _prometheus(lambda request: httpx.Response(503)).check()
        assert unavailable.message == "Prometheus did not answer: it answered HTTP 503."
        garbage = await _prometheus(
            lambda request: httpx.Response(200, json={"status": "error"})
        ).check()
        assert garbage.message == "Prometheus did not answer: its answer was not a query result."

    def test_the_address_is_shown_without_credentials(self) -> None:
        assert without_credentials(PROMETHEUS) == "http://prometheus.monitoring:9090/prom"
        assert without_credentials("http://localhost:9090") == "http://localhost:9090"


# ── The Alertmanager configuration ───────────────────────────────────────────


class TestSnippet:
    def test_it_routes_a_copy_of_the_watched_namespaces_alerts_to_argus(self) -> None:
        snippet = alertmanager_snippet(
            Settings(
                watched_namespaces=["crypt", "payments"],
                public_base_url="https://argus.example.com/",
            )
        )
        assert "    - receiver: argus\n      continue: true\n" in snippet
        assert 'namespace =~ "crypt|payments"' in snippet
        assert "url: https://argus.example.com/api/v1/webhooks/alertmanager" in snippet
        assert "send_resolved: false" in snippet
        assert "—" not in snippet

    def test_a_token_is_a_placeholder(self) -> None:
        token = "s3cr3t-" + uuid.uuid4().hex
        snippet = alertmanager_snippet(Settings(webhook_token=SecretStr(token)))
        assert token not in snippet
        assert "type: Bearer" in snippet
        assert f"credentials: {TOKEN_PLACEHOLDER}" in snippet


@h_settings(max_examples=60, deadline=None)
@given(first=st.text(min_size=1, max_size=80), second=st.text(min_size=1, max_size=80))
def test_property_3_the_snippet_never_carries_the_token(first: str, second: str) -> None:
    """For any two tokens the configuration is the same: it cannot carry either."""
    one = alertmanager_snippet(Settings(webhook_token=SecretStr(first)))
    two = alertmanager_snippet(Settings(webhook_token=SecretStr(second)))
    assert one == two
    assert f"credentials: {TOKEN_PLACEHOLDER}" in one
