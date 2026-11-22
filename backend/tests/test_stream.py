"""Tests for app.api.stream (SSE broadcaster and event stream) — task T10.

Covers:
- AgentEvent serialises to the documented JSON shape {type, incident_id, payload}.
- Broadcaster fans an event out to every subscribed client and stops
  delivering after unsubscribe.
- event_source: sends the `connected` handshake first, then each agent event
  as an unnamed SSE message (so the browser's `onmessage` receives it), in
  publish order, and unsubscribes when the client goes away.
- The route is mounted at GET /api/v1/stream.

These tests do not touch the database.
"""

from __future__ import annotations

import json

import pytest

from app.api.stream import AgentEvent, Broadcaster, event_source
from app.main import create_app


class TestAgentEvent:
    def test_json_shape(self) -> None:
        event = AgentEvent("fix_proposed", "inc-1", {"risk": "low"})
        assert json.loads(event.to_json()) == {
            "type": "fix_proposed",
            "incident_id": "inc-1",
            "payload": {"risk": "low"},
        }

    def test_payload_defaults_to_empty_object(self) -> None:
        assert json.loads(AgentEvent("node_entered", "inc-1").to_json())["payload"] == {}


class TestBroadcaster:
    @pytest.mark.anyio
    async def test_fans_out_to_every_subscriber(self) -> None:
        b = Broadcaster()
        first, second = b.subscribe(), b.subscribe()
        event = AgentEvent("node_entered", "inc-1", {"node": "analyze"})

        await b.broadcast(event)

        assert b.subscriber_count == 2
        assert first.get_nowait() is event
        assert second.get_nowait() is event

    @pytest.mark.anyio
    async def test_unsubscribed_client_receives_nothing(self) -> None:
        b = Broadcaster()
        q = b.subscribe()
        b.unsubscribe(q)

        await b.broadcast(AgentEvent("node_entered", "inc-1"))

        assert b.subscriber_count == 0
        assert q.empty()

    def test_unsubscribe_twice_is_harmless(self) -> None:
        b = Broadcaster()
        q = b.subscribe()
        b.unsubscribe(q)
        b.unsubscribe(q)
        assert b.subscriber_count == 0

    @pytest.mark.anyio
    async def test_broadcast_with_no_subscribers_does_not_raise(self) -> None:
        await Broadcaster().broadcast(AgentEvent("node_entered", "inc-1"))


class TestEventSource:
    @pytest.mark.anyio
    async def test_handshake_then_events_in_order(self) -> None:
        b = Broadcaster()
        stream = event_source(b)

        handshake = await anext(stream)
        assert handshake["event"] == "connected"
        assert b.subscriber_count == 1  # subscribed before the handshake is sent

        await b.broadcast(AgentEvent("node_entered", "inc-1", {"node": "analyze"}))
        await b.broadcast(AgentEvent("report_written", "inc-1", {"status": "resolved"}))
        first, second = await anext(stream), await anext(stream)
        await stream.aclose()

        assert json.loads(first["data"])["type"] == "node_entered"
        assert json.loads(second["data"]) == {
            "type": "report_written",
            "incident_id": "inc-1",
            "payload": {"status": "resolved"},
        }

    @pytest.mark.anyio
    async def test_agent_events_are_unnamed_messages(self) -> None:
        """A named SSE event would bypass the browser's `EventSource.onmessage`."""
        b = Broadcaster()
        stream = event_source(b)
        await anext(stream)

        await b.broadcast(AgentEvent("awaiting_approval", "inc-1"))
        message = await anext(stream)
        await stream.aclose()

        assert "event" not in message

    @pytest.mark.anyio
    async def test_client_is_unsubscribed_when_the_stream_closes(self) -> None:
        b = Broadcaster()
        stream = event_source(b)
        await anext(stream)
        assert b.subscriber_count == 1

        await stream.aclose()

        assert b.subscriber_count == 0


class TestRoute:
    def test_stream_route_is_mounted(self) -> None:
        paths = create_app().openapi()["paths"]
        assert "get" in paths["/api/v1/stream"]
