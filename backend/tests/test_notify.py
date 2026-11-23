"""Tests for notifications (Phase 4, P4-T08).  HTTP is mocked; nothing leaves the machine.

Covers:
- The bodies: Slack text and the generic JSON, the link, the root cause cut
  to 300 characters and redacted, Slack's control characters escaped.
- Sending: only for the statuses that need a human and only to configured
  channels; both channels at once; no redirect followed.
- Failures by kind only (HTTP status, error class, timeout); notify never raises.
- The notification URLs never reach the logs, also with INFO logging on for the
  HTTP client; other requests are logged as before.
- Settings: what each URL may be, and errors that never repeat a secret.
- Through the runner: a run that waits for approval, is escalated or fails
  sends a message after the incident is stored; a resolved one does not; a
  failed message is an event and changes nothing else.

Property 6 (Hypothesis): for any incident text and any answer of the endpoint,
a notification contains nothing redact_secrets would change, is bounded in
length, and notify never raises.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine
from sqlmodel import Session

from app.api.agent import run_agent
from app.api.stream import AgentEvent
from app.config import Settings
from app.db.models import Incident, IncidentStatus
from app.integrations import notify as notify_module
from app.integrations.clients import Clients
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.notify import (
    HIDDEN_URL,
    MAX_ROOT_CAUSE,
    IncidentFacts,
    Notifier,
    Outcome,
)
from app.integrations.prometheus import FakeMetricsClient
from app.integrations.redaction import redact_secrets

SLACK = "https://hooks.slack.com/services/T000/B000/notarealslacktoken"
WEBHOOK = "http://localhost:8099/argus"

Handler = Callable[[httpx.Request], httpx.Response]


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "notify_slack_webhook_url": SecretStr(SLACK),
        "notify_webhook_url": SecretStr(WEBHOOK),
        "public_base_url": "https://argus.example.org",
        **overrides,
    }
    return Settings(**values)


def _facts(**overrides: Any) -> IncidentFacts:
    values: dict[str, Any] = {
        "incident_id": "inc-1",
        "status": "awaiting_approval",
        "deployment": "memory-zombie",
        "namespace": "crypt",
        "severity": "high",
        "risk": "medium",
        "root_cause": "memory-zombie is killed by the kernel for exceeding its memory limit.",
        **overrides,
    }
    return IncidentFacts(**values)


class Recorder:
    """A mock transport that records each request and answers with *answer*."""

    def __init__(self, answer: Handler | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.answer = answer or (lambda request: httpx.Response(200))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def body(self, host: str) -> Any:
        (request,) = [r for r in self.requests if r.url.host == host]
        return json.loads(request.content)


# ── The bodies ────────────────────────────────────────────────────────────────


class TestBodies:
    def test_slack(self) -> None:
        body = Notifier(_settings()).slack_body(_facts())
        assert body == {
            "text": (
                "*Argus: Waiting for your approval* — memory-zombie in crypt\n"
                "Root cause: memory-zombie is killed by the kernel for exceeding its "
                "memory limit.\n"
                "Risk of the proposed fix: medium\n"
                "<https://argus.example.org/incidents/inc-1|Open the incident>"
            )
        }

    def test_generic_webhook(self) -> None:
        body = Notifier(_settings()).webhook_body(_facts(status="escalated", risk=None))
        assert body == {
            "incident_id": "inc-1",
            "status": "escalated",
            "deployment": "memory-zombie",
            "namespace": "crypt",
            "severity": "high",
            "risk": None,
            "root_cause": ("memory-zombie is killed by the kernel for exceeding its memory limit."),
            "url": "https://argus.example.org/incidents/inc-1",
        }

    def test_without_a_risk_slack_leaves_the_line_out(self) -> None:
        text = Notifier(_settings()).slack_body(_facts(risk=None))["text"]
        assert "Risk" not in text

    def test_slack_control_characters_are_escaped(self) -> None:
        cause = "Look at <https://evil.example|this> & tell <!channel>"
        text = Notifier(_settings()).slack_body(_facts(root_cause=cause))["text"]
        assert "&lt;https://evil.example|this&gt; &amp; tell &lt;!channel&gt;" in text
        assert "<!channel>" not in text

    def test_the_root_cause_is_cut_and_redacted(self) -> None:
        cause = "password=hunter2 " + "x" * 1000
        body = Notifier(_settings()).webhook_body(_facts(root_cause=cause))
        assert "hunter2" not in body["root_cause"]
        assert len(body["root_cause"]) <= MAX_ROOT_CAUSE + 20
        assert body["root_cause"].endswith("…")

    def test_the_link_uses_the_public_address(self) -> None:
        notifier = Notifier(_settings(public_base_url="http://localhost:5173/"))
        assert notifier.link("abc") == "http://localhost:5173/incidents/abc"


# ── Sending ───────────────────────────────────────────────────────────────────


class TestSending:
    @pytest.mark.anyio
    async def test_both_channels_get_their_body(self) -> None:
        recorder = Recorder()
        outcomes = await Notifier(_settings(), recorder.transport).notify(_facts())

        assert sorted(outcomes, key=lambda o: o.channel) == [
            Outcome("slack", sent=True),
            Outcome("webhook", sent=True),
        ]
        assert recorder.body("hooks.slack.com")["text"].startswith("*Argus:")
        assert recorder.body("localhost")["incident_id"] == "inc-1"
        assert all(r.method == "POST" for r in recorder.requests)
        assert all(r.headers["content-type"] == "application/json" for r in recorder.requests)

    @pytest.mark.anyio
    @pytest.mark.parametrize("status", ["awaiting_approval", "escalated", "failed"])
    async def test_every_status_that_needs_a_human(self, status: str) -> None:
        recorder = Recorder()
        await Notifier(_settings(), recorder.transport).notify(_facts(status=status))
        assert len(recorder.requests) == 2

    @pytest.mark.anyio
    @pytest.mark.parametrize("status", ["resolved", "rejected", "investigating", "fixing"])
    async def test_nothing_for_other_statuses(self, status: str) -> None:
        recorder = Recorder()
        assert await Notifier(_settings(), recorder.transport).notify(_facts(status=status)) == []
        assert recorder.requests == []

    @pytest.mark.anyio
    async def test_only_configured_channels(self) -> None:
        recorder = Recorder()
        notifier = Notifier(_settings(notify_slack_webhook_url=SecretStr("")), recorder.transport)
        assert notifier.channels == ["webhook"]
        assert [o.channel for o in await notifier.notify(_facts())] == ["webhook"]

        nothing = Notifier(Settings(), recorder.transport)
        assert nothing.channels == []
        assert await nothing.notify(_facts()) == []

    @pytest.mark.anyio
    async def test_a_redirect_is_not_followed(self) -> None:
        recorder = Recorder(
            lambda request: httpx.Response(302, headers={"location": "https://elsewhere.example"})
        )
        outcomes = await Notifier(_settings(), recorder.transport).notify(_facts())
        assert {o.kind for o in outcomes} == {"HTTP 302"}
        assert len(recorder.requests) == 2


# ── Failures ──────────────────────────────────────────────────────────────────


class TestFailures:
    @pytest.mark.anyio
    async def test_an_error_status_is_reported_by_its_code(self) -> None:
        recorder = Recorder(lambda request: httpx.Response(500, text=f"no {request.url}"))
        outcomes = await Notifier(_settings(), recorder.transport).notify(_facts())
        assert {(o.sent, o.kind) for o in outcomes} == {(False, "HTTP 500")}

    @pytest.mark.anyio
    async def test_a_connection_error_is_reported_by_its_class(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"refused: {request.url}")

        outcomes = await Notifier(_settings(), Recorder(refuse).transport).notify(_facts())
        assert {(o.sent, o.kind) for o in outcomes} == {(False, "ConnectError")}

    @pytest.mark.anyio
    async def test_a_slow_endpoint_cannot_hold_the_incident(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(notify_module, "TIMEOUT_SECONDS", 0.05)

        async def slow(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(5)
            return httpx.Response(200)

        notifier = Notifier(_settings(), httpx.MockTransport(slow))
        outcomes = await notifier.notify(_facts())
        assert {(o.sent, o.kind) for o in outcomes} == {(False, "TimeoutError")}

    @pytest.mark.anyio
    async def test_the_secret_url_is_never_in_an_outcome(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"refused: {request.url}")

        outcomes = await Notifier(_settings(), Recorder(refuse).transport).notify(_facts())
        assert "notarealslacktoken" not in repr(outcomes)


# ── Logs ──────────────────────────────────────────────────────────────────────


class TestLogs:
    @pytest.mark.anyio
    async def test_the_urls_stay_out_of_the_http_clients_log(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """httpx logs the URL of every request at INFO; these URLs are secrets."""
        caplog.set_level(logging.INFO)
        recorder = Recorder(lambda request: httpx.Response(500))

        await Notifier(_settings(), recorder.transport).notify(_facts())

        requests = [r.getMessage() for r in caplog.records if r.name == "httpx"]
        assert len(requests) == 2
        assert all(HIDDEN_URL in message for message in requests)
        assert "notarealslacktoken" not in caplog.text
        assert "hooks.slack.com" not in caplog.text
        assert WEBHOOK not in caplog.text

    @pytest.mark.anyio
    async def test_other_requests_are_logged_as_before(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO)
        Notifier(_settings())  # its URLs are hidden from now on
        transport = httpx.MockTransport(lambda request: httpx.Response(200))

        async with httpx.AsyncClient(transport=transport) as http:
            await http.get("http://prometheus.test:9090/api/v1/query")

        assert "http://prometheus.test:9090/api/v1/query" in caplog.text


# ── Settings ──────────────────────────────────────────────────────────────────


class TestSettings:
    def test_defaults_send_nothing(self) -> None:
        s = Settings()
        assert s.notify_slack_webhook_url.get_secret_value() == ""
        assert s.notify_webhook_url.get_secret_value() == ""
        assert s.public_base_url == "http://localhost:5173"

    @pytest.mark.parametrize(
        "url", ["https://example.org/hook", "http://hooks.slack.com/x", "hooks.slack.com/x"]
    )
    def test_slack_must_be_an_incoming_webhook(self, url: str) -> None:
        with pytest.raises(ValidationError, match="notify_slack_webhook_url") as raised:
            Settings(notify_slack_webhook_url=SecretStr(url))
        assert url not in str(raised.value)

    @pytest.mark.parametrize(
        ("url", "ok"),
        [
            ("https://example.org/hook", True),
            ("http://localhost:8099/argus", True),
            ("http://127.0.0.1/argus", True),
            ("http://example.org/hook", False),
            ("ftp://example.org/hook", False),
            ("localhost:8099", False),
        ],
    )
    def test_the_generic_webhook(self, url: str, ok: bool) -> None:
        if ok:
            assert Settings(notify_webhook_url=SecretStr(url)).notify_webhook_url
        else:
            with pytest.raises(ValidationError, match="notify_webhook_url") as raised:
                Settings(notify_webhook_url=SecretStr(url))
            assert url not in str(raised.value)

    @pytest.mark.parametrize(
        "url",
        ["argus.example.org", "ftp://argus.example.org", "https://u:p@argus.example.org"],
    )
    def test_the_public_address(self, url: str) -> None:
        with pytest.raises(ValidationError, match="public_base_url"):
            Settings(public_base_url=url)

    def test_the_urls_are_secrets(self) -> None:
        s = _settings()
        assert "notarealslacktoken" not in repr(s)
        assert "notarealslacktoken" not in s.model_dump_json()


# ── Through the runner ────────────────────────────────────────────────────────


class TestThroughTheRunner:
    @pytest.fixture()
    def incident_id(self, db_session: Session) -> str:
        incident = Incident(pod_name="frozen-specter", namespace="default")
        db_session.add(incident)
        db_session.commit()
        return incident.id

    @staticmethod
    def _clients(settings: Settings, recorder: Recorder) -> Clients:
        return Clients(
            kubernetes=FakeKubernetesClient(settings),
            metrics=FakeMetricsClient(settings),
            notifier=Notifier(settings, recorder.transport),
        )

    @staticmethod
    def _status(engine: Engine, incident_id: str) -> IncidentStatus:
        with Session(engine) as session:
            incident = session.get(Incident, incident_id)
            assert incident is not None
            return incident.status

    @pytest.mark.anyio
    async def test_waiting_for_approval_sends_a_message(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        medium_risk_proposal: None,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        settings = tmp_settings.model_copy(update=_settings().model_dump(include=_URLS))
        recorder = Recorder()

        await run_agent(
            incident_id,
            "frozen-specter",
            "default",
            settings,
            clients=self._clients(settings, recorder),
        )

        assert self._status(db_engine, incident_id) is IncidentStatus.awaiting_approval
        types = [e.type for e in published_events()]
        assert types[-3:] == ["awaiting_approval", "notification_sent", "notification_sent"]
        assert recorder.body("localhost")["status"] == "awaiting_approval"

    @pytest.mark.anyio
    async def test_a_resolved_incident_sends_nothing(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        settings = tmp_settings.model_copy(update=_settings().model_dump(include=_URLS))
        recorder = Recorder()

        await run_agent(
            incident_id,
            "frozen-specter",
            "default",
            settings,
            clients=self._clients(settings, recorder),
        )

        assert self._status(db_engine, incident_id) is IncidentStatus.resolved
        assert recorder.requests == []
        assert not any(e.type.startswith("notification") for e in published_events())

    @pytest.mark.anyio
    async def test_a_failed_run_sends_a_message_and_a_failed_message_changes_nothing(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        settings = tmp_settings.model_copy(update=_settings().model_dump(include=_URLS))
        recorder = Recorder(lambda request: httpx.Response(503))

        # An unwatched namespace makes the run fail.
        await run_agent(
            incident_id,
            "frozen-specter",
            "kube-system",
            settings,
            clients=self._clients(settings, recorder),
        )

        assert self._status(db_engine, incident_id) is IncidentStatus.failed
        events = published_events()
        failed = [e.payload for e in events if e.type == "notification_failed"]
        assert sorted(failed, key=lambda p: p["channel"]) == [
            {"channel": "slack", "kind": "HTTP 503"},
            {"channel": "webhook", "kind": "HTTP 503"},
        ]
        assert [e.type for e in events].index("error") < [e.type for e in events].index(
            "notification_failed"
        )


_URLS = {"notify_slack_webhook_url", "notify_webhook_url", "public_base_url"}


# ── Property 6: a notification cannot leak or block ───────────────────────────

_SECRETS = st.sampled_from(
    [
        "password=hunter2",
        "Authorization: Bearer notarealtoken0123456789",
        "postgres://admin:hunter2pass@db.internal:5432/app",
        "api_key=notarealkey0123456789abcdef",
    ]
)
_TEXT = st.lists(st.one_of(st.text(max_size=120), _SECRETS), max_size=8).map(" ".join)


def _answer(kind: str) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        if kind == "raise":
            raise httpx.ReadError("connection reset")
        if kind == "boom":
            raise RuntimeError("anything at all")
        return httpx.Response(int(kind), text="whatever the endpoint says")

    return handler


@h_settings(max_examples=150, deadline=None)
@given(
    cause=_TEXT,
    deployment=st.sampled_from(["memory-zombie", "web-<b>&", "frozen-specter"]),
    status=st.sampled_from(["awaiting_approval", "escalated", "failed", "resolved"]),
    answer=st.sampled_from(["200", "204", "301", "400", "500", "raise", "boom"]),
)
def test_property_6_a_notification_cannot_leak_or_block(
    cause: str, deployment: str, status: str, answer: str
) -> None:
    recorder = Recorder(_answer(answer))
    notifier = Notifier(_settings(), recorder.transport)
    facts = _facts(root_cause=cause, deployment=deployment, status=status)

    outcomes = asyncio.run(notifier.notify(facts))  # must not raise

    assert len(outcomes) == (2 if status != "resolved" else 0)
    for request in recorder.requests:
        sent = request.content.decode("utf-8")
        payload = json.loads(sent)
        text = payload.get("text") or payload["root_cause"]
        assert redact_secrets(text) == text
        assert len(sent) <= 4000
    for outcome in outcomes:
        assert "notarealslacktoken" not in repr(outcome)
