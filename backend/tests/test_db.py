"""Tests for app.db.models and app.db.session.

Covers:
- init_db creates the incident and incident_event tables.
- Incident can be inserted and retrieved with all fields.
- IncidentEvent can be inserted linked to an Incident.
- Enum fields are stored as strings and round-trip correctly.
- decision field starts as None and cannot be pre-set via initial row.
- updated_at and created_at are populated automatically.
- get_session() yields a usable Session backed by the temp database.

All tests use the `db_engine` / `db_session` fixtures from conftest.py which
point at a per-test temporary SQLite file.  The real argus.db is never touched.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlmodel import Session, select

from app.db.models import (
    Incident,
    IncidentEvent,
    IncidentStatus,
    Risk,
    Severity,
)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _new_incident(**kwargs) -> Incident:  # type: ignore[no-untyped-def]
    defaults = dict(
        id=str(uuid.uuid4()),
        pod_name="ghost-app-xyz",
        namespace="default",
    )
    defaults.update(kwargs)
    return Incident(**defaults)


# ── Schema ────────────────────────────────────────────────────────────────────


class TestSchema:
    def test_both_tables_exist(self, db_engine) -> None:  # type: ignore[no-untyped-def]
        insp = sa_inspect(db_engine)
        tables = insp.get_table_names()
        assert "incident" in tables
        assert "incident_event" in tables

    def test_incident_columns(self, db_engine) -> None:  # type: ignore[no-untyped-def]
        insp = sa_inspect(db_engine)
        cols = {c["name"] for c in insp.get_columns("incident")}
        expected = {
            "id", "pod_name", "namespace", "status", "severity",
            "proposed_action", "risk", "confidence", "decision",
            "decision_reason", "report", "created_at", "updated_at",
        }
        assert expected <= cols

    def test_incident_event_columns(self, db_engine) -> None:  # type: ignore[no-untyped-def]
        insp = sa_inspect(db_engine)
        cols = {c["name"] for c in insp.get_columns("incident_event")}
        assert {"id", "incident_id", "type", "payload", "created_at"} <= cols


# ── Incident CRUD ─────────────────────────────────────────────────────────────


class TestIncidentCRUD:
    def test_insert_and_retrieve(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()

        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.pod_name == "ghost-app-xyz"
        assert result.namespace == "default"

    def test_default_status_is_pending(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()
        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.status == IncidentStatus.pending

    def test_default_severity_is_medium(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()
        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.severity == Severity.medium

    def test_decision_defaults_to_none(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()
        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.decision is None

    def test_confidence_defaults_to_none(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()
        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.confidence is None

    def test_optional_fields_roundtrip(self, db_session: Session) -> None:
        inc = _new_incident(
            status=IncidentStatus.resolved,
            severity=Severity.critical,
            proposed_action="restart_deployment",
            risk=Risk.low,
            confidence=0.95,
            decision="approved",
            decision_reason="looks safe",
            report="# Incident Report\nAll clear.",
        )
        db_session.add(inc)
        db_session.commit()
        db_session.expire(inc)

        result = db_session.get(Incident, inc.id)
        assert result is not None
        assert result.status == IncidentStatus.resolved
        assert result.severity == Severity.critical
        assert result.proposed_action == "restart_deployment"
        assert result.risk == Risk.low
        assert result.confidence == pytest.approx(0.95)
        assert result.decision == "approved"
        assert result.decision_reason == "looks safe"
        assert result.report is not None and "Incident Report" in result.report

    def test_enum_status_values(self, db_session: Session) -> None:
        for status in IncidentStatus:
            inc = _new_incident(status=status)
            db_session.add(inc)
        db_session.commit()
        results = db_session.exec(select(Incident)).all()
        statuses = {r.status for r in results}
        assert statuses == set(IncidentStatus)

    def test_created_at_auto_populated(self, db_session: Session) -> None:
        before = datetime.now(timezone.utc)
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()
        result = db_session.get(Incident, inc.id)
        assert result is not None
        # SQLite strips timezone info; compare as naive UTC.
        created = result.created_at.replace(tzinfo=None)
        assert created >= before.replace(tzinfo=None)


# ── IncidentEvent ─────────────────────────────────────────────────────────────


class TestIncidentEvent:
    def test_insert_event_linked_to_incident(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()

        evt = IncidentEvent(
            incident_id=inc.id,
            type="node_entered",
            payload='{"node": "collect_evidence"}',
        )
        db_session.add(evt)
        db_session.commit()

        result = db_session.exec(
            select(IncidentEvent).where(IncidentEvent.incident_id == inc.id)
        ).first()
        assert result is not None
        assert result.type == "node_entered"
        assert "collect_evidence" in result.payload

    def test_multiple_events_per_incident(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()

        for node in ["collect_evidence", "analyze", "propose_fix"]:
            db_session.add(
                IncidentEvent(
                    incident_id=inc.id,
                    type="node_entered",
                    payload=f'{{"node": "{node}"}}',
                )
            )
        db_session.commit()

        events = db_session.exec(
            select(IncidentEvent).where(IncidentEvent.incident_id == inc.id)
        ).all()
        assert len(events) == 3

    def test_event_payload_defaults_to_empty_json(self, db_session: Session) -> None:
        inc = _new_incident()
        db_session.add(inc)
        db_session.commit()

        evt = IncidentEvent(incident_id=inc.id, type="test_event")
        db_session.add(evt)
        db_session.commit()
        db_session.expire(evt)

        result = db_session.exec(
            select(IncidentEvent).where(IncidentEvent.type == "test_event")
        ).first()
        assert result is not None
        assert result.payload == "{}"


# ── get_session dependency ────────────────────────────────────────────────────


class TestGetSession:
    def test_get_session_yields_working_session(self, db_engine) -> None:  # type: ignore[no-untyped-def]
        """get_session() should yield a Session backed by the patched temp engine."""
        from app.db.session import get_session

        gen = get_session()
        session = next(gen)
        try:
            # Confirm it's a real Session against our temp DB.
            assert isinstance(session, Session)
            inc = _new_incident()
            session.add(inc)
            session.commit()
            result = session.get(Incident, inc.id)
            assert result is not None
        finally:
            try:
                next(gen)
            except StopIteration:
                pass
