"""The LLM's daily token budget (``LLM_DAILY_TOKEN_BUDGET``).

Counted from what is already stored: every call to the model leaves an
``llm_called`` event with the tokens it sent and received.  So the count
survives a restart, and nothing new has to be written on the hot path.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlmodel import Session, col, select

import app.db.session as db_session_module
from app.config import Settings
from app.db.models import IncidentEvent


def start_of_day(now: datetime) -> datetime:
    """Midnight UTC of the day *now* is in."""
    utc = now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)
    return utc.replace(hour=0, minute=0, second=0, microsecond=0)


def tokens_used_today(now: datetime | None = None) -> int:
    """Tokens the LLM sent and received since midnight UTC."""
    since = start_of_day(now or datetime.now(UTC))
    with Session(db_session_module.engine) as session:
        payloads = session.exec(
            select(IncidentEvent.payload).where(
                col(IncidentEvent.type) == "llm_called",
                col(IncidentEvent.created_at) >= since,
            )
        ).all()
    total = 0
    for payload in payloads:
        try:
            data = json.loads(payload)
        except ValueError:
            continue
        if isinstance(data, dict):
            for key in ("input_tokens", "output_tokens"):
                value = data.get(key)
                if isinstance(value, int) and value > 0:
                    total += value
    return total


def budget_reached(settings: Settings, now: datetime | None = None) -> bool:
    """Whether today's budget is used up; never, without a budget."""
    budget = settings.llm_daily_token_budget
    return budget > 0 and tokens_used_today(now) >= budget
