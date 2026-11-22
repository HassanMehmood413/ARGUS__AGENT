"""Alertmanager webhook endpoint.

POST /api/v1/webhooks/alertmanager

Accepts the standard Alertmanager webhook payload (application/json).
For each firing alert that names a watched namespace and a target, creates an
Incident and enqueues an agent run.

Label extraction:
  1. labels.namespace  — required, and must be in WATCHED_NAMESPACES
  2. labels.deployment — preferred target name
  3. labels.service    — fallback if deployment is absent
  4. labels.pod        — last resort

An alert is skipped (counted in ``skipped``, no incident, no agent run) when
it is not firing, has no namespace label, names a namespace Argus does not
watch, or names no target.  Argus never guesses a namespace.

A firing alert whose fingerprint matches an incident that is still open is
counted in ``duplicates`` and creates nothing.
"""

from __future__ import annotations

import hashlib
import json
import logging

from fastapi import APIRouter, BackgroundTasks
from pydantic import BaseModel
from sqlmodel import Session, col, select

from app.api.agent import run_agent
from app.api.deps import RunSlotsDep, SessionDep, SettingsDep
from app.config import Settings
from app.db.models import OPEN_STATUSES, Incident, IncidentSource, IncidentStatus, Severity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])


# ── Alertmanager payload schema ───────────────────────────────────────────────
# We accept only the fields we care about; extra fields are ignored.


class AlertmanagerAlert(BaseModel):
    status: str = "firing"
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}
    fingerprint: str | None = None
    """Alertmanager's stable id for this alert (a hash of its labels)."""

    model_config = {"extra": "allow"}


class AlertmanagerPayload(BaseModel):
    alerts: list[AlertmanagerAlert] = []

    model_config = {"extra": "allow"}


class WebhookResponse(BaseModel):
    created: list[str]   # incident IDs created
    skipped: int         # alerts that cannot be acted on (not firing, unwatched, no target)
    duplicates: int      # firing alerts already covered by an incident that is still open


# ── Route ─────────────────────────────────────────────────────────────────────


@router.post("/alertmanager", response_model=WebhookResponse)
def alertmanager_webhook(
    payload: AlertmanagerPayload,
    background_tasks: BackgroundTasks,
    session: SessionDep,
    settings: SettingsDep,
    slots: RunSlotsDep,
) -> WebhookResponse:
    """Receive an Alertmanager webhook and create incidents for firing alerts.

    Alertmanager repeats a firing alert until it is resolved.  A repeat of an
    alert whose incident is still open creates nothing, so one problem is
    investigated once and a human is asked once.
    """
    started: list[tuple[str, str, str]] = []  # (incident_id, target, namespace)
    skipped = 0
    duplicates = 0
    seen_in_this_request: set[str] = set()

    for alert in payload.alerts:
        if alert.status != "firing":
            skipped += 1
            continue

        extracted = _extract_labels(alert.labels, settings)
        if extracted is None:
            skipped += 1
            continue
        namespace, target = extracted

        fingerprint = alert_fingerprint(alert)
        if fingerprint in seen_in_this_request or _has_open_incident(session, fingerprint):
            duplicates += 1
            logger.info(
                "alertmanager_webhook: alert for %s/%s is already being handled "
                "(fingerprint=%s)",
                namespace,
                target,
                fingerprint,
            )
            continue
        seen_in_this_request.add(fingerprint)

        inc = Incident(
            pod_name=target,
            namespace=namespace,
            source=IncidentSource.alertmanager,
            fingerprint=fingerprint,
            status=IncidentStatus.pending,
            severity=_map_severity(alert.labels.get("severity", "medium")),
        )
        session.add(inc)
        started.append((inc.id, target, namespace))

        logger.info(
            "alertmanager_webhook: created incident_id=%s target=%s namespace=%s",
            inc.id,
            target,
            namespace,
        )

    # Commit before any agent run is queued: the runner updates these rows.
    session.commit()
    for incident_id, target, namespace in started:
        background_tasks.add_task(run_agent, incident_id, target, namespace, settings, slots)

    return WebhookResponse(
        created=[incident_id for incident_id, _, _ in started],
        skipped=skipped,
        duplicates=duplicates,
    )


# ── Duplicate detection ───────────────────────────────────────────────────────


def alert_fingerprint(alert: AlertmanagerAlert) -> str:
    """Stable id of an alert: Alertmanager's own fingerprint, else a label hash.

    The fallback hashes the sorted labels, so the same alert always maps to the
    same value regardless of label order.
    """
    if alert.fingerprint:
        return alert.fingerprint
    canonical = json.dumps(sorted(alert.labels.items()), separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _has_open_incident(session: Session, fingerprint: str) -> bool:
    """True when an incident for this alert is still pending, running or waiting."""
    statement = (
        select(Incident.id)
        .where(col(Incident.fingerprint) == fingerprint)
        .where(col(Incident.status).in_(OPEN_STATUSES))
        .limit(1)
    )
    return session.exec(statement).first() is not None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _extract_labels(labels: dict[str, str], settings: Settings) -> tuple[str, str] | None:
    """Return (namespace, target_name), or None if the alert must be skipped."""
    namespace = labels.get("namespace", "").strip()
    if not namespace:
        logger.warning("alertmanager_webhook: skipping alert without a namespace label")
        return None
    if namespace not in settings.watched_namespaces:
        logger.warning(
            "alertmanager_webhook: skipping alert for namespace '%s' - not in "
            "WATCHED_NAMESPACES %s",
            namespace,
            settings.watched_namespaces,
        )
        return None

    target = (
        labels.get("deployment") or labels.get("service") or labels.get("pod") or ""
    ).strip()
    if not target:
        logger.warning(
            "alertmanager_webhook: skipping alert in namespace '%s' with no "
            "deployment, service or pod label",
            namespace,
        )
        return None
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
