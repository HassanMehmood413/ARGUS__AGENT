"""Notifications: tell a human when an incident needs one.

Argus sends a message when an incident waits for approval, is escalated or
fails, to a Slack incoming webhook (``NOTIFY_SLACK_WEBHOOK_URL``), to any
endpoint that takes JSON (``NOTIFY_WEBHOOK_URL``), or to both.

========  ======================================================================
Channel   Body
========  ======================================================================
slack     ``{"text": ...}``: the status in words, the app and its namespace,
          the root cause, the risk, and a link to the incident
webhook   ``{"incident_id", "status", "deployment", "namespace", "severity",
          "risk", "root_cause", "url"}``
========  ======================================================================

What a message may carry is limited on purpose: the root cause, cut to 300
characters and passed through ``redact_secrets``, and nothing from logs or
events.  Slack's control characters (``&``, ``<``, ``>``) are escaped, so an
app name or a root cause cannot turn into a link or a mention.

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
from typing import Any, Literal

import httpx

from app.config import Settings
from app.integrations.redaction import redact_secrets

__all__ = [
    "MAX_ROOT_CAUSE",
    "NOTIFIED_STATUSES",
    "TIMEOUT_SECONDS",
    "IncidentFacts",
    "Notifier",
    "Outcome",
]

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5.0
"""The most all channels together may take for one notification."""

MAX_ROOT_CAUSE = 300
"""Characters of the root cause a message carries, before redaction."""

NOTIFIED_STATUSES: frozenset[str] = frozenset({"awaiting_approval", "escalated", "failed"})
"""The statuses that need a human, and so a message."""

_STATUS_WORDS = {
    "awaiting_approval": "Waiting for your approval",
    "escalated": "Needs a human",
    "failed": "Failed",
}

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
class IncidentFacts:
    """What a message may say about an incident."""

    incident_id: str
    status: str
    deployment: str
    namespace: str
    severity: str
    risk: str | None
    root_cause: str


@dataclass(frozen=True)
class Outcome:
    """How sending to one channel went."""

    channel: Channel
    sent: bool
    kind: str | None = None
    """Why it failed, by kind only: ``HTTP 500``, ``ConnectError``, ``TimeoutError``."""


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def safe_root_cause(text: str) -> str:
    """The root cause as a message may carry it: cut, then redacted.

    Redaction is idempotent, so the result has nothing left to redact.
    """
    cut = text.strip()
    if len(cut) > MAX_ROOT_CAUSE:
        cut = cut[: MAX_ROOT_CAUSE - 1].rstrip() + "…"
    return redact_secrets(cut)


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

    def slack_body(self, facts: IncidentFacts) -> dict[str, Any]:
        status = _STATUS_WORDS.get(facts.status, facts.status)
        lines = [
            f"*Argus: {_slack_escape(status)}* — "
            f"{_slack_escape(facts.deployment)} in {_slack_escape(facts.namespace)}",
            f"Root cause: {_slack_escape(safe_root_cause(facts.root_cause))}",
        ]
        if facts.risk:
            lines.append(f"Risk of the proposed fix: {_slack_escape(facts.risk)}")
        lines.append(f"<{self.link(facts.incident_id)}|Open the incident>")
        return {"text": "\n".join(lines)}

    def webhook_body(self, facts: IncidentFacts) -> dict[str, Any]:
        return {
            "incident_id": facts.incident_id,
            "status": facts.status,
            "deployment": facts.deployment,
            "namespace": facts.namespace,
            "severity": facts.severity,
            "risk": facts.risk,
            "root_cause": safe_root_cause(facts.root_cause),
            "url": self.link(facts.incident_id),
        }

    async def notify(self, facts: IncidentFacts) -> list[Outcome]:
        """Send to every configured channel.  Never raises.

        Returns one outcome per channel; nothing when no channel is configured
        or the status needs no human.
        """
        if facts.status not in NOTIFIED_STATUSES or not self.channels:
            return []
        try:
            return await asyncio.wait_for(self._send_all(facts), timeout=TIMEOUT_SECONDS)
        except TimeoutError:
            return [Outcome(channel, sent=False, kind="TimeoutError") for channel in self.channels]
        except Exception as exc:  # noqa: BLE001 - a notification must never break a run
            logger.warning("Notifications failed: %s", type(exc).__name__)
            kind = type(exc).__name__
            return [Outcome(channel, sent=False, kind=kind) for channel in self.channels]

    async def _send_all(self, facts: IncidentFacts) -> list[Outcome]:
        targets: list[tuple[Channel, str, dict[str, Any]]] = []
        if self._slack:
            targets.append(("slack", self._slack, self.slack_body(facts)))
        if self._webhook:
            targets.append(("webhook", self._webhook, self.webhook_body(facts)))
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
