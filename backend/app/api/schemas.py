"""Request and response models of the HTTP API.

Every response is camelCase on the wire (see ``app.schemas.CamelModel``).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.actions.records import ActionRecord
from app.agents.diagnosis import Diagnosis
from app.agents.evidence import Evidence
from app.agents.nodes.verify import Verification
from app.db.models import IncidentSource, IncidentStatus, Risk, Severity
from app.graveyard import GraveState
from app.schemas import CamelModel


def as_utc(value: datetime) -> datetime:
    """Timestamps are stored in UTC but SQLite returns them without a zone.

    Attach UTC so the JSON carries an explicit offset; otherwise a browser
    would read the value as local time.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _optional_utc(value: datetime | None) -> datetime | None:
    return as_utc(value) if value is not None else None


def _parse_json(value: Any) -> Any:
    """Columns that hold JSON text are returned to clients as objects."""
    return json.loads(value) if isinstance(value, str) else value


def _parse_json_list(value: Any) -> Any:
    """A JSON list column; an empty column is an empty list."""
    return [] if value is None else _parse_json(value)


class HeldBack(CamelModel):
    """Why a fix that could run by itself waits for a human.

    ``cooldown``: the Deployment was fixed by another incident a short while
    ago (the other fields say when, by which incident, and until when).
    ``pod_not_found``: no pod could be seen for the alert.
    """

    reason: Literal["cooldown", "pod_not_found"]
    note: str
    """The reason in one sentence, as the report gives it."""

    fixed_at: datetime | None = None
    incident_id: str | None = None
    action: str | None = None
    until: datetime | None = None
    minutes: int | None = None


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

    decided_by: str | None
    """The name the approver gave.  A record, not an authentication."""

    decided_at: datetime | None

    created_at: datetime
    updated_at: datetime

    _utc = field_validator("created_at", "updated_at")(as_utc)
    _decided_at = field_validator("decided_at")(_optional_utc)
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


MAX_APPROVER_LENGTH = 80


class DecisionRequest(BaseModel):
    approved: bool
    reason: str | None = None
    approver: str = Field(min_length=1, max_length=MAX_APPROVER_LENGTH)
    """Who decides, as they give their name: 1 to 80 printable characters,
    trimmed.  Stored and shown with the decision; it is a record of who said
    yes or no, not an authentication (the access code is)."""

    @field_validator("approver", mode="before")
    @classmethod
    def _trimmed(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("approver")
    @classmethod
    def _printable(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("the approver's name must be printable text on one line")
        return value


Scenario = Literal["crash_loop", "oom", "bad_release", "not_responding"]


class ManualTriggerRequest(BaseModel):
    """Body of ``POST /api/v1/incidents`` ("Summon test incident")."""

    scenario: Scenario = "crash_loop"
    namespace: str | None = None
    """Defaults to the first watched namespace."""


class ChaosRequest(BaseModel):
    """Body of ``POST /api/v1/chaos/{app}``; may be left out."""

    namespace: str | None = None
    """Defaults to the first watched namespace."""


class ChaosRecipeResponse(CamelModel):
    """One chaos button: the app it breaks, how, and what Argus will do."""

    app: str
    name: str
    effect: str
    then: str
    wait_seconds: int
    """How long until it may be broken again; 0 when it may be now."""


class ChaosListResponse(CamelModel):
    """Body of ``GET /api/v1/chaos``."""

    namespace: str
    recipes: list[ChaosRecipeResponse]


class ChaosResponse(CamelModel):
    """Body of ``POST /api/v1/chaos/{app}``: what was broken."""

    app: str
    namespace: str
    recipe: str
    effect: str
    then: str


class AppIncident(CamelModel):
    """An app's latest incident, as the graveyard shows it."""

    id: str
    status: IncidentStatus
    severity: Severity
    proposed_action: str | None
    risk: Risk | None
    created_at: datetime
    updated_at: datetime

    _utc = field_validator("created_at", "updated_at")(as_utc)


class AppResponse(CamelModel):
    """One grave: a Deployment in a watched namespace (spec phase-5-haunted-ui, R1)."""

    name: str
    namespace: str
    state: GraveState
    detail: str
    """One line: what is wrong, or what Argus wants to do."""

    severity: Severity | None
    """How thick the fog is; None for a calm grave."""

    replicas: int
    ready_replicas: int
    restarts: int
    victim: bool
    """Labelled ``argus.dev/victim: "true"``: the only apps chaos may touch."""

    incident: AppIncident | None


class NamespaceProblem(CamelModel):
    """A watched namespace whose apps could not be read, with the reason."""

    namespace: str
    message: str


class AppsResponse(CamelModel):
    """Body of ``GET /api/v1/apps``: the graveyard."""

    apps: list[AppResponse]
    problems: list[NamespaceProblem]
    checked_at: datetime


class NamespaceCheck(CamelModel):
    """One watched namespace, as the Summoning Circle checks it."""

    namespace: str
    ok: bool
    message: str
    """"5 apps", or why it could not be read and what to do about it."""

    apps: list[str]


class KubernetesCheck(CamelModel):
    mode: str
    """``fake`` (built-in demo apps) or ``real`` (a cluster is read)."""

    ok: bool
    namespaces: list[NamespaceCheck]


class PrometheusCheck(CamelModel):
    ok: bool
    message: str
    address: str | None
    """Where Prometheus is asked, without credentials; None for the demo metrics."""


class LlmCheck(CamelModel):
    """How diagnoses are made.  The model is never called to find out."""

    ok: bool
    provider: str
    model: str | None
    message: str


class NotificationsCheck(CamelModel):
    """Which channels are set up.  Never their URLs or tokens."""

    slack: bool
    webhook: bool
    telegram: bool
    telegram_approvals: bool


class ComponentsResponse(CamelModel):
    """Body of ``GET /api/v1/health/components``: the Summoning Circle.  Must
    never contain a secret."""

    checked_at: datetime
    kubernetes: KubernetesCheck
    prometheus: PrometheusCheck
    llm: LlmCheck
    notifications: NotificationsCheck
    alert_rules: str
    """The Prometheus alert rules that call Argus, for the watched namespaces,
    to copy and apply (``app.alerting``)."""
    alertmanager_snippet: str
    """Alertmanager configuration to copy.  A placeholder stands where the
    webhook token goes, never the token (Property 3)."""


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
    confidence_threshold: float
    """Below this confidence Argus never fixes anything by itself (the case
    file's meter shows it)."""
    llm_budget_reached: bool
    """Today's LLM_DAILY_TOKEN_BUDGET is used up: the built-in rules diagnose
    until midnight UTC, and the dashboard says so."""
