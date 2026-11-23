"""Tests for approving and rejecting in Telegram (Phase 4, P4-T13, R12.7, R12.8).

Through the whole application with live fixes, on the recorded cluster, with
the Bot API as ``tests.fake_telegram.FakeTelegram``; nothing leaves the
machine.  The presses are read by the application's own long polling, as in
production.

Journeys:
- The owner of the chat approves memory-zombie's fix: the press is answered,
  the buttons go, the approval is answered in the thread, the fix is applied
  and verified, and the result is a reply in the same thread.
- A second press changes nothing and says who decided and when.
- Someone who is not an approver presses: nothing changes.
- A press from another chat, with data that is not Argus's, or for an
  incident that does not exist: nothing changes.
- A rejection in Telegram: nothing is written; the result says who rejected.
- A decision on the dashboard: Telegram's buttons go, and the thread says it.

The wait for presses: Telegram rejecting the token stops it; another reader is
told once; network errors back off up to 60 s; a 429 waits as long as
Telegram asks; every update is read once.

Property 9 (Hypothesis): for any press (any chat, any person, any data, any
incident status), a decision is recorded and the run resumed only when the
chat is TELEGRAM_CHAT_ID, the person is a Telegram approver, the data names an
incident awaiting approval, and no decision was recorded before.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Generator
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import SecretStr
from sqlalchemy import Engine, delete
from sqlmodel import Session

from app.api.deps import ACCESS_CODE_HEADER
from app.api.telegram import NOT_AN_APPROVER, NOT_FOR_THIS_CHAT, TelegramApprovals
from app.config import Settings
from app.db.models import Incident, IncidentEvent, IncidentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.notify import Notifier
from app.integrations.prometheus import FakeMetricsClient
from app.integrations.telegram import TelegramBot, TelegramError
from app.main import create_app
from tests import kube_fixtures as kf
from tests.fake_telegram import CHAT, OWNER, STRANGER, TOKEN, FakeTelegram

CODE = "correct-horse-battery-staple"
WEBHOOK_TOKEN = "webhook-token-for-tests"
WEBHOOK = "/api/v1/webhooks/alertmanager"
UNKNOWN = "0b6c3a7e-1f2d-4c5b-9a8e-7d6c5b4a3f21"
OWNER_NAME = "Ada Lovelace (Telegram)"
THREAD = {"message_id": 101, "allow_sending_without_reply": True}


class Stage:
    """The recorded cluster, the Bot API and the application."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.cluster = kf.RecordedCluster(heals=True)
        self.api = FakeTelegram()
        self.client: TestClient | None = None

    def clients(self, settings: Settings) -> Clients:
        return Clients(
            kubernetes=RealKubernetesClient(
                settings, core_api=self.cluster.core, apps_api=self.cluster.apps
            ),
            metrics=FakeMetricsClient(settings),
            notifier=Notifier(settings, self.api.transport),
        )

    @property
    def http(self) -> TestClient:
        assert self.client is not None
        return self.client

    @property
    def patches(self) -> list[Any]:
        return self.cluster.apps.bodies()

    def alert(self, alertname: str, pod: str) -> str:
        alert = {
            "status": "firing",
            "labels": {
                "alertname": alertname,
                "namespace": kf.NAMESPACE,
                "pod": pod,
                "container": "app",
                "severity": "critical",
            },
            "annotations": {"summary": f"{pod} needs attention"},
            "startsAt": "2026-11-23T10:20:00.000Z",
            "fingerprint": f"{alertname}-{pod}",
        }
        response = self.http.post(
            WEBHOOK,
            json={"version": "4", "status": "firing", "alerts": [alert]},
            headers={"Authorization": f"Bearer {WEBHOOK_TOKEN}"},
        )
        assert response.status_code == 200, response.text
        (incident_id,) = response.json()["created"]
        return str(incident_id)

    def incident(self, incident_id: str) -> dict[str, Any]:
        body: dict[str, Any] = self.http.get(f"/api/v1/incidents/{incident_id}").json()
        return body

    def timeline(self, incident_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = self.http.get(
            f"/api/v1/incidents/{incident_id}/events"
        ).json()
        return events

    def wait(self, condition: Callable[[], bool], what: str, seconds: float = 15.0) -> None:
        """The presses are read by the application's own loop: wait for it."""
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError(f"Timed out waiting for {what}")
            time.sleep(0.02)

    def requested(self, alertname: str = "ArgusContainerOOMKilled") -> str:
        """memory-zombie's fix waits for approval, and Telegram has the request."""
        incident_id = self.alert(alertname, kf.ZOMBIE_POD)
        assert self.incident(incident_id)["status"] == "awaiting_approval"
        (asked,) = self.api.sent()
        keyboard = asked["reply_markup"]["inline_keyboard"][0]
        assert [b["callback_data"] for b in keyboard] == [
            f"approve:{incident_id}",
            f"reject:{incident_id}",
        ]
        return incident_id


def _live(tmp_settings: Settings) -> Settings:
    return tmp_settings.model_copy(
        update={
            "dry_run": False,
            "kubernetes_mode": "real",
            "watched_namespaces": [kf.NAMESPACE],
            "access_code": SecretStr(CODE),
            "webhook_token": SecretStr(WEBHOOK_TOKEN),
            "public_base_url": "http://localhost:5173",
            "verify_stable_seconds": 0,
            "telegram_bot_token": SecretStr(TOKEN),
            "telegram_chat_id": str(CHAT),
        }
    )


@pytest.fixture()
def stage(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Generator[Stage, None, None]:
    stage = Stage(_live(tmp_settings))
    monkeypatch.setattr("app.main.build_clients", stage.clients)
    with TestClient(create_app(stage.settings)) as client:
        stage.client = client
        yield stage


# ── Journeys ──────────────────────────────────────────────────────────────────


def test_an_approval_in_telegram_applies_the_fix(stage: Stage) -> None:
    incident_id = stage.requested()

    press = stage.api.press(f"approve:{incident_id}")
    stage.wait(lambda: len(stage.api.sent()) == 3, "the result in Telegram")

    done = stage.incident(incident_id)
    assert (done["status"], done["decision"], done["decidedBy"]) == (
        "resolved",
        "approved",
        OWNER_NAME,
    )
    (record,) = done["actions"]
    assert record["changes"] == [
        {"field": "container app memory limit", "before": "64Mi", "after": "128Mi"}
    ]
    assert len(stage.patches) == 1
    assert stage.api.answered() == [(press, "Approved. Applying the fix now.")]
    assert stage.api.removed() == [101]

    _, acknowledged, told = stage.api.sent()
    assert acknowledged["text"] == (
        f"<b>✅ Approved by {OWNER_NAME}.</b> Applying the fix now; I will report back here."
    )
    assert told["text"].startswith("<b>✅ memory-zombie in crypt is healthy again</b>")
    assert f"as approved by {OWNER_NAME}." in told["text"]
    assert acknowledged["reply_parameters"] == told["reply_parameters"] == THREAD
    (decided,) = [e for e in stage.timeline(incident_id) if e["type"] == "decision_recorded"]
    assert decided["payload"]["approver"] == OWNER_NAME


def test_a_second_press_changes_nothing(stage: Stage) -> None:
    incident_id = stage.requested()
    stage.api.press(f"approve:{incident_id}")
    stage.wait(lambda: len(stage.api.sent()) == 3, "the result in Telegram")

    again = stage.api.press(f"reject:{incident_id}")
    stage.wait(lambda: len(stage.api.answered()) == 2, "the answer to the second press")

    query, answer = stage.api.answered()[1]
    assert query == again
    assert answer.startswith(f"Already approved by {OWNER_NAME} at ")
    assert answer.endswith(" UTC.")
    assert len(stage.patches) == 1
    assert stage.incident(incident_id)["decision"] == "approved"
    assert len(stage.api.sent()) == 3


def test_someone_who_is_not_an_approver_changes_nothing(stage: Stage) -> None:
    incident_id = stage.requested()

    refused = stage.api.press(f"approve:{incident_id}", person=STRANGER)
    stage.wait(lambda: bool(stage.api.answered()), "the answer to the press")

    assert stage.api.answered() == [(refused, NOT_AN_APPROVER)]
    waiting = stage.incident(incident_id)
    assert (waiting["status"], waiting["decision"]) == ("awaiting_approval", None)
    assert stage.patches == []
    assert stage.api.removed() == []

    # The owner can still decide.
    stage.api.press(f"approve:{incident_id}")
    stage.wait(lambda: len(stage.api.sent()) == 3, "the result in Telegram")
    assert stage.incident(incident_id)["decidedBy"] == OWNER_NAME


def test_presses_that_are_not_for_this_chat(stage: Stage) -> None:
    incident_id = stage.requested()

    other_chat = stage.api.press(f"approve:{incident_id}", chat_id=-1009999)
    not_ours = stage.api.press("approve:../../etc/passwd")
    no_incident = stage.api.press(f"approve:{UNKNOWN}")
    stage.wait(lambda: len(stage.api.answered()) == 3, "the answers to the presses")

    assert stage.api.answered() == [
        (other_chat, NOT_FOR_THIS_CHAT),
        (not_ours, NOT_FOR_THIS_CHAT),
        (no_incident, "This incident no longer exists."),
    ]
    assert stage.incident(incident_id)["status"] == "awaiting_approval"
    assert stage.patches == []


def test_a_rejection_in_telegram(stage: Stage) -> None:
    incident_id = stage.requested()

    press = stage.api.press(f"reject:{incident_id}")
    stage.wait(lambda: len(stage.api.sent()) == 2, "the result in Telegram")

    done = stage.incident(incident_id)
    assert (done["status"], done["decision"], done["decidedBy"]) == (
        "rejected",
        "rejected",
        OWNER_NAME,
    )
    assert stage.patches == []
    assert stage.api.answered() == [(press, "Rejected.")]
    assert stage.api.removed() == [101]
    _, told = stage.api.sent()
    assert told["text"].startswith("<b>👍 Left memory-zombie in crypt as it is</b>")
    assert f"{OWNER_NAME} rejected the fix." in told["text"]
    assert told["reply_parameters"] == THREAD


def test_a_decision_on_the_dashboard_is_told_in_telegram(stage: Stage) -> None:
    incident_id = stage.requested()

    response = stage.http.post(
        f"/api/v1/incidents/{incident_id}/decision",
        json={"approved": True, "approver": "Ada", "reason": "checked the evidence"},
        headers={ACCESS_CODE_HEADER: CODE},
    )
    assert response.status_code == 200
    stage.wait(lambda: len(stage.api.sent()) == 3, "the result in Telegram")

    assert stage.api.removed() == [101]
    _, acknowledged, told = stage.api.sent()
    assert acknowledged["text"] == (
        "<b>✅ Approved by Ada.</b> Applying the fix now; I will report back here."
    )
    assert "as approved by Ada." in told["text"]

    late = stage.api.press(f"approve:{incident_id}")
    stage.wait(lambda: bool(stage.api.answered()), "the answer to the late press")
    ((query, answer),) = stage.api.answered()
    assert query == late
    assert answer.startswith("Already approved by Ada at ")
    assert len(stage.patches) == 1


# ── The wait for presses ──────────────────────────────────────────────────────


class ScriptedBot:
    """``updates`` follows a script: each step returns updates or raises.
    When the script is over, the wait is cancelled, as at shutdown."""

    def __init__(self, *steps: list[dict[str, Any]] | Exception) -> None:
        self.steps = list(steps)
        self.offsets: list[int | None] = []
        self.answers: list[tuple[str, str]] = []
        self.removed: list[int] = []

    async def updates(self, offset: int | None, wait_seconds: int) -> list[dict[str, Any]]:
        self.offsets.append(offset)
        if not self.steps:
            raise asyncio.CancelledError
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    async def answer(self, callback_query_id: str, text: str) -> None:
        self.answers.append((callback_query_id, text))

    async def remove_buttons(self, chat_id: int, message_id: int) -> None:
        self.removed.append(message_id)


def _approvals(
    bot: ScriptedBot, settings: Settings | None = None, **kwargs: Any
) -> tuple[TelegramApprovals, list[float]]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    s = settings or Settings(  # type: ignore[call-arg]
        _env_file=None, telegram_bot_token=SecretStr(TOKEN), telegram_chat_id=str(CHAT)
    )
    approvals = TelegramApprovals(
        s, cast(TelegramBot, bot), None, None, sleep=sleep, **kwargs
    )
    return approvals, waits


def _run(approvals: TelegramApprovals) -> None:
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(approvals.run())


class TestTheWait:
    def test_a_rejected_token_stops_it(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.WARNING)
        bot = ScriptedBot(TelegramError("HTTP 401", status=401))
        approvals, waits = _approvals(bot)

        asyncio.run(approvals.run())  # returns: no more reading

        assert bot.offsets == [None]
        assert waits == []
        assert "Telegram rejected the bot token (HTTP 401)" in caplog.text

    def test_another_reader_is_told_once(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.WARNING)
        conflict = TelegramError("HTTP 409", status=409)
        bot = ScriptedBot(conflict, conflict, conflict, [])
        approvals, waits = _approvals(bot)

        _run(approvals)

        assert waits == [30.0, 30.0, 30.0]
        assert caplog.text.count("Another process reads this bot's updates") == 1

    def test_network_errors_back_off_up_to_a_minute(self) -> None:
        down = TelegramError("ConnectError")
        bot = ScriptedBot(*([down] * 8), [], down)
        approvals, waits = _approvals(bot)

        _run(approvals)

        assert waits == [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0, 1.0]

    def test_429_waits_as_long_as_telegram_asks(self) -> None:
        bot = ScriptedBot(TelegramError("HTTP 429", status=429, retry_after=7.0), [])
        approvals, waits = _approvals(bot)
        _run(approvals)
        assert waits == [7.0]

    def test_every_update_is_read_once(self) -> None:
        press = {
            "update_id": 5,
            "callback_query": {
                "id": "q5",
                "from": OWNER,
                "message": {"message_id": 1, "chat": {"id": -1009999}},
                "data": f"approve:{UNKNOWN}",
            },
        }
        other = {"update_id": 6, "message": {"message_id": 2, "chat": {"id": CHAT}, "text": "hi"}}
        bot = ScriptedBot([press, other], [])
        approvals, _ = _approvals(bot)

        _run(approvals)

        assert bot.offsets == [None, 7, 7]
        assert bot.answers == [("q5", NOT_FOR_THIS_CHAT)]

    def test_a_press_that_breaks_does_not_stop_the_others(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        class Broken(ScriptedBot):
            async def answer(self, callback_query_id: str, text: str) -> None:
                if callback_query_id == "q1":
                    raise RuntimeError("boom")
                await super().answer(callback_query_id, text)

        def press(n: int) -> dict[str, Any]:
            return {
                "update_id": n,
                "callback_query": {
                    "id": f"q{n}",
                    "from": OWNER,
                    "message": {"message_id": 1, "chat": {"id": -1009999}},
                    "data": "x",
                },
            }

        bot = Broken([press(1), press(2)])
        approvals, _ = _approvals(bot)

        _run(approvals)

        assert bot.answers == [("q2", NOT_FOR_THIS_CHAT)]
        assert "A press in Telegram could not be handled" in caplog.text


def test_the_wait_is_not_started_where_nobody_may_press(
    db_engine: Engine, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A group without TELEGRAM_APPROVER_IDS has no buttons: nothing to read."""
    settings = _live(tmp_settings).model_copy(update={"telegram_chat_id": "-1005550001"})
    stage = Stage(settings)
    monkeypatch.setattr("app.main.build_clients", stage.clients)
    with TestClient(create_app(settings)):
        time.sleep(0.1)
    assert stage.api.bodies("getUpdates") == []


# ── Property 9: only an approver decides in Telegram ──────────────────────────

INCIDENT = "5d6e7f80-91a2-4b3c-8d4e-5f6a7b8c9d0e"
LISTED = 8880008
GROUP = -1005550001


@h_settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    status=st.sampled_from(list(IncidentStatus)),
    configured=st.sampled_from([CHAT, GROUP]),
    approvers=st.sampled_from([[], [LISTED]]),
    from_chat=st.sampled_from(["configured", "other"]),
    person=st.sampled_from([CHAT, LISTED, STRANGER["id"]]),
    data=st.sampled_from(
        [f"approve:{INCIDENT}", f"reject:{INCIDENT}", f"approve:{UNKNOWN}", "approve", ""]
    ),
)
def test_property_9_only_an_approver_decides_in_telegram(
    db_engine: Engine,
    tmp_settings: Settings,
    status: IncidentStatus,
    configured: int,
    approvers: list[int],
    from_chat: str,
    person: int,
    data: str,
) -> None:
    settings = tmp_settings.model_copy(
        update={
            "telegram_bot_token": SecretStr(TOKEN),
            "telegram_chat_id": str(configured),
            "telegram_approver_ids": approvers,
        }
    )
    with Session(db_engine) as session:
        session.exec(delete(IncidentEvent))  # type: ignore[call-overload]
        session.exec(delete(Incident))  # type: ignore[call-overload]
        session.add(
            Incident(id=INCIDENT, pod_name="memory-zombie", namespace="crypt", status=status)
        )
        session.commit()

    resumed: list[tuple[Any, ...]] = []

    async def resume(*args: Any, **kwargs: Any) -> None:
        resumed.append(args)

    bot = ScriptedBot()
    approvals, _ = _approvals(bot, settings, resume=resume)
    chat_id = configured if from_chat == "configured" else 7770007
    update = {
        "update_id": 1,
        "callback_query": {
            "id": "q",
            "from": {"id": person, "first_name": "P"},
            "message": {"message_id": 101, "chat": {"id": chat_id}},
            "data": data,
        },
    }

    async def press() -> None:
        await approvals.handle(update)
        await asyncio.sleep(0)  # let a resumed run start

    asyncio.run(press())

    approver = person in approvers if approvers else (configured > 0 and person == configured)
    expected = (
        chat_id == configured
        and data in (f"approve:{INCIDENT}", f"reject:{INCIDENT}")
        and approver
        and status is IncidentStatus.awaiting_approval
    )
    with Session(db_engine) as session:
        stored = session.get(Incident, INCIDENT)
        assert stored is not None
        if expected:
            assert stored.status is IncidentStatus.investigating
            assert stored.decision == ("approved" if data.startswith("approve") else "rejected")
            assert stored.decided_by == "P (Telegram)"
            assert len(resumed) == 1
        else:
            assert stored.status is status
            assert stored.decision is None
            assert resumed == []
    assert len(bot.answers) == 1  # every press is answered
