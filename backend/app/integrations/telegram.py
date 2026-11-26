"""The Telegram Bot API calls Argus makes (P4-T12, P4-T13, R12).

Argus uses five methods, over HTTPS POST with JSON:

======================  ======================================================
Method                  Used for
======================  ======================================================
``sendMessage``         a message about an incident; the buttons Approve and
                        Reject; a reply in the incident's thread
``answerCallbackQuery`` the answer to a press, shown by Telegram as a toast
``editMessageReplyMarkup``  removing the buttons once an incident is decided
``getUpdates``          waiting for presses (long polling: no public address)
``getMe``               ``make telegram-check``: which bot the token belongs to
======================  ======================================================

The address of every call contains the bot token
(``https://api.telegram.org/bot<token>/<method>``), so:

- the notifier's log filter hides every address under that prefix, whatever
  the log level (``httpx`` logs each request's URL at INFO);
- a failure is a ``TelegramError`` that carries its kind only (``HTTP 400``,
  ``ConnectError``), never the address, the exception's text or Telegram's
  ``description``;
- the original exception is not chained, so a traceback cannot show it.

Who may decide in Telegram (R12.7): a user listed in TELEGRAM_APPROVER_IDS, or,
when that list is empty, the person whose private chat with the bot is
TELEGRAM_CHAT_ID (in a private chat the chat id is the person's user id).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx

from app.config import Settings
from app.integrations.hidden_urls import hide_url_prefix
from app.integrations.redaction import redact_secrets

if TYPE_CHECKING:
    from app.integrations.messages import Message

__all__ = [
    "API",
    "Decision",
    "TelegramBot",
    "TelegramError",
    "approvals_possible",
    "button_data",
    "decision_text",
    "is_approver",
    "keyboard",
    "parse_button",
    "telegram_text",
]

API = "https://api.telegram.org"

TIMEOUT_SECONDS = 10.0
"""The most one call may take, a long poll's own wait aside."""

Decision = Literal["approve", "reject"]

_BUTTON = re.compile(
    r"(approve|reject):([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)


class TelegramError(Exception):
    """A Bot API call failed.  ``kind`` is all it says: ``HTTP 400``,
    ``ConnectError``, ``TimeoutError``, ``not ok``."""

    def __init__(self, kind: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(kind)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        """Seconds Telegram asks to wait (HTTP 429), when it says."""


# ── Who may decide ────────────────────────────────────────────────────────────


def _chat(settings: Settings) -> int | None:
    return int(settings.telegram_chat_id) if settings.telegram_chat_id else None


def approvals_possible(settings: Settings) -> bool:
    """Whether anyone can be a Telegram approver in TELEGRAM_CHAT_ID.

    A message that asks carries the buttons only then; otherwise it asks the
    reader to decide in the case file.
    """
    chat = _chat(settings)
    if chat is None:
        return False
    return bool(settings.telegram_approver_ids) or chat > 0


def is_approver(settings: Settings, chat_id: int, user_id: int) -> bool:
    """Whether a press by *user_id* in *chat_id* may decide (R12.7)."""
    chat = _chat(settings)
    if chat is None or chat_id != chat:
        return False
    if settings.telegram_approver_ids:
        return user_id in settings.telegram_approver_ids
    return chat > 0 and user_id == chat


# ── Buttons and text ──────────────────────────────────────────────────────────


def button_data(decision: Decision, incident_id: str) -> str:
    """The ``callback_data`` of a button: at most 64 bytes, as Telegram allows."""
    return f"{decision}:{incident_id}"


def parse_button(data: object) -> tuple[Decision, str] | None:
    """The decision and incident a button names, or None for anything else."""
    if not isinstance(data, str):
        return None
    match = _BUTTON.fullmatch(data)
    if match is None:
        return None
    decision: Decision = "approve" if match.group(1) == "approve" else "reject"
    return decision, match.group(2)


def _escape(text: str) -> str:
    """What Telegram's HTML mode needs: ``&``, ``<`` and ``>`` as entities."""
    return html.escape(text, quote=False)


def telegram_text(message: Message, link: str | None, ask: str | None = None) -> str:
    """The message in Telegram's HTML: the headline and labels in bold, then
    *ask* (for a message that asks without buttons), then the link.

    The link stays plain text: Telegram makes a public address a link by
    itself, and refuses some local ones as links.
    """
    lines = [f"<b>{_escape(message.headline)}</b>", ""]
    for line in message.lines:
        text = _escape(line.text)
        lines.append(f"<b>{_escape(line.label)}:</b> {text}" if line.label else text)
    if ask:
        lines.append(_escape(ask))
    if link:
        lines += ["", f"Case file: {_escape(link)}"]
    # Last, as on every channel; a replacement holds no character of the markup.
    return redact_secrets("\n".join(lines))


def decision_text(approver: str | None, dry_run: bool) -> str:
    """The reply to an approval, in the thread, before the fix runs: applying
    a fix and watching the app recover can take two minutes."""
    who = _escape(approver or "a human")
    then = (
        "This is a dry run: I will say what I would change."
        if dry_run
        else "Applying the fix now; I will report back here."
    )
    return redact_secrets(f"<b>✅ Approved by {who}.</b> {then}")


def keyboard(incident_id: str) -> dict[str, Any]:
    """The buttons Approve and Reject for one incident."""
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Approve", "callback_data": button_data("approve", incident_id)},
                {"text": "❌ Reject", "callback_data": button_data("reject", incident_id)},
            ]
        ]
    }


