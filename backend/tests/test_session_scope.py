"""Tests for the rule that a request gives its database connection back before the
investigation it starts runs in the background (app.api.deps.SessionDep).

With FastAPI's default scope the request's session closed only after its
background tasks, so every request that started an investigation kept its
connection for the whole investigation.  Twenty alerts at once exhausted the pool
(5 + 10 connections): the 16th request waited 30 s and failed with a 500.

Covers:
- POST /api/v1/incidents and the Alertmanager webhook: when the investigation
  starts, no connection is checked out any more.
- Twenty test incidents started at once all succeed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.db.session as db_session_module


def _connections_in_use() -> int:
    """Connections the application's engine has handed out and not taken back."""
    return int(db_session_module.engine.pool.checkedout())  # type: ignore[attr-defined]


@pytest.fixture()
def seen_at_start(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Replace the investigation: it only notes how many connections are in use
    when it starts."""
    seen: list[int] = []

    async def fake_run_agent(*args: Any, **kwargs: Any) -> None:
        seen.append(_connections_in_use())

    monkeypatch.setattr("app.api.incidents.run_agent", fake_run_agent)
    monkeypatch.setattr("app.api.webhooks.run_agent", fake_run_agent)
    return seen


def test_a_test_incident_gives_its_connection_back_before_it_runs(
    client: TestClient, seen_at_start: list[int]
) -> None:
    response = client.post("/api/v1/incidents", json={"scenario": "oom"})
    assert response.status_code == 201
    assert seen_at_start == [0]


def test_an_alert_gives_its_connection_back_before_it_is_investigated(
    client: TestClient, seen_at_start: list[int]
) -> None:
    alert = {
        "status": "firing",
        "labels": {"namespace": "default", "deployment": "ghost-app", "severity": "critical"},
        "annotations": {},
    }
    response = client.post("/api/v1/webhooks/alertmanager", json={"alerts": [alert]})
    assert response.status_code == 200
    assert seen_at_start == [0]


def test_twenty_test_incidents_at_once_all_start(
    client: TestClient, seen_at_start: list[int]
) -> None:
    scenarios = ["crash_loop", "oom", "bad_release", "not_responding"]

    def start(index: int) -> int:
        body = {"scenario": scenarios[index % len(scenarios)]}
        return client.post("/api/v1/incidents", json=body).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(start, range(20)))

    assert codes == [201] * 20
    assert len(seen_at_start) == 20
