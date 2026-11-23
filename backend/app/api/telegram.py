"""Approve or reject in Telegram (P4-T13, R12.7, R12.8).

While the application runs with TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID set,
and someone may press the buttons there, ``TelegramApprovals`` asks Telegram
for presses of Approve and Reject by long polling (``getUpdates``), so Argus
needs no public address.  For each press, in this order:

1. The chat is TELEGRAM_CHAT_ID and the data names a decision and an incident
   (``parse_button``).  Otherwise: "This button is not for this chat."
2. The person is a Telegram approver (``is_approver``).  Otherwise: "Only an
   approver can decide this.", and nothing changes.
3. ``claim_decision`` records the decision exactly as ``POST /decision``
   does.  When the incident no longer waits for one, the answer says who
   decided and when, and the buttons go.
4. The run resumes (``resume_agent``); it removes the buttons, answers an
   approval in the thread at once, and reports the result there.

Every press is answered: Telegram shows the answer to the person who pressed.
The approver is recorded as "<name> (Telegram)".

Why a press does not need the access code: the code guards the HTTP API,
which anyone can reach.  A press reaches Argus only through the bot's own
``getUpdates``, authenticated by the token, and Telegram names the person who
pressed; only approvers count.  Human approval of every major fix is unchanged.

When Telegram cannot be reached (or answers 5xx), the wait for presses tries
again after 1, 2, 4 ... up to 60 seconds, or after what Telegram asks (429).
When Telegram rejects the token (401, 404), it stops with one warning.  When
another process reads the bot's updates (409), it warns once and tries again
every 30 seconds.  None of this ever touches an incident.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from sqlmodel import Session

import app.db.session as db_session_module
from app.api.agent import resume_agent
from app.api.decisions import Claim, claim_decision
from app.config import Settings
from app.db.models import Incident
from app.integrations.clients import Clients
from app.integrations.messages import safe_text
from app.integrations.telegram import (
    TelegramBot,
    TelegramError,
    approvals_possible,
    is_approver,
    parse_button,
)

__all__ = ["TelegramApprovals", "approver_name", "start_telegram_approvals"]

logger = logging.getLogger(__name__)

WAIT_SECONDS = 25
"""How long one ``getUpdates`` waits for a press."""

MAX_BACKOFF_SECONDS = 60.0
CONFLICT_WAIT_SECONDS = 30.0

NOT_FOR_THIS_CHAT = "This button is not for this chat."
NOT_AN_APPROVER = "Only an approver can decide this."

Resume = Callable[..., Coroutine[Any, Any, None]]


def _part(value: Any, key: str) -> dict[str, Any]:
    """``value[key]`` when it is an object, else an empty one."""
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


def approver_name(person: dict[str, Any]) -> str:
    """How a Telegram decision is recorded: "Ada Lovelace (Telegram)"."""
    name = " ".join(
        str(part) for part in (person.get("first_name"), person.get("last_name")) if part
    )
    if not name and person.get("username"):
        name = f"@{person['username']}"
    name = safe_text(name or f"user {person.get('id')}", 60)
    return f"{name} (Telegram)"


def _already(incident: Incident | None) -> str:
    """The answer to a press on an incident that no longer waits for a decision."""
    if incident is None:
        return "This incident no longer exists."
    if incident.decision:
        when = f" at {incident.decided_at:%H:%M} UTC" if incident.decided_at else ""
        who = incident.decided_by or "someone"
        return f"Already {incident.decision} by {who}{when}."
    return f"This incident no longer waits for a decision (it is {incident.status.value})."


class TelegramApprovals:
    """Reads presses of Approve and Reject and records them as decisions."""

    def __init__(
        self,
        settings: Settings,
        bot: TelegramBot,
        slots: asyncio.Semaphore | None,
        clients: Clients | None,
        resume: Resume = resume_agent,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """*resume* and *sleep* replace the run and the waiting in tests."""
        self._settings = settings
        self._sleep = sleep
        self._bot = bot
        self._slots = slots
        self._clients = clients
        self._resume = resume
        self._chat = int(settings.telegram_chat_id)
        self._offset: int | None = None
        self._task: asyncio.Task[None] | None = None
        self._runs: set[asyncio.Task[None]] = set()
        """Resumed runs, kept referenced until they end."""

    # ── The wait for presses ──────────────────────────────────────────────────

    def start(self) -> None:
        self._task = asyncio.create_task(self.run(), name="telegram-approvals")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def run(self) -> None:
        """Until cancelled, or until Telegram rejects the token."""
        backoff = 1.0
        conflict_told = False
        while True:
            try:
                updates = await self._bot.updates(self._offset, WAIT_SECONDS)
            except TelegramError as error:
                if error.status in (401, 404):
                    logger.warning(
                        "Telegram rejected the bot token (%s): presses in Telegram are no "
                        "longer read. Check TELEGRAM_BOT_TOKEN with make telegram-check.",
                        error.kind,
                    )
                    return
                if error.status == 409:
                    if not conflict_told:
                        logger.warning(
                            "Another process reads this bot's updates (%s): trying again "
                            "every %g s.",
                            error.kind,
                            CONFLICT_WAIT_SECONDS,
                        )
                        conflict_told = True
                    await self._sleep(CONFLICT_WAIT_SECONDS)
                    continue
                wait = error.retry_after or backoff
                logger.warning(
                    "Could not read presses from Telegram (%s): trying again in %g s.",
                    error.kind,
                    wait,
                )
                await self._sleep(wait)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
                continue
            backoff = 1.0
            conflict_told = False
            for update in updates:
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    # Read once: the next getUpdates confirms everything before it.
                    self._offset = max(self._offset or 0, update_id + 1)
                await self.handle(update)

    # ── One press ─────────────────────────────────────────────────────────────

    async def handle(self, update: dict[str, Any]) -> None:
        """Handle one update.  Never raises."""
        query = update.get("callback_query")
        if not isinstance(query, dict):
            return
        try:
            await self._press(query)
        except Exception:  # noqa: BLE001 - one bad press must not stop the others
            logger.exception("A press in Telegram could not be handled")

    async def _press(self, query: dict[str, Any]) -> None:
        query_id = str(query.get("id") or "")
        message = _part(query, "message")
        person = _part(query, "from")
        chat_id = _part(message, "chat").get("id")
        user_id, message_id = person.get("id"), message.get("message_id")

        button = parse_button(query.get("data"))
        if button is None or chat_id != self._chat:
            await self._answer(query_id, NOT_FOR_THIS_CHAT)
            return
        if not isinstance(user_id, int) or not is_approver(self._settings, self._chat, user_id):
            logger.warning("A press in Telegram by user %s was refused: not an approver", user_id)
            await self._answer(query_id, NOT_AN_APPROVER)
            return

        choice, incident_id = button
        approver = approver_name(person)
        claim = await asyncio.to_thread(
            self._claim, incident_id, choice == "approve", approver
        )
        if not claim.claimed:
            await self._answer(query_id, _already(claim.incident))
            if isinstance(message_id, int):
                await self._remove_buttons(message_id)
            return

        decision = "approved" if choice == "approve" else "rejected"
        logger.info(
            "Decision recorded from Telegram: incident_id=%s decision=%s approver=%r",
            incident_id,
            decision,
            approver,
        )
        await self._answer(
            query_id,
            "Approved. Applying the fix now." if decision == "approved" else "Rejected.",
        )
        run: asyncio.Task[None] = asyncio.create_task(
            self._resume(
                incident_id,
                decision,
                None,
                self._settings,
                self._slots,
                self._clients,
                approver=approver,
            )
        )
        self._runs.add(run)
        run.add_done_callback(self._runs.discard)

    @staticmethod
    def _claim(incident_id: str, approved: bool, approver: str) -> Claim:
        with Session(db_session_module.engine) as session:
            return claim_decision(session, incident_id, approved, approver)

    async def _answer(self, query_id: str, text: str) -> None:
        if not query_id:
            return
        try:
            await self._bot.answer(query_id, text)
        except TelegramError as error:
            logger.warning("Could not answer a press in Telegram (%s)", error.kind)

    async def _remove_buttons(self, message_id: int) -> None:
        try:
            await self._bot.remove_buttons(self._chat, message_id)
        except TelegramError as error:
            logger.info("Telegram: the buttons could not be removed (%s)", error.kind)


def start_telegram_approvals(
    settings: Settings, clients: Clients, slots: asyncio.Semaphore | None
) -> TelegramApprovals | None:
    """Start reading presses when Telegram is set up and someone may press."""
    bot = clients.notifier.telegram if clients.notifier is not None else None
    if bot is None or not approvals_possible(settings):
        return None
    approvals = TelegramApprovals(settings, bot, slots, clients)
    approvals.start()
    logger.info("Reading presses of Approve and Reject in Telegram")
    return approvals
