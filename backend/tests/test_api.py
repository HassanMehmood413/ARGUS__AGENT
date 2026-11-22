"""Tests for FastAPI routes.

Covers:
- GET /healthz returns {"status": "ok"}.
- GET /api/v1/incidents returns an empty list when no incidents exist.
- GET /api/v1/incidents returns incidents sorted newest-first.
- GET /api/v1/incidents/{id} returns 404 for unknown ID.
- GET /api/v1/incidents/{id} returns the incident for a known ID.
- POST /api/v1/incidents/{id}/decision returns 404 for unknown ID.
- POST /api/v1/incidents/{id}/decision returns 409 when status is not awaiting_approval.
- POST /api/v1/incidents/{id}/decision (approve) records decision and enqueues resume.
- POST /api/v1/incidents/{id}/decision (reject) records decision and enqueues resume.
- POST /api/v1/webhooks/alertmanager creates incidents for firing alerts.
- POST /api/v1/webhooks/alertmanager skips resolved alerts.
- POST /api/v1/webhooks/alertmanager extracts namespace + deployment from labels.
- POST /api/v1/webhooks/alertmanager falls back to service when deployment absent.

All tests use a temporary SQLite database via db_engine fixture.
Background tasks (graph runs) are not awaited in these tests — we verify
the HTTP layer only.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.db.models import Incident, IncidentStatus, Severity
from app.main import create_app


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture()
def client(db_engine: Any, tmp_settings: Any) -> TestClient:  # type: ignore[no-untyped-def]
    """TestClient backed by the per-test temporary database.

    - tmp_settings points DATABASE_URL at a temp file.
    - db_engine patches app.db.session.engine so get_session() uses the temp DB.
    - create_app(tmp_settings) passes tmp_settings to lifespan so init_db()
      also targets the temp DB.
    """
    app = create_app(tmp_settings)
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c  # type: ignore[misc]


def _make_incident(session: Session, **kwargs: Any) -> Incident:
    defaults: dict[str, Any] = dict(
        id=str(uuid.uuid4()),
        pod_name="ghost-app-xyz",
        namespace="default",
        status=IncidentStatus.pending,
        severity=Severity.medium,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    defaults.update(kwargs)
    inc = Incident(**defaults)
    session.add(inc)
    session.commit()
    session.refresh(inc)
    return inc


# ── /healthz ──────────────────────────────────────────────────────────────────


class TestHealthz:
    def test_returns_ok(self, client: TestClient) -> None:
        resp = client.get("/healthz")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


# ── GET /api/v1/incidents ─────────────────────────────────────────────────────


class TestListIncidents:
    def test_empty_list(self, client: TestClient) -> None:
        resp = client.get("/api/v1/incidents")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_returns_incident(self, client: TestClient, db_session: Session) -> None:
        _make_incident(db_session)
        resp = client.get("/api/v1/incidents")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["podName"] == "ghost-app-xyz"

    def test_newest_first(self, client: TestClient, db_session: Session) -> None:
        import time
        inc1 = _make_incident(db_session, id=str(uuid.uuid4()), pod_name="old-pod")
        time.sleep(0.01)
        inc2 = _make_incident(db_session, id=str(uuid.uuid4()), pod_name="new-pod")
        resp = client.get("/api/v1/incidents")
        data = resp.json()
        assert len(data) == 2
        # Newest first: inc2 should be first
        assert data[0]["id"] == inc2.id

    def test_response_shape(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session)
        resp = client.get("/api/v1/incidents")
        item = resp.json()[0]
        required_keys = {
            "id", "podName", "namespace", "status", "severity",
            "createdAt", "updatedAt",
        }
        assert required_keys <= set(item.keys())
        assert item["id"] == inc.id


# ── GET /api/v1/incidents/{id} ────────────────────────────────────────────────


class TestGetIncident:
    def test_404_for_unknown(self, client: TestClient) -> None:
        resp = client.get(f"/api/v1/incidents/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_returns_incident(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session)
        resp = client.get(f"/api/v1/incidents/{inc.id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == inc.id


# ── POST /api/v1/incidents/{id}/decision ─────────────────────────────────────


class TestDecision:
    def test_404_for_unknown(self, client: TestClient) -> None:
        resp = client.post(
            f"/api/v1/incidents/{uuid.uuid4()}/decision",
            json={"approved": True},
        )
        assert resp.status_code == 404

    def test_409_when_not_awaiting(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.pending)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": True},
        )
        assert resp.status_code == 409

    def test_approve_records_decision(
        self, client: TestClient, db_session: Session
    ) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": True, "reason": "looks good"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "approved"
        assert data["decisionReason"] == "looks good"

    def test_reject_records_decision(
        self, client: TestClient, db_session: Session
    ) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": False, "reason": "too risky"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "rejected"
        assert data["decisionReason"] == "too risky"

    def test_approve_without_reason(
        self, client: TestClient, db_session: Session
    ) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": True},
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "approved"


# ── POST /api/v1/webhooks/alertmanager ────────────────────────────────────────


class TestAlertmanagerWebhook:
    def _firing_alert(self, **label_overrides: str) -> dict[str, Any]:
        labels: dict[str, str] = {
            "namespace": "default",
            "deployment": "ghost-app",
            "severity": "critical",
        }
        labels.update(label_overrides)
        return {"status": "firing", "labels": labels, "annotations": {}}

    def test_creates_incident_for_firing_alert(
        self, client: TestClient, db_session: Session
    ) -> None:
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": [self._firing_alert()]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["created"]) == 1
        assert data["skipped"] == 0

    def test_skips_resolved_alerts(self, client: TestClient) -> None:
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": [{"status": "resolved", "labels": {}, "annotations": {}}]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["created"]) == 0
        assert data["skipped"] == 1

    def test_extracts_namespace_and_deployment(
        self, client: TestClient, db_session: Session
    ) -> None:
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": [self._firing_alert(namespace="default", deployment="my-app")]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["created"]) == 1
        # Verify the incident was written to the DB with the right labels.
        incident_id = data["created"][0]
        db_session.expire_all()
        inc = db_session.get(Incident, incident_id)
        assert inc is not None
        assert inc.namespace == "default"
        assert inc.pod_name == "my-app"

    def test_falls_back_to_service_label(
        self, client: TestClient, db_session: Session
    ) -> None:
        alert = {
            "status": "firing",
            "labels": {"namespace": "default", "service": "my-svc"},
            "annotations": {},
        }
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": [alert]},
        )
        assert resp.status_code == 200
        incident_id = resp.json()["created"][0]
        db_session.expire_all()
        inc = db_session.get(Incident, incident_id)
        assert inc is not None
        assert inc.pod_name == "my-svc"

    def test_multiple_firing_alerts(
        self, client: TestClient, db_session: Session
    ) -> None:
        alerts = [self._firing_alert(deployment=f"app-{i}") for i in range(3)]
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": alerts},
        )
        assert resp.status_code == 200
        assert len(resp.json()["created"]) == 3

    def test_mixed_firing_and_resolved(
        self, client: TestClient, db_session: Session
    ) -> None:
        alerts = [
            self._firing_alert(deployment="app-1"),
            {"status": "resolved", "labels": {}, "annotations": {}},
            self._firing_alert(deployment="app-2"),
        ]
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": alerts},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["created"]) == 2
        assert data["skipped"] == 1

    def test_empty_alerts_list(self, client: TestClient) -> None:
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": []},
        )
        assert resp.status_code == 200
        assert resp.json() == {"created": [], "skipped": 0}

    def test_severity_mapping(
        self, client: TestClient, db_session: Session
    ) -> None:
        resp = client.post(
            "/api/v1/webhooks/alertmanager",
            json={"alerts": [self._firing_alert(severity="critical")]},
        )
        assert resp.status_code == 200
        incident_id = resp.json()["created"][0]
        db_session.expire_all()
        inc = db_session.get(Incident, incident_id)
        assert inc is not None
        assert inc.severity == Severity.critical
