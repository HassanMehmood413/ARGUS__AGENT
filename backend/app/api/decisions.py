"""Recording a human decision: one claim for every way a decision arrives.

A decision arrives as ``POST /api/v1/incidents/{id}/decision`` (the dashboard,
with the access code) or as a press of Approve or Reject in Telegram (P4-T13).
Both go through ``claim_decision``: only an incident in ``awaiting_approval``
accepts a decision, and the status leaves ``awaiting_approval`` in the same
UPDATE that records the decision, so a repeated or concurrent decision, from
the same place or from the other one, finds nothing to claim and a fix can
never be applied twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, col, update

from app.db.models import Incident, IncidentStatus

__all__ = ["Claim", "claim_decision"]


@dataclass(frozen=True)
class Claim:
    """What came of a decision."""

    incident: Incident | None
    """The incident as stored after the claim; None when there is none."""

    claimed: bool
    """True: this decision was recorded, and the run may be resumed with it."""


def claim_decision(
    session: Session,
    incident_id: str,
    approved: bool,
    approver: str,
    reason: str | None = None,
) -> Claim:
    """Record the decision if the incident waits for one (blocking)."""
    incident = session.get(Incident, incident_id)
    if incident is None:
        return Claim(incident=None, claimed=False)
    result = session.exec(
        update(Incident)
        .where(
            col(Incident.id) == incident_id,
            col(Incident.status) == IncidentStatus.awaiting_approval,
        )
        .values(
            status=IncidentStatus.investigating,
            decision="approved" if approved else "rejected",
            decision_reason=reason,
            decided_by=approver,
            decided_at=datetime.now(UTC),
        )
    )
    session.commit()
    session.refresh(incident)
    return Claim(incident=incident, claimed=result.rowcount == 1)
