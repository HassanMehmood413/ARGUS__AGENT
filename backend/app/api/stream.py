"""SSE stream endpoint and event broadcaster.

Architecture
------------
A module-level ``Broadcaster`` holds a list of per-client ``asyncio.Queue``
instances.  Any part of the application calls ``broadcast(event)`` to fan-out
an event to every connected client.

The ``GET /api/v1/stream`` endpoint registers a new queue, streams events as
Server-Sent Events, and removes the queue on disconnect.

Event shape (JSON)::

    {
        "type": "node_entered | analysis_complete | fix_proposed |
                 awaiting_approval | fix_applied | report_written | error",
        "incident_id": "<uuid>",
        "payload": { ... }
    }

Wire format
-----------
Every agent event is sent as a default (unnamed) SSE message whose ``data`` is
the JSON object above, so a browser receives all of them through a single
``EventSource.onmessage`` handler and switches on ``type``.  Only the initial
handshake uses a named event (``connected``).  Keep-alive pings are SSE
comments sent by ``sse-starlette``; browsers ignore them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter
from sse_starlette.sse import EventSourceResponse

from app.api.deps import DashboardIdentityDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["stream"])

PING_INTERVAL_SECONDS = 15


# ── Event model ───────────────────────────────────────────────────────────────


class AgentEvent:
    """A single event emitted by the agent and broadcast to SSE clients."""

    __slots__ = ("type", "incident_id", "payload")

    def __init__(
        self,
        type: str,  # noqa: A002
        incident_id: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.type = type
        self.incident_id = incident_id
        self.payload = payload or {}

    def to_json(self) -> str:
        return json.dumps(
            {
                "type": self.type,
                "incident_id": self.incident_id,
                "payload": self.payload,
            }
        )


# ── Broadcaster ───────────────────────────────────────────────────────────────


class Broadcaster:
    """Fan-out broadcaster: one queue per connected SSE client."""

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue[AgentEvent]] = []

    def subscribe(self) -> asyncio.Queue[AgentEvent]:
        """Register a new client queue and return it."""
        q: asyncio.Queue[AgentEvent] = asyncio.Queue()
        self._queues.append(q)
        logger.debug("SSE client subscribed (total=%d)", len(self._queues))
        return q

    def unsubscribe(self, q: asyncio.Queue[AgentEvent]) -> None:
        """Remove a client queue (called on disconnect)."""
        with contextlib.suppress(ValueError):
            self._queues.remove(q)
        logger.debug("SSE client unsubscribed (total=%d)", len(self._queues))

    async def broadcast(self, event: AgentEvent) -> None:
        """Fan the event out to every subscribed client queue."""
        for q in list(self._queues):
            await q.put(event)
        logger.debug(
            "broadcast type=%s incident_id=%s clients=%d",
            event.type,
            event.incident_id,
            len(self._queues),
        )

    @property
    def subscriber_count(self) -> int:
        return len(self._queues)


# Module-level broadcaster — shared across the whole process.
broadcaster = Broadcaster()


# ── SSE endpoint ──────────────────────────────────────────────────────────────


async def event_source(
    source: Broadcaster, expires_at: int | None = None
) -> AsyncIterator[dict[str, str]]:
    """Yield SSE messages for one client until it disconnects.

    The client is subscribed before the handshake is sent, so no event
    published after ``connected`` can be missed.
    """
    q = source.subscribe()
    try:
        yield {"event": "connected", "data": json.dumps({"status": "connected"})}
        while True:
            try:
                remaining = None if expires_at is None else expires_at - time.time()
                if remaining is not None and remaining <= 0:
                    break
                async with asyncio.timeout(remaining):
                    event = await q.get()
            except TimeoutError:
                break
            if expires_at is None or time.time() < expires_at:
                yield {"data": event.to_json()}
    finally:
        source.unsubscribe(q)


@router.get("/stream")
async def stream_events(identity: DashboardIdentityDep) -> EventSourceResponse:
    """Stream agent events as Server-Sent Events.

    Each message's data field is a JSON string matching the AgentEvent schema.
    The stream stays open until the client disconnects.
    """
    return EventSourceResponse(
        event_source(broadcaster, identity.expires_at if identity else None),
        ping=PING_INTERVAL_SECONDS,
        headers={"Cache-Control": "no-store"},
    )
