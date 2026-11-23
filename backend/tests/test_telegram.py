"""Tests for Telegram as a channel (Phase 4, P4-T12, R12).  The Bot API is an
``httpx.MockTransport``; nothing leaves the machine.

Covers:
- Settings: the token's shape, the chat id, the approver ids; the startup
  check (a token without a chat stops the application); secrets stay secret.
- Who may decide: approvals_possible, is_approver; the buttons' data.
- The text in Telegram's HTML: bold headline and labels, everything escaped.
- Sending: the sendMessage call (chat, HTML mode, no link preview, buttons
  only when someone can press them, the reply to the first message), the
  outcome with the message id, failures by kind only.
- The token never reaches a log line, whatever the call and its result.
- Through the runner: the request with buttons, then, after the decision,
  the reply in the same thread.
- make telegram-check: finds the chat, sends the test message, never prints
  the token.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.api.agent import resume_agent, run_agent
from app.api.stream import AgentEvent
from app.config import Settings, validate_telegram_settings
from app.db.models import Incident, IncidentEvent, IncidentStatus
from app.integrations.clients import Clients
from app.integrations.hidden_urls import HIDDEN_URL, hide_url_prefix
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.messages import Line, Message
from app.integrations.notify import ASK, Notifier, Outcome
from app.integrations.prometheus import FakeMetricsClient
from app.integrations.telegram import (
    TelegramBot,
    TelegramError,
    approvals_possible,
    button_data,
    is_approver,
    parse_button,
    telegram_text,
)

# The shape of a bot token, built so that no secret scanner mistakes it for one.
TOKEN = "".join(["4242424242", ":", "notarealtelegramtoken", "0" * 15])
SECRET_PART = TOKEN.split(":")[1]
CHAT = "5550001"
GROUP = "-1005550001"
INCIDENT = "0b6c3a7e-1f2d-4c5b-9a8e-7d6c5b4a3f21"
LINK = f"https://argus.example.org/incidents/{INCIDENT}"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "telegram_bot_token": SecretStr(TOKEN),
        "telegram_chat_id": CHAT,
        "public_base_url": "https://argus.example.org",
        **overrides,
    }
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def _message(**overrides: Any) -> Message:
    values: dict[str, Any] = {
        "incident_id": INCIDENT,
        "status": "awaiting_approval",
        "app": "memory-zombie",
        "namespace": "crypt",
        "severity": "high",
        "risk": "medium",
        "root_cause": "It ran out of memory.",
        "kind": "approval",
        "headline": "🟡 memory-zombie in crypt needs your OK",
        "lines": (
            Line("What happened", "It ran out of memory."),
            Line("What I want to do", "Raise the memory limit of container app."),
        ),
        "asks": True,
        **overrides,
    }
    return Message(**values)


class FakeTelegram:
    """The Bot API: records each call and answers as Telegram does."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.paths: list[str] = []
        self.next_id = 100
        self.answers: dict[str, Callable[[dict[str, Any]], httpx.Response]] = {}
        self.updates: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        self.paths.append(request.url.path)
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        self.calls.append((method, body))
        if method in self.answers:
            return self.answers[method](body)
        if method == "sendMessage":
            self.next_id += 1
            result = {"message_id": self.next_id, "chat": {"id": body["chat_id"]}}
            return httpx.Response(200, json={"ok": True, "result": result})
        if method == "getUpdates":
            updates, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": updates})
        if method == "getMe":
            me = {"id": 4242424242, "is_bot": True, "first_name": "Argus", "username": "argus_bot"}
            return httpx.Response(200, json={"ok": True, "result": me})
        return httpx.Response(200, json={"ok": True, "result": True})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def sent(self) -> list[dict[str, Any]]:
        return [body for method, body in self.calls if method == "sendMessage"]


