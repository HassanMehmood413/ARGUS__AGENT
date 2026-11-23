"""SQLModel ORM models for Argus Agent.

Tables:
    Incident      — one row per detected problem, tracks the full lifecycle.
    IncidentEvent — append-only log of agent node transitions for an incident.

Note: we do NOT use `from __future__ import annotations` here because SQLAlchemy
relationship() resolution relies on real runtime annotations, not string-deferred ones.
"""

import enum
import uuid
from datetime import UTC, datetime

from sqlmodel import Field, Relationship, SQLModel


def _utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def _new_id() -> str:
    """Fresh UUID4 string for a new incident."""
    return str(uuid.uuid4())


# ── Enums ─────────────────────────────────────────────────────────────────────


class IncidentStatus(enum.StrEnum):
    """Lifecycle states of an incident."""

    pending = "pending"
    investigating = "investigating"
    awaiting_approval = "awaiting_approval"
    resolved = "resolved"
    rejected = "rejected"
    escalated = "escalated"
    """Argus did not act: no safe fix is known, so a human has to look at it."""
    failed = "failed"
    """The run itself broke (an error, a restart of Argus), or the cluster rejected a fix."""


class Severity(enum.StrEnum):
    """How urgently an incident needs attention."""

    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class Risk(enum.StrEnum):
    """Risk level of the proposed fix action."""

    low = "low"
    medium = "medium"
    high = "high"


class IncidentSource(enum.StrEnum):
    """Where an incident came from."""

    alertmanager = "alertmanager"
    manual = "manual"


OPEN_STATUSES: frozenset[IncidentStatus] = frozenset(
    {IncidentStatus.pending, IncidentStatus.investigating, IncidentStatus.awaiting_approval}
)
"""Statuses of an incident that Argus is still working on."""


# ── Tables ────────────────────────────────────────────────────────────────────


class Incident(SQLModel, table=True):
    """One detected Kubernetes problem and its full resolution lifecycle."""

    __tablename__ = "incident"

    id: str = Field(default_factory=_new_id, primary_key=True)
    """UUID string — generated automatically unless the caller supplies one."""

    pod_name: str = Field(index=True)
    """Alert target: a Deployment, Service or pod name."""

    namespace: str = Field(index=True)

    deployment_name: str | None = Field(default=None, index=True)
    """Deployment that owns the target, resolved by collect_evidence."""

    source: IncidentSource = Field(default=IncidentSource.alertmanager)
    """How the incident was created."""

    fingerprint: str | None = Field(default=None, index=True)
    """Alert fingerprint, used to ignore repeats of an alert that is still open."""

    status: IncidentStatus = Field(default=IncidentStatus.pending)
    severity: Severity = Field(default=Severity.medium)

    evidence: str | None = Field(default=None)
    """JSON of ``app.agents.evidence.Evidence``."""

    diagnosis: str | None = Field(default=None)
    """JSON of ``app.agents.diagnosis.Diagnosis``."""

    proposed_action: str | None = Field(default=None)
    """Name of the allowlisted action proposed by the agent."""

    risk: Risk | None = Field(default=None)
    """Risk level of the proposed action, set by the propose_fix node."""

    confidence: float | None = Field(default=None)
    """LLM confidence score [0, 1] set by the analyze node."""

    decision: str | None = Field(default=None)
    """Human decision: None | 'approved' | 'rejected'. Never pre-set."""

    decision_reason: str | None = Field(default=None)
    """Optional free-text reason supplied with the /decision request."""

    report: str | None = Field(default=None)
    """Markdown incident report written by the summarize node."""

    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(
        default_factory=_utcnow,
        # Refreshed by SQLAlchemy on every UPDATE of the row.
        sa_column_kwargs={"onupdate": _utcnow},
    )

    # The forward reference stays a string: IncidentEvent is defined below and
    # this module deliberately has no `from __future__ import annotations`.
    events: list["IncidentEvent"] = Relationship(back_populates="incident")


class IncidentEvent(SQLModel, table=True):
    """Append-only log of agent events for an incident."""

    __tablename__ = "incident_event"

    id: int | None = Field(default=None, primary_key=True)
    """Auto-increment integer PK."""

    incident_id: str = Field(foreign_key="incident.id", index=True)
    type: str
    """Node name or event type, e.g. 'node_entered', 'analysis_complete'."""

    payload: str = Field(default="{}")
    """JSON-encoded event payload."""

    created_at: datetime = Field(default_factory=_utcnow)

    incident: Incident | None = Relationship(back_populates="events")
