"""Tests for FastAPI routes.

Covers:
- GET /healthz returns {"status": "ok"}.
- GET /api/v1/incidents: empty list, newest first, camelCase shape, UTC timestamps.
- GET /api/v1/incidents/{id}: 404 for unknown ID, incident for a known ID.
- POST /api/v1/incidents/{id}/decision: 404, 409 when not awaiting approval,
  decision recorded, a repeated decision is refused, and a decision for an
  incident with no paused run ends as 'failed' rather than 'resolved'.
- POST /api/v1/webhooks/alertmanager: creates incidents for firing alerts,
  extracts namespace + deployment (falling back to service, then pod), maps
  severity, and skips alerts that are resolved, have no namespace, name an
  unwatched namespace, or name no target.
- Full flows through the HTTP layer:
    webhook → low-risk fix auto-applied → 'resolved' with a report;
    webhook → medium-risk fix → 'awaiting_approval' → approve → 'resolved';
    webhook → medium-risk fix → 'awaiting_approval' → reject  → 'rejected'.

All tests use the `client` fixture: an app created with `tmp_settings`, so the
incident table and the LangGraph checkpoints live in a per-test temporary
database.  Background tasks (agent runs) complete before a request returns.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlmodel import Session, select

from app.api.webhooks import AlertmanagerAlert, alert_fingerprint
from app.config import Settings
from app.db.models import Incident, IncidentStatus, Severity
from app.integrations.clients import Clients
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.main import create_app

# ── Helpers ───────────────────────────────────────────────────────────────────


def _make_incident(session: Session, **kwargs: Any) -> Incident:
    defaults: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "pod_name": "ghost-app-xyz",
        "namespace": "default",
        "status": IncidentStatus.pending,
        "severity": Severity.medium,
    }
    defaults.update(kwargs)
    inc = Incident(**defaults)
    session.add(inc)
    session.commit()
    session.refresh(inc)
    return inc


def _firing_alert(**label_overrides: str) -> dict[str, Any]:
    labels: dict[str, str] = {
        "namespace": "default",
        "deployment": "ghost-app",
        "severity": "critical",
    }
    labels.update(label_overrides)
    return {"status": "firing", "labels": labels, "annotations": {}}


def _post_alerts(client: TestClient, *alerts: dict[str, Any]) -> dict[str, Any]:
    resp = client.post("/api/v1/webhooks/alertmanager", json={"alerts": list(alerts)})
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


def _get_incident(client: TestClient, incident_id: str) -> dict[str, Any]:
    resp = client.get(f"/api/v1/incidents/{incident_id}")
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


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
        _make_incident(db_session, pod_name="old-pod")
        time.sleep(0.01)
        newest = _make_incident(db_session, pod_name="new-pod")
        data = client.get("/api/v1/incidents").json()
        assert [item["podName"] for item in data] == ["new-pod", "old-pod"]
        assert data[0]["id"] == newest.id

    def test_response_shape_is_camel_case(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session)
        item = client.get("/api/v1/incidents").json()[0]
        assert set(item.keys()) == {
            "id", "podName", "namespace", "deploymentName", "source", "status", "severity",
            "proposedAction", "risk", "confidence", "decision", "decisionReason", "report",
            "evidence", "diagnosis", "actions", "verification", "heldBack", "decidedBy",
            "decidedAt", "createdAt", "updatedAt",
        }
        assert item["id"] == inc.id
        assert item["actions"] == []
        assert item["verification"] is None
        assert item["heldBack"] is None
        assert (item["decidedBy"], item["decidedAt"]) == (None, None)
        assert item["status"] == "pending"
        assert item["severity"] == "medium"
        assert item["source"] == "alertmanager"
        assert item["risk"] is None
        assert item["evidence"] is None
        assert item["diagnosis"] is None

    def test_timestamps_carry_an_explicit_utc_offset(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Without an offset a browser would read the time as local time."""
        before = datetime.now(UTC)
        _make_incident(db_session)
        item = client.get("/api/v1/incidents").json()[0]
        for key in ("createdAt", "updatedAt"):
            parsed = datetime.fromisoformat(item[key])
            assert parsed.utcoffset() is not None, f"{key} has no timezone: {item[key]}"
            assert parsed.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
            assert abs((parsed - before).total_seconds()) < 60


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
            json={"approved": True, "approver": "Ada"},
        )
        assert resp.status_code == 404

    def test_409_when_not_awaiting(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.pending)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision", json={"approved": True, "approver": "Ada"}
        )
        assert resp.status_code == 409
        assert _get_incident(client, inc.id)["decision"] is None

    def test_422_when_body_is_invalid(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(f"/api/v1/incidents/{inc.id}/decision", json={"reason": "no flag"})
        assert resp.status_code == 422

    def test_approve_records_decision(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": True, "approver": "Ada", "reason": "looks good"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "approved"
        assert data["decisionReason"] == "looks good"
        assert data["decidedBy"] == "Ada"
        decided_at = datetime.fromisoformat(data["decidedAt"])
        assert abs((datetime.now(UTC) - decided_at).total_seconds()) < 60
        # The incident leaves 'awaiting_approval' in the same step.
        assert data["status"] == "investigating"

    @pytest.mark.parametrize(
        "approver",
        [None, "", "   ", "x" * 81, "Ada\nLovelace", "Ada\x00", "\t"],
        ids=["missing", "empty", "blank", "too-long", "newline", "control", "tab"],
    )
    def test_a_decision_needs_the_approvers_name(
        self, client: TestClient, db_session: Session, approver: str | None
    ) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        body: dict[str, object] = {"approved": True}
        if approver is not None:
            body["approver"] = approver
        resp = client.post(f"/api/v1/incidents/{inc.id}/decision", json=body)
        assert resp.status_code == 422
        after = _get_incident(client, inc.id)
        assert (after["status"], after["decision"], after["decidedBy"]) == (
            "awaiting_approval",
            None,
            None,
        )

    def test_the_name_is_trimmed_and_may_be_80_characters(
        self, client: TestClient, db_session: Session
    ) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        name = "Grace Brewster Murray Hopper " + "x" * 51
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": False, "approver": f"  {name}  "},
        )
        assert resp.status_code == 200
        assert resp.json()["decidedBy"] == name

    def test_reject_records_decision(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision",
            json={"approved": False, "approver": "Ada", "reason": "too risky"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "rejected"
        assert data["decisionReason"] == "too risky"

    def test_approve_without_reason(self, client: TestClient, db_session: Session) -> None:
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision", json={"approved": True, "approver": "Ada"}
        )
        assert resp.status_code == 200
        assert resp.json()["decision"] == "approved"
        assert resp.json()["decisionReason"] is None

    def test_decision_without_a_paused_run_fails_instead_of_resolving(
        self, client: TestClient, db_session: Session
    ) -> None:
        """An approval must never mark an incident resolved if nothing was applied."""
        inc = _make_incident(db_session, status=IncidentStatus.awaiting_approval)
        resp = client.post(
            f"/api/v1/incidents/{inc.id}/decision", json={"approved": True, "approver": "Ada"}
        )
        assert resp.status_code == 200

        after = _get_incident(client, inc.id)
        assert after["status"] == "failed"
        assert "no run paused for approval" in after["report"]


# ── POST /api/v1/webhooks/alertmanager ────────────────────────────────────────


class TestAlertmanagerWebhook:
    def test_creates_incident_for_firing_alert(self, client: TestClient) -> None:
        data = _post_alerts(client, _firing_alert())
        assert len(data["created"]) == 1
        assert data["skipped"] == 0

    def test_skips_resolved_alerts(self, client: TestClient, db_session: Session) -> None:
        data = _post_alerts(client, {"status": "resolved", "labels": {}, "annotations": {}})
        assert data == {"created": [], "skipped": 1, "duplicates": 0}
        assert db_session.exec(select(Incident)).all() == []

    def test_extracts_namespace_and_deployment(self, client: TestClient) -> None:
        data = _post_alerts(client, _firing_alert(namespace="default", deployment="my-app"))
        inc = _get_incident(client, data["created"][0])
        assert inc["namespace"] == "default"
        assert inc["podName"] == "my-app"

    def test_falls_back_to_service_label(self, client: TestClient) -> None:
        alert = {
            "status": "firing",
            "labels": {"namespace": "default", "service": "my-svc"},
            "annotations": {},
        }
        data = _post_alerts(client, alert)
        assert _get_incident(client, data["created"][0])["podName"] == "my-svc"

    def test_falls_back_to_pod_label(self, client: TestClient) -> None:
        alert = {
            "status": "firing",
            "labels": {"namespace": "default", "pod": "frozen-specter-6c8b7d9f54-t9v2c"},
            "annotations": {},
        }
        data = _post_alerts(client, alert)
        inc = _get_incident(client, data["created"][0])
        assert inc["podName"] == "frozen-specter-6c8b7d9f54-t9v2c"
        # The fix still targets the Deployment, not the pod.
        assert "would restart_deployment frozen-specter in default" in inc["report"]

    def test_deployment_label_wins_over_service_and_pod(self, client: TestClient) -> None:
        data = _post_alerts(client, _firing_alert(service="svc", pod="pod-1"))
        assert _get_incident(client, data["created"][0])["podName"] == "ghost-app"

    def test_multiple_firing_alerts(self, client: TestClient) -> None:
        alerts = [_firing_alert(deployment=f"app-{i}") for i in range(3)]
        data = _post_alerts(client, *alerts)
        assert len(data["created"]) == 3
        assert len(set(data["created"])) == 3

    def test_mixed_firing_and_resolved(self, client: TestClient) -> None:
        data = _post_alerts(
            client,
            _firing_alert(deployment="app-1"),
            {"status": "resolved", "labels": {}, "annotations": {}},
            _firing_alert(deployment="app-2"),
        )
        assert len(data["created"]) == 2
        assert data["skipped"] == 1

    def test_empty_alerts_list(self, client: TestClient) -> None:
        assert _post_alerts(client) == {"created": [], "skipped": 0, "duplicates": 0}

    def test_severity_mapping(self, client: TestClient) -> None:
        data = _post_alerts(
            client,
            _firing_alert(deployment="app-a", severity="critical"),
            _firing_alert(deployment="app-b", severity="warning"),
            _firing_alert(deployment="app-c", severity="info"),
            _firing_alert(deployment="app-d", severity="something-else"),
        )
        severities = [_get_incident(client, i)["severity"] for i in data["created"]]
        assert severities == ["critical", "medium", "low", "medium"]

    def test_alert_without_namespace_is_skipped(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Argus never guesses a namespace."""
        alert = {"status": "firing", "labels": {"deployment": "ghost-app"}, "annotations": {}}
        assert _post_alerts(client, alert) == {"created": [], "skipped": 1, "duplicates": 0}
        assert db_session.exec(select(Incident)).all() == []

    def test_alert_for_unwatched_namespace_is_skipped(
        self, client: TestClient, db_session: Session
    ) -> None:
        data = _post_alerts(client, _firing_alert(namespace="kube-system"))
        assert data == {"created": [], "skipped": 1, "duplicates": 0}
        assert db_session.exec(select(Incident)).all() == []

    def test_alert_without_target_is_skipped(self, client: TestClient) -> None:
        alert = {"status": "firing", "labels": {"namespace": "default"}, "annotations": {}}
        assert _post_alerts(client, alert) == {"created": [], "skipped": 1, "duplicates": 0}


# ── Duplicate alerts ──────────────────────────────────────────────────────────


class TestDuplicateAlerts:
    """Alertmanager repeats a firing alert; one problem must mean one incident."""

    def test_repeat_of_an_open_alert_creates_nothing(
        self, client: TestClient, db_session: Session
    ) -> None:
        alert = _firing_alert(deployment="memory-zombie")  # stays awaiting_approval
        first = _post_alerts(client, alert)
        second = _post_alerts(client, alert)

        assert len(first["created"]) == 1
        assert second == {"created": [], "skipped": 0, "duplicates": 1}
        assert len(db_session.exec(select(Incident)).all()) == 1

    def test_same_alert_twice_in_one_request_is_one_incident(self, client: TestClient) -> None:
        alert = _firing_alert(deployment="memory-zombie")
        data = _post_alerts(client, alert, alert)
        assert len(data["created"]) == 1
        assert data["duplicates"] == 1

    def test_alert_fires_again_after_its_incident_was_closed(self, client: TestClient) -> None:
        """Once the incident is resolved, a new firing alert is a new problem."""
        alert = _firing_alert(deployment="frozen-specter")  # resolves by itself
        first = _post_alerts(client, alert)
        assert _get_incident(client, first["created"][0])["status"] == "resolved"

        second = _post_alerts(client, alert)
        assert len(second["created"]) == 1
        assert second["duplicates"] == 0
        assert second["created"][0] != first["created"][0]

    def test_rejected_incident_does_not_block_a_later_alert(self, client: TestClient) -> None:
        alert = _firing_alert(deployment="memory-zombie")
        first = _post_alerts(client, alert)
        client.post(
            f"/api/v1/incidents/{first['created'][0]}/decision",
            json={"approved": False, "approver": "Ada"},
        )

        assert len(_post_alerts(client, alert)["created"]) == 1

    def test_alerts_for_different_deployments_are_not_duplicates(
        self, client: TestClient
    ) -> None:
        data = _post_alerts(
            client,
            _firing_alert(deployment="memory-zombie"),
            _firing_alert(deployment="cursed-release"),
        )
        assert len(data["created"]) == 2
        assert data["duplicates"] == 0

    def test_alertmanager_fingerprint_is_used_when_present(self, client: TestClient) -> None:
        """Two payloads with the same fingerprint are the same alert, whatever the labels."""
        first = {**_firing_alert(deployment="memory-zombie"), "fingerprint": "abc123"}
        again = {
            **_firing_alert(deployment="memory-zombie", extra="label-added-later"),
            "fingerprint": "abc123",
        }
        assert len(_post_alerts(client, first)["created"]) == 1
        assert _post_alerts(client, again)["duplicates"] == 1

    def test_label_order_does_not_change_the_fallback_fingerprint(self) -> None:
        one = AlertmanagerAlert(labels={"namespace": "default", "deployment": "web"})
        two = AlertmanagerAlert(labels={"deployment": "web", "namespace": "default"})
        other = AlertmanagerAlert(labels={"deployment": "api", "namespace": "default"})

        assert alert_fingerprint(one) == alert_fingerprint(two)
        assert alert_fingerprint(one) != alert_fingerprint(other)

    def test_manual_incidents_are_never_treated_as_duplicates(self, client: TestClient) -> None:
        first = _summon(client, {"scenario": "oom"})
        second = _summon(client, {"scenario": "oom"})
        assert first["id"] != second["id"]


# ── Full flows through the HTTP layer ─────────────────────────────────────────


class TestLowRiskFlow:
    def test_webhook_to_resolved(self, client: TestClient) -> None:
        data = _post_alerts(client, _firing_alert(deployment="frozen-specter"))
        inc = _get_incident(client, data["created"][0])

        assert inc["status"] == "resolved"
        assert inc["deploymentName"] == "frozen-specter"
        assert inc["proposedAction"] == "restart_deployment"
        assert inc["risk"] == "low"
        assert inc["confidence"] == 1.0
        assert inc["decision"] is None
        assert "would restart_deployment frozen-specter in default" in inc["report"]

    def test_incident_carries_evidence_and_diagnosis_in_camel_case(
        self, client: TestClient
    ) -> None:
        data = _post_alerts(client, _firing_alert(deployment="memory-zombie"))
        inc = _get_incident(client, data["created"][0])

        pod = inc["evidence"]["pod"]
        assert pod["name"] == "memory-zombie-6b474476c4-m7xqz"
        assert pod["restartCount"] == 7
        assert pod["lastTerminationReason"] == "OOMKilled"
        assert inc["evidence"]["events"][0]["firstTime"]
        assert inc["evidence"]["warnings"] == []

        diagnosis = inc["diagnosis"]
        assert diagnosis["category"] == "oom"
        assert "memory limit" in diagnosis["rootCause"]
        assert "last termination reason: OOMKilled" in diagnosis["evidenceRefs"]
        assert diagnosis["proposedActions"] == [
            {
                "type": "set_memory_limit",
                "parameters": {"container": "app", "memory_limit": "128Mi"},
                "reason": diagnosis["proposedActions"][0]["reason"],
            }
        ]

    def test_oom_alert_waits_for_approval_without_any_test_fixture(
        self, client: TestClient
    ) -> None:
        """The fake OOM victim reaches the approval path through the real pipeline."""
        data = _post_alerts(client, _firing_alert(deployment="memory-zombie"))
        incident_id = data["created"][0]
        inc = _get_incident(client, incident_id)
        assert inc["status"] == "awaiting_approval"
        assert inc["proposedAction"] == "set_memory_limit"
        assert inc["risk"] == "medium"

        client.post(
            f"/api/v1/incidents/{incident_id}/decision", json={"approved": True, "approver": "Ada"}
        )
        after = _get_incident(client, incident_id)
        assert after["status"] == "resolved"
        assert "would set_memory_limit memory-zombie in default" in after["report"]
        (record,) = after["actions"]
        assert (record["name"], record["status"]) == ("set_memory_limit", "dry_run")
        assert record["message"] == "would set_memory_limit memory-zombie in default"
        assert {"startedAt", "finishedAt", "before", "after", "changes"} <= set(record)

    def test_run_stays_inside_the_temporary_database(self, client: TestClient) -> None:
        """Neither the incident table nor the checkpoints may leak into argus.db."""
        _post_alerts(client, _firing_alert())
        assert not Path("argus.db").exists()


class TestApprovalFlow:
    def _paused_incident(self, client: TestClient) -> str:
        data = _post_alerts(client, _firing_alert())
        incident_id: str = data["created"][0]
        return incident_id

    def test_medium_risk_fix_waits_for_a_human(
        self, client: TestClient, medium_risk_proposal: None
    ) -> None:
        inc = _get_incident(client, self._paused_incident(client))

        assert inc["status"] == "awaiting_approval"
        assert inc["proposedAction"] == "rollback_deployment"
        assert inc["risk"] == "medium"
        assert inc["confidence"] == 1.0
        assert inc["report"] is None
        assert inc["decision"] is None

    def test_approve_applies_the_fix(self, client: TestClient, medium_risk_proposal: None) -> None:
        incident_id = self._paused_incident(client)
        resp = client.post(
            f"/api/v1/incidents/{incident_id}/decision",
            json={"approved": True, "approver": "Ada", "reason": "rollback is fine"},
        )
        assert resp.status_code == 200

        inc = _get_incident(client, incident_id)
        assert inc["status"] == "resolved"
        assert inc["decision"] == "approved"
        assert "would rollback_deployment ghost-app in default" in inc["report"]
        assert "Human decision: approved" in inc["report"]
        assert "rollback is fine" in inc["report"]

    def test_reject_applies_nothing(self, client: TestClient, medium_risk_proposal: None) -> None:
        incident_id = self._paused_incident(client)
        resp = client.post(
            f"/api/v1/incidents/{incident_id}/decision",
            json={"approved": False, "approver": "Ada", "reason": "not during business hours"},
        )
        assert resp.status_code == 200

        inc = _get_incident(client, incident_id)
        assert inc["status"] == "rejected"
        assert inc["decision"] == "rejected"
        assert "No actions were applied." in inc["report"]
        assert "not during business hours" in inc["report"]

    def test_second_decision_is_refused(
        self, client: TestClient, medium_risk_proposal: None
    ) -> None:
        incident_id = self._paused_incident(client)
        first = client.post(
            f"/api/v1/incidents/{incident_id}/decision", json={"approved": False, "approver": "Ada"}
        )
        second = client.post(
            f"/api/v1/incidents/{incident_id}/decision", json={"approved": True, "approver": "Ada"}
        )

        assert first.status_code == 200
        assert second.status_code == 409
        inc = _get_incident(client, incident_id)
        assert inc["status"] == "rejected"
        assert inc["decision"] == "rejected"


# ── POST /api/v1/incidents (manual trigger) ───────────────────────────────────


def _summon(client: TestClient, body: dict[str, Any] | None = None) -> dict[str, Any]:
    resp = (
        client.post("/api/v1/incidents")
        if body is None
        else client.post("/api/v1/incidents", json=body)
    )
    assert resp.status_code == 201, resp.text
    created: dict[str, Any] = resp.json()
    return created


class TestManualTrigger:
    def test_returns_201_with_the_new_incident(self, client: TestClient) -> None:
        created = _summon(client, {"scenario": "oom"})

        assert created["source"] == "manual"
        assert created["podName"] == "memory-zombie"
        assert created["namespace"] == "default"
        assert created["severity"] == "high"
        assert created["status"] == "pending"

    def test_no_body_means_crash_loop_in_the_first_watched_namespace(
        self, client: TestClient
    ) -> None:
        for created in (_summon(client), _summon(client, {})):
            assert created["podName"] == "crash-wraith"
            assert created["namespace"] == "default"

    def test_crash_loop_is_handed_to_a_human(self, client: TestClient) -> None:
        """crash-wraith exits with code 1 by itself: no restart can help."""
        created = _summon(client, {"scenario": "crash_loop"})
        inc = _get_incident(client, created["id"])

        assert inc["status"] == "escalated"
        assert inc["proposedAction"] is None
        assert inc["risk"] is None
        assert inc["diagnosis"]["category"] == "crash_loop"
        assert inc["diagnosis"]["proposedActions"] == []
        assert inc["diagnosis"]["escalationReason"].startswith(
            "crash-wraith exits by itself with code 1; a restart cannot help."
        )
        assert "## Why Argus did not act" in inc["report"]
        assert "would restart_deployment" not in inc["report"]

    def test_not_responding_is_restarted_without_a_human(self, client: TestClient) -> None:
        """frozen-specter: critical for the people it serves, low risk to fix.
        The severity does not stand in the way of the automatic restart."""
        created = _summon(client, {"scenario": "not_responding"})
        assert created["podName"] == "frozen-specter"
        assert created["severity"] == "critical"

        inc = _get_incident(client, created["id"])
        assert inc["status"] == "resolved"
        assert inc["proposedAction"] == "restart_deployment"
        assert inc["risk"] == "low"
        assert inc["decision"] is None
        assert inc["diagnosis"]["category"] == "not_responding"
        assert inc["evidence"]["pod"]["status"] == "Running"
        assert inc["evidence"]["pod"]["ready"] is False
        assert "would restart_deployment frozen-specter in default" in inc["report"]

    def test_oom_waits_for_approval_then_resolves(self, client: TestClient) -> None:
        created = _summon(client, {"scenario": "oom"})
        paused = _get_incident(client, created["id"])
        assert paused["status"] == "awaiting_approval"
        assert paused["proposedAction"] == "set_memory_limit"
        assert paused["risk"] == "medium"
        assert paused["diagnosis"]["category"] == "oom"
        assert paused["report"] is None

        resp = client.post(
            f"/api/v1/incidents/{created['id']}/decision",
            json={"approved": True, "approver": "Ada"},
        )
        assert resp.status_code == 200
        done = _get_incident(client, created["id"])
        assert done["status"] == "resolved"
        assert "would set_memory_limit memory-zombie in default" in done["report"]

    def test_bad_release_waits_for_approval_and_can_be_rejected(self, client: TestClient) -> None:
        created = _summon(client, {"scenario": "bad_release"})
        paused = _get_incident(client, created["id"])
        assert paused["status"] == "awaiting_approval"
        assert paused["proposedAction"] == "rollback_deployment"
        assert paused["podName"] == "cursed-release"

        client.post(
            f"/api/v1/incidents/{created['id']}/decision",
            json={"approved": False, "approver": "Ada", "reason": "release is intended"},
        )
        done = _get_incident(client, created["id"])
        assert done["status"] == "rejected"
        assert "No actions were applied." in done["report"]
        assert "release is intended" in done["report"]

    def test_unknown_scenario_is_rejected(self, client: TestClient, db_session: Session) -> None:
        resp = client.post("/api/v1/incidents", json={"scenario": "delete_everything"})
        assert resp.status_code == 422
        assert db_session.exec(select(Incident)).all() == []

    def test_unwatched_namespace_is_forbidden(
        self, client: TestClient, db_session: Session
    ) -> None:
        """A manual trigger gets no more reach than an alert."""
        resp = client.post(
            "/api/v1/incidents", json={"scenario": "oom", "namespace": "kube-system"}
        )
        assert resp.status_code == 403
        assert "kube-system" in resp.json()["detail"]
        assert db_session.exec(select(Incident)).all() == []

    def test_explicit_watched_namespace_is_used(
        self, db_engine: Any, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(update={"watched_namespaces": ["default", "crypt"]})
        with TestClient(create_app(settings)) as crypt_client:
            created = _summon(crypt_client, {"scenario": "not_responding", "namespace": "crypt"})
            inc = _get_incident(crypt_client, created["id"])

        assert inc["namespace"] == "crypt"
        assert "would restart_deployment frozen-specter in crypt" in inc["report"]

    def test_forbidden_when_nothing_is_watched(
        self, db_engine: Any, tmp_settings: Settings
    ) -> None:
        settings = tmp_settings.model_copy(update={"watched_namespaces": []})
        with TestClient(create_app(settings)) as empty_client:
            resp = empty_client.post("/api/v1/incidents", json={"scenario": "oom"})
        assert resp.status_code == 403


# ── GET /api/v1/incidents/{id}/events ────────────────────────────────────────


class TestIncidentEvents:
    def test_timeline_of_an_auto_resolved_incident(self, client: TestClient) -> None:
        created = _summon(client, {"scenario": "not_responding"})

        resp = client.get(f"/api/v1/incidents/{created['id']}/events")
        assert resp.status_code == 200
        events = resp.json()

        assert [event["type"] for event in events] == [
            "node_entered",
            "node_entered",
            "node_entered",
            "analysis_complete",
            "node_entered",
            "fix_proposed",
            "fix_started",
            "action_finished",
            "node_entered",
            "fix_applied",
            "node_entered",
            "node_entered",
            "report_written",
        ]
        assert [event["id"] for event in events] == sorted(event["id"] for event in events)

    def test_event_shape(self, client: TestClient) -> None:
        created = _summon(client, {"scenario": "crash_loop"})
        first = client.get(f"/api/v1/incidents/{created['id']}/events").json()[0]

        assert set(first) == {"id", "incidentId", "type", "payload", "createdAt"}
        assert first["incidentId"] == created["id"]
        assert first["payload"] == {"node": "start"}
        assert datetime.fromisoformat(first["createdAt"]).utcoffset() is not None

    def test_timeline_shows_the_wait_for_approval_and_the_decision(
        self, client: TestClient
    ) -> None:
        created = _summon(client, {"scenario": "oom"})
        url = f"/api/v1/incidents/{created['id']}/events"
        assert client.get(url).json()[-1]["type"] == "awaiting_approval"

        client.post(
            f"/api/v1/incidents/{created['id']}/decision",
            json={"approved": True, "approver": "Ada"},
        )

        types = [event["type"] for event in client.get(url).json()]
        assert types.index("awaiting_approval") < types.index("fix_applied")
        assert types[-1] == "report_written"

    def test_events_belong_to_their_own_incident(self, client: TestClient) -> None:
        first = _summon(client, {"scenario": "crash_loop"})
        second = _summon(client, {"scenario": "oom"})

        for created in (first, second):
            events = client.get(f"/api/v1/incidents/{created['id']}/events").json()
            assert {event["incidentId"] for event in events} == {created["id"]}

    def test_empty_timeline_for_an_incident_that_has_not_run(
        self, client: TestClient, db_session: Session
    ) -> None:
        inc = _make_incident(db_session)
        assert client.get(f"/api/v1/incidents/{inc.id}/events").json() == []

    def test_404_for_unknown_incident(self, client: TestClient) -> None:
        assert client.get(f"/api/v1/incidents/{uuid.uuid4()}/events").status_code == 404


# ── GET /api/v1/health ────────────────────────────────────────────────────────


class TestHealthEndpoint:
    def test_reports_status_and_safe_configuration(self, client: TestClient) -> None:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "ok",
            "version": "0.1.0",
            "dryRun": True,
            "llmProvider": "fake",
            "llmModel": None,
            "kubernetesMode": "fake",
            "watchedNamespaces": ["default"],
            "accessCodeRequired": False,
            "demoMode": False,
            "confidenceThreshold": 0.8,
            "llmBudgetReached": False,
        }

    def test_reflects_the_settings_the_app_was_created_with(
        self, db_engine: Any, tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Live fixes: real mode and an access code (the clients are replaced, so
        no cluster is needed)."""
        settings = tmp_settings.model_copy(
            update={
                "dry_run": False,
                "kubernetes_mode": "real",
                "access_code": SecretStr("correct-horse-battery"),
                "watched_namespaces": ["crypt"],
            }
        )
        monkeypatch.setattr(
            "app.main.build_clients",
            lambda s: Clients(kubernetes=FakeKubernetesClient(s), metrics=FakeMetricsClient(s)),
        )
        with TestClient(create_app(settings)) as live_client:
            response = live_client.get("/api/v1/health")
        body = response.json()
        assert body["dryRun"] is False
        assert body["watchedNamespaces"] == ["crypt"]
        assert body["accessCodeRequired"] is True
        assert "correct-horse-battery" not in response.text

    def test_never_exposes_the_api_key(self, db_engine: Any, tmp_settings: Settings) -> None:
        secret = "test-key-that-must-not-leak"
        settings = tmp_settings.model_copy(
            update={"llm_provider": "openai", "openai_api_key": SecretStr(secret)}
        )
        with TestClient(create_app(settings)) as keyed_client:
            resp = keyed_client.get("/api/v1/health")
        assert resp.json()["llmProvider"] == "openai"
        assert resp.json()["llmModel"] == "gpt-4o-mini"
        assert secret not in resp.text

    def test_healthz_is_unchanged(self, client: TestClient) -> None:
        assert client.get("/healthz").json() == {"status": "ok"}
