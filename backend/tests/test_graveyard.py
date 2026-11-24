"""Tests for app.graveyard: one grave state per app.

Covers:
- Each pod trouble and its line of detail: a bad release, out of memory, a
  crash loop, not responding (after the readiness grace), anything else.
- Starting, healthy, scaled to zero; pods being deleted are left out.
- An incident Argus is working on decides first and says what Argus does.
- An incident handed to a human, while the app is still broken.
- "Fixed" for 15 minutes after a fix, unless the app broke again.
- The detail is one line of plain words, at most 100 characters.

Hypothesis property test (Property 1 of spec phase-5-haunted-ui):
- For any pods and any latest incident there is exactly one state; an open
  incident always decides first; a broken pod is never shown as healthy,
  starting or fixed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.db.models import IncidentStatus, Risk, Severity
from app.graveyard import (
    ACTIVE,
    DETAIL_LIMIT,
    HANDED_TO_HUMAN,
    NOT_READY_GRACE,
    RECENT_FIX,
    SETTLE_AFTER_CRASH,
    GraveState,
    LatestIncident,
    grave_state,
    pod_trouble,
)
from app.integrations.kubernetes import PodInfo

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)

CALM = {GraveState.healthy, GraveState.starting, GraveState.resolved}


def _pod(
    *,
    phase: str = "Running",
    state: str = "running",
    ready: bool = True,
    restarts: int = 0,
    waiting_reason: str | None = None,
    last_termination: str | None = None,
    last_exit_code: int | None = None,
    started: timedelta | None = timedelta(minutes=5),
    image: str = "web:1.0",
    terminating: bool = False,
) -> PodInfo:
    """A pod of the app "web"; *started* is how long ago its container started."""
    return PodInfo(
        name="web-5d4f8c7b9-zx8kq",
        namespace="crypt",
        phase=phase,
        restart_count=restarts,
        image=image,
        node="argus-control-plane",
        labels={"app": "web"},
        last_termination_reason=last_termination,
        container="app",
        ready=ready,
        state=state,
        waiting_reason=waiting_reason,
        last_exit_code=last_exit_code,
        owner_kind="ReplicaSet",
        owner_name="web-5d4f8c7b9",
        started_at=NOW - started if started is not None else None,
        terminating=terminating,
    )


def _waiting(reason: str, **kwargs: Any) -> PodInfo:
    """A pod whose container waits for *reason*."""
    return _pod(state="waiting", ready=False, waiting_reason=reason, started=None, **kwargs)


HEALTHY = _pod()
CRASH_LOOP = _waiting("CrashLoopBackOff", restarts=13, last_termination="Error", last_exit_code=1)
OOM = _waiting("CrashLoopBackOff", restarts=13, last_termination="OOMKilled", last_exit_code=137)
BAD_RELEASE = _waiting("ImagePullBackOff", phase="Pending", image="web:2.0-cursed")
FROZEN = _pod(ready=False)
"""Running for five minutes and never ready: the readiness grace is long over."""
CREATING = _waiting("ContainerCreating", phase="Pending")


def _incident(
    status: IncidentStatus,
    *,
    severity: Severity = Severity.high,
    age: timedelta = timedelta(minutes=1),
    action: str | None = None,
    risk: Risk | None = None,
    reason: str = "",
    fixed: bool = False,
) -> LatestIncident:
    return LatestIncident(
        status=status,
        severity=severity,
        updated_at=NOW - age,
        proposed_action=action,
        risk=risk,
        escalation_reason=reason,
        fix_applied=fixed,
    )


# ── What is wrong with the pods ───────────────────────────────────────────────


class TestPodTroubles:
    def test_a_ready_pod_is_healthy(self) -> None:
        grave = grave_state([HEALTHY], None, NOW)
        assert (grave.state, grave.detail, grave.severity) == (
            GraveState.healthy,
            "1 of 1 ready",
            None,
        )

    def test_a_crash_loop_counts_restarts_and_names_the_exit_code(self) -> None:
        grave = grave_state([CRASH_LOOP], None, NOW)
        assert (grave.state, grave.detail, grave.severity) == (
            GraveState.crash_loop,
            "Crashes on start: 13 restarts, exit code 1",
            Severity.high,
        )

    def test_one_restart_without_an_exit_code(self) -> None:
        pod = _waiting("CrashLoopBackOff", restarts=1)
        assert grave_state([pod], None, NOW).detail == "Crashes on start: 1 restart"

    def test_out_of_memory_names_the_limit_when_known(self) -> None:
        grave = grave_state([OOM], None, NOW, memory_limit="64Mi")
        assert grave.state is GraveState.out_of_memory
        assert grave.detail == "Killed for using too much memory (64Mi limit)"
        assert grave_state([OOM], None, NOW).detail == "Killed for using too much memory"

    def test_a_pod_that_recovered_from_a_memory_kill_is_healthy(self) -> None:
        recovered = _pod(restarts=1, last_termination="OOMKilled", last_exit_code=137)
        assert grave_state([recovered], None, NOW).state is GraveState.healthy

    def test_a_bad_release_names_the_image(self) -> None:
        grave = grave_state([BAD_RELEASE, HEALTHY], None, NOW)
        assert grave.state is GraveState.bad_release
        assert grave.detail == "The image cannot be pulled: web:2.0-cursed"

    @pytest.mark.parametrize("reason", ["ImagePullBackOff", "ErrImagePull", "InvalidImageName"])
    def test_every_image_failure_is_a_bad_release(self, reason: str) -> None:
        assert pod_trouble(_waiting(reason, phase="Pending"), NOW) is GraveState.bad_release

    def test_not_responding_once_the_readiness_grace_is_over(self) -> None:
        grave = grave_state([FROZEN], None, NOW)
        assert grave.state is GraveState.not_responding
        assert grave.detail == "Running, but it does not answer its readiness check"
        assert pod_trouble(_pod(ready=False, started=NOT_READY_GRACE), NOW) is (
            GraveState.not_responding
        )

    def test_still_starting_within_the_readiness_grace(self) -> None:
        young = _pod(ready=False, started=NOT_READY_GRACE - timedelta(seconds=1))
        grave = grave_state([young], None, NOW)
        assert (grave.state, grave.detail) == (GraveState.starting, "Starting: 0 of 1 ready")

    def test_running_and_unready_since_an_unknown_time_is_not_responding(self) -> None:
        assert pod_trouble(_pod(ready=False, started=None), NOW) is GraveState.not_responding

    def test_a_container_being_created_is_starting(self) -> None:
        assert pod_trouble(CREATING, NOW) is None
        assert grave_state([CREATING], None, NOW).state is GraveState.starting

    @pytest.mark.parametrize(
        ("pod", "status"),
        [
            (_waiting("CreateContainerConfigError", phase="Pending"), "CreateContainerConfigError"),
            (_waiting("Unschedulable", phase="Pending"), "Unschedulable"),
            (
                _pod(phase="Failed", state="terminated", ready=False, last_termination="Error"),
                "Error",
            ),
            (_pod(phase="Unknown", state="unknown", ready=False, started=None), "Unknown"),
        ],
    )
    def test_anything_else_is_unhealthy_with_the_pod_status(
        self, pod: PodInfo, status: str
    ) -> None:
        grave = grave_state([pod], None, NOW)
        assert (grave.state, grave.detail) == (GraveState.unhealthy, f"Unhealthy: {status}")

    def test_the_worst_pod_decides(self) -> None:
        assert grave_state([FROZEN, CRASH_LOOP, BAD_RELEASE], None, NOW).state is (
            GraveState.bad_release
        )
        assert grave_state([FROZEN, CRASH_LOOP, OOM], None, NOW).state is GraveState.out_of_memory
        assert grave_state([FROZEN, CRASH_LOOP], None, NOW).state is GraveState.crash_loop

    def test_pods_being_deleted_are_left_out(self) -> None:
        # The old pod lingers after a restart: running, unready, about to go.
        leaving = _pod(ready=False, terminating=True)
        assert grave_state([leaving, HEALTHY], None, NOW).state is GraveState.healthy
        crashed_and_leaving = _waiting("CrashLoopBackOff", restarts=4, terminating=True)
        assert grave_state([crashed_and_leaving, HEALTHY], None, NOW).state is (GraveState.healthy)


class TestBetweenCrashes:
    """Kubernetes says CrashLoopBackOff only while it waits; then it runs the
    container again for a moment. The grave must not flicker to "Starting"."""

    def test_just_started_again_after_a_crash_is_still_a_crash_loop(self) -> None:
        again = _pod(
            ready=False,
            restarts=57,
            last_termination="Error",
            last_exit_code=1,
            started=timedelta(seconds=3),
        )
        grave = grave_state([again], None, NOW)
        assert (grave.state, grave.detail) == (
            GraveState.crash_loop,
            "Crashes on start: 57 restarts, exit code 1",
        )

    @pytest.mark.parametrize(
        "pod",
        [
            _waiting("ContainerCreating", restarts=5, last_termination="Error", last_exit_code=1),
            _pod(
                state="terminated", ready=False, restarts=5, last_termination="Error", started=None
            ),
            _pod(ready=False, restarts=5, last_termination="Completed", started=None),
        ],
    )
    def test_being_restarted_or_just_stopped_is_a_crash_loop(self, pod: PodInfo) -> None:
        assert pod_trouble(pod, NOW) is GraveState.crash_loop

    def test_running_unready_past_the_grace_is_not_responding(self) -> None:
        stuck = _pod(
            ready=False, restarts=2, last_termination="Error", started=timedelta(minutes=5)
        )
        assert pod_trouble(stuck, NOW) is GraveState.not_responding

    def test_a_pod_that_recovered_from_its_crashes_is_healthy(self) -> None:
        recovered = _pod(restarts=3, last_termination="Error", last_exit_code=1)
        assert grave_state([recovered], None, NOW).state is GraveState.healthy

    def test_ready_for_a_moment_between_two_memory_kills_is_still_out_of_memory(self) -> None:
        # Seen on the kind cluster: after each kill the container runs and passes
        # its readiness check for some seconds before it is killed again.
        again = _pod(
            restarts=3,
            last_termination="OOMKilled",
            last_exit_code=137,
            started=timedelta(seconds=10),
        )
        grave = grave_state([again], None, NOW, memory_limit="64Mi")
        assert (grave.state, grave.detail) == (
            GraveState.out_of_memory,
            "Killed for using too much memory (64Mi limit)",
        )

    def test_ready_for_a_moment_between_two_crashes_is_still_a_crash_loop(self) -> None:
        again = _pod(
            restarts=4, last_termination="Error", last_exit_code=1, started=timedelta(seconds=10)
        )
        assert pod_trouble(again, NOW) is GraveState.crash_loop

    def test_a_container_that_ran_a_minute_after_its_crash_has_recovered(self) -> None:
        almost = _pod(
            restarts=1,
            last_termination="OOMKilled",
            started=SETTLE_AFTER_CRASH - timedelta(seconds=1),
        )
        settled = _pod(restarts=1, last_termination="OOMKilled", started=SETTLE_AFTER_CRASH)
        assert pod_trouble(almost, NOW) is GraveState.out_of_memory
        assert pod_trouble(settled, NOW) is None

    def test_ready_since_an_unknown_time_counts_as_recovered(self) -> None:
        unknown = _pod(restarts=2, last_termination="Error", started=None)
        assert pod_trouble(unknown, NOW) is None

    def test_a_first_start_is_still_starting(self) -> None:
        first = _pod(ready=False, started=timedelta(seconds=3))
        assert grave_state([first], None, NOW).state is GraveState.starting


class TestReplicas:
    def test_starting_until_every_replica_is_ready(self) -> None:
        grave = grave_state([HEALTHY, CREATING], None, NOW, replicas=2, ready_replicas=1)
        assert (grave.state, grave.detail) == (GraveState.starting, "Starting: 1 of 2 ready")

    def test_without_the_deployment_s_count_the_ready_pods_are_counted(self) -> None:
        grave = grave_state([HEALTHY, CREATING], None, NOW, replicas=2)
        assert grave.detail == "Starting: 1 of 2 ready"
        leaving = _pod(terminating=True)
        assert grave_state([leaving], None, NOW).detail == "Starting: 0 of 1 ready"

    def test_every_replica_ready(self) -> None:
        grave = grave_state([HEALTHY, HEALTHY, HEALTHY], None, NOW, replicas=3, ready_replicas=3)
        assert (grave.state, grave.detail) == (GraveState.healthy, "3 of 3 ready")

    def test_scaled_to_zero_is_healthy(self) -> None:
        grave = grave_state([], None, NOW, replicas=0, ready_replicas=0)
        assert (grave.state, grave.detail) == (GraveState.healthy, "Scaled to zero")


# ── The latest incident ───────────────────────────────────────────────────────


class TestArgusAtWork:
    @pytest.mark.parametrize(
        ("status", "state", "detail"),
        [
            (IncidentStatus.pending, GraveState.investigating, "Argus is reading the evidence"),
            (
                IncidentStatus.investigating,
                GraveState.investigating,
                "Argus is reading the evidence",
            ),
            (IncidentStatus.fixing, GraveState.fixing, "Applying the fix: restart it"),
            (IncidentStatus.verifying, GraveState.verifying, "Checking that the fix worked"),
        ],
    )
    def test_an_incident_argus_works_on_decides_first(
        self, status: IncidentStatus, state: GraveState, detail: str
    ) -> None:
        incident = _incident(
            status, severity=Severity.critical, action="restart_deployment", risk=Risk.low
        )
        for pods in ([CRASH_LOOP], [HEALTHY], []):
            grave = grave_state(pods, incident, NOW)
            assert (grave.state, grave.detail, grave.severity) == (
                state,
                detail,
                Severity.critical,
            )

    def test_waiting_for_approval_says_what_argus_wants_to_do(self) -> None:
        incident = _incident(
            IncidentStatus.awaiting_approval, action="set_memory_limit", risk=Risk.medium
        )
        grave = grave_state([OOM], incident, NOW, memory_limit="64Mi")
        assert (grave.state, grave.detail, grave.severity) == (
            GraveState.awaiting_approval,
            "Wants to raise its memory limit (medium risk)",
            Severity.high,
        )

    @pytest.mark.parametrize(
        ("action", "detail"),
        [
            ("rollback_deployment", "Wants to roll it back (high risk)"),
            ("scale_deployment", "Wants to scale it up (high risk)"),
            ("restart_deployment", "Wants to restart it (high risk)"),
            ("something_new", "Wants to apply a fix (high risk)"),
        ],
    )
    def test_each_action_in_plain_words(self, action: str, detail: str) -> None:
        incident = _incident(IncidentStatus.awaiting_approval, action=action, risk=Risk.high)
        assert grave_state([CRASH_LOOP], incident, NOW).detail == detail

    def test_without_an_action_or_a_risk(self) -> None:
        waiting = _incident(IncidentStatus.awaiting_approval)
        assert grave_state([OOM], waiting, NOW).detail == "Wants to apply a fix"
        fixing = _incident(IncidentStatus.fixing)
        assert grave_state([OOM], fixing, NOW).detail == "Applying the fix"


class TestHandedToAHuman:
    def test_an_escalation_shows_the_first_sentence_of_its_reason(self) -> None:
        incident = _incident(
            IncidentStatus.escalated,
            severity=Severity.critical,
            reason="The image tag does not exist, e.g. web:2.0-cursed. Push it or roll back.",
        )
        grave = grave_state([BAD_RELEASE], incident, NOW)
        assert (grave.state, grave.detail, grave.severity) == (
            GraveState.needs_human,
            "The image tag does not exist, e.g. web:2.0-cursed.",
            Severity.critical,
        )

    @pytest.mark.parametrize(
        ("status", "detail"),
        [
            (IncidentStatus.rejected, "The fix was rejected: a person takes it from here"),
            (IncidentStatus.failed, "Argus could not finish: a person takes it from here"),
            (IncidentStatus.escalated, "Argus changed nothing: a person takes it from here"),
        ],
    )
    def test_without_a_reason(self, status: IncidentStatus, detail: str) -> None:
        grave = grave_state([CRASH_LOOP], _incident(status, reason="  —  "), NOW)
        assert (grave.state, grave.detail) == (GraveState.needs_human, detail)

    def test_a_rejection_is_said_as_such_whatever_the_diagnosis_said(self) -> None:
        incident = _incident(IncidentStatus.rejected, reason="No safe fix is known.")
        assert grave_state([CRASH_LOOP], incident, NOW).detail == (
            "The fix was rejected: a person takes it from here"
        )

    @pytest.mark.parametrize("status", sorted(HANDED_TO_HUMAN))
    def test_an_app_that_recovered_since_is_healthy(self, status: IncidentStatus) -> None:
        assert grave_state([HEALTHY], _incident(status), NOW).state is GraveState.healthy


class TestFixed:
    def test_fixed_just_now(self) -> None:
        incident = _incident(IncidentStatus.resolved, age=timedelta(seconds=20), fixed=True)
        grave = grave_state([HEALTHY], incident, NOW)
        assert (grave.state, grave.detail, grave.severity) == (
            GraveState.resolved,
            "Fixed just now",
            None,
        )

    def test_fixed_minutes_ago(self) -> None:
        incident = _incident(
            IncidentStatus.resolved, age=timedelta(minutes=14, seconds=59), fixed=True
        )
        assert grave_state([HEALTHY], incident, NOW).detail == "Fixed 14 min ago"

    def test_after_15_minutes_it_is_simply_healthy(self) -> None:
        incident = _incident(IncidentStatus.resolved, age=RECENT_FIX, fixed=True)
        assert grave_state([HEALTHY], incident, NOW).state is GraveState.healthy

    def test_an_incident_closed_without_a_fix_fixed_nothing(self) -> None:
        # An alert that was already over, or a dry run: resolved, and nothing changed.
        incident = _incident(IncidentStatus.resolved, age=timedelta(seconds=20))
        grave = grave_state([HEALTHY], incident, NOW)
        assert (grave.state, grave.detail) == (GraveState.healthy, "1 of 1 ready")

    def test_an_app_that_broke_again_is_not_shown_fixed(self) -> None:
        incident = _incident(IncidentStatus.resolved, age=timedelta(minutes=2), fixed=True)
        grave = grave_state([CRASH_LOOP], incident, NOW)
        assert (grave.state, grave.severity) == (GraveState.crash_loop, Severity.high)

    def test_a_time_without_a_zone_is_utc(self) -> None:
        # SQLite gives times back without their zone.
        updated = (NOW - timedelta(minutes=3)).replace(tzinfo=None)
        incident = LatestIncident(IncidentStatus.resolved, Severity.low, updated, fix_applied=True)
        assert grave_state([HEALTHY], incident, NOW).detail == "Fixed 3 min ago"


# ── The line of detail ────────────────────────────────────────────────────────


class TestDetail:
    def test_a_long_reason_is_cut_at_a_word(self) -> None:
        reason = "The " + "very " * 40 + "long reason"
        grave = grave_state([CRASH_LOOP], _incident(IncidentStatus.escalated, reason=reason), NOW)
        assert len(grave.detail) <= DETAIL_LIMIT
        assert grave.detail.endswith(" very…")

    def test_a_reason_on_several_lines_reads_as_one(self) -> None:
        reason = "No safe fix\n  is known.\nLook at the logs."
        grave = grave_state([CRASH_LOOP], _incident(IncidentStatus.escalated, reason=reason), NOW)
        assert grave.detail == "No safe fix is known."

    def test_dashes_from_the_model_become_plain_punctuation(self) -> None:
        reason = "The limit is too low — the app needs 96–128Mi"
        grave = grave_state([OOM], _incident(IncidentStatus.escalated, reason=reason), NOW)
        assert grave.detail == "The limit is too low, the app needs 96-128Mi"


# ── Property 1 ────────────────────────────────────────────────────────────────

_WAITING_REASONS = st.sampled_from(
    [
        None,
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "InvalidImageName",
        "ContainerCreating",
        "PodInitializing",
        "CreateContainerConfigError",
        "Unschedulable",
    ]
)

_pods = st.builds(
    _pod,
    phase=st.sampled_from(["Pending", "Running", "Succeeded", "Failed", "Unknown"]),
    state=st.sampled_from(["running", "waiting", "terminated", "unknown"]),
    ready=st.booleans(),
    restarts=st.integers(0, 50),
    waiting_reason=_WAITING_REASONS,
    last_termination=st.sampled_from([None, "OOMKilled", "Error", "Completed"]),
    last_exit_code=st.one_of(st.none(), st.integers(0, 255)),
    started=st.one_of(st.none(), st.timedeltas(timedelta(0), timedelta(hours=2))),
    image=st.text(max_size=150),
    terminating=st.booleans(),
)

_incidents = st.one_of(
    st.none(),
    st.builds(
        LatestIncident,
        status=st.sampled_from(IncidentStatus),
        severity=st.sampled_from(Severity),
        updated_at=st.timedeltas(timedelta(0), timedelta(hours=3)).map(lambda age: NOW - age),
        proposed_action=st.sampled_from(
            [None, "restart_deployment", "rollback_deployment", "set_memory_limit", "other"]
        ),
        risk=st.one_of(st.none(), st.sampled_from(Risk)),
        escalation_reason=st.text(max_size=300),
        fix_applied=st.booleans(),
    ),
)

_BROKEN_REASONS = frozenset(
    {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "InvalidImageName",
        "CreateContainerConfigError",
        "Unschedulable",
    }
)


def _clearly_broken(pod: PodInfo) -> bool:
    """Broken by any reading, decided here without the code under test."""
    crashed_and_down = (
        pod.restart_count > 0
        and pod.last_termination_reason is not None
        and not pod.ready
        and pod.state != "running"
    )
    return not pod.terminating and (
        pod.waiting_reason in _BROKEN_REASONS
        or pod.phase in {"Failed", "Unknown"}
        or crashed_and_down
    )


@h_settings(max_examples=400, deadline=None)
@given(
    pods=st.lists(_pods, max_size=4),
    incident=_incidents,
    replicas=st.integers(0, 4),
    memory_limit=st.one_of(st.none(), st.sampled_from(["64Mi", "1Gi"])),
)
def test_property_1_one_state_by_the_precedence(
    pods: list[PodInfo],
    incident: LatestIncident | None,
    replicas: int,
    memory_limit: str | None,
) -> None:
    grave = grave_state(pods, incident, NOW, replicas=replicas, memory_limit=memory_limit)

    # Exactly one state, with one line of plain words.
    assert isinstance(grave.state, GraveState)
    assert grave.detail.strip() == grave.detail != ""
    assert len(grave.detail) <= DETAIL_LIMIT
    assert "\n" not in grave.detail
    assert "—" not in grave.detail

    # An incident Argus is working on always decides first.
    if incident is not None and incident.status in ACTIVE:
        assert grave.state is ACTIVE[incident.status]
        assert grave.severity is incident.severity
        return
    assert grave.state not in set(ACTIVE.values())

    # A broken pod is never shown as healthy, starting or fixed.
    if any(_clearly_broken(pod) for pod in pods):
        assert grave.state not in CALM
    # Fog only over a grave that is not calm.
    assert (grave.severity is None) == (grave.state in CALM)
    # Only the latest incident's words can say that a human takes over.
    if grave.state is GraveState.needs_human:
        assert incident is not None and incident.status in HANDED_TO_HUMAN
    if grave.state is GraveState.resolved:
        assert incident is not None and incident.status is IncidentStatus.resolved
        # "Fixed" is only said of a fix that was really applied.
        assert incident.fix_applied
