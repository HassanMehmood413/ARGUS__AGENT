"""Tests for the pattern rules added in Phase 3 (app.agents.patterns).

Covers:
- ``not_responding``: a container that is running, not ready and has never
  restarted, with a failing readiness probe.  Each of the four conditions is
  needed; without one of them the rule does not match.
- A running pod is only called healthy when it is also ready.
- frozen-specter, the built-in demo app for this failure, is diagnosed as a hung
  process and gets a restart.
- No crash loop is ever restarted.  An app-caused one (exit code not 0, reason
  Error, no OOM, no image pull) is escalated with a reason that says so; each
  condition is checked.  crash-wraith is escalated.
- The memory step: at most double, at most MAX_MEMORY_LIMIT, no fix without a
  current limit, and an escalation when there is no room.
- ``cpu_saturation``: needs both the usage and a CPU limit; one more replica,
  inside MIN_REPLICAS and MAX_REPLICAS.
- Hypothesis: for any evidence and any bounds, the rules propose only what the
  guardrails allow (R1.6), and a diagnosis without an action asks for a human.

The rules for the other categories are covered in ``tests/test_diagnosis.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.registry import ACTIONS
from app.agents.diagnosis import Diagnosis, IncidentContext
from app.agents.evidence import (
    ContainerEvidence,
    DeploymentEvidence,
    EventEvidence,
    Evidence,
    MetricsEvidence,
    PodEvidence,
    build_evidence,
    find_target_pod,
)
from app.agents.patterns import (
    detect,
    diagnose_from_patterns,
    is_app_caused_crash_loop,
    shows_crash_loop,
    suggest_replicas,
)
from app.config import Settings
from app.integrations.kubernetes import (
    ContainerSpec,
    DeploymentInfo,
    PodEvent,
    PodInfo,
    format_memory_quantity,
    parse_cpu_quantity,
    parse_memory_quantity,
)
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.prometheus import WorkloadMetrics

T0 = datetime(2026, 10, 31, tzinfo=UTC)

READINESS_FAILED = (
    'Readiness probe failed: Get "http://10.244.0.21:8080/": context deadline exceeded '
    "(Client.Timeout exceeded while awaiting headers)"
)


def _pod(**overrides: object) -> PodInfo:
    base: dict[str, object] = {
        "name": "web-7d9f8b6c5d-x2k4q",
        "namespace": "default",
        "phase": "Running",
        "restart_count": 0,
        "image": "web:1.0",
        "node": "node-1",
        "labels": {"app": "web"},
        "container": "app",
        "state": "running",
        "ready": False,
    }
    base.update(overrides)
    return PodInfo(**base)  # type: ignore[arg-type]


def _event(reason: str, message: str = "", count: int = 1, type_: str = "Warning") -> PodEvent:
    return PodEvent(
        reason=reason, message=message, count=count, first_time=T0, last_time=T0, type=type_
    )


def _evidence(pod: PodInfo | None, events: list[PodEvent]) -> Evidence:
    return build_evidence("web", pod, "Listening on :8080\n", events)


async def _victim_context(deployment: str) -> IncidentContext:
    """Evidence for one built-in victim, built the way collect_evidence builds it."""
    client = FakeKubernetesClient(Settings())
    pods = await client.list_pods("default")
    pod = find_target_pod(deployment, deployment, pods)
    assert pod is not None
    evidence = build_evidence(
        deployment,
        pod,
        await client.get_pod_logs(pod.name, "default"),
        await client.get_events("default", pod_name=pod.name),
        deployment=await client.get_deployment(deployment, "default"),
        replicasets=await client.get_replicasets("default", deployment),
    )
    return IncidentContext(
        pod_name=deployment, deployment_name=deployment, namespace="default", evidence=evidence
    )


# ── not_responding ────────────────────────────────────────────────────────────


class TestNotResponding:
    def test_running_not_ready_never_restarted_with_a_failing_readiness_probe(self) -> None:
        evidence = _evidence(_pod(), [_event("Unhealthy", READINESS_FAILED, 24)])
        category, signals = detect(evidence)

        assert category == "not_responding"
        assert signals[0] == "pod status: Running, not ready (0 restarts)"
        assert signals[1] == f"event Unhealthy x24: {READINESS_FAILED}"

    def test_a_ready_pod_is_not_hung(self) -> None:
        """One old probe failure on a pod that answers again is not a hang."""
        evidence = _evidence(_pod(ready=True), [_event("Unhealthy", READINESS_FAILED, 1)])
        assert detect(evidence)[0] == "unknown"

    def test_running_between_two_crashes_is_a_crash_loop_not_a_hang(self) -> None:
        """Its BackOff events give a crash loop away, even while it runs."""
        events = [
            _event("Unhealthy", READINESS_FAILED, 5),
            _event("BackOff", "Back-off restarting failed container app", 4),
        ]
        evidence = _evidence(_pod(restart_count=3, last_termination_reason="Error"), events)
        assert detect(evidence)[0] == "crash_loop"

    def test_a_node_restart_does_not_hide_a_hang(self) -> None:
        """Seen on the kind cluster after Docker restarted: every container had
        restarted (reason Unknown, exit code 255), and frozen-specter was still
        frozen.  Restarts alone are not a crash loop."""
        pod = _pod(restart_count=2, last_termination_reason="Unknown", last_exit_code=255)
        events = [
            _event(
                "SandboxChanged",
                "Pod sandbox changed, it will be killed and re-created.",
                1,
                "Normal",
            ),
            _event("Unhealthy", READINESS_FAILED, 310),
        ]
        category, signals = detect(_evidence(pod, events))
        assert category == "not_responding"
        assert signals[0] == "pod status: Running, not ready (2 restarts)"

    def test_not_ready_without_a_failing_probe_may_still_be_starting(self) -> None:
        evidence = _evidence(_pod(), [_event("Started", "Container started", 1, "Normal")])
        assert detect(evidence)[0] == "unknown"

    @pytest.mark.parametrize(
        "event",
        [
            _event("Unhealthy", "Liveness probe failed: HTTP probe failed with statuscode: 500", 3),
            _event("Unhealthy", "Startup probe failed: dial tcp 10.244.0.9:8080: refused", 3),
            _event("Unhealthy", READINESS_FAILED, 3, "Normal"),
            _event("FailedScheduling", "0/1 nodes are available: readiness probe", 3),
        ],
    )
    def test_only_a_failing_readiness_probe_counts(self, event: PodEvent) -> None:
        assert detect(_evidence(_pod(), [event]))[0] == "unknown"

    def test_a_waiting_container_is_not_hung(self) -> None:
        pod = _pod(state="waiting", waiting_reason="ContainerCreating", phase="Pending")
        assert detect(_evidence(pod, [_event("Unhealthy", READINESS_FAILED, 2)]))[0] == "unknown"

    def test_no_pod_no_match(self) -> None:
        assert detect(_evidence(None, [_event("Unhealthy", READINESS_FAILED, 9)]))[0] == "unknown"

    def test_crash_loop_wins_over_a_failing_readiness_probe(self) -> None:
        """A crash-looping container fails its readiness probe too."""
        pod = _pod(state="waiting", waiting_reason="CrashLoopBackOff", restart_count=7)
        events = [_event("BackOff", "Back-off restarting failed container", 7)]
        events.append(_event("Unhealthy", READINESS_FAILED, 4))
        assert detect(_evidence(pod, events))[0] == "crash_loop"

    def test_oom_wins_over_a_failing_readiness_probe(self) -> None:
        pod = _pod(last_termination_reason="OOMKilled", restart_count=2)
        assert detect(_evidence(pod, [_event("Unhealthy", READINESS_FAILED, 4)]))[0] == "oom"

    def test_diagnosis_proposes_a_restart_and_cites_the_probe(self) -> None:
        context = IncidentContext(
            pod_name="web",
            deployment_name="web",
            namespace="default",
            evidence=_evidence(_pod(), [_event("Unhealthy", READINESS_FAILED, 24)]),
        )
        diagnosis = diagnose_from_patterns(context)

        assert diagnosis.category == "not_responding"
        assert diagnosis.root_cause == "web is running but has stopped responding."
        assert [fix.type for fix in diagnosis.proposed_actions] == ["restart_deployment"]
        assert diagnosis.proposed_actions[0].parameters == {}
        assert any("Readiness probe failed" in ref for ref in diagnosis.evidence_refs)
        assert "liveness probe" in diagnosis.reasoning


# ── healthy needs ready ───────────────────────────────────────────────────────


class TestHealthyNeedsReady:
    def test_running_and_ready_without_warnings_is_healthy(self) -> None:
        category, signals = detect(_evidence(_pod(ready=True), []))
        assert category == "healthy"
        assert signals == ["pod status: Running and ready (0 restarts, no warnings)"]

    def test_running_and_not_ready_is_never_healthy(self) -> None:
        """Without this a hung app whose events could not be read would be
        reported as "no problem found"."""
        assert detect(_evidence(_pod(), []))[0] == "unknown"


# ── The built-in victim ───────────────────────────────────────────────────────


class TestFrozenSpecter:
    @pytest.mark.anyio
    async def test_is_diagnosed_as_a_hung_process_and_gets_a_restart(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("frozen-specter"))

        assert diagnosis.category == "not_responding"
        assert diagnosis.confidence == 1.0
        assert [fix.type for fix in diagnosis.proposed_actions] == ["restart_deployment"]
        assert "pod status: Running, not ready (0 restarts)" in diagnosis.evidence_refs

    @pytest.mark.anyio
    async def test_healthy_ghost_is_still_healthy(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("healthy-ghost"))
        assert diagnosis.category == "healthy"
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalate is False


# ── Helpers for evidence with a Deployment and metrics ────────────────────────


def _deployment(
    *,
    memory_limit: str | None = "64Mi",
    cpu_limit: str | None = None,
    replicas: int = 1,
    container: str = "app",
) -> DeploymentInfo:
    return DeploymentInfo(
        name="web",
        namespace="default",
        revision=1,
        replicas=replicas,
        ready_replicas=replicas,
        updated_replicas=replicas,
        containers=(
            ContainerSpec(
                name=container, image="web:1.0", memory_limit=memory_limit, cpu_limit=cpu_limit
            ),
        ),
    )


def _context_of(
    pod: PodInfo | None,
    events: list[PodEvent],
    *,
    deployment: DeploymentInfo | None = None,
    metrics: WorkloadMetrics | None = None,
) -> IncidentContext:
    evidence = build_evidence("web", pod, "log line\n", events, metrics, deployment=deployment)
    return IncidentContext(
        pod_name="web", deployment_name="web", namespace="default", evidence=evidence
    )


def _crash_looping(**overrides: object) -> PodInfo:
    base: dict[str, object] = {
        "state": "waiting",
        "waiting_reason": "CrashLoopBackOff",
        "restart_count": 9,
        "last_termination_reason": "Error",
        "last_exit_code": 1,
    }
    base.update(overrides)
    return _pod(**base)


BACK_OFF = _event("BackOff", "Back-off restarting failed container app in pod web-1", 9)
MIB = 1024 * 1024


# ── Crash loops are never restarted ───────────────────────────────────────────


class TestCrashLoop:
    def test_app_caused_crash_loop_is_escalated_with_its_exit_code(self) -> None:
        context = _context_of(_crash_looping(), [BACK_OFF], deployment=_deployment())
        diagnosis = diagnose_from_patterns(context)

        assert is_app_caused_crash_loop(context.evidence)
        assert diagnosis.category == "crash_loop"
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalate is True
        assert diagnosis.escalation_reason == (
            "web exits by itself with code 1; a restart cannot help. The cause is in the "
            "application or its configuration, so a human has to fix it."
        )
        assert diagnosis.root_cause == "web exits by itself with code 1 shortly after starting."
        assert "last exit code: 1" in diagnosis.evidence_refs

    @pytest.mark.parametrize(
        "overrides",
        [
            {"last_exit_code": 0},
            {"last_exit_code": None},
            {"last_termination_reason": "Completed"},
            {"last_termination_reason": None},
        ],
        ids=["exit-0", "no-exit-code", "completed", "no-termination"],
    )
    def test_without_a_failing_exit_it_is_not_called_app_caused(
        self, overrides: dict[str, object]
    ) -> None:
        context = _context_of(_crash_looping(**overrides), [BACK_OFF])
        diagnosis = diagnose_from_patterns(context)

        assert not is_app_caused_crash_loop(context.evidence)
        # Still a crash loop, and still never restarted.
        assert diagnosis.category == "crash_loop"
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalate is True
        assert "does not show why" in diagnosis.escalation_reason

    def test_an_oom_kill_is_not_app_caused(self) -> None:
        pod = _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137)
        context = _context_of(pod, [BACK_OFF], deployment=_deployment())

        assert not is_app_caused_crash_loop(context.evidence)
        assert detect(context.evidence)[0] == "oom"

    def test_a_failed_image_pull_is_not_app_caused(self) -> None:
        events = [BACK_OFF, _event("Failed", "Failed to pull image web:2.0: not found", 3)]
        context = _context_of(_crash_looping(), events)

        assert not is_app_caused_crash_loop(context.evidence)
        assert detect(context.evidence)[0] == "bad_release"

    def test_a_back_off_event_alone_shows_a_crash_loop(self) -> None:
        """Between two crashes the container is briefly running again."""
        pod = _pod(restart_count=3, last_termination_reason="Error", last_exit_code=2)
        context = _context_of(pod, [BACK_OFF])

        assert shows_crash_loop(context.evidence)
        assert is_app_caused_crash_loop(context.evidence)
        assert diagnose_from_patterns(context).proposed_actions == []

    def test_a_hung_process_is_not_a_crash_loop(self) -> None:
        context = _context_of(_pod(), [_event("Unhealthy", READINESS_FAILED, 9)])
        assert not shows_crash_loop(context.evidence)

    @pytest.mark.anyio
    async def test_crash_wraith_is_escalated(self) -> None:
        diagnosis = diagnose_from_patterns(await _victim_context("crash-wraith"))

        assert diagnosis.category == "crash_loop"
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalation_reason.startswith(
            "crash-wraith exits by itself with code 1; a restart cannot help."
        )


# ── Memory: at most double, never without a current limit ────────────────────


class TestMemoryStep:
    def test_memory_zombie_case_doubles_64mi_to_128mi(self) -> None:
        diagnosis = diagnose_from_patterns(
            _context_of(
                _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137),
                [BACK_OFF],
                deployment=_deployment(memory_limit="64Mi"),
            )
        )
        (fix,) = diagnosis.proposed_actions
        assert fix.parameters == {"container": "app", "memory_limit": "128Mi"}
        assert diagnosis.escalate is False

    def test_no_current_limit_means_no_memory_fix(self) -> None:
        for deployment in (None, _deployment(memory_limit=None), _deployment(container="other")):
            diagnosis = diagnose_from_patterns(
                _context_of(
                    _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137),
                    [BACK_OFF],
                    deployment=deployment,
                )
            )
            assert diagnosis.category == "oom"
            assert diagnosis.proposed_actions == []
            assert diagnosis.escalate is True
            assert "current memory limit of container app is not known" in (
                diagnosis.escalation_reason
            )

    def test_at_the_maximum_it_asks_a_human(self) -> None:
        diagnosis = diagnose_from_patterns(
            _context_of(
                _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137),
                [BACK_OFF],
                deployment=_deployment(memory_limit="1Gi"),
            )
        )
        assert diagnosis.proposed_actions == []
        assert "already 1Gi, the most Argus may set (MAX_MEMORY_LIMIT=1Gi)" in (
            diagnosis.escalation_reason
        )

    def test_the_maximum_comes_from_the_settings(self) -> None:
        settings = Settings(max_memory_limit="100Mi")
        diagnosis = diagnose_from_patterns(
            _context_of(
                _crash_looping(last_termination_reason="OOMKilled", last_exit_code=137),
                [BACK_OFF],
                deployment=_deployment(memory_limit="64Mi"),
            ),
            settings,
        )
        (fix,) = diagnosis.proposed_actions
        assert fix.parameters["memory_limit"] == "100Mi"

    def test_memory_pressure_gets_the_same_step(self) -> None:
        metrics = WorkloadMetrics(memory_usage_bytes=60 * MIB, memory_limit_bytes=64 * MIB)
        diagnosis = diagnose_from_patterns(
            _context_of(_pod(ready=True), [], deployment=_deployment(), metrics=metrics)
        )
        assert diagnosis.category == "oom"
        assert diagnosis.proposed_actions[0].parameters["memory_limit"] == "128Mi"


# ── CPU saturation: one more replica ──────────────────────────────────────────


class TestCpuSaturation:
    def _diagnose(
        self, usage: float | None, cpu_limit: str | None, replicas: int, **bounds: int
    ) -> Diagnosis:
        metrics = WorkloadMetrics(cpu_usage_millicores=usage)
        deployment = _deployment(cpu_limit=cpu_limit, replicas=replicas)
        return diagnose_from_patterns(
            _context_of(_pod(ready=True), [], deployment=deployment, metrics=metrics),
            Settings(**bounds) if bounds else None,
        )

    def test_at_90_percent_of_the_limit_one_replica_is_added(self) -> None:
        diagnosis = self._diagnose(950.0, "500m", replicas=2)

        assert diagnosis.category == "cpu_saturation"
        (fix,) = diagnosis.proposed_actions
        assert (fix.type, fix.parameters) == ("scale_deployment", {"replicas": 3})
        assert diagnosis.evidence_refs == ["CPU usage: 950m of 1000m limit (95%) over 2 replica(s)"]

    @pytest.mark.parametrize(
        ("usage", "cpu_limit"),
        [(800.0, "500m"), (None, "500m"), (950.0, None), (950.0, "lots")],
        ids=["below-90", "no-usage", "no-limit", "unreadable-limit"],
    )
    def test_both_numbers_are_needed(self, usage: float | None, cpu_limit: str | None) -> None:
        assert self._diagnose(usage, cpu_limit, replicas=2).category == "healthy"

    def test_a_whole_core_limit_is_read(self) -> None:
        assert self._diagnose(1900.0, "1", replicas=2).category == "cpu_saturation"

    def test_at_the_maximum_it_asks_a_human(self) -> None:
        diagnosis = self._diagnose(4900.0, "1", replicas=5)
        assert diagnosis.proposed_actions == []
        assert "MAX_REPLICAS=5" in diagnosis.escalation_reason

    def test_the_bounds_come_from_the_settings(self) -> None:
        diagnosis = self._diagnose(1900.0, "1", replicas=2, min_replicas=1, max_replicas=3)
        assert diagnosis.proposed_actions[0].parameters == {"replicas": 3}


@pytest.mark.parametrize(
    ("current", "bounds", "expected"),
    [
        (1, (1, 5), 2),
        (2, (1, 5), 3),
        (4, (1, 5), 5),
        (5, (1, 5), None),  # at the maximum
        (1, (3, 5), None),  # doubling would not reach the minimum
        (2, (3, 5), 3),
        (0, (1, 5), None),  # nothing to scale from
        (None, (1, 5), None),
    ],
)
def test_suggest_replicas(
    current: int | None, bounds: tuple[int, int], expected: int | None
) -> None:
    assert suggest_replicas(current, *bounds) == expected


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (128 * MIB, "128Mi"),
        (1024**3, "1Gi"),
        (3 * 1024**3 // 2, "1536Mi"),
        (512 * 1024, "512Ki"),
        (600_000_000, "600000000"),
        (0, "0"),
    ],
)
def test_format_memory_quantity_is_exact(amount: int, text: str) -> None:
    assert format_memory_quantity(amount) == text
    if amount:
        assert parse_memory_quantity(text) == amount


@pytest.mark.parametrize(
    ("quantity", "millicores"),
    [("500m", 500.0), ("1", 1000.0), ("0.5", 500.0), ("2", 2000.0), (" 250m ", 250.0)],
)
def test_parse_cpu_quantity(quantity: str, millicores: float) -> None:
    assert parse_cpu_quantity(quantity) == millicores


@pytest.mark.parametrize("quantity", [None, "", "lots", "1Gi", "-1", "1e3"])
def test_unreadable_cpu_quantity_is_none(quantity: str | None) -> None:
    assert parse_cpu_quantity(quantity) is None


# ── Hypothesis: the rules stay inside the guardrails' bounds (R1.6) ───────────

_statuses = st.sampled_from(
    ["Running", "CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "Pending", "Error"]
)
_pods = st.one_of(
    st.none(),
    st.builds(
        PodEvidence,
        name=st.just("web-1"),
        namespace=st.just("default"),
        phase=st.sampled_from(["Running", "Pending"]),
        status=_statuses,
        restart_count=st.integers(min_value=0, max_value=50),
        image=st.just("web:1.0"),
        node=st.just("node-1"),
        container=st.sampled_from(["app", "", "sidecar"]),
        ready=st.booleans(),
        last_termination_reason=st.sampled_from([None, "OOMKilled", "Error", "Completed"]),
        last_exit_code=st.sampled_from([None, 0, 1, 2, 137]),
    ),
)
_events = st.lists(
    st.builds(
        EventEvidence,
        reason=st.sampled_from(["BackOff", "OOMKilling", "Failed", "Unhealthy", "Started"]),
        message=st.sampled_from(
            ["Back-off restarting failed container", "Failed to pull image x", READINESS_FAILED, ""]
        ),
        count=st.integers(min_value=1, max_value=50),
        type=st.sampled_from(["Normal", "Warning"]),
        first_time=st.just(T0.isoformat()),
        last_time=st.just(T0.isoformat()),
    ),
    max_size=4,
)
_memory_limits = st.sampled_from([None, "", "lots", "32Mi", "64Mi", "100M", "600Mi", "1Gi", "4Gi"])
_deployments = st.one_of(
    st.none(),
    st.builds(
        DeploymentEvidence,
        name=st.just("web"),
        revision=st.integers(min_value=1, max_value=3),
        replicas=st.integers(min_value=0, max_value=60),
        ready_replicas=st.integers(min_value=0, max_value=3),
        updated_replicas=st.just(1),
        containers=st.lists(
            st.builds(
                ContainerEvidence,
                name=st.sampled_from(["app", "sidecar"]),
                image=st.just("web:1.0"),
                memory_limit=_memory_limits,
                cpu_limit=st.sampled_from([None, "100m", "500m", "1", "x"]),
            ),
            max_size=2,
        ),
    ),
)
_metrics = st.one_of(
    st.none(),
    st.builds(
        MetricsEvidence,
        cpu_usage_millicores=st.one_of(st.none(), st.floats(min_value=0, max_value=100_000)),
        memory_usage_bytes=st.one_of(st.none(), st.floats(min_value=0, max_value=8 * 1024**3)),
        memory_limit_bytes=st.one_of(st.none(), st.floats(min_value=0, max_value=8 * 1024**3)),
    ),
)
_bounds = st.integers(min_value=1, max_value=50).flatmap(
    lambda top: st.tuples(
        st.integers(min_value=1, max_value=top),
        st.just(top),
        st.sampled_from(["128Mi", "1Gi", "3Gi", "1000M"]),
    )
)


@h_settings(max_examples=400, deadline=None)
@given(pod=_pods, events=_events, deployment=_deployments, metrics=_metrics, bounds=_bounds)
def test_the_rules_propose_only_what_the_guardrails_allow(
    pod: PodEvidence | None,
    events: list[EventEvidence],
    deployment: DeploymentEvidence | None,
    metrics: MetricsEvidence | None,
    bounds: tuple[int, int, str],
) -> None:
    min_replicas, max_replicas, max_memory = bounds
    settings = Settings(
        min_replicas=min_replicas, max_replicas=max_replicas, max_memory_limit=max_memory
    )
    evidence = Evidence(pod=pod, events=events, deployment=deployment, metrics=metrics)
    context = IncidentContext(
        pod_name="web", deployment_name="web", namespace="default", evidence=evidence
    )
    diagnosis = diagnose_from_patterns(context, settings)
    ceiling = parse_memory_quantity(max_memory)
    assert ceiling is not None

    for fix in diagnosis.proposed_actions:
        assert fix.type in ACTIONS
        assert not {"namespace", "deployment_name"} & set(fix.parameters)
        if fix.type == "restart_deployment":
            assert not shows_crash_loop(evidence), "a crash loop is never restarted"
        if fix.type == "set_memory_limit":
            container = fix.parameters["container"]
            assert deployment is not None
            (spec,) = [c for c in deployment.containers if c.name == container][:1]
            current = parse_memory_quantity(spec.memory_limit)
            new = parse_memory_quantity(fix.parameters["memory_limit"])
            assert current is not None and new is not None
            assert current < new <= min(2 * current, ceiling)
        if fix.type == "scale_deployment":
            assert deployment is not None
            replicas = fix.parameters["replicas"]
            current_replicas = deployment.replicas
            assert current_replicas + 1 <= replicas <= min(2 * current_replicas, max_replicas)
            assert replicas >= min_replicas

    if diagnosis.escalate:
        assert diagnosis.proposed_actions == []
        assert diagnosis.escalation_reason.strip()
    if not diagnosis.proposed_actions and diagnosis.category != "healthy":
        assert diagnosis.escalate, "a diagnosis that does nothing must say a human is needed"
    if is_app_caused_crash_loop(evidence):
        assert diagnosis.escalate
