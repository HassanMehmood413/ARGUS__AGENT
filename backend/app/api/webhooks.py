"""Alertmanager webhook endpoint.

POST /api/v1/webhooks/alertmanager

Accepts the standard Alertmanager webhook payload (application/json).
For each firing alert that names a watched namespace and a target, creates an
Incident and enqueues an agent run.

Authentication
--------------
When ``WEBHOOK_TOKEN`` is set, the request must carry it as a bearer token
(``Authorization: Bearer <token>``); anything else gets ``401``.  When it is
not set the endpoint accepts any caller, which is only acceptable on a
developer machine.

Label extraction:
  1. labels.namespace  — required, and must be in WATCHED_NAMESPACES
  2. labels.deployment — preferred target name
  3. labels.service    — fallback if deployment is absent
  4. labels.pod        — last resort

An alert is skipped (counted in ``skipped``, no incident, no agent run) when
it is not firing, has no namespace label, names a namespace Argus does not
watch, names no target, or names a target that cannot be a Kubernetes object
name.  Argus never guesses a namespace.

One problem, one incident
-------------------------
Alertmanager repeats a firing alert, and one broken app usually trips several
alert rules (an OOM-killed container is also crash-looping).  A firing alert is
counted in ``duplicates`` and creates nothing when:

- an incident for the same Deployment is still open, or
- the same alert was already handled.  "The same alert" is its fingerprint
  plus the time it started firing, so an alert that resolves and fires again
  later is a new one.  An incident that ended ``failed`` does not count as
  handled: the next repeat of the alert starts a fresh investigation.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session, col, or_, select

from app.api.agent import run_agent
from app.api.deps import ClientsDep, RunSlotsDep, SessionDep, SettingsDep
from app.config import Settings
from app.db.models import OPEN_STATUSES, Incident, IncidentSource, IncidentStatus, Severity
from app.integrations.kubernetes import deployment_name_for, is_valid_object_name

logger = logging.getLogger(__name__)
_open_lock = threading.Lock()
"""Serialize detection from the watcher and concurrent webhook requests.

Argus runs as one process with its SQLite file. Checking coverage and inserting
the incident must be one operation within that process.
"""

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])

# Alertmanager sends this start time for an alert that has none.
_ZERO_TIME = "0001-01-01T00:00:00Z"


# ── Alertmanager payload schema ───────────────────────────────────────────────
# We accept only the fields we care about; extra fields are ignored.


class AlertmanagerAlert(BaseModel):
    status: str = "firing"
    labels: dict[str, str] = {}
    annotations: dict[str, str] = {}
    fingerprint: str | None = None
    """Alertmanager's stable id for this alert (a hash of its labels)."""

    starts_at: str | None = Field(default=None, alias="startsAt")
    """When the alert started firing.  It stays the same in every repeat."""

    model_config = {"extra": "allow", "populate_by_name": True}


class AlertmanagerPayload(BaseModel):
    alerts: list[AlertmanagerAlert] = []

    model_config = {"extra": "allow"}


class WebhookResponse(BaseModel):
    created: list[str]   # incident IDs created
    skipped: int         # alerts that cannot be acted on (not firing, unwatched, no target)
    duplicates: int      # firing alerts already covered by an incident


# ── Authentication ────────────────────────────────────────────────────────────


def require_webhook_token(request: Request, settings: SettingsDep) -> None:
    """Reject the request unless it carries WEBHOOK_TOKEN (when one is set).

    The comparison takes the same time whatever the presented value is, and
    neither value is ever logged.
    """
    expected = settings.webhook_token.get_secret_value()
    if not expected:
        return
    scheme, _, presented = request.headers.get("Authorization", "").partition(" ")
    valid = scheme.lower() == "bearer" and secrets.compare_digest(
        presented.strip().encode("utf-8"), expected.encode("utf-8")
    )
    if not valid:
        logger.warning("alertmanager_webhook: rejected a request without a valid token")
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid webhook token.",
            headers={"WWW-Authenticate": "Bearer"},
        )


# ── Route ─────────────────────────────────────────────────────────────────────


@router.post(
    "/alertmanager",
    response_model=WebhookResponse,
    dependencies=[Depends(require_webhook_token)],
)
def alertmanager_webhook(
    payload: AlertmanagerPayload,
    background_tasks: BackgroundTasks,
    session: SessionDep,
    settings: SettingsDep,
    slots: RunSlotsDep,
    clients: ClientsDep,
) -> WebhookResponse:
    """Receive an Alertmanager webhook and create incidents for firing alerts.

    One problem is investigated once and a human is asked once: see "One
    problem, one incident" in the module docstring.
    """
    started, skipped, duplicates = open_incidents(
        session, settings, payload.alerts, IncidentSource.alertmanager
    )
    for incident_id, target, namespace in started:
        background_tasks.add_task(
            run_agent, incident_id, target, namespace, settings, slots, clients
        )

    return WebhookResponse(
        created=[incident_id for incident_id, _, _ in started],
        skipped=skipped,
        duplicates=duplicates,
    )


