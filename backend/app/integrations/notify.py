"""Notifications: tell people what happened, what Argus did, and when it
needs them.

Argus sends a message when a run stops or pauses: an incident waits for
approval, is escalated, fails, is resolved or is rejected
(``NOTIFIED_STATUSES``).  What it says comes from ``app.integrations.messages``
(the incident in plain words); this module only formats and sends it, to a
Slack incoming webhook (``NOTIFY_SLACK_WEBHOOK_URL``), to any endpoint that
takes JSON (``NOTIFY_WEBHOOK_URL``), or to both.

========  ======================================================================
Channel   Body
========  ======================================================================
slack     ``{"text": ...}``: the headline in bold, the lines, for a message
          that asks "Approve or reject it in the case file", and the link
webhook   ``{"incident_id", "status", "deployment", "namespace", "severity",
          "risk", "root_cause", "url", "headline", "text"}``; ``text`` is the
          whole message as plain text
========  ======================================================================

What a message may carry is limited on purpose: every text Argus did not
write itself is redacted and cut to 300 characters (``safe_text``), and
nothing comes from logs or events.  Slack's control characters (``&``, ``<``,
``>``) are escaped, so an app name or a root cause cannot turn into a link or
a mention.

A notification can never stop or slow down an incident: ``notify`` never
raises, all channels together get at most ``TIMEOUT_SECONDS``, and a failure
is reported by its kind only (``HTTP 500``, ``ConnectError``), never with the
URL, which is a secret.

The URLs also stay out of the logs.  ``httpx`` logs the URL of every request
at INFO; a filter on its logger replaces a notification URL with a
placeholder, whatever the log level of the deployment is.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx

from app.config import Settings

if TYPE_CHECKING:
    # Only a type here: app.integrations.messages imports the registry, which
    # imports the clients, which import this module.
    from app.integrations.messages import Message

__all__ = [
    "ASK",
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

Channel = Literal["slack", "webhook"]

HIDDEN_URL = "[notification endpoint]"


class _NotificationUrlFilter(logging.Filter):
    """Replaces the URL of a notification in a log record with a placeholder.

    A webhook URL is a secret: anyone who has it can post to the channel.
    Requests to anything else (Prometheus, for example) are logged as before.
    """

    def __init__(self) -> None:
        super().__init__()
        self.urls: set[str] = set()

    def hide(self, *urls: str) -> None:
        for url in urls:
            if url:
                # As configured, and as httpx writes it after normalising it.
                self.urls.update({url, str(httpx.URL(url))})

    def filter(self, record: logging.LogRecord) -> bool:
        if self.urls and isinstance(record.args, tuple):
            record.args = tuple(HIDDEN_URL if str(arg) in self.urls else arg for arg in record.args)
        return True


_url_filter = _NotificationUrlFilter()
logging.getLogger("httpx").addFilter(_url_filter)


@dataclass(frozen=True)
class Outcome:
    """How sending to one channel went."""

    channel: Channel
    sent: bool
    kind: str | None = None
    """Why it failed, by kind only: ``HTTP 500``, ``ConnectError``, ``TimeoutError``."""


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
        _url_filter.hide(self._slack, self._webhook)

    @property
    def channels(self) -> list[Channel]:
        """The configured channels."""
        found: list[Channel] = []
        if self._slack:
            found.append("slack")
        if self._webhook:
            found.append("webhook")
        return found

    def link(self, incident_id: str) -> str:
        return f"{self._base_url}/incidents/{incident_id}"

    def slack_body(self, message: Message) -> dict[str, Any]:
        lines = [f"*{_slack_escape(message.headline)}*"]
        for line in message.lines:
            text = _slack_escape(line.text)
            lines.append(f"*{_slack_escape(line.label)}:* {text}" if line.label else text)
        if message.asks:
            lines.append(ASK)
        lines.append(f"<{self.link(message.incident_id)}|Open the case file>")
        return {"text": "\n".join(lines)}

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
            "headline": message.headline,
            "text": message.plain(link),
        }

    async def notify(self, message: Message) -> list[Outcome]:
        """Send to every configured channel.  Never raises.

        Returns one outcome per channel; nothing when no channel is configured
        or no message is sent for the status.
        """
        if message.status not in NOTIFIED_STATUSES or not self.channels:
            return []
        try:
            return await asyncio.wait_for(self._send_all(message), timeout=TIMEOUT_SECONDS)
        except TimeoutError:
            return [Outcome(channel, sent=False, kind="TimeoutError") for channel in self.channels]
        except Exception as exc:  # noqa: BLE001 - a notification must never break a run
            logger.warning("Notifications failed: %s", type(exc).__name__)
            kind = type(exc).__name__
            return [Outcome(channel, sent=False, kind=kind) for channel in self.channels]

    async def _send_all(self, message: Message) -> list[Outcome]:
        targets: list[tuple[Channel, str, dict[str, Any]]] = []
        if self._slack:
            targets.append(("slack", self._slack, self.slack_body(message)))
        if self._webhook:
            targets.append(("webhook", self._webhook, self.webhook_body(message)))
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SECONDS, transport=self._transport, follow_redirects=False
        ) as http:
            return list(
                await asyncio.gather(
                    *(self._send(http, channel, url, body) for channel, url, body in targets)
                )
            )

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
