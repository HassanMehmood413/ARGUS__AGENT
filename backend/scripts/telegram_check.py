"""Check the Telegram setup and find the chat id (``make telegram-check``).

Run it while Argus is stopped: Telegram gives a bot's updates to one reader at
a time.

1. Reads TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID and TELEGRAM_APPROVER_IDS the way
   Argus does (``backend/.env`` or the environment), in this process.
2. Says which bot the token belongs to (``getMe``).
3. Without TELEGRAM_CHAT_ID: lists the chats that wrote to the bot (id, kind,
   name), waiting up to a minute for one, so the chat id can be set.  It marks
   nothing as read.
4. With TELEGRAM_CHAT_ID: sends a test message there and says who can approve
   in it.

It never prints the token, and it reports a failure by its kind only.

Usage::

    uv run python scripts/telegram_check.py
"""

from __future__ import annotations

import asyncio
import sys
import time
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.integrations.telegram import TelegramBot, TelegramError, approvals_possible

WAIT_SECONDS = 60
"""How long to wait for a first message to the bot."""

TEST_MESSAGE = (
    "<b>👁 Argus is connected to this chat.</b>\n\n"
    "I will write here when I fix something by myself, and ask here before a major fix."
)


def _chat_line(chat: dict[str, Any]) -> str:
    name = chat.get("title") or " ".join(
        str(part) for part in (chat.get("first_name"), chat.get("last_name")) if part
    )
    user = f" @{chat['username']}" if chat.get("username") else ""
    return f"  {chat.get('id')}  ({chat.get('type', '?')})  {name}{user}".rstrip()


def _chats(updates: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for update in updates:
        message = update.get("message") or update.get("my_chat_member") or {}
        chat = message.get("chat") if isinstance(message, dict) else None
        if isinstance(chat, dict) and isinstance(chat.get("id"), int):
            found[chat["id"]] = chat
    return found


def _failure(error: TelegramError) -> str:
    if error.status in (401, 404):
        return f"Telegram does not accept this token ({error.kind}). Copy it again from @BotFather."
    if error.status == 409:
        return (
            f"Another process reads this bot's updates ({error.kind}): stop Argus, or "
            "anything else that uses this token, and run this again."
        )
    return f"Telegram could not be reached or refused the call ({error.kind})."


async def _find_chats(bot: TelegramBot, username: str) -> int:
    print(f"TELEGRAM_CHAT_ID is not set. Send any message to @{username} in Telegram now;")
    print(f"waiting up to {WAIT_SECONDS} seconds for it...")
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        wait = max(1, min(10, int(deadline - time.monotonic())))
        updates = await bot.call(
            "getUpdates",
            {"timeout": wait, "allowed_updates": ["message", "my_chat_member", "callback_query"]},
            timeout=wait + 10,
        )
        listed = updates if isinstance(updates, list) else []
        chats = _chats([u for u in listed if isinstance(u, dict)])
        if chats:
            print("Chats that wrote to the bot:")
            for chat in chats.values():
                print(_chat_line(chat))
            print("Put the one Argus should write to in backend/.env as TELEGRAM_CHAT_ID=<id>,")
            print("then run make telegram-check again to send a test message.")
            return 0
        if updates:
            await asyncio.sleep(1)  # only presses or other updates: do not spin
    print("No message arrived. Send one to the bot and run this again.")
    return 1


async def check(transport: httpx.AsyncBaseTransport | None = None) -> int:
    """The whole check; returns the exit code.  *transport* replaces the network in tests."""
    try:
        settings = Settings()
    except ValidationError as error:
        # Never str(error): it would repeat the input, which may be the token.
        for problem in error.errors():
            print(f"{'.'.join(str(p) for p in problem['loc'])}: {problem['msg']}")
        return 1
    token = settings.telegram_bot_token.get_secret_value()
    if not token:
        print("TELEGRAM_BOT_TOKEN is not set. In Telegram, talk to @BotFather, send /newbot,")
        print("and put the token it gives you in backend/.env as TELEGRAM_BOT_TOKEN=...")
        return 1

    bot = TelegramBot(token, transport)
    try:
        me = await bot.me()
        username = str(me.get("username") or "your bot")
        print(f"Bot: @{username} ({me.get('first_name', '')})")
        if not settings.telegram_chat_id:
            return await _find_chats(bot, username)
        chat = int(settings.telegram_chat_id)
        sent = await bot.send(chat, TEST_MESSAGE)
    except TelegramError as error:
        if error.status == 400 and settings.telegram_chat_id:
            print(
                f"Telegram did not accept TELEGRAM_CHAT_ID ({error.kind}). Is the id right, "
                "and did that chat write to the bot first?"
            )
        else:
            print(_failure(error))
        return 1

    print(f"Test message sent to chat {chat} (message {sent.message_id}).")
    if not approvals_possible(settings):
        print("Nobody can approve in this chat: it is a group and TELEGRAM_APPROVER_IDS is empty.")
    elif settings.telegram_approver_ids:
        ids = ", ".join(str(user) for user in settings.telegram_approver_ids)
        print(f"Approve and Reject work for these Telegram users: {ids}.")
    else:
        print("Approve and Reject work for the owner of this private chat.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(check()))
