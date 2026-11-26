"""Notifications: tell people what happened, what Argus did, and when it
needs them.

Argus sends a message when a run stops or pauses: an incident waits for
approval, is escalated, fails, is resolved or is rejected
(``NOTIFIED_STATUSES``).  What it says comes from ``app.integrations.messages``
(the incident in plain words); this module only formats and sends it, to a
Slack incoming webhook (``NOTIFY_SLACK_WEBHOOK_URL``), to any endpoint that
takes JSON (``NOTIFY_WEBHOOK_URL``), to a Telegram chat (``TELEGRAM_BOT_TOKEN``
and ``TELEGRAM_CHAT_ID``), or to any of them together.

========  ======================================================================
Channel   Body
========  ======================================================================
slack     ``{"text": ...}``: the headline in bold, the lines, for a message
          that asks "Approve or reject it in the case file", and the link
webhook   ``{"incident_id", "status", "deployment", "namespace", "severity",
          "risk", "root_cause", "url", "headline", "text"}``; ``text`` is the
          whole message as plain text
telegram  ``sendMessage`` in HTML mode (``app.integrations.telegram``): the
          headline and labels in bold, the link; a message that asks carries
          the buttons Approve and Reject when a Telegram approver can exist;
          a later message about the incident replies to its first one
========  ======================================================================

What a message may carry is limited on purpose: every text Argus did not
write itself is redacted and cut to 300 characters (``safe_text``), and
nothing comes from logs or events.  Slack's control characters (``&``, ``<``,
``>``) are escaped, so an app name or a root cause cannot turn into a link or
a mention.

A notification can never stop or slow down an incident: ``notify`` never
raises, all channels together get at most ``TIMEOUT_SECONDS``, and a failure
is reported by its kind only (``HTTP 500``, ``ConnectError``), never with the
URL, which is a secret, nor with what the endpoint answered.

The URLs and the Telegram API addresses (which contain the bot token) also
stay out of the logs: see ``app.integrations.hidden_urls``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx

from app.config import Settings
from app.integrations.hidden_urls import HIDDEN_URL, hide_url
from app.integrations.redaction import redact_secrets
from app.integrations.telegram import (
    TelegramBot,
    TelegramError,
    approvals_possible,
    decision_text,
    keyboard,
    telegram_text,
)

if TYPE_CHECKING:
    # Only a type here: app.integrations.messages imports the registry, which
    # imports the clients, which import this module.
    from app.integrations.messages import Message

__all__ = [
    "ASK",
    "HIDDEN_URL",
    "NOTIFIED_STATUSES",
    "TIMEOUT_SECONDS",
    "Notifier",
    "Outcome",
]

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5.0
"""The most all channels together may take for one notification."""

NOTIFIED_STATUSES: frozenset[str] = frozenset(
    {"awaiting_approval", "escalated", "failed", "resolved", "rejected"}
)
"""The statuses a message is sent for: where a run stops or pauses."""

ASK = "Approve or reject it in the case file."
"""The last line of a message that asks, on a channel without buttons."""

Channel = Literal["slack", "webhook", "telegram"]


@dataclass(frozen=True)
class Outcome:
    """How sending to one channel went."""

    channel: Channel
    sent: bool
    kind: str | None = None
    """Why it failed, by kind only: ``HTTP 500``, ``ConnectError``, ``TimeoutError``."""

    message_id: int | None = None
    """Telegram's id of the message sent, which later messages reply to."""


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Notifier:
    """Sends the messages.  Built once, with the other clients."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        """*transport* replaces the network in tests."""
        self._slack = settings.notify_slack_webhook_url.get_secret_value()
        self._webhook = settings.notify_webhook_url.get_secret_value()
        self._base_url = settings.public_base_url
        self._transport = transport
        hide_url(self._slack, self._webhook)
        # Telegram needs the token and the chat (the startup check refuses one
        # without the other).
        self._telegram = (
            TelegramBot.from_settings(settings, transport) if settings.telegram_chat_id else None
        )
        self._telegram_chat = int(settings.telegram_chat_id or 0)
        self._buttons = approvals_possible(settings)
        self._dry_run = settings.dry_run

    @property
    def telegram(self) -> TelegramBot | None:
        """The Telegram bot, when Telegram is configured; the approvals use it too."""
        return self._telegram

    @property
    def channels(self) -> list[Channel]:
        """The configured channels."""
        found: list[Channel] = []
        if self._slack:
            found.append("slack")
        if self._webhook:
            found.append("webhook")
        if self._telegram is not None:
            found.append("telegram")
        return found

    def link(self, incident_id: str) -> str | None:
        return f"{self._base_url}/incidents/{incident_id}" if self._base_url else None

    def slack_body(self, message: Message) -> dict[str, Any]:
        lines = [f"*{_slack_escape(message.headline)}*"]
        for line in message.lines:
            text = _slack_escape(line.text)
            lines.append(f"*{_slack_escape(line.label)}:* {text}" if line.label else text)
        if message.asks:
            lines.append(ASK)
        if link := self.link(message.incident_id):
            lines.append(f"<{link}|Open the case file>")
        return {"text": redact_secrets("\n".join(lines))}

    def webhook_body(self, message: Message) -> dict[str, Any]:
        link = self.link(message.incident_id)
        return {
            "incident_id": message.incident_id,
            "status": message.status,
            "deployment": message.app,
            "namespace": message.namespace,
            "severity": message.severity,
            "risk": message.risk,
            "root_cause": message.root_cause,
            "url": link,
            "headline": redact_secrets(message.headline),
            "text": message.plain(link),
        }

    def telegram_body(self, message: Message, reply_to: int | None = None) -> dict[str, Any]:
        """What ``sendMessage`` gets: the text, the buttons, the reply."""
        buttons = message.asks and self._buttons
        text = telegram_text(
            message,
            self.link(message.incident_id),
            ask=ASK if message.asks and not buttons else None,
        )
        return {
            "text": text,
            "reply_markup": keyboard(message.incident_id) if buttons else None,
            "reply_to": reply_to,
        }

    async def notify(self, message: Message, reply_to: int | None = None) -> list[Outcome]:
        """Send to every configured channel.  Never raises.

        *reply_to* is the Telegram message the incident's later messages reply
        to (its first one).  Returns one outcome per channel; nothing when no
        channel is configured or no message is sent for the status.
        """
        if message.status not in NOTIFIED_STATUSES or not self.channels:
            return []
        try:
            return await asyncio.wait_for(
                self._send_all(message, reply_to), timeout=TIMEOUT_SECONDS
            )
        except TimeoutError:
            return [Outcome(channel, sent=False, kind="TimeoutError") for channel in self.channels]
        except Exception as exc:  # noqa: BLE001 - a notification must never break a run
            logger.warning("Notifications failed: %s", type(exc).__name__)
            kind = type(exc).__name__
            return [Outcome(channel, sent=False, kind=kind) for channel in self.channels]

    async def _send_all(self, message: Message, reply_to: int | None) -> list[Outcome]:
        targets: list[tuple[Channel, str, dict[str, Any]]] = []
        if self._slack:
            targets.append(("slack", self._slack, self.slack_body(message)))
        if self._webhook:
            targets.append(("webhook", self._webhook, self.webhook_body(message)))
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=self._transport, follow_redirects=False
        ) as http:
            jobs = [self._send(http, channel, url, body) for channel, url, body in targets]
            if self._telegram is not None:
                jobs.append(self._send_telegram(self._telegram, message, reply_to))
            return list(await asyncio.gather(*jobs))

    async def acknowledge(
        self, decision: str, approver: str | None, thread: int
    ) -> Outcome | None:
        """In Telegram, once a decision is recorded (here or on the dashboard):
        the request's buttons go, and an approval is answered in the thread at
        once.  A rejection gets no reply: the message that ends its run says
        it.  Never raises; None when nothing was sent.
        """
        bot = self._telegram
        if bot is None:
            return None
        try:
            return await asyncio.wait_for(
                self._acknowledge(bot, decision, approver, thread), timeout=TIMEOUT_SECONDS
            )
        except TimeoutError:
            return Outcome("telegram", sent=False, kind="TimeoutError")
        except Exception as exc:  # noqa: BLE001 - a notification must never break a run
            logger.warning("Telegram acknowledgement failed: %s", type(exc).__name__)
            return Outcome("telegram", sent=False, kind=type(exc).__name__)

    async def _acknowledge(
        self, bot: TelegramBot, decision: str, approver: str | None, thread: int
    ) -> Outcome | None:
        try:
            await bot.remove_buttons(self._telegram_chat, thread)
        except TelegramError as error:
            # Already gone (a press removed them first), or the message was deleted.
            logger.info("Telegram: the buttons could not be removed (%s)", error.kind)
        if decision != "approved":
            return None
        try:
            sent = await bot.send(
                self._telegram_chat, decision_text(approver, self._dry_run), reply_to=thread
            )
        except TelegramError as error:
            logger.warning("Notification to telegram failed: %s", error.kind)
            return Outcome("telegram", sent=False, kind=error.kind)
        return Outcome("telegram", sent=True, message_id=sent.message_id)

    async def _send_telegram(
        self, bot: TelegramBot, message: Message, reply_to: int | None
    ) -> Outcome:
        body = self.telegram_body(message, reply_to)
        try:
            sent = await bot.send(
                self._telegram_chat, body["text"], body["reply_markup"], body["reply_to"]
            )
        except TelegramError as error:
            logger.warning("Notification to telegram failed: %s", error.kind)
            return Outcome("telegram", sent=False, kind=error.kind)
        logger.info("Notification sent to telegram")
        return Outcome("telegram", sent=True, message_id=sent.message_id)

    async def _send(
        self, http: httpx.AsyncClient, channel: Channel, url: str, body: dict[str, Any]
    ) -> Outcome:
        try:
            response = await http.post(url, json=body)
        except Exception as exc:  # noqa: BLE001 - reported by kind, never raised
            kind = type(exc).__name__
            logger.warning("Notification to %s failed: %s", channel, kind)
            return Outcome(channel, sent=False, kind=kind)
        if response.is_success:
            logger.info("Notification sent to %s", channel)
            return Outcome(channel, sent=True)
        kind = f"HTTP {response.status_code}"
        logger.warning("Notification to %s failed: %s", channel, kind)
        return Outcome(channel, sent=False, kind=kind)
