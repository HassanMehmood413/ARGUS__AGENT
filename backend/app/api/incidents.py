"""REST routes for incidents.

Endpoints:
    GET  /api/v1/incidents           — the newest incidents first (?limit, default 100)
    POST /api/v1/incidents           — manual trigger ("Summon test incident")
    GET  /api/v1/incidents/{id}      — single incident detail
    GET  /api/v1/incidents/{id}/events — stored event timeline, oldest first
    POST /api/v1/incidents/{id}/decision — approve or reject a pending fix
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from sqlmodel import Session, col, select

from app.api.agent import resume_agent, run_agent
from app.api.decisions import claim_decision
from app.api.deps import (
    AccessCodeDep,
    ClientsDep,
    DashboardIdentityDep,
    RunSlotsDep,
    SessionDep,
    SettingsDep,
)
from app.api.schemas import (
    DecisionRequest,
    IncidentEventResponse,
    IncidentResponse,
    ManualTriggerRequest,
    Scenario,
)
from app.db.models import Incident, IncidentEvent, IncidentSource, IncidentStatus, Severity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])

DEFAULT_LIST_LIMIT = 100
MAX_LIST_LIMIT = 500

# Manual trigger: which demo victim each scenario points at, and how severe the
# incident is shown.  What happens next is decided by the evidence, exactly as
# for a real alert.
SCENARIO_TARGETS: dict[Scenario, tuple[str, Severity]] = {
    "crash_loop": ("crash-wraith", Severity.critical),
    "oom": ("memory-zombie", Severity.high),
    "bad_release": ("cursed-release", Severity.medium),
    # Critical: the app serves nothing.  The severity is for display only and
    # never changes whether a fix needs approval.
    "not_responding": ("frozen-specter", Severity.critical),
}


# ── Helpers ───────────────────────────────────────────────────────────────────


def _get_or_404(incident_id: str, session: Session) -> Incident:
    inc = session.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    return inc


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get("", response_model=list[IncidentResponse])
def list_incidents(
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=MAX_LIST_LIMIT)] = DEFAULT_LIST_LIMIT,
) -> list[IncidentResponse]:
    """Return the newest incidents first, at most *limit* of them.

    Bounded so a dashboard that refreshes on every event never downloads weeks
    of history (spec phase-5-haunted-ui, R5.4).
    """
    incidents = session.exec(
        select(Incident).order_by(col(Incident.created_at).desc()).limit(limit)
    ).all()
    return [IncidentResponse.model_validate(inc) for inc in incidents]


@router.post("", response_model=IncidentResponse, status_code=201, dependencies=[AccessCodeDep])
def create_incident(
    background_tasks: BackgroundTasks,
    session: SessionDep,
    settings: SettingsDep,
    slots: RunSlotsDep,
    clients: ClientsDep,
    body: ManualTriggerRequest | None = None,
) -> IncidentResponse:
    """Start an investigation by hand ("Summon test incident").

    Creates an incident for the scenario's demo victim and starts the agent,
    exactly as the Alertmanager webhook would.  The namespace must be watched:
    a manual trigger gets no more reach than an alert.
    """
    request = body or ManualTriggerRequest()

    if not settings.watched_namespaces:
        raise HTTPException(status_code=403, detail="No namespace is watched.")
    namespace = request.namespace or settings.watched_namespaces[0]
    if namespace not in settings.watched_namespaces:
        raise HTTPException(
            status_code=403,
            detail=(
                f"Namespace '{namespace}' is not in WATCHED_NAMESPACES "
                f"{settings.watched_namespaces}."
            ),
        )

    target, severity = SCENARIO_TARGETS[request.scenario]
    inc = Incident(
        pod_name=target,
        namespace=namespace,
        source=IncidentSource.manual,
        status=IncidentStatus.pending,
        severity=severity,
    )
    session.add(inc)
    session.commit()
    session.refresh(inc)

    logger.info(
        "Manual incident created: incident_id=%s scenario=%s target=%s namespace=%s",
        inc.id,
        request.scenario,
        target,
        namespace,
    )
    background_tasks.add_task(run_agent, inc.id, target, namespace, settings, slots, clients)

    return IncidentResponse.model_validate(inc)


@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(incident_id: str, session: SessionDep) -> IncidentResponse:
    """Return a single incident by ID."""
    return IncidentResponse.model_validate(_get_or_404(incident_id, session))


@router.get("/{incident_id}/events", response_model=list[IncidentEventResponse])
def list_incident_events(incident_id: str, session: SessionDep) -> list[IncidentEventResponse]:
    """Return the incident's stored event timeline, oldest first."""
    _get_or_404(incident_id, session)
    events = session.exec(
        select(IncidentEvent)
        .where(col(IncidentEvent.incident_id) == incident_id)
        .order_by(col(IncidentEvent.id))
    ).all()
    return [IncidentEventResponse.model_validate(event) for event in events]


@router.post(
    "/{incident_id}/decision", response_model=IncidentResponse, dependencies=[AccessCodeDep]
)
def post_decision(
    incident_id: str,
    body: DecisionRequest,
    background_tasks: BackgroundTasks,
    session: SessionDep,
    settings: SettingsDep,
    slots: RunSlotsDep,
    clients: ClientsDep,
    identity: DashboardIdentityDep,
) -> IncidentResponse:
    """Record a human approval or rejection and resume the paused agent graph.

    - approved=true  → graph resumes to apply_fix → summarize, status becomes 'resolved'
    - approved=false → graph resumes to summarize (skips apply_fix), status becomes 'rejected'

    Only an incident in status 'awaiting_approval' accepts a decision
    (``claim_decision``, shared with the buttons in Telegram), so a repeated
    or concurrent request, from here or from Telegram, gets 409 and the fix
    can never be applied twice.
    """
    approver = identity.user_id if identity else body.approver
    if approver is None:
        raise HTTPException(status_code=422, detail="Enter the approver's name.")
    decision = "approved" if body.approved else "rejected"
    claim = claim_decision(session, incident_id, body.approved, approver, body.reason)
    inc = claim.incident
    if inc is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")

    if not claim.claimed:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Incident '{incident_id}' is in status '{inc.status.value}', "
                "not 'awaiting_approval'. Cannot record a decision."
            ),
        )

    logger.info(
        "Decision recorded: incident_id=%s decision=%s approver=%r",
        incident_id,
        decision,
        approver,
    )

    # Resume the graph in the background so the HTTP response returns immediately.
    background_tasks.add_task(
        resume_agent,
        incident_id,
        decision,
        body.reason,
        settings,
        slots,
        clients,
        approver=approver,
    )

    return IncidentResponse.model_validate(inc)
