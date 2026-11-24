"""The graveyard's view of one app: its grave state, one line of detail, and the fog.

The dashboard shows one grave per Deployment (spec phase-5-haunted-ui, R1). Its
state comes from the app's pods and its latest incident together, by the
precedence of R1.3:

1. an incident Argus is working on decides first: investigating, waiting for
   approval, applying or checking a fix;
2. then a broken pod: a bad release, out of memory, a crash loop, not responding,
   or anything else unhealthy; while the latest incident was handed to a human
   (escalated, failed, or its fix rejected), the grave says the app needs a human;
3. then a fix made in the last 15 minutes: "Fixed".  Only a fix that was really
   applied counts: an incident closed because nothing was wrong (an alert that
   was already over) or after a dry run fixed nothing;
4. otherwise the app is healthy, or still starting.

One function decides it, so the browser only draws it and Hypothesis can test it.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.db.models import IncidentStatus, Risk, Severity
from app.integrations.kubernetes import STARTING_REASONS, PodInfo

RECENT_FIX = timedelta(minutes=15)
"""How long a fixed app is shown as "Fixed" before it is simply healthy."""

NOT_READY_GRACE = timedelta(seconds=30)
"""A running pod that is not ready for longer than this is not responding; before
it, it is still starting (a readiness probe has its first seconds)."""

SETTLE_AFTER_CRASH = timedelta(seconds=60)
"""A container that Kubernetes restarted after a crash counts as recovered only
once it has run this long: a crash loop runs for a few seconds between two
crashes, and its readiness check can even pass before the next one."""

DETAIL_LIMIT = 100

IMAGE_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull", "InvalidImageName"})

_EM_DASH = re.compile(r"\s*—\s*")
_SENTENCE_END = re.compile(r"[.!?]\s+(?=[A-Z])")


class GraveState(enum.StrEnum):
    """What the graveyard says about an app."""

    healthy = "healthy"
    starting = "starting"
    resolved = "resolved"
    investigating = "investigating"
    awaiting_approval = "awaiting_approval"
    fixing = "fixing"
    verifying = "verifying"
    needs_human = "needs_human"
    bad_release = "bad_release"
    out_of_memory = "out_of_memory"
    crash_loop = "crash_loop"
    not_responding = "not_responding"
    unhealthy = "unhealthy"


ACTIVE: dict[IncidentStatus, GraveState] = {
    IncidentStatus.pending: GraveState.investigating,
    IncidentStatus.investigating: GraveState.investigating,
    IncidentStatus.awaiting_approval: GraveState.awaiting_approval,
    IncidentStatus.fixing: GraveState.fixing,
    IncidentStatus.verifying: GraveState.verifying,
}
"""Statuses of an incident Argus is working on, and the grave state each shows."""

HANDED_TO_HUMAN = frozenset(
    {IncidentStatus.escalated, IncidentStatus.failed, IncidentStatus.rejected}
)

BROKEN = (
    GraveState.bad_release,
    GraveState.out_of_memory,
    GraveState.crash_loop,
    GraveState.not_responding,
    GraveState.unhealthy,
)
"""Pod troubles, the worst first: an app shows the worst of its pods."""

ACTION_PHRASES = {
    "restart_deployment": "restart it",
    "rollback_deployment": "roll it back",
    "scale_deployment": "scale it up",
    "set_memory_limit": "raise its memory limit",
}


@dataclass(frozen=True)
class LatestIncident:
    """What the graveyard needs of an app's latest incident."""

    status: IncidentStatus
    severity: Severity
    updated_at: datetime
    proposed_action: str | None = None
    risk: Risk | None = None
    escalation_reason: str = ""
    fix_applied: bool = False
    """An action of the incident really changed the cluster."""


@dataclass(frozen=True)
class Grave:
    state: GraveState
    detail: str
    severity: Severity | None
    """How thick the fog is; None for a calm grave."""


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _one_line(text: str) -> str:
    """Plain words on one line.  The detail can quote the model, so an em dash
    becomes the comma it stands for, and an en dash a hyphen."""
    text = _EM_DASH.sub(", ", text).replace("–", "-")
    return " ".join(text.split()).strip(" ,")


def _short(text: str) -> str:
    """One line, at most DETAIL_LIMIT characters, cut at a word."""
    line = _one_line(text)
    if len(line) <= DETAIL_LIMIT:
        return line
    cut = line[: DETAIL_LIMIT - 1].rsplit(" ", 1)[0]
    return cut.rstrip(",;:.") + "…"


def _first_sentence(text: str) -> str:
    """Up to the first full stop that starts a new sentence (so "e.g. x" stays whole)."""
    line = _one_line(text)
    end = _SENTENCE_END.search(line)
    return line[: end.start() + 1] if end is not None else line


def _between_crashes(pod: PodInfo, now: datetime) -> bool:
    """A crash loop between two crashes.

    Kubernetes says CrashLoopBackOff only while it waits to restart the
    container; then it runs it again for a moment, and the readiness check can
    even pass before the next crash.  So a container that crashed before is
    still in the loop while it is being started, has just stopped, or has run
    for less than SETTLE_AFTER_CRASH.  A fix replaces the pod, and the new pod
    has no crash behind it: a fixed app is healthy at once.
    """
    if pod.restart_count == 0 or pod.last_termination_reason is None:
        return False
    if pod.state != "running":
        return True
    if pod.started_at is None:
        # The cluster did not say since when it runs: readiness is all there is.
        return not pod.ready
    return now - _utc(pod.started_at) < SETTLE_AFTER_CRASH


