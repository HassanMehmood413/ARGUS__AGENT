"""A stand-in for the Telegram Bot API, for tests.  Nothing leaves the machine.

``FakeTelegram`` is the handler of an ``httpx.MockTransport``: it records each
call and answers as Telegram does.  ``getUpdates`` behaves like the real one:
an update stays until a later call confirms it with ``offset``, and with
nothing to hand out the call waits a moment, as a long poll does, so a reader
of presses does not spin.  Tests queue presses from their own thread while the
application runs in another, hence the lock.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from typing import Any

import httpx

# The shape of a bot token, built so that no secret scanner mistakes it for one.
TOKEN = "".join(["4242424242", ":", "notarealtelegramtoken", "0" * 15])
SECRET_PART = TOKEN.split(":")[1]
CHAT = 5550001
"""A private chat: its id is its owner's user id."""

OWNER = {"id": CHAT, "is_bot": False, "first_name": "Ada", "last_name": "Lovelace"}
STRANGER = {"id": 6660006, "is_bot": False, "first_name": "Mallory", "username": "mallory"}

Answer = Callable[[dict[str, Any]], httpx.Response]


class FakeTelegram:
    """The Bot API: records each call and answers as Telegram does."""

    def __init__(self, idle_seconds: float = 0.02) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.paths: list[str] = []
        self.answers: dict[str, Answer] = {}
        self.updates: list[dict[str, Any]] = []
        self.next_id = 100
        self.idle_seconds = idle_seconds
        self._next_update = 0
        self._next_query = 0
        self._lock = threading.Lock()

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        method = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        with self._lock:
            self.paths.append(request.url.path)
            self.calls.append((method, body))
            answer = self.answers.get(method)
        if answer is not None:
            return answer(body)
        if method == "sendMessage":
            with self._lock:
                self.next_id += 1
                message_id = self.next_id
            result = {"message_id": message_id, "chat": {"id": body["chat_id"]}}
            return httpx.Response(200, json={"ok": True, "result": result})
        if method == "getUpdates":
            return await self._get_updates(body)
        if method == "getMe":
            me = {"id": 4242424242, "is_bot": True, "first_name": "Argus", "username": "argus_bot"}
            return httpx.Response(200, json={"ok": True, "result": me})
        return httpx.Response(200, json={"ok": True, "result": True})

    async def _get_updates(self, body: dict[str, Any]) -> httpx.Response:
        offset = body.get("offset")
        with self._lock:
            if isinstance(offset, int):
                self.updates = [u for u in self.updates if u["update_id"] >= offset]
            pending = list(self.updates)
        if not pending:
            await asyncio.sleep(self.idle_seconds)
        return httpx.Response(200, json={"ok": True, "result": pending})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    # ── What tests do and look at ─────────────────────────────────────────────

    def press(
        self, data: str, person: dict[str, Any] = OWNER, chat_id: int = CHAT, message_id: int = 101
    ) -> str:
        """Queue a press of a button; return the press's id."""
        with self._lock:
            self._next_update += 1
            self._next_query += 1
            query_id = f"press-{self._next_query}"
            self.updates.append(
                {
                    "update_id": self._next_update,
                    "callback_query": {
                        "id": query_id,
                        "from": person,
                        "message": {
                            "message_id": message_id,
                            "chat": {"id": chat_id, "type": "private" if chat_id > 0 else "group"},
                        },
                        "chat_instance": "1",
                        "data": data,
                    },
                }
            )
        return query_id

    def queue(self, update: dict[str, Any]) -> None:
        with self._lock:
            self._next_update += 1
            self.updates.append({"update_id": self._next_update, **update})

    def bodies(self, method: str) -> list[dict[str, Any]]:
        with self._lock:
            return [body for name, body in self.calls if name == method]

    def sent(self) -> list[dict[str, Any]]:
        return self.bodies("sendMessage")

    def answered(self) -> list[tuple[str, str]]:
        return [(b["callback_query_id"], b["text"]) for b in self.bodies("answerCallbackQuery")]

    def removed(self) -> list[int]:
        """The messages whose buttons were removed."""
        return [b["message_id"] for b in self.bodies("editMessageReplyMarkup")]


def refuse(status: int, description: str = "Bad Request: chat not found", **extra: Any) -> Answer:
    """An answer of Telegram that refuses the call."""

    def answer(body: dict[str, Any]) -> httpx.Response:
        return httpx.Response(
            status, json={"ok": False, "error_code": status, "description": description, **extra}
        )

    return answer
