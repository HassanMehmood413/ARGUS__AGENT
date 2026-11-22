"""REST routes for incidents.

Endpoints:
    GET  /api/v1/incidents           — list all incidents, newest first
    GET  /api/v1/incidents/{id}      — single incident detail
    POST /api/v1/incidents/{id}/decision — approve or reject a pending fix
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel
from sqlmodel import Session, select

from app.db.models import Incident, IncidentStatus
from app.db.session import get_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


# ── Response / request schemas ────────────────────────────────────────────────


class IncidentResponse(BaseModel):
    id: str
    pod_name: str
    namespace: str
    status: str
    severity: str
    proposed_action: str | None
    risk: str | None
    confidence: float | None
    decision: str | None
    decision_reason: str | None
    report: str | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )


class DecisionRequest(BaseModel):
    approved: bool
    reason: str | None = None


# ── Helpers ───────────────────────────────────────────────────────────────────


def _to_response(inc: Incident) -> IncidentResponse:
    return IncidentResponse(
        id=inc.id,
        pod_name=inc.pod_name,
        namespace=inc.namespace,
        status=inc.status.value if hasattr(inc.status, "value") else str(inc.status),
        severity=inc.severity.value if hasattr(inc.severity, "value") else str(inc.severity),
        proposed_action=inc.proposed_action,
        risk=inc.risk,
        confidence=inc.confidence,
        decision=inc.decision,
        decision_reason=inc.decision_reason,
        report=inc.report,
        created_at=inc.created_at,
        updated_at=inc.updated_at,
    )


def _get_or_404(incident_id: str, session: Session) -> Incident:
    inc = session.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
    return inc


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get("", response_model=list[IncidentResponse])
def list_incidents(
    session: Session = Depends(get_session),
) -> Any:
    """Return all incidents ordered newest-first."""
    incidents = session.exec(
        select(Incident).order_by(Incident.created_at.desc())  # type: ignore[arg-type]
    ).all()
    return [i.model_dump(by_alias=True) if hasattr(i, "model_dump") else _to_response(i) for i in incidents]


@router.get("/{incident_id}", response_model=IncidentResponse)
def get_incident(
    incident_id: str,
    session: Session = Depends(get_session),
) -> Any:
    """Return a single incident by ID."""
    return _to_response(_get_or_404(incident_id, session)).model_dump(by_alias=True)


@router.post("/{incident_id}/decision", response_model=IncidentResponse)
async def post_decision(
    incident_id: str,
    body: DecisionRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
) -> Any:
    """Record a human approval or rejection and resume the agent graph.

    - approved=true  → graph resumes to apply_fix → summarize, status becomes 'resolved'
    - approved=false → graph resumes to summarize (skips apply_fix), status becomes 'rejected'
    """
    inc = _get_or_404(incident_id, session)

    if inc.status != IncidentStatus.awaiting_approval:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Incident '{incident_id}' is in status '{inc.status.value}', "
                "not 'awaiting_approval'. Cannot record a decision."
            ),
        )

    decision = "approved" if body.approved else "rejected"
    inc.decision = decision
    inc.decision_reason = body.reason
    inc.updated_at = datetime.now(timezone.utc)
    session.add(inc)
    session.commit()
    session.refresh(inc)

    logger.info(
        "Decision recorded: incident_id=%s decision=%s", incident_id, decision
    )

    # Resume the graph in the background so the HTTP response returns immediately.
    background_tasks.add_task(_resume_graph, incident_id, decision, body.reason)

    return _to_response(inc).model_dump(by_alias=True)


# ── Graph resume helper ───────────────────────────────────────────────────────


async def _resume_graph(
    incident_id: str,
    decision: str,
    reason: str | None,
) -> None:
    """Resume the LangGraph agent after a human decision.

    Loads the checkpoint by thread_id=incident_id, injects the decision into
    the state, and re-invokes the graph which routes based on route_after_decision.
    """
    from app.agents.graph import build_graph, open_checkpointer
    from app.agents.state import AgentState
    from app.config import get_settings
    from app.db.session import get_session as _get_session
    from sqlmodel import Session as _Session

    settings = get_settings()
    resume_state = AgentState(  # type: ignore[misc]
        decision=decision,
        decision_reason=reason,
    )
    config: dict[str, Any] = {"configurable": {"thread_id": incident_id}}

    try:
        async with open_checkpointer(settings) as cp:
            graph = build_graph(settings, cp)
            final = await graph.ainvoke(resume_state, config=config)

        # Persist the final status and report to the database.
        final_status = final.get("final_status", "resolved" if decision == "approved" else "rejected")
        report = final.get("report")

        db_status = (
            IncidentStatus.resolved if final_status == "resolved"
            else IncidentStatus.rejected if final_status == "rejected"
            else IncidentStatus.failed
        )

        for s in _get_session():
            inc = s.get(Incident, incident_id)
            if inc:
                inc.status = db_status
                inc.report = report
                inc.updated_at = datetime.now(timezone.utc)
                s.add(inc)
                s.commit()
            break

    except Exception:
        logger.exception("Error resuming graph for incident_id=%s", incident_id)
        # Mark as failed so the UI does not hang in awaiting_approval forever.
        for s in _get_session():
            inc = s.get(Incident, incident_id)
            if inc:
                inc.status = IncidentStatus.failed
                inc.updated_at = datetime.now(timezone.utc)
                s.add(inc)
                s.commit()
            break