def pod_trouble(pod: PodInfo, now: datetime) -> GraveState | None:
    """What is wrong with one pod, or None when nothing is (or it is still starting)."""
    if pod.waiting_reason in IMAGE_REASONS:
        return GraveState.bad_release
    if pod.last_termination_reason == "OOMKilled" and (
        pod.waiting_reason == "CrashLoopBackOff"
        or pod.state != "running"
        or not pod.ready
        or _between_crashes(pod, now)
    ):
        return GraveState.out_of_memory
    if pod.waiting_reason == "CrashLoopBackOff":
        return GraveState.crash_loop
    if pod.waiting_reason is not None and pod.waiting_reason not in STARTING_REASONS:
        return GraveState.unhealthy
    if pod.phase in {"Failed", "Unknown"}:
        return GraveState.unhealthy
    if _between_crashes(pod, now):
        return GraveState.crash_loop
    running_unready = pod.phase == "Running" and pod.state == "running" and not pod.ready
    if running_unready and (
        pod.started_at is None or now - _utc(pod.started_at) >= NOT_READY_GRACE
    ):
        return GraveState.not_responding
    return None


def _pod_detail(state: GraveState, pod: PodInfo, memory_limit: str | None) -> str:
    if state is GraveState.bad_release:
        return f"The image cannot be pulled: {pod.image}" if pod.image else (
            "The image cannot be pulled"
        )
    if state is GraveState.out_of_memory:
        return f"Killed for using too much memory ({memory_limit} limit)" if memory_limit else (
            "Killed for using too much memory"
        )
    if state is GraveState.crash_loop:
        restarts = f"{pod.restart_count} restart{'s' if pod.restart_count != 1 else ''}"
        code = f", exit code {pod.last_exit_code}" if pod.last_exit_code is not None else ""
        return f"Crashes on start: {restarts}{code}"
    if state is GraveState.not_responding:
        return "Running, but it does not answer its readiness check"
    return f"Unhealthy: {pod.status}"


def _incident_detail(state: GraveState, incident: LatestIncident) -> str:
    phrase = ACTION_PHRASES.get(incident.proposed_action or "", "")
    if state is GraveState.investigating:
        return "Argus is reading the evidence"
    if state is GraveState.awaiting_approval:
        what = phrase or "apply a fix"
        risk = f" ({incident.risk.value} risk)" if incident.risk is not None else ""
        return f"Wants to {what}{risk}"
    if state is GraveState.fixing:
        return f"Applying the fix: {phrase}" if phrase else "Applying the fix"
    return "Checking that the fix worked"


def _human_detail(incident: LatestIncident) -> str:
    if incident.status is IncidentStatus.rejected:
        return "The fix was rejected: a person takes it from here"
    reason = _first_sentence(incident.escalation_reason)
    if reason:
        return reason
    if incident.status is IncidentStatus.failed:
        return "Argus could not finish: a person takes it from here"
    return "Argus changed nothing: a person takes it from here"


def grave_state(
    pods: Sequence[PodInfo],
    incident: LatestIncident | None,
    now: datetime,
    *,
    replicas: int = 1,
    ready_replicas: int | None = None,
    memory_limit: str | None = None,
) -> Grave:
    """The grave of one app, by the precedence of the module docstring.

    Pods being deleted are left out: after a restart or a rollback the old pods
    linger for a while, and they say nothing about the app as it is now.
    """
    now = _utc(now)
    if incident is not None and incident.status in ACTIVE:
        state = ACTIVE[incident.status]
        return Grave(state, _short(_incident_detail(state, incident)), incident.severity)

    live = [pod for pod in pods if not pod.terminating]
    troubles = [(trouble, pod) for pod in live if (trouble := pod_trouble(pod, now)) is not None]
    if troubles:
        state, pod = min(troubles, key=lambda pair: BROKEN.index(pair[0]))
        if incident is not None and incident.status in HANDED_TO_HUMAN:
            return Grave(GraveState.needs_human, _short(_human_detail(incident)), incident.severity)
        return Grave(state, _short(_pod_detail(state, pod, memory_limit)), Severity.high)

    if (
        incident is not None
        and incident.status is IncidentStatus.resolved
        and incident.fix_applied
        and now - _utc(incident.updated_at) < RECENT_FIX
    ):
        minutes = int((now - _utc(incident.updated_at)).total_seconds() // 60)
        when = "just now" if minutes < 1 else f"{minutes} min ago"
        return Grave(GraveState.resolved, f"Fixed {when}", None)

    ready = ready_replicas if ready_replicas is not None else sum(1 for pod in live if pod.ready)
    if replicas > 0 and ready < replicas:
        return Grave(GraveState.starting, f"Starting: {ready} of {replicas} ready", None)
    if replicas == 0:
        return Grave(GraveState.healthy, "Scaled to zero", None)
    return Grave(GraveState.healthy, f"{ready} of {replicas} ready", None)
