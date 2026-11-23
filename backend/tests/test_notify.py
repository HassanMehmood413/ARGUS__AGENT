"""Tests for notifications (Phase 4, P4-T08, P4-T11).  HTTP is mocked; nothing
leaves the machine.

Covers:
- The bodies: the message in Slack mrkdwn (headline and labels in bold, the
  ask line, the link) and the generic JSON (the R8 fields, the headline and the
  whole message as text); Slack's control characters escaped.  What a message
  says is tested in test_messages.py.
- Sending: for every status a message is sent for, only to configured
  channels; both channels at once; no redirect followed.
- Failures by kind only (HTTP status, error class, timeout); notify never raises.
- The notification URLs never reach the logs, also with INFO logging on for the
  HTTP client; other requests are logged as before.
- Settings: what each URL may be, and errors that never repeat a secret.
- Through the runner: a run that waits for approval, ends (here a dry run) or
  fails sends its message after the incident is stored; a failed message is an
  event and changes nothing else.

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
from app.integrations.messages import Line, Message, compose
from app.integrations.notify import (
    ASK,
    HIDDEN_URL,
    NOTIFIED_STATUSES,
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


CAUSE = "memory-zombie is killed by the kernel for exceeding its memory limit."
RAISE = "from 64Mi to 128Mi"


def _message(**overrides: Any) -> Message:
    values: dict[str, Any] = {
        "incident_id": "inc-1",
        "status": "awaiting_approval",
        "app": "memory-zombie",
        "namespace": "crypt",
        "severity": "high",
        "risk": "medium",
        "root_cause": CAUSE,
        "kind": "approval",
        "headline": "🟡 memory-zombie in crypt needs your OK",
        "lines": (
            Line("What happened", CAUSE),
            Line("What I want to do", f"Raise the memory limit of container app {RAISE}."),
            Line("", "One more sentence."),
        ),
        "asks": True,
        **overrides,
    }
    return Message(**values)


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
        body = Notifier(_settings()).slack_body(_message())
        assert body == {
            "text": (
                "*🟡 memory-zombie in crypt needs your OK*\n"
                f"*What happened:* {CAUSE}\n"
                "*What I want to do:* Raise the memory limit of container app from 64Mi "
                "to 128Mi.\n"
                "One more sentence.\n"
                f"{ASK}\n"
                "<https://argus.example.org/incidents/inc-1|Open the case file>"
            )
        }

    def test_generic_webhook(self) -> None:
        message = _message(status="escalated", risk=None, asks=False)
        body = Notifier(_settings()).webhook_body(message)
        assert body == {
            "incident_id": "inc-1",
            "status": "escalated",
            "deployment": "memory-zombie",
            "namespace": "crypt",
            "severity": "high",
            "risk": None,
            "root_cause": CAUSE,
            "url": "https://argus.example.org/incidents/inc-1",
            "headline": "🟡 memory-zombie in crypt needs your OK",
            "text": message.plain("https://argus.example.org/incidents/inc-1"),
        }

    def test_a_message_that_does_not_ask_has_no_ask_line(self) -> None:
        text = Notifier(_settings()).slack_body(_message(asks=False))["text"]
        assert ASK not in text

    def test_slack_control_characters_are_escaped(self) -> None:
        cause = "Look at <https://evil.example|this> & tell <!channel>"
        message = _message(
            headline="<!here> web-<b>&",
            lines=(Line("What <happened>", cause), Line("", "<@U123> & more")),
        )
        text = Notifier(_settings()).slack_body(message)["text"]
        assert "*&lt;!here&gt; web-&lt;b&gt;&amp;*" in text
        assert "*What &lt;happened&gt;:* " in text
        assert "&lt;https://evil.example|this&gt; &amp; tell &lt;!channel&gt;" in text
        assert "&lt;@U123&gt; &amp; more" in text
        assert "<!channel>" not in text
        assert "<!here>" not in text

    def test_the_link_uses_the_public_address(self) -> None:
        notifier = Notifier(_settings(public_base_url="http://localhost:5173/"))
        assert notifier.link("abc") == "http://localhost:5173/incidents/abc"


# ── Sending ───────────────────────────────────────────────────────────────────


class TestSending:
    @pytest.mark.anyio
    async def test_both_channels_get_their_body(self) -> None:
        recorder = Recorder()
        outcomes = await Notifier(_settings(), recorder.transport).notify(_message())

        assert sorted(outcomes, key=lambda o: o.channel) == [
            Outcome("slack", sent=True),
            Outcome("webhook", sent=True),
        ]
        assert recorder.body("hooks.slack.com")["text"].startswith("*🟡 memory-zombie")
        assert recorder.body("localhost")["incident_id"] == "inc-1"
        assert all(r.method == "POST" for r in recorder.requests)
        assert all(r.headers["content-type"] == "application/json" for r in recorder.requests)

    def test_the_statuses_a_message_is_sent_for(self) -> None:
        expected = {"awaiting_approval", "escalated", "failed", "resolved", "rejected"}
        assert expected == NOTIFIED_STATUSES

    @pytest.mark.anyio
    @pytest.mark.parametrize("status", sorted(NOTIFIED_STATUSES))
    async def test_every_status_a_message_is_sent_for(self, status: str) -> None:
        recorder = Recorder()
        await Notifier(_settings(), recorder.transport).notify(_message(status=status))
        assert len(recorder.requests) == 2

    @pytest.mark.anyio
    @pytest.mark.parametrize("status", ["pending", "investigating", "fixing", "verifying"])
    async def test_nothing_while_a_run_is_going(self, status: str) -> None:
        recorder = Recorder()
        notifier = Notifier(_settings(), recorder.transport)
        assert await notifier.notify(_message(status=status)) == []
        assert recorder.requests == []

    @pytest.mark.anyio
    async def test_only_configured_channels(self) -> None:
        recorder = Recorder()
        notifier = Notifier(_settings(notify_slack_webhook_url=SecretStr("")), recorder.transport)
        assert notifier.channels == ["webhook"]
        assert [o.channel for o in await notifier.notify(_message())] == ["webhook"]

        nothing = Notifier(Settings(), recorder.transport)
        assert nothing.channels == []
        assert await nothing.notify(_message()) == []

    @pytest.mark.anyio
    async def test_a_redirect_is_not_followed(self) -> None:
        recorder = Recorder(
            lambda request: httpx.Response(302, headers={"location": "https://elsewhere.example"})
        )
        outcomes = await Notifier(_settings(), recorder.transport).notify(_message())
        assert {o.kind for o in outcomes} == {"HTTP 302"}
        assert len(recorder.requests) == 2


# ── Failures ──────────────────────────────────────────────────────────────────


class TestFailures:
    @pytest.mark.anyio
    async def test_an_error_status_is_reported_by_its_code(self) -> None:
        recorder = Recorder(lambda request: httpx.Response(500, text=f"no {request.url}"))
        outcomes = await Notifier(_settings(), recorder.transport).notify(_message())
        assert {(o.sent, o.kind) for o in outcomes} == {(False, "HTTP 500")}

    @pytest.mark.anyio
    async def test_a_connection_error_is_reported_by_its_class(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"refused: {request.url}")

        outcomes = await Notifier(_settings(), Recorder(refuse).transport).notify(_message())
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
        outcomes = await notifier.notify(_message())
        assert {(o.sent, o.kind) for o in outcomes} == {(False, "TimeoutError")}

    @pytest.mark.anyio
    async def test_the_secret_url_is_never_in_an_outcome(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"refused: {request.url}")

        outcomes = await Notifier(_settings(), Recorder(refuse).transport).notify(_message())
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

        await Notifier(_settings(), recorder.transport).notify(_message())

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
        db_session: Session,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        """memory-zombie of the fake cluster: out of memory, a medium-risk fix."""
        incident = Incident(pod_name="memory-zombie", namespace="crypt")
        db_session.add(incident)
        db_session.commit()
        settings = tmp_settings.model_copy(
            update={**_settings().model_dump(include=_URLS), "watched_namespaces": ["crypt"]}
        )
        recorder = Recorder()

        await run_agent(
            incident.id,
            "memory-zombie",
            "crypt",
            settings,
            clients=self._clients(settings, recorder),
        )

        assert self._status(db_engine, incident.id) is IncidentStatus.awaiting_approval
        types = [e.type for e in published_events()]
        assert types[-3:] == ["awaiting_approval", "notification_sent", "notification_sent"]
        body = recorder.body("localhost")
        assert body["status"] == "awaiting_approval"
        assert body["headline"] == "🟡 memory-zombie in crypt needs your OK"
        assert "\nWhy I ask: A memory limit change is medium risk" in body["text"]

    @pytest.mark.anyio
    async def test_a_run_that_ends_says_what_was_done(
        self,
        incident_id: str,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        """The restart is low risk, so it runs by itself: here as a dry run."""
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
        body = recorder.body("localhost")
        assert body["status"] == "resolved"
        assert body["headline"] == "🧪 Dry run for frozen-specter in default"
        assert "\nWhat I would have done: Restart frozen-specter" in body["text"]
        types = [e.type for e in published_events()]
        assert types[-2:] == ["notification_sent", "notification_sent"]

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


_TELEGRAM_TOKEN = "".join(["4242424242", ":", "notarealtelegramtoken", "0" * 15])


def _incident_with(text: str, deployment: str, status: str) -> Incident:
    """An incident whose every free text is *text*."""
    decided = status in {"rejected", "resolved"}
    return Incident(
        id="inc-1",
        pod_name=deployment,
        namespace="crypt",
        deployment_name=deployment,
        status=IncidentStatus(status),
        diagnosis=json.dumps(
            {
                "root_cause": text,
                "confidence": 0.9,
                "escalation_reason": text,
                "proposed_actions": [{"type": "restart_deployment", "parameters": {}}],
            }
        ),
        actions=json.dumps(
            [{"name": "restart_deployment", "params": {}, "status": "failed", "message": text}]
        )
        if status == "failed"
        else None,
        decision="rejected" if decided else None,
        decided_by=text[:80] or None,
        decision_reason=text if decided else None,
    )


@h_settings(max_examples=150, deadline=None)
@given(
    text=_TEXT,
    deployment=st.sampled_from(["memory-zombie", "web-<b>&", "frozen-specter"]),
    status=st.sampled_from([*sorted(NOTIFIED_STATUSES), "investigating"]),
    answer=st.sampled_from(["200", "204", "301", "400", "500", "raise", "boom"]),
)
def test_property_6_a_notification_cannot_leak_or_block(
    text: str, deployment: str, status: str, answer: str
) -> None:
    recorder = Recorder(_answer(answer))
    settings = _settings(
        telegram_bot_token=SecretStr(_TELEGRAM_TOKEN), telegram_chat_id="5550001"
    )
    notifier = Notifier(settings, recorder.transport)
    message = compose(_incident_with(text, deployment, status), settings)

    if message is None:
        assert status == "investigating"
        return
    outcomes = asyncio.run(notifier.notify(message, reply_to=7))  # must not raise

    assert len(outcomes) == 3
    assert {request.url.host for request in recorder.requests} == {
        "hooks.slack.com",
        "localhost",
        "api.telegram.org",
    }
    for request in recorder.requests:
        sent = request.content.decode("utf-8")
        payload = json.loads(sent)
        for value in (payload.get("text"), payload.get("root_cause"), payload.get("headline")):
            if value:
                assert redact_secrets(value) == value
        assert len(sent) <= 8000
    for outcome in outcomes:
        assert "notarealslacktoken" not in repr(outcome)