# ── The calls ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Sent:
    """A message Telegram accepted."""

    message_id: int


class TelegramBot:
    """The Bot API, for one token.  Every failure is a ``TelegramError``."""

    def __init__(
        self,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
        api: str = API,
    ) -> None:
        """*transport* replaces the network in tests."""
        self._base = f"{api}/bot{token}/"
        self._transport = transport
        hide_url_prefix(self._base)

    @classmethod
    def from_settings(
        cls, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> TelegramBot | None:
        token = settings.telegram_bot_token.get_secret_value()
        return cls(token, transport) if token else None

    async def call(
        self, method: str, payload: dict[str, Any], timeout: float = TIMEOUT_SECONDS
    ) -> Any:
        """POST *method* with *payload*; return Telegram's ``result``."""
        try:
            async with httpx.AsyncClient(
                timeout=timeout, transport=self._transport, follow_redirects=False
            ) as http:
                response = await http.post(self._base + method, json=payload)
        except Exception as exc:  # noqa: BLE001 - only the kind may leave
            raise TelegramError(type(exc).__name__) from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        if response.status_code != 200 or body.get("ok") is not True:
            parameters = body.get("parameters")
            retry_after = (
                parameters.get("retry_after") if isinstance(parameters, dict) else None
            )
            kind = f"HTTP {response.status_code}" if response.status_code != 200 else "not ok"
            raise TelegramError(
                kind,
                status=response.status_code,
                retry_after=float(retry_after) if isinstance(retry_after, int | float) else None,
            )
        return body.get("result")

    async def send(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        reply_to: int | None = None,
    ) -> Sent:
        """``sendMessage`` in HTML mode, without a link preview."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to is not None:
            # A deleted first message must not cost the reply.
            payload["reply_parameters"] = {
                "message_id": reply_to,
                "allow_sending_without_reply": True,
            }
        result = await self.call("sendMessage", payload)
        message_id = result.get("message_id") if isinstance(result, dict) else None
        if not isinstance(message_id, int):
            raise TelegramError("not ok")
        return Sent(message_id)

    async def answer(self, callback_query_id: str, text: str) -> None:
        """``answerCallbackQuery``: Telegram shows *text* to the person who pressed."""
        await self.call(
            "answerCallbackQuery", {"callback_query_id": callback_query_id, "text": text[:200]}
        )

    async def remove_buttons(self, chat_id: int, message_id: int) -> None:
        """``editMessageReplyMarkup`` with no keyboard."""
        await self.call(
            "editMessageReplyMarkup",
            {"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
        )

    async def updates(self, offset: int | None, wait_seconds: int) -> list[dict[str, Any]]:
        """``getUpdates`` for presses only, waiting up to *wait_seconds* for one."""
        payload: dict[str, Any] = {
            "timeout": wait_seconds,
            "allowed_updates": ["callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = await self.call("getUpdates", payload, timeout=wait_seconds + TIMEOUT_SECONDS)
        return [u for u in result if isinstance(u, dict)] if isinstance(result, list) else []

    async def me(self) -> dict[str, Any]:
        """``getMe``: the bot's id, name and username."""
        result = await self.call("getMe", {})
        return result if isinstance(result, dict) else {}
