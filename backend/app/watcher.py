"""Argus watches the cluster by itself (WATCH_INTERVAL_SECONDS, default 15).

Without the watcher an investigation starts only when Alertmanager calls the
webhook, which needs Prometheus, Argus's alert rules and an Alertmanager route.
With it, installing Argus is enough: every few seconds it reads the pods of each
watched namespace and looks for the four problems it can act on, the same ones its
alert rules describe (``app/alerting``):

- ``ArgusContainerOOMKilled``: killed for using too much memory, and restarted in
  the last 10 minutes or waiting to restart;
- ``ArgusContainerCrashLooping``: Kubernetes is backing off its restarts;
- ``ArgusContainerImagePullFailed``: its image cannot be pulled;
- ``ArgusContainerNotResponding``: running, but not ready.

As with an alert rule's ``for``, a problem counts only once it has lasted (30
seconds for a kill, a minute for an image, two minutes for the others), and a
moment without it (a crash-looping container runs briefly between two crashes)
does not reset the clock: a problem is forgotten after 5 minutes without it, or
when its pod is gone. A pod has one problem at a time, the most specific.

A problem is reported as an alert through the webhook's door
(``app.api.webhooks.open_incidents``), so one problem is one incident whether
Alertmanager reports it too or not. It belongs to one version of the app: the
pods of one ReplicaSet break together, and a fix rolls out new ones. Its
fingerprint names the problem, the namespace, the ReplicaSet (the pod when it
has none) and the container. It is not reported again while an incident for
that version (the watcher's or Alertmanager's) is open, or once one finished
(fixed, escalated or rejected), unless the problem went away and came back
after that incident. A problem that was already there when Argus started counts
as the same one. After an investigation that failed it is tried again 15
minutes later.

Every read goes through the client's namespace guard. A read that fails is
skipped until the next look, and only its kind is logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from pydantic import TypeAdapter, ValidationError
from sqlmodel import Session, and_, col, or_, select

import app.db.session as db_session_module
from app.actions.records import ActionRecord
from app.api.agent import run_agent
from app.api.webhooks import AlertmanagerAlert, open_incidents
from app.config import Settings
from app.db.models import OPEN_STATUSES, Incident, IncidentSource, IncidentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesError, PodInfo

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Problem:
    """One of the four problems, as its alert rule names and times it."""

    alertname: str
    severity: str
    hold: timedelta
    """How long it must last before it counts (an alert rule's ``for``)."""


OOM_KILLED = Problem("ArgusContainerOOMKilled", "critical", timedelta(seconds=30))
CRASH_LOOP = Problem("ArgusContainerCrashLooping", "critical", timedelta(minutes=2))
IMAGE_PULL = Problem("ArgusContainerImagePullFailed", "warning", timedelta(minutes=1))
NOT_RESPONDING = Problem("ArgusContainerNotResponding", "critical", timedelta(minutes=2))

PULL_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull", "InvalidImageName"})
RECENT_RESTART = timedelta(minutes=10)
"""An OOM kill counts while the container restarted this recently."""
FORGET_AFTER = timedelta(minutes=5)
"""A problem not seen for this long is over."""
RETRY_FAILED_AFTER = timedelta(minutes=15)
"""After an investigation that failed, the same problem is tried again this late."""
FINGERPRINT_PREFIX = "watcher-"


def problem_of(pod: PodInfo, restarted_recently: bool) -> Problem | None:
    """The problem a pod shows right now, the most specific first; None if none."""
    if pod.terminating:
        return None
    if pod.last_termination_reason == "OOMKilled" and (
        pod.state == "waiting" or restarted_recently
    ):
        return OOM_KILLED
    if pod.waiting_reason == "CrashLoopBackOff":
        return CRASH_LOOP
    if pod.waiting_reason in PULL_REASONS:
        return IMAGE_PULL
    if pod.state == "running" and not pod.ready:
        return NOT_RESPONDING
    return None


def version_of(pod: PodInfo) -> str:
    """The version of the app a pod runs: its ReplicaSet, or the pod itself."""
    if pod.owner_kind == "ReplicaSet" and pod.owner_name:
        return pod.owner_name
    return pod.name


def fingerprint_of(alertname: str, namespace: str, version: str, container: str) -> str:
    """One problem of one version of an app always gives the same fingerprint."""
    key = "|".join((alertname, namespace, version, container))
    return FINGERPRINT_PREFIX + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class Report:
    """A problem that lasted long enough, as the alert that reports it."""

    alert: AlertmanagerAlert
    version: str
    """The pod's ReplicaSet, or the pod when it has none."""
    since: datetime
    """When the watcher first saw the problem."""
    new: bool
    """The problem began while Argus was watching (False: it was already there
    at the first look)."""


@dataclass
class _Seen:
    problem: Problem
    since: datetime
    last: datetime
    new: bool


@dataclass
class _Restarts:
    count: int
    changed_at: datetime | None = None


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class Watcher:
    """Looks at the watched namespaces every few seconds; see the module docstring."""

    def __init__(
        self,
        settings: Settings,
        clients: Clients,
        slots: asyncio.Semaphore | None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self.clients = clients
        self.slots = slots
        self._clock = clock
        self._seen: dict[tuple[str, str], _Seen] = {}
        self._restarts: dict[tuple[str, str], _Restarts] = {}
        self._looked: set[str] = set()
        """Namespaces read at least once."""
        self._task: asyncio.Task[None] | None = None
        self._runs: set[asyncio.Task[None]] = set()

    # ── What is seen ─────────────────────────────────────────────────────────

    def look(self, namespace: str, pods: list[PodInfo], now: datetime) -> list[Report]:
        """Take in one read of a namespace; return the problems that are
        present now and have lasted long enough."""
        first_look = namespace not in self._looked
        self._looked.add(namespace)
        present: set[tuple[str, str]] = set()
        for pod in pods:
            key = (namespace, pod.name)
            present.add(key)
            problem = problem_of(pod, self._restarted_recently(key, pod.restart_count, now))
            if problem is None:
                continue
            seen = self._seen.get(key)
            if seen is not None and (
                seen.problem == problem
                # Between two crashes the container runs for a moment, not ready.
                or (problem == NOT_RESPONDING and seen.problem in (CRASH_LOOP, OOM_KILLED))
            ):
                seen.last = now
            else:
                # A pod seen before without this problem, or a pod that appeared
                # since the first look: the problem began while Argus watched.
                self._seen[key] = _Seen(problem, now, now, new=not first_look)

        for key in [key for key in self._seen if key[0] == namespace]:
            if key not in present or now - self._seen[key].last > FORGET_AFTER:
                del self._seen[key]
        for key in [key for key in self._restarts if key[0] == namespace]:
            if key not in present:
                del self._restarts[key]

        due: list[Report] = []
        for pod in pods:
            seen = self._seen.get((namespace, pod.name))
            if seen is None or seen.last != now or now - seen.since < seen.problem.hold:
                continue
            version = version_of(pod)
            labels = {
                "alertname": seen.problem.alertname,
                "namespace": namespace,
                "pod": pod.name,
                "container": pod.container,
                "severity": seen.problem.severity,
            }
            fingerprint = fingerprint_of(seen.problem.alertname, namespace, version, pod.container)
            alert = AlertmanagerAlert(labels=labels, fingerprint=fingerprint)
            due.append(Report(alert, version, seen.since, seen.new))
        return due

    def _restarted_recently(self, key: tuple[str, str], count: int, now: datetime) -> bool:
        known = self._restarts.get(key)
        if known is None:
            self._restarts[key] = _Restarts(count)
            return False
        if count > known.count:
            known.count, known.changed_at = count, now
        return known.changed_at is not None and now - known.changed_at <= RECENT_RESTART

    # ── What is reported ─────────────────────────────────────────────────────

    def open(self, reports: list[Report], now: datetime) -> list[tuple[str, str, str]]:
        """Open an incident for each problem not taken care of yet; return what
        to investigate as ``(incident_id, target, namespace)``."""
        with Session(db_session_module.engine) as session:
            fresh = [
                report.alert
                for report in reports
                if not _handled(session, report, now, live=not self.settings.dry_run)
            ]
            if not fresh:
                return []
            started, _, _ = open_incidents(session, self.settings, fresh, IncidentSource.watcher)
            return started

    async def look_once(self) -> None:
        """One look at every watched namespace, and the investigations it starts."""
        now = self._clock()
        reports: list[Report] = []
        for namespace in self.settings.watched_namespaces:
            try:
                pods = await self.clients.kubernetes.list_pods(namespace)
            except KubernetesError as exc:
                logger.warning(
                    "watcher: could not read the pods of %s (%s)", namespace, type(exc).__name__
                )
                continue
            reports += self.look(namespace, pods, now)
        if not reports:
            return
        started = await asyncio.to_thread(self.open, reports, now)
        for incident_id, target, namespace in started:
            logger.info(
                "watcher: incident_id=%s opened for %s in %s", incident_id, target, namespace
            )
            run = asyncio.create_task(
                run_agent(incident_id, target, namespace, self.settings, self.slots, self.clients)
            )
            self._runs.add(run)
            run.add_done_callback(self._runs.discard)

    # ── Running ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._task = asyncio.create_task(self.run(), name="watcher")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        # These investigations are tasks owned by the watcher, rather than
        # request background tasks. Close them before the application exits;
        # interrupted runs are recovered by the usual startup recovery.
        runs = tuple(self._runs)
        for run in runs:
            run.cancel()
        await asyncio.gather(*runs, return_exceptions=True)
        self._runs.clear()

    async def run(self) -> None:
        """Until cancelled: look, then wait WATCH_INTERVAL_SECONDS."""
        while True:
            try:
                await self.look_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - the watcher must keep watching
                logger.warning("watcher: one look failed (%s)", type(exc).__name__)
            await asyncio.sleep(self.settings.watch_interval_seconds)


def _handled(session: Session, report: Report, now: datetime, *, live: bool = False) -> bool:
    """True when an incident already takes or took care of this problem (see
    the module docstring)."""
    labels = report.alert.labels
    namespace, pod = labels["namespace"], labels["pod"]
    # This problem as the watcher reported it, or any incident for this
    # version of the app (Alertmanager names a pod of it).
    same_version = col(Incident.pod_name) == pod
    if report.version != pod:
        same_version = or_(same_version, col(Incident.pod_name).startswith(report.version + "-"))
    latest = session.exec(
        select(Incident)
        .where(
            or_(
                col(Incident.fingerprint) == report.alert.fingerprint,
                and_(col(Incident.namespace) == namespace, same_version),
            )
        )
        .order_by(col(Incident.created_at).desc())
        .limit(1)
    ).first()
    if latest is None:
        return False
    if latest.status in OPEN_STATUSES:
        return True
    if latest.status == IncidentStatus.failed:
        return now - _utc(latest.updated_at) < RETRY_FAILED_AFTER
    if live and latest.status == IncidentStatus.resolved and _only_simulated(latest.actions):
        # Enabling live fixes must not leave a broken app permanently covered
        # by an earlier dry run. This is a fresh diagnosis and approval, never
        # a replay of the old proposal or decision.
        return False
    # Fixed, escalated or rejected: a new problem only if it came back after.
    return not (report.new and _utc(latest.updated_at) < report.since)


def _only_simulated(actions: str | None) -> bool:
    if not actions:
        return False
    try:
        records = TypeAdapter(list[ActionRecord]).validate_json(actions)
    except ValidationError:
        return False
    return bool(records) and all(record.status == "dry_run" for record in records)


def start_watcher(
    settings: Settings, clients: Clients, slots: asyncio.Semaphore | None
) -> Watcher | None:
    """Start watching when Argus reads a real cluster and the interval is not 0."""
    if settings.kubernetes_mode != "real" or settings.watch_interval_seconds == 0:
        return None
    watcher = Watcher(settings, clients, slots)
    watcher.start()
    logger.info(
        "Watching %s every %d s", settings.watched_namespaces, settings.watch_interval_seconds
    )
    return watcher
