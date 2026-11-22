"""Alertmanager webhook endpoint.

POST /api/v1/webhooks/alertmanager

Accepts the standard Alertmanager webhook payload (application/json).
For each firing alert, creates an Incident and enqueues an agent run.

Label extraction order:
  1. labels.namespace  (required; defaults to "default" if absent)
  2. labels.deployment (preferred target name)
  3. labels.service    (fallback if deployment is absent)
  4. labels.pod        (last resort)
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel
from sqlmodel import Session

from app.db.models import Incident, IncidentStatus, Severity
from app.db.session import get_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


# ── Alertmanager payload schema ───────────────────────────────────────────────
# We accept only the fields we care about; extra fields are ignored.


class AlertmanagerAlert(BaseModel):
    status: str = "firing"
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}

    model_config = {"extra": "allow"}


class AlertmanagerPayload(BaseModel):
    alerts: list[AlertmanagerAlert] = []

    model_config = {"extra": "allow"}


class WebhookResponse(BaseModel):
    created: list[str]   # incident IDs created
    skipped: int         # resolved / non-firing alerts skipped


# ── Route ─────────────────────────────────────────────────────────────────────


@router.post("/alertmanager", response_model=WebhookResponse)
async def alertmanager_webhook(
    payload: AlertmanagerPayload,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> WebhookResponse:
    """Receive an Alertmanager webhook and create incidents for firing alerts."""
    created_ids: list[str] = []
    skipped = 0

    for alert in payload.alerts:
        if alert.status != "firing":
            skipped += 1
            continue

        namespace, target = _extract_labels(alert.labels)
        incident_id = str(uuid.uuid4())
        severity = _map_severity(alert.labels.get("severity", "medium"))

        inc = Incident(
            id=incident_id,
            pod_name=target,
            namespace=namespace,
            status=IncidentStatus.pending,
            severity=severity,
        )
        session.add(inc)
        created_ids.append(incident_id)

        logger.info(
            "alertmanager_webhook: created incident_id=%s pod=%s namespace=%s",
            incident_id,
            target,
            namespace,
        )

        # Start the agent graph in the background.
        background_tasks.add_task(_start_agent, incident_id, target, namespace)

    session.commit()
    return WebhookResponse(created=created_ids, skipped=skipped)


# ── Helpers ───────────────────────────────────────────────────────────────────


def _extract_labels(labels: dict[str, str]) -> tuple[str, str]:
    """Return (namespace, target_name) from Alertmanager alert labels."""
    namespace = labels.get("namespace", "default")
    target = (
        labels.get("deployment")
        or labels.get("service")
        or labels.get("pod")
        or "unknown"
    )
    return namespace, target


def _map_severity(raw: str) -> Severity:
    mapping = {
        "critical": Severity.critical,
        "high": Severity.high,
        "warning": Severity.medium,
        "medium": Severity.medium,
        "info": Severity.low,
        "low": Severity.low,
    }
    return mapping.get(raw.lower(), Severity.medium)


async def _start_agent(
    incident_id: str,
    pod_name: str,
    namespace: str,
) -> None:
    """Launch the agent graph for a newly created incident."""
    from app.agents.graph import build_graph, open_checkpointer
    from app.agents.state import AgentState
    from app.config import get_settings
    from app.db.models import IncidentStatus
    from app.db.session import get_session as _get_session

    settings = get_settings()
    initial: AgentState = AgentState(  # type: ignore[misc]
        incident_id=incident_id,
        pod_name=pod_name,
        namespace=namespace,
    )
    config: dict[str, Any] = {"configurable": {"thread_id": incident_id}}

    # Mark as investigating.
    for s in _get_session():
        inc = s.get(Incident, incident_id)
        if inc:
            inc.status = IncidentStatus.investigating
            inc.updated_at = datetime.now(timezone.utc)
            s.add(inc)
            s.commit()
        break

    try:
        async with open_checkpointer(settings) as cp:
            graph = build_graph(settings, cp)
            final = await graph.ainvoke(initial, config=config)

        final_status_str = final.get("final_status", "resolved")
        db_status = (
            IncidentStatus.awaiting_approval
            if final_status_str == "awaiting_approval"
            else IncidentStatus.resolved
            if final_status_str == "resolved"
            else IncidentStatus.failed
        )
        # If the graph paused at interrupt, final state has no final_status yet.
        # Detect interrupt by checking if report is absent.
        if not final.get("report"):
            db_status = IncidentStatus.awaiting_approval

        proposed = None
        if final.get("proposed_actions"):
            proposed = ", ".join(a["name"] for a in final["proposed_actions"])

        for s in _get_session():
            inc = s.get(Incident, incident_id)
            if inc:
                inc.status = db_status
                inc.proposed_action = proposed
                inc.confidence = final.get("confidence")
                inc.report = final.get("report")
                inc.updated_at = datetime.now(timezone.utc)
                s.add(inc)
                s.commit()
            break

    except Exception:
        logger.exception("Agent error for incident_id=%s", incident_id)
        for s in _get_session():
            inc = s.get(Incident, incident_id)
            if inc:
                inc.status = IncidentStatus.failed
                inc.updated_at = datetime.now(timezone.utc)
                s.add(inc)
                s.commit()
            break
