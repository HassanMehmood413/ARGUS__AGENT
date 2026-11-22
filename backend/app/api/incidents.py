"""REST routes for incidents.

Endpoints:
    GET  /api/v1/incidents           — list all incidents, newest first
    GET  /api/v1/incidents/{id}      — single incident detail
    POST /api/v1/incidents/{id}/decision — approve or reject a pending fix
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict, field_validator
from pydantic.alias_generators import to_camel
from sqlmodel import Session, col, select, update

from app.api.agent import resume_agent
from app.api.deps import SessionDep, SettingsDep
from app.db.models import Incident, IncidentStatus, Risk, Severity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


# ── Response / request schemas ────────────────────────────────────────────────


class IncidentResponse(BaseModel):
    """Incident as returned by the API (camelCase keys)."""

    model_config = ConfigDict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )

    id: str
    pod_name: str
    namespace: str
    status: IncidentStatus
    severity: Severity
    proposed_action: str | None
    risk: Risk | None
    confidence: float | None
    decision: str | None
    decision_reason: str | None
    report: str | None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at")
    @classmethod
    def _as_utc(cls, value: datetime) -> datetime:
        """Timestamps are stored in UTC but SQLite returns them without a zone.

        Attach UTC so the JSON carries an explicit offset; otherwise a browser
        would read the value as local time.
        """
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class DecisionRequest(BaseModel):
    approved: bool
    reason: str | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _get_or_404(incident_id: str, session: Session) -> Incident:
    inc = session.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    return inc


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get("", response_model=list[IncidentResponse])
def list_incidents(session: SessionDep) -> list[IncidentResponse]:
    """Return all incidents ordered newest-first."""
    incidents = session.exec(
        select(Incident).order_by(col(Incident.created_at).desc())
    ).all()
    return [IncidentResponse.model_validate(inc) for inc in incidents]


@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(incident_id: str, session: SessionDep) -> IncidentResponse:
    """Return a single incident by ID."""
    return IncidentResponse.model_validate(_get_or_404(incident_id, session))


@router.post("/{incident_id}/decision", response_model=IncidentResponse)
def post_decision(
    incident_id: str,
    body: DecisionRequest,
    background_tasks: BackgroundTasks,
    session: SessionDep,
    settings: SettingsDep,
) -> IncidentResponse:
    """Record a human approval or rejection and resume the paused agent graph.

    - approved=true  → graph resumes to apply_fix → summarize, status becomes 'resolved'
    - approved=false → graph resumes to summarize (skips apply_fix), status becomes 'rejected'

    Only an incident in status 'awaiting_approval' accepts a decision.  The
    status leaves 'awaiting_approval' in the same UPDATE that records the
    decision, so a repeated or concurrent request gets 409 and the fix can
    never be applied twice.
    """
    inc = _get_or_404(incident_id, session)
    decision = "approved" if body.approved else "rejected"

    claimed = session.exec(
        update(Incident)
        .where(
            col(Incident.id) == incident_id,
            col(Incident.status) == IncidentStatus.awaiting_approval,
        )
        .values(
            status=IncidentStatus.investigating,
            decision=decision,
            decision_reason=body.reason,
        )
    )
    session.commit()
    session.refresh(inc)

    if claimed.rowcount != 1:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Incident '{incident_id}' is in status '{inc.status.value}', "
                "not 'awaiting_approval'. Cannot record a decision."
            ),
        )

    logger.info("Decision recorded: incident_id=%s decision=%s", incident_id, decision)

    # Resume the graph in the background so the HTTP response returns immediately.
    background_tasks.add_task(resume_agent, incident_id, decision, body.reason, settings)

    return IncidentResponse.model_validate(inc)