def _refuse(status: int, description: str = "Bad Request: chat not found", **extra: Any) -> Any:
    def answer(body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(
            status, json={"ok": False, "error_code": status, "description": description, **extra}
        )

    return answer


# ── Settings ──────────────────────────────────────────────────────────────────


class TestSettings:
    def test_defaults_mean_no_telegram(self) -> None:
        s = Settings(_env_file=None)  # type: ignore[call-arg]
        assert s.telegram_bot_token.get_secret_value() == ""
        assert (s.telegram_chat_id, s.telegram_approver_ids) == ("", [])
        assert "telegram" not in Notifier(s).channels

    @pytest.mark.parametrize(
        "token",
        [
            "not-a-token",
            "4242424242:short",
            f"https://api.telegram.org/bot{TOKEN}/",
            f"'{TOKEN}'",
            f"bot{TOKEN}",
        ],
    )
    def test_the_token_must_have_its_shape(self, token: str) -> None:
        with pytest.raises(ValidationError, match="telegram_bot_token") as raised:
            _settings(telegram_bot_token=SecretStr(token))
        assert SECRET_PART not in str(raised.value)
        assert token not in str(raised.value)

    def test_the_token_is_a_secret(self) -> None:
        s = _settings()
        assert SECRET_PART not in repr(s)
        assert SECRET_PART not in s.model_dump_json()

    @pytest.mark.parametrize(
        ("chat", "ok"),
        [
            ("5550001", True),
            ("-1005550001", True),
            (" 5550001 ", True),
            ("@argus_channel", False),
            ("0", False),
            ("12a", False),
            ("+5550001", False),
        ],
    )
    def test_the_chat_is_a_whole_number(self, chat: str, ok: bool) -> None:
        if ok:
            assert _settings(telegram_chat_id=chat).telegram_chat_id == chat.strip()
        else:
            with pytest.raises(ValidationError, match="telegram_chat_id"):
                _settings(telegram_chat_id=chat)

    @pytest.mark.parametrize(
        ("value", "expected"), [("1, 2", [1, 2]), ("[3]", [3]), ("", []), ("77", [77])]
    )
    def test_approver_ids_from_the_environment(self, value: str, expected: list[int]) -> None:
        assert _settings(telegram_approver_ids=value).telegram_approver_ids == expected

    @pytest.mark.parametrize("value", ["0", "-5", "abc", "1, x"])
    def test_approver_ids_must_be_user_ids(self, value: str) -> None:
        with pytest.raises(ValidationError, match="telegram_approver_ids"):
            _settings(telegram_approver_ids=value)

    def test_a_token_without_a_chat_stops_the_application(self) -> None:
        with pytest.raises(ValueError, match="make telegram-check") as raised:
            validate_telegram_settings(_settings(telegram_chat_id=""))
        assert SECRET_PART not in str(raised.value)

    def test_a_chat_without_a_token_is_a_warning(self) -> None:
        warnings = validate_telegram_settings(_settings(telegram_bot_token=SecretStr("")))
        assert warnings == [
            "TELEGRAM_CHAT_ID is set without TELEGRAM_BOT_TOKEN: no Telegram messages."
        ]

    def test_a_group_without_approvers_is_a_warning(self) -> None:
        (warning,) = validate_telegram_settings(_settings(telegram_chat_id=GROUP))
        assert "nobody can approve in Telegram" in warning
        assert validate_telegram_settings(
            _settings(telegram_chat_id=GROUP, telegram_approver_ids="7")
        ) == []
        assert validate_telegram_settings(_settings()) == []


# ── Who may decide ────────────────────────────────────────────────────────────


class TestWhoDecides:
    def test_in_a_private_chat_its_owner(self) -> None:
        s = _settings()
        assert approvals_possible(s)
        assert is_approver(s, chat_id=5550001, user_id=5550001)
        assert not is_approver(s, chat_id=5550001, user_id=5550002)
        assert not is_approver(s, chat_id=5550002, user_id=5550002)

    def test_in_a_group_only_the_listed_people(self) -> None:
        nobody = _settings(telegram_chat_id=GROUP)
        assert not approvals_possible(nobody)
        assert not is_approver(nobody, chat_id=-1005550001, user_id=7)

        listed = _settings(telegram_chat_id=GROUP, telegram_approver_ids="7, 8")
        assert approvals_possible(listed)
        assert is_approver(listed, chat_id=-1005550001, user_id=8)
        assert not is_approver(listed, chat_id=-1005550001, user_id=9)
        assert not is_approver(listed, chat_id=5550001, user_id=7)  # another chat

    def test_a_list_also_limits_a_private_chat(self) -> None:
        s = _settings(telegram_approver_ids="7")
        assert not is_approver(s, chat_id=5550001, user_id=5550001)
        assert is_approver(s, chat_id=5550001, user_id=7)

    def test_without_telegram_nobody(self) -> None:
        s = _settings(telegram_bot_token=SecretStr(""), telegram_chat_id="")
        assert not approvals_possible(s)
        assert not is_approver(s, chat_id=5550001, user_id=5550001)

    def test_the_buttons_name_a_decision_and_an_incident(self) -> None:
        for decision in ("approve", "reject"):
            data = button_data(decision, INCIDENT)  # type: ignore[arg-type]
            assert len(data.encode()) <= 64
            assert parse_button(data) == (decision, INCIDENT)

    @pytest.mark.parametrize(
        "data",
        [
            None,
            42,
            "",
            f"approved:{INCIDENT}",
            f"approve:{INCIDENT}x",
            f"approve:{INCIDENT.upper()}",
            "approve:../../etc/passwd",
            f"reject:{INCIDENT[:-1]}",
            f" approve:{INCIDENT}",
        ],
    )
    def test_anything_else_is_not_a_button(self, data: object) -> None:
        assert parse_button(data) is None


# ── The text ──────────────────────────────────────────────────────────────────


class TestText:
    def test_html_with_the_headline_and_labels_in_bold(self) -> None:
        text = telegram_text(_message(asks=False), LINK)
        assert text == (
            "<b>🟡 memory-zombie in crypt needs your OK</b>\n"
            "\n"
            "<b>What happened:</b> It ran out of memory.\n"
            "<b>What I want to do:</b> Raise the memory limit of container app.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_everything_is_escaped(self) -> None:
        message = _message(
            headline="<b>web</b> & <i>",
            lines=(Line("What <happened>", "a < b && c > d <a href='x'>"),),
        )
        text = telegram_text(message, "https://argus.example.org/incidents/a&b<c>", ask="<ask>")
        assert "<b>&lt;b&gt;web&lt;/b&gt; &amp; &lt;i&gt;</b>" in text
        line = "<b>What &lt;happened&gt;:</b> a &lt; b &amp;&amp; c &gt; d &lt;a href='x'&gt;"
        assert line in text
        assert "&lt;ask&gt;" in text
        assert text.endswith("Case file: https://argus.example.org/incidents/a&amp;b&lt;c&gt;")
        assert text.count("<b>") == 2

    def test_buttons_when_the_owner_of_the_chat_can_press_them(self) -> None:
        body = Notifier(_settings()).telegram_body(_message())
        assert body["reply_markup"] == {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve", "callback_data": f"approve:{INCIDENT}"},
                    {"text": "❌ Reject", "callback_data": f"reject:{INCIDENT}"},
                ]
            ]
        }
        assert ASK not in body["text"]

    def test_no_buttons_where_nobody_may_press_them(self) -> None:
        body = Notifier(_settings(telegram_chat_id=GROUP)).telegram_body(_message())
        assert body["reply_markup"] is None
        assert ASK in body["text"]

    def test_no_buttons_on_a_message_that_does_not_ask(self) -> None:
        body = Notifier(_settings()).telegram_body(_message(asks=False))
        assert body["reply_markup"] is None
        assert ASK not in body["text"]