def open_incidents(
    session: Session,
    settings: Settings,
    alerts: list[AlertmanagerAlert],
    source: IncidentSource,
) -> tuple[list[tuple[str, str, str]], int, int]:
    """Create an incident for each firing alert that is not covered yet, and
    commit them. Returns ``(started, skipped, duplicates)``, where *started*
    lists ``(incident_id, target, namespace)`` for the investigations the
    caller then runs: Alertmanager's alerts and the watcher's
    (``app.watcher``) go through this one door, so one problem is one incident
    whoever reports it.
    """
    with _open_lock:
        return _open_incidents(session, settings, alerts, source)


def _open_incidents(
    session: Session,
    settings: Settings,
    alerts: list[AlertmanagerAlert],
    source: IncidentSource,
) -> tuple[list[tuple[str, str, str]], int, int]:
    started: list[tuple[str, str, str]] = []  # (incident_id, target, namespace)
    skipped = 0
    duplicates = 0
    alerts_in_this_request: set[str] = set()
    deployments_in_this_request: set[tuple[str, str]] = set()

    for alert in alerts:
        if alert.status != "firing":
            skipped += 1
            continue

        extracted = _extract_labels(alert.labels, settings)
        if extracted is None:
            skipped += 1
            continue
        namespace, target = extracted
        deployment = deployment_name_for(target)

        fingerprint = alert_fingerprint(alert)
        if (
            fingerprint in alerts_in_this_request
            or (namespace, deployment) in deployments_in_this_request
            or _already_covered(session, alert, fingerprint, namespace, target, deployment)
        ):
            duplicates += 1
            logger.info(
                "%s: alert for %s/%s is already covered by an incident (fingerprint=%s)",
                source.value,
                namespace,
                target,
                fingerprint,
            )
            continue
        alerts_in_this_request.add(fingerprint)
        deployments_in_this_request.add((namespace, deployment))

        inc = Incident(
            pod_name=target,
            namespace=namespace,
            # A first answer from the name alone; collect_evidence replaces it
            # with the owner the cluster reports.
            deployment_name=deployment,
            source=source,
            fingerprint=fingerprint,
            status=IncidentStatus.pending,
            severity=_map_severity(alert.labels.get("severity", "medium")),
        )
        session.add(inc)
        started.append((inc.id, target, namespace))

        logger.info(
            "%s: created incident_id=%s target=%s namespace=%s",
            source.value,
            inc.id,
            target,
            namespace,
        )

    # Commit before any agent run is queued: the runner updates these rows.
    session.commit()
    return started, skipped, duplicates


# ── Duplicate detection ───────────────────────────────────────────────────────


def _started_at(alert: AlertmanagerAlert) -> str | None:
    """The alert's start time, or None when Alertmanager did not send a real one."""
    value = (alert.starts_at or "").strip()
    return value if value and value != _ZERO_TIME else None


def alert_fingerprint(alert: AlertmanagerAlert) -> str:
    """Stable id of one firing alert.

    Alertmanager's own fingerprint, else a hash of the sorted labels (so label
    order never matters).  When the alert carries a start time it is appended:
    the same rule firing again later is a different alert.
    """
    if alert.fingerprint:
        base = alert.fingerprint
    else:
        canonical = json.dumps(sorted(alert.labels.items()), separators=(",", ":"))
        base = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    started = _started_at(alert)
    return f"{base}@{started}" if started else base


def _already_covered(
    session: Session,
    alert: AlertmanagerAlert,
    fingerprint: str,
    namespace: str,
    target: str,
    deployment: str,
) -> bool:
    """True when an existing incident already takes care of this alert."""
    # 1. An incident for the same Deployment is still open.
    same_workload = (
        select(Incident.id)
        .where(col(Incident.namespace) == namespace)
        .where(
            or_(
                col(Incident.deployment_name) == deployment,
                col(Incident.pod_name) == target,
            )
        )
        .where(col(Incident.status).in_(OPEN_STATUSES))
        .limit(1)
    )
    if session.exec(same_workload).first() is not None:
        return True

    # 2. This very alert was handled before.  Without a start time a repeat
    #    cannot be told from a new occurrence, so only open incidents count.
    same_alert = select(Incident.id).where(col(Incident.fingerprint) == fingerprint).limit(1)
    if _started_at(alert) is None:
        same_alert = same_alert.where(col(Incident.status).in_(OPEN_STATUSES))
    else:
        same_alert = same_alert.where(col(Incident.status) != IncidentStatus.failed)
    return session.exec(same_alert).first() is not None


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
    if not is_valid_object_name(target):
        # %r: the value is untrusted and may contain control characters.
        logger.warning(
            "alertmanager_webhook: skipping alert in namespace '%s': target %r is "
            "not a valid Kubernetes object name",
            namespace,
            target[:80],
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
