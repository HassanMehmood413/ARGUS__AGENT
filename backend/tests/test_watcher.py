"""Argus watching the cluster by itself (``app.watcher``).

What is a problem, how long it must last, what resets it, and when a problem
already has its incident. The clock is injected; no test waits.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app import watcher as watcher_module
from app.actions.records import ActionRecord, ActionStatus
from app.api import webhooks
from app.config import Settings
from app.db.models import Incident, IncidentSource, IncidentStatus, Severity
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesApiError, PodInfo
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from app.watcher import (
    CRASH_LOOP,
    IMAGE_PULL,
    NOT_RESPONDING,
    OOM_KILLED,
    Report,
    Watcher,
    fingerprint_of,
    problem_of,
    start_watcher,
    version_of,
)

T0 = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
LOOK = timedelta(seconds=15)
VERSION = "web-5d4f8c7b9"
"""The ReplicaSet of the pods below."""
POD = f"{VERSION}-zx8kq"
REPLICA = f"{VERSION}-q7m2p"
NEXT_VERSION_POD = "web-6c8d9e7f1-abcde"
"""A pod of the version a fix rolled out."""


def _pod(
    name: str = POD,
    *,
    state: str = "running",
    ready: bool = True,
    restarts: int = 0,
    waiting_reason: str | None = None,
    last_termination: str | None = None,
    terminating: bool = False,
) -> PodInfo:
    return PodInfo(
        name=name,
        namespace="crypt",
        phase="Running",
        restart_count=restarts,
        image="web:1.0",
        node="argus-control-plane",
        container="app",
        ready=ready,
        state=state,
        waiting_reason=waiting_reason,
        last_termination_reason=last_termination,
        terminating=terminating,
        owner_kind="ReplicaSet",
        owner_name=name.rsplit("-", 1)[0],
    )


def _crash(name: str = POD, restarts: int = 3) -> PodInfo:
    return _pod(
        name,
        state="waiting",
        ready=False,
        restarts=restarts,
        waiting_reason="CrashLoopBackOff",
        last_termination="Error",
    )


def _settings(tmp_settings: Settings, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": tmp_settings.database_url,
        "watched_namespaces": ["crypt"],
    }
    values.update(overrides)
    return Settings(**values)


def _watcher(settings: Settings, kubernetes: FakeKubernetesClient | None = None) -> Watcher:
    clients = Clients(
        kubernetes=kubernetes or FakeKubernetesClient(settings),
        metrics=FakeMetricsClient(settings),
    )
    return Watcher(settings, clients, None, clock=lambda: T0)


def _looks(watcher: Watcher, pods: list[PodInfo], start: datetime, count: int) -> list[Report]:
    """*count* looks, LOOK apart, at the same pods; the reports of the last one."""
    reports: list[Report] = []
    for step in range(count):
        reports = watcher.look("crypt", pods, start + step * LOOK)
    return reports


# ── What is a problem ─────────────────────────────────────────────────────────


class TestProblemOf:
    def test_a_healthy_pod_has_none(self) -> None:
        assert problem_of(_pod(), restarted_recently=False) is None

    def test_crash_loop(self) -> None:
        assert problem_of(_crash(), restarted_recently=True) is CRASH_LOOP

    @pytest.mark.parametrize("reason", ["ImagePullBackOff", "ErrImagePull", "InvalidImageName"])
    def test_an_image_that_cannot_be_pulled(self, reason: str) -> None:
        pod = _pod(state="waiting", ready=False, waiting_reason=reason)
        assert problem_of(pod, restarted_recently=False) is IMAGE_PULL

    def test_running_but_not_ready(self) -> None:
        assert problem_of(_pod(ready=False), restarted_recently=False) is NOT_RESPONDING

    def test_an_oom_kill_waiting_to_restart(self) -> None:
        pod = _pod(
            state="waiting",
            ready=False,
            restarts=1,
            last_termination="OOMKilled",
            waiting_reason="CrashLoopBackOff",
        )
        # The most specific problem wins over the crash loop it causes.
        assert problem_of(pod, restarted_recently=False) is OOM_KILLED

    def test_an_oom_kill_counts_only_while_the_restart_is_recent(self) -> None:
        pod = _pod(restarts=1, last_termination="OOMKilled")
        assert problem_of(pod, restarted_recently=True) is OOM_KILLED
        assert problem_of(pod, restarted_recently=False) is None

    def test_a_terminating_pod_says_nothing(self) -> None:
        assert problem_of(dataclasses.replace(_crash(), terminating=True), True) is None


# ── How long it must last ─────────────────────────────────────────────────────


class TestLook:
    def test_a_crash_loop_is_reported_after_two_minutes(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        # 0 s to 1 min 45 s: not yet.
        assert _looks(watcher, [_crash()], T0, 8) == []
        # 2 min.
        reports = watcher.look("crypt", [_crash()], T0 + 8 * LOOK)
        assert [r.alert.labels["alertname"] for r in reports] == ["ArgusContainerCrashLooping"]
        assert reports[0].since == T0

    def test_the_alert_names_the_pod_and_container(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        (report,) = _looks(watcher, [_crash()], T0, 9)
        labels = report.alert.labels
        assert labels == {
            "alertname": "ArgusContainerCrashLooping",
            "namespace": "crypt",
            "pod": POD,
            "container": "app",
            "severity": "critical",
        }
        assert report.alert.status == "firing"
        assert report.alert.fingerprint == fingerprint_of(
            "ArgusContainerCrashLooping", "crypt", VERSION, "app"
        )
        assert report.alert.starts_at is None
        assert report.version == VERSION

    def test_an_image_counts_after_a_minute(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        pulling = _pod(state="waiting", ready=False, waiting_reason="ImagePullBackOff")
        assert _looks(watcher, [pulling], T0, 4) == []
        (report,) = watcher.look("crypt", [pulling], T0 + 4 * LOOK)
        assert report.alert.labels["alertname"] == "ArgusContainerImagePullFailed"
        assert report.alert.labels["severity"] == "warning"

    def test_running_between_two_crashes_does_not_reset_the_clock(
        self, tmp_settings: Settings
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        moments = [_crash(), _pod(ready=False, restarts=4), _crash(restarts=4), _pod(restarts=5)]
        for step in range(8):
            watcher.look("crypt", [moments[step % 4]], T0 + step * LOOK)
        (report,) = watcher.look("crypt", [_crash(restarts=5)], T0 + 8 * LOOK)
        assert report.alert.labels["alertname"] == "ArgusContainerCrashLooping"
        assert report.since == T0

    def test_nothing_is_reported_in_a_look_without_the_problem(
        self, tmp_settings: Settings
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        _looks(watcher, [_crash()], T0, 9)
        assert watcher.look("crypt", [_pod(restarts=4)], T0 + 9 * LOOK) == []

    def test_a_problem_is_forgotten_after_five_minutes_without_it(
        self, tmp_settings: Settings
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        _looks(watcher, [_crash()], T0, 3)
        healthy_until = T0 + 2 * LOOK + timedelta(minutes=5, seconds=15)
        watcher.look("crypt", [_pod(restarts=3)], healthy_until)
        # It comes back: the two minutes start again.
        assert _looks(watcher, [_crash()], healthy_until + LOOK, 8) == []

    def test_a_pod_that_is_gone_is_forgotten(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        _looks(watcher, [_crash()], T0, 8)
        watcher.look("crypt", [], T0 + 8 * LOOK)
        assert watcher.look("crypt", [_crash()], T0 + 9 * LOOK) == []

    def test_an_old_oom_kill_is_not_reported(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        recovered = _pod(restarts=2, last_termination="OOMKilled")
        assert _looks(watcher, [recovered], T0, 20) == []

    def test_an_oom_kill_seen_restarting_is_reported_after_30_seconds(
        self, tmp_settings: Settings
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        watcher.look("crypt", [_pod(restarts=2, last_termination="OOMKilled")], T0)
        restarted = _pod(restarts=3, last_termination="OOMKilled")
        assert _looks(watcher, [restarted], T0 + LOOK, 2) == []
        (report,) = watcher.look("crypt", [restarted], T0 + 3 * LOOK)
        assert report.alert.labels["alertname"] == "ArgusContainerOOMKilled"

    def test_each_namespace_keeps_its_own_pods(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings, watched_namespaces=["crypt", "shop"]))
        for step in range(9):
            watcher.look("crypt", [_crash()], T0 + step * LOOK)
            watcher.look("shop", [], T0 + step * LOOK)
        assert len(watcher.look("crypt", [_crash()], T0 + 9 * LOOK)) == 1


class TestNew:
    """Did the problem begin while Argus was watching?"""

    def test_not_when_it_was_there_at_the_first_look(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        (report,) = _looks(watcher, [_crash()], T0, 9)
        assert report.new is False

    def test_when_a_pod_seen_healthy_breaks(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        watcher.look("crypt", [_pod()], T0)
        (report,) = _looks(watcher, [_crash()], T0 + LOOK, 9)
        assert report.new is True

    def test_when_a_pod_appeared_after_the_first_look(self, tmp_settings: Settings) -> None:
        watcher = _watcher(_settings(tmp_settings))
        watcher.look("crypt", [], T0)
        (report,) = _looks(watcher, [_crash()], T0 + LOOK, 9)
        assert report.new is True


def test_the_version_is_the_replica_set_or_the_pod() -> None:
    assert version_of(_pod()) == VERSION
    statefulset_pod = dataclasses.replace(_pod("db-0"), owner_kind="StatefulSet", owner_name="db")
    assert version_of(statefulset_pod) == "db-0"
    assert version_of(dataclasses.replace(_pod("lonely"), owner_kind=None)) == "lonely"


def test_the_fingerprint_names_the_problem_and_the_version() -> None:
    fingerprint = fingerprint_of("A", "crypt", VERSION, "app")
    assert fingerprint == fingerprint_of("A", "crypt", VERSION, "app")
    assert fingerprint.startswith("watcher-")
    for other in [
        ("B", "crypt", VERSION, "app"),
        ("A", "shop", VERSION, "app"),
        ("A", "crypt", "web-6c8d9e7f1", "app"),
        ("A", "crypt", VERSION, "sidecar"),
    ]:
        assert fingerprint_of(*other) != fingerprint


# ── When a problem already has its incident ───────────────────────────────────


def _report(watcher: Watcher, pod: str = POD, since: datetime = T0) -> Report:
    """A crash loop already there at the watcher's first look, at *since*."""
    (report,) = _looks(watcher, [_crash(pod)], since, 9)
    return report


