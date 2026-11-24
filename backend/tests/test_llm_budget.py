"""Tests for production hardening: the LLM's daily token budget and SQLite.

Covers:
- Tokens are counted from today's stored llm_called events (midnight UTC),
  sent and received; other events and other days do not count.
- With LLM_DAILY_TOKEN_BUDGET reached, the model is not asked: the built-in
  rules diagnose, marked as a fallback that waits for a person, and the
  reasoning says why. Without a budget, nothing is ever counted.
- /api/v1/health says when the budget is reached; the Summoning Circle shows
  today's use.
- Every SQLite connection uses write-ahead logging and a busy timeout.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session

from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.nodes.analyze import analyze
from app.agents.nodes.collect_evidence import collect_evidence
from app.agents.state import AgentState
from app.api.health import health
from app.api.status import llm_check
from app.config import Settings
from app.db.models import Incident, IncidentEvent
from app.db.session import BUSY_TIMEOUT_MS, _make_engine
from app.integrations.clients import build_clients
from app.integrations.llm import LLMCall, LLMProvider
from app.integrations.llm_budget import budget_reached, start_of_day, tokens_used_today

NOW = datetime(2026, 11, 24, 15, 30, tzinfo=UTC)


class Recording(LLMProvider):
    """A model that counts how often it is asked."""

    model = "openai/gpt-4o-mini"

    def __init__(self) -> None:
        self.asked = 0

    async def diagnose(
        self, context: IncidentContext, hint: Diagnosis, calls: list[LLMCall] | None = None
    ) -> Diagnosis:
        self.asked += 1
        return hint.model_copy(update={"source": "llm", "model": self.model})


def _record(
    session: Session,
    at: datetime,
    tokens: tuple[int | None, int | None] = (900, 120),
    kind: str = "llm_called",
) -> None:
    incident = Incident(pod_name="frozen-specter", namespace="default")
    session.add(incident)
    session.commit()
    payload = {"model": "m", "input_tokens": tokens[0], "output_tokens": tokens[1]}
    session.add(
        IncidentEvent(
            incident_id=incident.id, type=kind, payload=json.dumps(payload), created_at=at
        )
    )
    session.commit()


class TestCounting:
    def test_start_of_day_is_midnight_utc(self) -> None:
        assert start_of_day(NOW) == datetime(2026, 11, 24, tzinfo=UTC)
        riyadh = NOW.astimezone(UTC).replace(hour=22).astimezone()
        assert start_of_day(riyadh).tzinfo == UTC

    def test_only_todays_model_calls_count(self, db_session: Session) -> None:
        _record(db_session, NOW - timedelta(hours=2), (900, 120))
        _record(db_session, NOW - timedelta(minutes=5), (1000, 200))
        _record(db_session, NOW - timedelta(days=1), (5000, 500))
        _record(db_session, NOW - timedelta(minutes=1), (7000, 700), kind="node_entered")
        _record(db_session, NOW - timedelta(minutes=1), (None, None))

        assert tokens_used_today(NOW) == 900 + 120 + 1000 + 200

    def test_an_unreadable_payload_counts_nothing(self, db_session: Session) -> None:
        incident = Incident(pod_name="x", namespace="default")
        db_session.add(incident)
        db_session.commit()
        db_session.add(
            IncidentEvent(
                incident_id=incident.id, type="llm_called", payload="not json", created_at=NOW
            )
        )
        db_session.commit()
        assert tokens_used_today(NOW) == 0

    def test_the_budget(self, db_session: Session) -> None:
        _record(db_session, NOW - timedelta(minutes=5), (900, 100))
        assert budget_reached(Settings(llm_daily_token_budget=1000), NOW) is True
        assert budget_reached(Settings(llm_daily_token_budget=1001), NOW) is False
        assert budget_reached(Settings(llm_daily_token_budget=0), NOW) is False


async def _analyze(llm: LLMProvider, settings: Settings) -> AgentState:
    clients = dataclasses.replace(build_clients(settings), llm=llm)
    state = AgentState(incident_id="inc-1", pod_name="frozen-specter", namespace="default")
    state.update(await collect_evidence(state, settings, clients))
    return await analyze(state, settings, clients)


class TestAnalyze:
    @pytest.mark.anyio
    async def test_a_used_up_budget_means_the_rules_and_no_call(self, db_session: Session) -> None:
        _record(db_session, datetime.now(UTC), (4000, 500))
        model = Recording()

        result = await _analyze(model, Settings(llm_daily_token_budget=4000))

        assert model.asked == 0
        diagnosis = result["diagnosis"]
        assert diagnosis["source"] == "fallback"
        assert diagnosis["reasoning"].startswith(
            "Today's LLM budget (LLM_DAILY_TOKEN_BUDGET) is used up, so the built-in rules "
            "diagnosed this incident; any fix they propose waits for a human."
        )
        assert result["llm_calls"] == []

    @pytest.mark.anyio
    async def test_the_model_is_asked_while_the_budget_lasts(self, db_session: Session) -> None:
        _record(db_session, datetime.now(UTC), (900, 100))
        model = Recording()

        result = await _analyze(model, Settings(llm_daily_token_budget=50_000))

        assert model.asked == 1
        assert result["diagnosis"]["source"] == "llm"

    @pytest.mark.anyio
    async def test_without_a_budget_the_model_is_always_asked(self, db_session: Session) -> None:
        _record(db_session, datetime.now(UTC), (10_000_000, 0))
        model = Recording()
        await _analyze(model, Settings())
        assert model.asked == 1


class TestShown:
    def test_health_says_when_the_budget_is_reached(self, db_session: Session) -> None:
        _record(db_session, datetime.now(UTC), (900, 100))
        settings = Settings(llm_provider="openai", llm_daily_token_budget=1000)
        assert health(settings).llm_budget_reached is True
        assert (
            health(settings.model_copy(update={"llm_daily_token_budget": 0})).llm_budget_reached
            is False
        )
        # The rules cost nothing: no budget can be reached without a model.
        assert health(Settings(llm_daily_token_budget=1)).llm_budget_reached is False

    def test_the_summoning_circle_shows_todays_use(self) -> None:
        settings = Settings(
            llm_provider="openai", openai_model="openai/gpt-4o-mini", llm_daily_token_budget=200_000
        )
        check = llm_check(settings, "llm", tokens_today=12_345)
        assert check.ok is True
        assert check.message == (
            "The last diagnosis came from the model. 12,345 of 200,000 tokens used today."
        )
        spent = llm_check(settings, "llm", tokens_today=200_000)
        assert spent.ok is False
        assert spent.message == (
            "Today's budget is used up (200,000 of 200,000 tokens): the built-in rules "
            "diagnose until midnight UTC."
        )


class TestSqlite:
    def test_every_connection_uses_wal_and_a_busy_timeout(self, tmp_path: Path) -> None:
        engine: Engine = _make_engine(f"sqlite:///{(tmp_path / 'argus.db').as_posix()}")
        try:
            with engine.connect() as connection:
                assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"
                assert connection.execute(text("PRAGMA busy_timeout")).scalar() == BUSY_TIMEOUT_MS
                assert connection.execute(text("PRAGMA synchronous")).scalar() == 1
        finally:
            engine.dispose()