# ── Sending ───────────────────────────────────────────────────────────────────


class TestSending:
    @pytest.mark.anyio
    async def test_the_send_message_call(self) -> None:
        api = FakeTelegram()
        notifier = Notifier(_settings(), api.transport)
        assert notifier.channels == ["telegram"]

        outcomes = await notifier.notify(_message(), reply_to=77)

        assert outcomes == [Outcome("telegram", sent=True, message_id=101)]
        assert api.paths == [f"/bot{TOKEN}/sendMessage"]
        (body,) = api.sent()
        assert body["chat_id"] == 5550001
        assert body["parse_mode"] == "HTML"
        assert body["link_preview_options"] == {"is_disabled": True}
        assert body["text"].startswith("<b>🟡 memory-zombie in crypt needs your OK</b>")
        assert len(body["reply_markup"]["inline_keyboard"][0]) == 2
        assert body["reply_parameters"] == {"message_id": 77, "allow_sending_without_reply": True}

    @pytest.mark.anyio
    async def test_a_first_message_replies_to_nothing(self) -> None:
        api = FakeTelegram()
        await Notifier(_settings(), api.transport).notify(_message(asks=False))
        (body,) = api.sent()
        assert "reply_parameters" not in body
        assert "reply_markup" not in body

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("answer", "kind"),
        [
            (_refuse(400), "HTTP 400"),
            (_refuse(403, "Forbidden: bot was blocked by the user"), "HTTP 403"),
            (_refuse(429, "Too Many Requests", parameters={"retry_after": 3}), "HTTP 429"),
            (lambda body: httpx.Response(200, json={"ok": False}), "not ok"),
            (lambda body: httpx.Response(200, text="<html>gateway</html>"), "not ok"),
            (lambda body: httpx.Response(200, json={"ok": True, "result": {}}), "not ok"),
            (
                lambda body: httpx.Response(302, headers={"location": "https://x.example"}),
                "HTTP 302",
            ),
        ],
    )
    async def test_failures_by_kind_only(
        self, answer: Callable[[dict[str, Any]], httpx.Response], kind: str
    ) -> None:
        api = FakeTelegram()
        api.answers["sendMessage"] = answer
        (outcome,) = await Notifier(_settings(), api.transport).notify(_message())
        assert outcome == Outcome("telegram", sent=False, kind=kind)
        assert "chat not found" not in repr(outcome)
        assert SECRET_PART not in repr(outcome)

    @pytest.mark.anyio
    async def test_a_network_error(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"cannot reach {request.url}")

        (outcome,) = await Notifier(_settings(), httpx.MockTransport(refuse)).notify(_message())
        assert outcome == Outcome("telegram", sent=False, kind="ConnectError")

    @pytest.mark.anyio
    async def test_an_error_carries_no_address_and_no_cause(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"cannot reach {request.url}")

        bot = TelegramBot(TOKEN, httpx.MockTransport(refuse))
        with pytest.raises(TelegramError) as raised:
            await bot.send(5550001, "hello")
        assert raised.value.kind == "ConnectError"
        assert SECRET_PART not in str(raised.value)
        assert raised.value.__cause__ is None
        assert raised.value.__suppress_context__

    @pytest.mark.anyio
    async def test_429_says_how_long_to_wait(self) -> None:
        api = FakeTelegram()
        api.answers["getUpdates"] = _refuse(429, "Too Many Requests", parameters={"retry_after": 7})
        with pytest.raises(TelegramError) as raised:
            await TelegramBot(TOKEN, api.transport).updates(offset=None, wait_seconds=1)
        assert (raised.value.status, raised.value.retry_after) == (429, 7.0)

    @pytest.mark.anyio
    async def test_slack_and_the_webhook_are_unaffected(self) -> None:
        api = FakeTelegram()
        seen: list[str] = []

        def route(request: httpx.Request) -> httpx.Response:
            if request.url.host == "api.telegram.org":
                return api(request)
            seen.append(request.url.host)
            return httpx.Response(200)

        settings = _settings(
            notify_slack_webhook_url=SecretStr("https://hooks.slack.com/services/T0/B0/notreal"),
            notify_webhook_url=SecretStr("http://localhost:8099/argus"),
        )
        outcomes = await Notifier(settings, httpx.MockTransport(route)).notify(_message())
        assert sorted(o.channel for o in outcomes if o.sent) == ["slack", "telegram", "webhook"]
        assert sorted(seen) == ["hooks.slack.com", "localhost"]


