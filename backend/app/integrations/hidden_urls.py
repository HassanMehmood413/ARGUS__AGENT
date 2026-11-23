"""Secret addresses kept out of the logs.

A notification webhook's URL is a secret (anyone who has it can post to the
channel), and every Telegram Bot API address contains the bot token.  ``httpx``
logs the URL of every request at INFO, so a filter on its logger replaces any
registered address with a placeholder, whatever the log level of the
deployment is.  Requests to anything else (Prometheus, for example) are logged
as before.

``hide_url`` registers a whole address; ``hide_url_prefix`` registers every
address under a prefix (``https://api.telegram.org/bot<token>/``).  The filter
looks at the arguments of a record and at its message, as text, wherever the
address appears in them.

This module imports nothing of the application, so every client that sends to
a secret address can register it as it is built.
"""

from __future__ import annotations

import logging
import re

import httpx

__all__ = ["HIDDEN_URL", "hide_url", "hide_url_prefix"]

HIDDEN_URL = "[notification endpoint]"


class _SecretUrlFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self.urls: set[str] = set()
        self.prefixes: set[str] = set()
        self._pattern: re.Pattern[str] | None = None

    def _compile(self) -> None:
        # Longest first, so an address is replaced whole, not a part of it.
        whole = sorted(self.urls, key=len, reverse=True)
        parts = [re.escape(url) for url in whole]
        parts += [re.escape(prefix) + r"[^\s\"'<>]*" for prefix in sorted(self.prefixes)]
        self._pattern = re.compile("|".join(parts)) if parts else None

    def hide(self, *urls: str) -> None:
        for url in urls:
            if url:
                # As configured, and as httpx writes it after normalising it.
                self.urls.update({url, str(httpx.URL(url))})
        self._compile()

    def hide_prefix(self, prefix: str) -> None:
        if prefix:
            self.prefixes.update({prefix, str(httpx.URL(prefix))})
            self._compile()

    def _scrub(self, value: object) -> object:
        if self._pattern is None or not isinstance(value, str | httpx.URL):
            return value
        text = str(value)
        hidden = self._pattern.sub(HIDDEN_URL, text)
        return hidden if hidden != text else value

    def filter(self, record: logging.LogRecord) -> bool:
        if self._pattern is None:
            return True
        if isinstance(record.args, tuple):
            record.args = tuple(self._scrub(arg) for arg in record.args)
        if isinstance(record.msg, str):
            record.msg = self._pattern.sub(HIDDEN_URL, record.msg)
        return True


_filter = _SecretUrlFilter()
logging.getLogger("httpx").addFilter(_filter)


def hide_url(*urls: str) -> None:
    """Keep these whole addresses out of the HTTP client's log."""
    _filter.hide(*urls)


def hide_url_prefix(prefix: str) -> None:
    """Keep every address that starts with *prefix* out of the HTTP client's log."""
    _filter.hide_prefix(prefix)