def _came_back(report: Report, since: datetime) -> Report:
    """The same problem, begun again while Argus watched."""
    return dataclasses.replace(report, new=True, since=since)


def _incidents(engine: Engine) -> list[Incident]:
    with Session(engine) as session:
        return list(session.exec(select(Incident)).all())


def _set_status(engine: Engine, status: IncidentStatus, **fields: Any) -> None:
    with Session(engine) as session:
        for incident in session.exec(select(Incident)).all():
            incident.status = status
            for name, value in fields.items():
                setattr(incident, name, value)
            session.add(incident)
        session.commit()


class TestOpen:
    @pytest.mark.parametrize(
        ("action_status", "live", "reopens"),
        [("dry_run", True, True), ("dry_run", False, False), ("applied", True, False)],
    )
    def test_enabling_live_fixes_reinvestigates_a_simulation_without_reusing_approval(
        self,
        tmp_settings: Settings,
        db_engine: Engine,
        action_status: ActionStatus,
        live: bool,
        reopens: bool,
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        report = _report(watcher)
        watcher.open([report], T0)
        record = ActionRecord(
            name="restart_deployment",
            params={},
            status=action_status,
            message="Recorded outcome",
            started_at=T0.isoformat(),
            finished_at=T0.isoformat(),
        )
        _set_status(
            db_engine,
            IncidentStatus.resolved,
            actions=f"[{record.model_dump_json()}]",
            decision="approved",
        )
        live_watcher = _watcher(_settings(tmp_settings, dry_run=not live))
        started = live_watcher.open([report], T0 + 10 * LOOK)
        assert bool(started) is reopens
        if reopens:
            with Session(db_engine) as session:
                incident = session.get(Incident, started[0][0])
                assert incident is not None
                assert incident.decision is None
                assert incident.status == IncidentStatus.pending

    def test_a_problem_opens_one_incident(self, tmp_settings: Settings, db_engine: Engine) -> None:
        watcher = _watcher(_settings(tmp_settings))
        report = _report(watcher)
        started = watcher.open([report], T0 + 2 * LOOK)
        (incident,) = _incidents(db_engine)
        assert started == [(incident.id, POD, "crypt")]
        assert incident.source == IncidentSource.watcher
        assert incident.pod_name == POD
        assert incident.deployment_name == "web"
        assert incident.severity == Severity.critical
        assert incident.fingerprint == report.alert.fingerprint
        # Every later look finds it taken care of.
        assert watcher.open([report], T0 + 3 * LOOK) == []
        assert len(_incidents(db_engine)) == 1

    @pytest.mark.parametrize(
        "status",
        [IncidentStatus.resolved, IncidentStatus.escalated, IncidentStatus.rejected],
    )
    def test_a_finished_incident_is_not_repeated(
        self, tmp_settings: Settings, db_engine: Engine, status: IncidentStatus
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        report = _report(watcher)
        watcher.open([report], T0)
        _set_status(db_engine, status)
        assert watcher.open([report], T0 + timedelta(hours=3)) == []

    def test_a_failed_investigation_is_tried_again_15_minutes_later(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        report = _report(watcher)
        watcher.open([report], T0)
        _set_status(db_engine, IncidentStatus.failed, updated_at=T0 + timedelta(minutes=1))
        assert watcher.open([report], T0 + timedelta(minutes=15)) == []
        assert len(watcher.open([report], T0 + timedelta(minutes=16, seconds=1))) == 1
        assert len(_incidents(db_engine)) == 2

    def test_a_problem_that_came_back_after_the_incident_is_new(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        report = _report(watcher)
        watcher.open([report], T0)
        _set_status(db_engine, IncidentStatus.resolved, updated_at=T0 + timedelta(minutes=3))
        # Seen again since before it ended: still the same problem.
        assert watcher.open([_came_back(report, T0 + timedelta(minutes=2))], T0) == []
        later = T0 + timedelta(hours=1)
        assert len(watcher.open([_came_back(report, later)], later)) == 1

    @pytest.mark.parametrize("status", [IncidentStatus.investigating, IncidentStatus.escalated])
    def test_a_replica_of_the_same_version_is_covered(
        self, tmp_settings: Settings, db_engine: Engine, status: IncidentStatus
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        watcher.open([_report(watcher)], T0)
        _set_status(db_engine, status)
        replica = _report(_watcher(_settings(tmp_settings)), REPLICA)
        assert (
            replica.alert.fingerprint
            == _report(_watcher(_settings(tmp_settings))).alert.fingerprint
        )
        assert watcher.open([replica], T0 + LOOK) == []
        assert len(_incidents(db_engine)) == 1

    def test_the_version_a_fix_rolled_out_is_watched_afresh(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        watcher = _watcher(_settings(tmp_settings))
        watcher.open([_report(watcher)], T0)
        _set_status(db_engine, IncidentStatus.resolved)
        next_version = _report(_watcher(_settings(tmp_settings)), NEXT_VERSION_POD)
        assert len(watcher.open([next_version], T0 + timedelta(minutes=5))) == 1

    def test_an_incident_alertmanager_opened_for_this_version_covers_it(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        # As after a restart of Argus: the crash loop was already handled.
        with Session(db_engine) as session:
            session.add(
                Incident(
                    pod_name=REPLICA,
                    namespace="crypt",
                    deployment_name="web",
                    status=IncidentStatus.escalated,
                    fingerprint="from-alertmanager@2026-11-24T11:00:00Z",
                )
            )
            session.commit()
        watcher = _watcher(_settings(tmp_settings))
        assert watcher.open([_report(watcher)], T0) == []
        assert len(_incidents(db_engine)) == 1

    def test_an_open_incident_from_alertmanager_covers_the_deployment(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        with Session(db_engine) as session:
            session.add(
                Incident(
                    pod_name="web",
                    namespace="crypt",
                    deployment_name="web",
                    status=IncidentStatus.investigating,
                    fingerprint="am-1",
                )
            )
            session.commit()
        watcher = _watcher(_settings(tmp_settings))
        assert watcher.open([_report(watcher)], T0 + 2 * LOOK) == []
        assert len(_incidents(db_engine)) == 1


# ── One look, and the loop ────────────────────────────────────────────────────


def test_simultaneous_watcher_and_webhook_open_only_one_incident(
    tmp_settings: Settings, db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_settings)
    watcher = _watcher(settings)
    report = _report(watcher)
    start = Barrier(2)
    original = webhooks._already_covered

    def slow_check(*args: Any, **kwargs: Any) -> bool:
        covered = original(*args, **kwargs)
        # Both detectors can be inside this check at the same time without
        # serialization. Delay the write to reproduce that real overlap.
        time.sleep(0.05)
        return covered

    monkeypatch.setattr(webhooks, "_already_covered", slow_check)

    def detect(source: str) -> int:
        start.wait(timeout=5)
        if source == "watcher":
            return len(watcher.open([report], T0))
        with Session(db_engine) as session:
            started, _, _ = webhooks.open_incidents(
                session, settings, [report.alert], IncidentSource.alertmanager
            )
            return len(started)

    with ThreadPoolExecutor(max_workers=2) as workers:
        counts = list(workers.map(detect, ["watcher", "alertmanager"]))
    assert sorted(counts) == [0, 1]
    assert len(_incidents(db_engine)) == 1


@pytest.mark.anyio
async def test_stopping_the_watcher_closes_its_in_flight_investigations(
    tmp_settings: Settings,
) -> None:
    watcher = _watcher(_settings(tmp_settings))
    started, closed = asyncio.Event(), asyncio.Event()

    async def investigation() -> None:
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    run = asyncio.create_task(investigation())
    watcher._runs.add(run)
    await started.wait()
    await watcher.stop()
    assert closed.is_set()
    assert run.cancelled()
    assert not watcher._runs


class ScriptedCluster(FakeKubernetesClient):
    """Pods per namespace; a namespace in *refuse* answers 403."""

    def __init__(
        self,
        settings: Settings,
        pods: dict[str, list[PodInfo]],
        refuse: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(settings)
        self.pods = pods
        self.refuse = refuse
        self.reads: list[str] = []

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        self.reads.append(namespace)
        if namespace in self.refuse:
            raise KubernetesApiError("list_pods", "pods is forbidden", status=403)
        return self.pods.get(namespace, [])


@pytest.mark.anyio
async def test_one_look_opens_incidents_and_starts_their_runs(
    tmp_settings: Settings,
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = _settings(tmp_settings, watched_namespaces=["shop", "crypt"])
    cluster = ScriptedCluster(settings, {"crypt": [_crash()]}, refuse=frozenset({"shop"}))
    runs: list[tuple[str, str, str]] = []

    async def fake_run_agent(incident_id: str, target: str, namespace: str, *_: Any) -> None:
        runs.append((incident_id, target, namespace))

    monkeypatch.setattr(watcher_module, "run_agent", fake_run_agent)
    now = [T0]
    watcher = _watcher(settings, cluster)
    watcher._clock = lambda: now[0]

    caplog.set_level(logging.WARNING, logger="app.watcher")
    for step in range(9):
        now[0] = T0 + step * LOOK
        await watcher.look_once()
    await asyncio.sleep(0)

    (incident,) = _incidents(db_engine)
    assert runs == [(incident.id, POD, "crypt")]
    # The namespace it may not read is skipped every time; the other is read.
    assert cluster.reads.count("shop") == 9 and cluster.reads.count("crypt") == 9
    assert "could not read the pods of shop (KubernetesApiError)" in caplog.text
    assert "forbidden" not in caplog.text


@pytest.mark.anyio
async def test_the_loop_keeps_watching_after_a_failed_look(
    tmp_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_settings, kubernetes_mode="real", watch_interval_seconds=0)
    watcher = _watcher(settings)
    looks = 0

    async def failing_look() -> None:
        nonlocal looks
        looks += 1
        if looks == 1:
            raise RuntimeError("boom")
        if looks == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(watcher, "look_once", failing_look)
    with pytest.raises(asyncio.CancelledError):
        await watcher.run()
    assert looks == 3


class TestStartWatcher:
    def _clients(self, settings: Settings) -> Clients:
        return Clients(
            kubernetes=FakeKubernetesClient(settings), metrics=FakeMetricsClient(settings)
        )

    def test_not_with_the_built_in_data(self, tmp_settings: Settings) -> None:
        settings = _settings(tmp_settings)
        assert start_watcher(settings, self._clients(settings), None) is None

    def test_not_when_turned_off(self, tmp_settings: Settings) -> None:
        settings = _settings(tmp_settings, kubernetes_mode="real", watch_interval_seconds=0)
        assert start_watcher(settings, self._clients(settings), None) is None

    @pytest.mark.anyio
    async def test_starts_and_stops_on_a_real_cluster(
        self, tmp_settings: Settings, db_engine: Engine
    ) -> None:
        settings = _settings(tmp_settings, kubernetes_mode="real")
        watcher = start_watcher(settings, self._clients(settings), None)
        assert watcher is not None
        await asyncio.sleep(0)
        await watcher.stop()
        assert watcher._task is None


@pytest.mark.parametrize("value", [-1, 301])
def test_the_interval_is_bounded(tmp_settings: Settings, value: int) -> None:
    with pytest.raises(ValueError, match="watch_interval_seconds"):
        _settings(tmp_settings, watch_interval_seconds=value)