# ── The token never reaches a log line ────────────────────────────────────────


class TestLogs:
    @pytest.mark.anyio
    @pytest.mark.parametrize("status", [200, 400, 500])
    async def test_the_token_stays_out_of_the_http_clients_log(
        self, caplog: pytest.LogCaptureFixture, status: int
    ) -> None:
        caplog.set_level(logging.DEBUG)
        api = FakeTelegram()
        if status != 200:
            api.answers["sendMessage"] = _refuse(status, f"error mentioning bot{TOKEN}")

        await Notifier(_settings(), api.transport).notify(_message())

        assert SECRET_PART not in caplog.text
        requests = [r.getMessage() for r in caplog.records if r.name == "httpx"]
        assert requests
        assert all(HIDDEN_URL in line for line in requests)

    @pytest.mark.anyio
    async def test_a_failed_call_logs_its_kind_only(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.INFO)

        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(f"cannot reach {request.url}")

        await Notifier(_settings(), httpx.MockTransport(refuse)).notify(_message())

        assert "Notification to telegram failed: ConnectError" in caplog.text
        assert SECRET_PART not in caplog.text

    def test_any_address_under_a_hidden_prefix_is_hidden_wherever_it_appears(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO)
        prefix = "https://secret.example/hook-0123456789/"
        hide_url_prefix(prefix)
        log = logging.getLogger("httpx")

        log.info("HTTP Request: %s %s", "POST", httpx.URL(prefix + "sendMessage?x=1"))
        log.info(f"inline {prefix}getUpdates and more")  # noqa: G004 - the point of the test
        log.info("other %s", "https://prometheus.test:9090/api/v1/query")

        assert "hook-0123456789" not in caplog.text
        assert caplog.text.count(HIDDEN_URL) == 2
        assert "https://prometheus.test:9090/api/v1/query" in caplog.text


