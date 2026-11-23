"""Request and response models of the HTTP API.

Every response is camelCase on the wire (see ``app.schemas.CamelModel``).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, field_validator

from app.actions.records import ActionRecord
from app.agents.diagnosis import Diagnosis
from app.agents.evidence import Evidence
from app.agents.nodes.verify import Verification
from app.db.models import IncidentSource, IncidentStatus, Risk, Severity
from app.schemas import CamelModel


def as_utc(value: datetime) -> datetime:
    """Timestamps are stored in UTC but SQLite returns them without a zone.

    Attach UTC so the JSON carries an explicit offset; otherwise a browser
    would read the value as local time.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_json(value: Any) -> Any:
    """Columns that hold JSON text are returned to clients as objects."""
    return json.loads(value) if isinstance(value, str) else value


def _parse_json_list(value: Any) -> Any:
    """A JSON list column; an empty column is an empty list."""
    return [] if value is None else _parse_json(value)


class HeldBack(CamelModel):
    """The cooldown: the Deployment was fixed by another incident a short while ago."""

    fixed_at: datetime
    incident_id: str
    action: str
    until: datetime
    minutes: int
    note: str
    """The reason in one sentence, as the report gives it."""


class IncidentResponse(CamelModel):
    """Incident as returned by the API."""

    id: str
    pod_name: str
    namespace: str
    deployment_name: str | None
    source: IncidentSource
    status: IncidentStatus
    severity: Severity
    proposed_action: str | None
    risk: Risk | None
    confidence: float | None
    decision: str | None
    decision_reason: str | None
    report: str | None
    evidence: Evidence | None
    diagnosis: Diagnosis | None
    actions: list[ActionRecord]
    """What the fix did, one record per action, with the Deployment before and
    after and the changes field by field.  Empty until a fix ran."""

    verification: Verification | None
    """What Argus saw while it watched the app after an applied fix."""

    held_back: HeldBack | None
    """Why the fix waits for a human although it could run by itself."""

    created_at: datetime
    updated_at: datetime

    _utc = field_validator("created_at", "updated_at")(as_utc)
    _json = field_validator(
        "evidence", "diagnosis", "verification", "held_back", mode="before"
    )(_parse_json)
    _json_list = field_validator("actions", mode="before")(_parse_json_list)


class IncidentEventResponse(CamelModel):
    """One entry of an incident's timeline."""

    id: int
    incident_id: str
    type: str
    payload: dict[str, Any]
    created_at: datetime

    _utc = field_validator("created_at")(as_utc)
    _json = field_validator("payload", mode="before")(_parse_json)


class DecisionRequest(BaseModel):
    approved: bool
    reason: str | None = None


Scenario = Literal["crash_loop", "oom", "bad_release", "not_responding"]


class ManualTriggerRequest(BaseModel):
    """Body of ``POST /api/v1/incidents`` ("Summon test incident")."""

    scenario: Scenario = "crash_loop"
    namespace: str | None = None
    """Defaults to the first watched namespace."""


class HealthResponse(CamelModel):
    """Body of ``GET /api/v1/health``.  Must never contain a secret."""

    status: Literal["ok"] = "ok"
    version: str
    dry_run: bool
    llm_provider: str
    llm_model: str | None
    """The model that diagnoses incidents; None when the built-in rules do."""
    kubernetes_mode: str
    """``fake`` (built-in demo data) or ``real`` (a cluster is being read)."""
    watched_namespaces: list[str]
    access_code_required: bool
    """True when decisions and manual investigations need the access code."""
    demo_mode: bool
