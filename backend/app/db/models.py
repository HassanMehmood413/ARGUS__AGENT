"""SQLModel ORM models for Argus Agent.

Tables:
    Incident      — one row per detected problem, tracks the full lifecycle.
    IncidentEvent — append-only log of agent node transitions for an incident.

Note: we do NOT use `from __future__ import annotations` here because SQLAlchemy
relationship() resolution relies on real runtime annotations, not string-deferred ones.
"""

import enum
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy.orm import Mapped
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    pass  # kept for future use


# ── Enums ─────────────────────────────────────────────────────────────────────


class IncidentStatus(str, enum.Enum):
    """Lifecycle states of an incident."""

    pending = "pending"
    investigating = "investigating"
    awaiting_approval = "awaiting_approval"
    resolved = "resolved"
    rejected = "rejected"
    failed = "failed"


class Severity(str, enum.Enum):
    """How urgently an incident needs attention."""

    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class Risk(str, enum.Enum):
    """Risk level of the proposed fix action."""

    low = "low"
    medium = "medium"
    high = "high"


# ── Tables ────────────────────────────────────────────────────────────────────


class Incident(SQLModel, table=True):
    """One detected Kubernetes problem and its full resolution lifecycle."""

    __tablename__ = "incident"

    id: str = Field(primary_key=True)
    """UUID string — set by the caller before INSERT."""

    pod_name: str = Field(index=True)
    namespace: str = Field(index=True)

    status: IncidentStatus = Field(default=IncidentStatus.pending)
    severity: Severity = Field(default=Severity.medium)

    proposed_action: Optional[str] = Field(default=None)
    """Name of the allowlisted action proposed by the agent."""

    risk: Optional[str] = Field(default=None)
    """Risk level string ('low' | 'medium' | 'high') set by propose_fix node."""

    confidence: Optional[float] = Field(default=None)
    """LLM confidence score [0, 1] set by the analyze node."""

    decision: Optional[str] = Field(default=None)
    """Human decision: None | 'approved' | 'rejected'. Never pre-set."""

    decision_reason: Optional[str] = Field(default=None)
    """Optional free-text reason supplied with the /decision request."""

    report: Optional[str] = Field(default=None)
    """Markdown incident report written by the summarize node."""

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    # Use a plain list annotation without __future__ annotations to keep
    # SQLAlchemy's mapper happy at class-definition time.
    events: list["IncidentEvent"] = Relationship(back_populates="incident")


class IncidentEvent(SQLModel, table=True):
    """Append-only log of agent events for an incident."""

    __tablename__ = "incident_event"

    id: Optional[int] = Field(default=None, primary_key=True)
    """Auto-increment integer PK."""

    incident_id: str = Field(foreign_key="incident.id", index=True)
    type: str
    """Node name or event type, e.g. 'node_entered', 'analysis_complete'."""

    payload: str = Field(default="{}")
    """JSON-encoded event payload."""

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    incident: Optional["Incident"] = Relationship(back_populates="events")