# ── Through the runner: a request, a decision, a reply in the thread ──────────


class TestThread:
    @pytest.mark.anyio
    async def test_the_decision_is_answered_in_the_same_thread(
        self,
        db_session: Session,
        db_engine: Engine,
        tmp_settings: Settings,
        published_events: Callable[[], list[AgentEvent]],
    ) -> None:
        incident = Incident(pod_name="memory-zombie", namespace="crypt")
        db_session.add(incident)
        db_session.commit()
        settings = tmp_settings.model_copy(
            update={
                "watched_namespaces": ["crypt"],
                "telegram_bot_token": SecretStr(TOKEN),
                "telegram_chat_id": CHAT,
                "public_base_url": "https://argus.example.org",
            }
        )
        api = FakeTelegram()
        clients = Clients(
            kubernetes=FakeKubernetesClient(settings),
            metrics=FakeMetricsClient(settings),
            notifier=Notifier(settings, api.transport),
        )

        await run_agent(incident.id, "memory-zombie", "crypt", settings, clients=clients)

        (asked,) = api.sent()
        assert asked["text"].startswith("<b>🟡 memory-zombie in crypt needs your OK</b>")
        assert asked["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == (
            f"approve:{incident.id}"
        )
        assert "reply_parameters" not in asked
        sent = [e.payload for e in published_events() if e.type == "notification_sent"]
        assert sent == [{"channel": "telegram", "message_id": 101}]

        with Session(db_engine) as session:
            stored = session.get(Incident, incident.id)
            assert stored is not None
            stored.status = IncidentStatus.investigating
            stored.decision = "approved"
            stored.decided_by = "Ada (Telegram)"
            session.add(stored)
            session.commit()
        await resume_agent(
            incident.id, "approved", None, settings, clients=clients, approver="Ada (Telegram)"
        )

        asked_again, told = api.sent()
        assert asked_again == asked
        assert told["reply_parameters"] == {"message_id": 101, "allow_sending_without_reply": True}
        assert "reply_markup" not in told
        assert told["text"].startswith("<b>🧪 Dry run for memory-zombie in crypt</b>")
        assert "Ada (Telegram) approved it." in told["text"]
        with Session(db_engine) as session:
            payloads = [
                json.loads(e.payload)
                for e in session.exec(
                    select(IncidentEvent).where(IncidentEvent.incident_id == incident.id)
                )
                if e.type == "notification_sent"
            ]
        assert payloads == [
            {"channel": "telegram", "message_id": 101},
            {"channel": "telegram", "message_id": 102},
        ]


