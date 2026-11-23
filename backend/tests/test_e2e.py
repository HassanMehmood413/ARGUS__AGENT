"""End-to-end tests (task T14).

One test per journey, through the real HTTP layer, the real agent graph, the
real SQLite checkpointer and the real event broadcaster.  Only the cluster and
the LLM are fake.

Journeys:
- Alertmanager webhook → investigation → low-risk fix applied automatically →
  resolved, with a report (roadmap Phase 1 exit criterion, spec R10.8).
- Alertmanager webhook → medium-risk fix → waits for a human → approved →
  resolved.
- The same, rejected → nothing applied.

Each journey is checked from three sides that must agree: the incident returned
by the API, the stored timeline, and the events a dashboard would have received
live.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.api.stream import AgentEvent

Drain = Callable[[], list[AgentEvent]]


def _alertmanager_payload(deployment: str, alertname: str, severity: str) -> dict[str, Any]:
    """A payload shaped like the one Alertmanager really sends (webhook v4)."""
    return {
        "version": "4",
        "groupKey": f'{{}}:{{alertname="{alertname}"}}',
        "truncatedAlerts": 0,
        "status": "firing",
        "receiver": "argus",
        "groupLabels": {"alertname": alertname},
        "commonLabels": {"alertname": alertname, "namespace": "default"},
        "commonAnnotations": {},
        "externalURL": "http://alertmanager.monitoring:9093",
        "alerts": [
            {
                "status": "firing",
                "labels": {
                    "alertname": alertname,
                    "namespace": "default",
                    "deployment": deployment,
                    "severity": severity,
                },
                "annotations": {"summary": f"{deployment} is unhealthy"},
                "startsAt": "2026-10-31T00:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prometheus.monitoring:9090/graph",
                "fingerprint": f"fp-{deployment}",
            }
        ],
    }


def _incident(client: TestClient, incident_id: str) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"/api/v1/incidents/{incident_id}").json()
    return body


def _timeline(client: TestClient, incident_id: str) -> list[str]:
    events = client.get(f"/api/v1/incidents/{incident_id}/events").json()
    return [event["type"] for event in events]


def test_alert_to_resolved_without_a_human(client: TestClient, published_events: Drain) -> None:
    """A hung app is diagnosed, restarted and reported with nobody involved."""
    response = client.post(
        "/api/v1/webhooks/alertmanager",
        json=_alertmanager_payload("frozen-specter", "ArgusContainerNotResponding", "critical"),
    )
    assert response.status_code == 200
    assert response.json()["skipped"] == 0
    (incident_id,) = response.json()["created"]

    incident = _incident(client, incident_id)

    # R10.8: resolved, with a non-empty report.
    assert incident["status"] == "resolved"
    assert incident["report"]

    # What was found, what was done, and that nobody had to decide.
    assert incident["source"] == "alertmanager"
    assert incident["severity"] == "critical"
    assert incident["deploymentName"] == "frozen-specter"
    assert incident["diagnosis"]["category"] == "not_responding"
    assert incident["diagnosis"]["evidenceRefs"]
    assert incident["proposedAction"] == "restart_deployment"
    assert incident["risk"] == "low"
    assert incident["decision"] is None
    assert "would restart_deployment frozen-specter in default" in incident["report"]
    assert "Auto-approved" in incident["report"]
    assert "Time to resolution" in incident["report"]

    # The stored timeline and the live stream tell the same story, start to end.
    live = [event.type for event in published_events()]
    assert _timeline(client, incident_id) == live
    assert live[0] == "node_entered"
    assert live[-1] == "report_written"
    assert "fix_applied" in live
    assert "awaiting_approval" not in live

    # It appears in the list the dashboard loads.
    listed = client.get("/api/v1/incidents").json()
    assert [item["id"] for item in listed] == [incident_id]

    # And none of it touched a database outside the test's temp directory.
    assert not Path("argus.db").exists()


def test_alert_waits_for_approval_then_resolves(
    client: TestClient, published_events: Drain
) -> None:
    """An OOM kill needs a spec change: Argus stops and asks, then applies it."""
    payload = _alertmanager_payload("memory-zombie", "KubeContainerOOMKilled", "warning")
    (incident_id,) = client.post("/api/v1/webhooks/alertmanager", json=payload).json()["created"]

    waiting = _incident(client, incident_id)
    assert waiting["status"] == "awaiting_approval"
    assert waiting["proposedAction"] == "set_memory_limit"
    assert waiting["risk"] == "medium"
    assert waiting["report"] is None
    assert "last termination reason: OOMKilled" in waiting["diagnosis"]["evidenceRefs"]
    assert [event.type for event in published_events()][-1] == "awaiting_approval"

    # Alertmanager repeats the alert while it fires: still one incident, one question.
    repeat = client.post("/api/v1/webhooks/alertmanager", json=payload).json()
    assert repeat == {"created": [], "skipped": 0, "duplicates": 1}

    decision = client.post(
        f"/api/v1/incidents/{incident_id}/decision",
        json={"approved": True, "approver": "Ada", "reason": "128Mi was never enough"},
    )
    assert decision.status_code == 200

    done = _incident(client, incident_id)
    assert done["status"] == "resolved"
    assert done["decision"] == "approved"
    assert "would set_memory_limit memory-zombie in default" in done["report"]
    assert "Human decision: approved" in done["report"]
    assert "128Mi was never enough" in done["report"]

    timeline = _timeline(client, incident_id)
    assert timeline.index("awaiting_approval") < timeline.index("fix_applied")
    assert timeline[-1] == "report_written"
    # The investigation ran once: approval resumed it, it did not start again.
    assert timeline.count("analysis_complete") == 1

    # A second decision cannot re-apply the fix.
    again = client.post(
        f"/api/v1/incidents/{incident_id}/decision", json={"approved": True, "approver": "Ada"}
    )
    assert again.status_code == 409


def test_rejected_fix_changes_nothing(client: TestClient) -> None:
    """A human can say no; Argus then does nothing and records why."""
    payload = _alertmanager_payload("cursed-release", "KubePodImagePullBackOff", "critical")
    (incident_id,) = client.post("/api/v1/webhooks/alertmanager", json=payload).json()["created"]
    assert _incident(client, incident_id)["proposedAction"] == "rollback_deployment"

    client.post(
        f"/api/v1/incidents/{incident_id}/decision",
        json={"approved": False, "approver": "Ada", "reason": "the release is being fixed forward"},
    )

    done = _incident(client, incident_id)
    assert done["status"] == "rejected"
    assert "No actions were applied." in done["report"]
    assert "the release is being fixed forward" in done["report"]
    assert "fix_applied" not in _timeline(client, incident_id)