# ── make telegram-check ───────────────────────────────────────────────────────

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "telegram_check.py"


def _script() -> ModuleType:
    if "telegram_check" in sys.modules:
        return sys.modules["telegram_check"]
    spec = importlib.util.spec_from_file_location("telegram_check", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["telegram_check"] = module
    spec.loader.exec_module(module)
    return module


class TestCheckScript:
    def _run(self, api: FakeTelegram, monkeypatch: pytest.MonkeyPatch, **env: str) -> int:
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(_script(), "WAIT_SECONDS", 2)
        code: int = asyncio.run(_script().check(api.transport))
        return code

    def test_without_a_token_it_says_how_to_get_one(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._run(FakeTelegram(), monkeypatch) == 1
        assert "@BotFather" in capsys.readouterr().out

    def test_it_lists_the_chats_that_wrote_to_the_bot(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        api = FakeTelegram()
        api.updates = [
            {
                "update_id": 1,
                "message": {
                    "message_id": 1,
                    "chat": {"id": 5550001, "type": "private", "first_name": "Ada"},
                    "text": "/start",
                },
            }
        ]

        assert self._run(api, monkeypatch, TELEGRAM_BOT_TOKEN=TOKEN) == 0

        out = capsys.readouterr().out
        assert "Bot: @argus_bot (Argus)" in out
        assert "5550001  (private)  Ada" in out
        assert SECRET_PART not in out
        (updates,) = [body for method, body in api.calls if method == "getUpdates"]
        assert "offset" not in updates  # nothing is marked as read

    def test_it_sends_the_test_message(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        api = FakeTelegram()
        assert self._run(api, monkeypatch, TELEGRAM_BOT_TOKEN=TOKEN, TELEGRAM_CHAT_ID=CHAT) == 0
        out = capsys.readouterr().out
        assert "Test message sent to chat 5550001" in out
        assert "owner of this private chat" in out
        (body,) = api.sent()
        assert body["chat_id"] == 5550001
        assert SECRET_PART not in out

    def test_a_rejected_token(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        api = FakeTelegram()
        api.answers["getMe"] = _refuse(401, "Unauthorized")
        assert self._run(api, monkeypatch, TELEGRAM_BOT_TOKEN=TOKEN) == 1
        out = capsys.readouterr().out
        assert "does not accept this token (HTTP 401)" in out
        assert SECRET_PART not in out

    def test_a_token_of_the_wrong_shape_is_never_printed(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        wrong = "4242424242-" + SECRET_PART
        assert self._run(FakeTelegram(), monkeypatch, TELEGRAM_BOT_TOKEN=wrong) == 1
        out = capsys.readouterr().out
        assert "telegram_bot_token" in out
        assert SECRET_PART not in out
