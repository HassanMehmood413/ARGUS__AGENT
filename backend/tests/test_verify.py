"""Tests for the verify node (Phase 4, P4-T03).

Time is simulated: the clock advances only when the verification sleeps, and
each sleep moves a scripted cluster to its next state.

Covers:
- observe: the rollout and the pods of the current revision; a rollout that
  has not started; pods of earlier revisions ignored; a crash-looping or a
  missing pod; a Deployment that is gone; a read that fails.
- watch: healthy after the stability window; at once with a window of 0; a
  restart or a replaced pod starts the window again; time up with what the
  last look saw; failed reads are counted; no sleep goes past the timeout.
- verify: nothing to do unless a fix was applied; watches the Deployment the
  fix wrote to.

Property 5 (Hypothesis): for any sequence of states, the verification ends
healthy exactly when, before the timeout, the app was healthy without a break
and without a restart for VERIFY_STABLE_SECONDS, and at that moment.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.agents.nodes import verify as verify_module
from app.agents.nodes.verify import observe, verify, watch
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients
from app.integrations.kubernetes import (
    DeploymentInfo,
    KubernetesApiError,
    KubernetesClient,
    PodEvent,
    PodInfo,
    ReplicaSetInfo,
)
from app.integrations.prometheus import FakeMetricsClient
from tests import kube_fixtures as kf

NS = "crypt"
APP = "web"
NEW_RS = "web-rs2"
OLD_RS = "web-rs1"


# ── A scripted cluster and simulated time ─────────────────────────────────────


@dataclass
class Frame:
    """What the cluster reports between two sleeps."""

    replicas: int = 1
    ready: int = 1
    updated: int = 1
    available: int = 1
    generation: int = 2
    observed: int = 2
    pods: list[PodInfo] = field(default_factory=list)
    deployment_gone: bool = False
    error: Exception | None = None


def _pod(
    name: str = "web-rs2-aaaaa",
    *,
    ready: bool = True,
    restarts: int = 0,
    owner: str = NEW_RS,
    waiting: str | None = None,
) -> PodInfo:
    return PodInfo(
        name=name,
        namespace=NS,
        phase="Running",
        restart_count=restarts,
        image="web:2",
        node="argus-control-plane",
        container="app",
        ready=ready,
        state="waiting" if waiting else "running",
        waiting_reason=waiting,
        owner_kind="ReplicaSet",
        owner_name=owner,
    )


def healthy(**overrides: Any) -> Frame:
    values: dict[str, Any] = {"pods": [_pod()], **overrides}
    return Frame(**values)


def crash_looping(restarts: int = 3) -> Frame:
    return Frame(
        ready=0,
        available=0,
        pods=[_pod(ready=False, restarts=restarts, waiting="CrashLoopBackOff")],
    )


class Scripted(KubernetesClient):
    """A cluster whose state follows a script, one frame per sleep."""

    def __init__(self, frames: list[Frame]) -> None:
        super().__init__(Settings(watched_namespaces=[NS]))
        self.frames = frames
        self.index = 0

    @property
    def frame(self) -> Frame:
        return self.frames[min(self.index, len(self.frames) - 1)]

    def _maybe_fail(self) -> None:
        if self.frame.error is not None:
            raise self.frame.error

    async def _get_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo | None:
        self._maybe_fail()
        f = self.frame
        if f.deployment_gone:
            return None
        return DeploymentInfo(
            name=deployment_name,
            namespace=namespace,
            revision=2,
            replicas=f.replicas,
            ready_replicas=f.ready,
            updated_replicas=f.updated,
            available_replicas=f.available,
            generation=f.generation,
            observed_generation=f.observed,
        )

    async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]:
        self._maybe_fail()
        return [
            ReplicaSetInfo(name=OLD_RS, namespace=NS, revision=1, owner_deployment=APP),
            ReplicaSetInfo(name=NEW_RS, namespace=NS, revision=2, owner_deployment=APP),
        ]

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        self._maybe_fail()
        return list(self.frame.pods)

    async def _get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        return ""

    async def _get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        return ""

    async def _get_events(
        self, namespace: str, field_selector: str | None, pod_name: str | None
    ) -> list[PodEvent]:
        return []


class SimulatedTime:
    """A clock that moves only when the verification sleeps."""

    def __init__(self, cluster: Scripted) -> None:
        self.now = 1000.0
        self.cluster = cluster
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        self.cluster.index += 1


def _watch(
    frames: list[Frame], *, timeout: float = 60, stable: float = 20, poll: float = 5
) -> tuple[Any, SimulatedTime]:
    cluster = Scripted(frames)
    time = SimulatedTime(cluster)
    result = asyncio.run(
        watch(
            cluster,
            APP,
            NS,
            timeout=timeout,
            stable=stable,
            poll=poll,
            clock=time.clock,
            sleep=time.sleep,
        )
    )
    return result, time


# ── observe ───────────────────────────────────────────────────────────────────


class TestObserve:
    @pytest.mark.anyio
    async def test_a_healthy_app(self) -> None:
        seen = await observe(Scripted([healthy()]), APP, NS)
        assert seen.healthy
        assert seen.detail == (
            "1 of 1 replicas updated, 1 ready, 1 available; revision 2: 1 pod(s); "
            "every pod running and ready"
        )
        assert seen.restarts == {"web-rs2-aaaaa": 0}

    @pytest.mark.anyio
    async def test_a_rollout_that_has_not_started_is_not_healthy(self) -> None:
        seen = await observe(Scripted([healthy(generation=3, observed=2)]), APP, NS)
        assert not seen.healthy
        assert "the rollout has not started yet" in seen.detail

    @pytest.mark.anyio
    async def test_pods_of_earlier_revisions_do_not_count(self) -> None:
        frame = healthy()
        frame.pods.append(
            _pod("web-rs1-bbbbb", ready=False, restarts=9, owner=OLD_RS, waiting="CrashLoopBackOff")
        )
        seen = await observe(Scripted([frame]), APP, NS)
        assert seen.healthy
        assert seen.restarts == {"web-rs2-aaaaa": 0}

    @pytest.mark.anyio
    async def test_a_crash_looping_pod_is_named(self) -> None:
        seen = await observe(Scripted([crash_looping(3)]), APP, NS)
        assert not seen.healthy
        assert seen.detail == (
            "1 of 1 replicas updated, 0 ready, 0 available; revision 2: 1 pod(s); "
            "pod web-rs2-aaaaa: CrashLoopBackOff, 3 restarts"
        )

    @pytest.mark.anyio
    async def test_fewer_pods_than_desired_is_not_healthy(self) -> None:
        seen = await observe(
            Scripted([healthy(replicas=2, ready=2, updated=2, available=2)]), APP, NS
        )
        assert not seen.healthy

    @pytest.mark.anyio
    async def test_a_deployment_that_is_gone(self) -> None:
        seen = await observe(Scripted([Frame(deployment_gone=True)]), APP, NS)
        assert not seen.healthy
        assert seen.detail == "Deployment web no longer exists"

    @pytest.mark.anyio
    async def test_a_failed_read_is_not_healthy_and_is_said(self) -> None:
        error = KubernetesApiError("list_pods", "connection refused, token=abcdefghijklmnop")
        seen = await observe(Scripted([Frame(error=error)]), APP, NS)
        assert not seen.healthy and seen.read_failed
        assert seen.detail.startswith("the cluster could not be read: ")
        assert "abcdefghijklmnop" not in seen.detail


# ── watch ─────────────────────────────────────────────────────────────────────


class TestWatch:
    def test_healthy_after_the_stability_window(self) -> None:
        result, time = _watch([healthy()] * 10, stable=20)
        assert (result.outcome, result.seconds) == ("healthy", 20.0)
        assert time.sleeps == [5, 5, 5, 5]

    def test_a_window_of_zero_is_healthy_at_the_first_healthy_look(self) -> None:
        result, time = _watch([healthy()], stable=0)
        assert (result.outcome, result.seconds) == ("healthy", 0.0)
        assert time.sleeps == []

    def test_unhealthy_first_then_stable(self) -> None:
        result, _ = _watch([crash_looping(), crash_looping(), *[healthy()] * 10], stable=20)
        assert (result.outcome, result.seconds) == ("healthy", 30.0)

    def test_a_break_starts_the_window_again(self) -> None:
        frames = [healthy(), healthy(), crash_looping(), *[healthy()] * 10]
        result, _ = _watch(frames, stable=10)
        assert (result.outcome, result.seconds) == ("healthy", 25.0)

    def test_a_restart_starts_the_window_again(self) -> None:
        """OOM-killed and back: running and ready again, one restart more."""
        restarted = Frame(pods=[_pod(restarts=1)])
        frames = [healthy(), healthy(), *[restarted] * 10]
        result, _ = _watch(frames, stable=10)
        assert (result.outcome, result.seconds) == ("healthy", 20.0)

    def test_a_replaced_pod_starts_the_window_again(self) -> None:
        replaced = Frame(pods=[_pod("web-rs2-ccccc")])
        frames = [healthy(), healthy(), *[replaced] * 10]
        result, _ = _watch(frames, stable=10)
        assert (result.outcome, result.seconds) == ("healthy", 20.0)

    def test_time_up_says_what_the_last_look_saw(self) -> None:
        result, time = _watch([crash_looping(13)] * 20, timeout=30, stable=20)
        assert result.outcome == "not_recovered"
        assert result.seconds == 30.0
        assert result.detail.endswith("pod web-rs2-aaaaa: CrashLoopBackOff, 13 restarts")
        assert sum(time.sleeps) == 30

    def test_an_app_that_flaps_never_counts_as_recovered(self) -> None:
        result, _ = _watch([healthy(), crash_looping()] * 20, timeout=60, stable=10)
        assert result.outcome == "not_recovered"

    def test_failed_reads_are_counted(self) -> None:
        error = KubernetesApiError("list_pods", "the cluster could not be reached")
        frames = [Frame(error=error), Frame(error=error), *[crash_looping()] * 10]
        result, _ = _watch(frames, timeout=30)
        assert result.detail.endswith("(2 look(s) at the cluster failed)")

    def test_no_sleep_goes_past_the_timeout(self) -> None:
        _, time = _watch([crash_looping()] * 20, timeout=30, poll=7)
        assert time.sleeps == [7, 7, 7, 7, 2]


# ── verify ────────────────────────────────────────────────────────────────────


def _clients(cluster: KubernetesClient) -> Clients:
    return Clients(kubernetes=cluster, metrics=FakeMetricsClient(Settings()))


class TestVerifyNode:
    @pytest.mark.anyio
    @pytest.mark.parametrize("outcome", [None, "dry_run", "refused", "failed", "uncertain"])
    async def test_nothing_to_verify_unless_a_fix_was_applied(self, outcome: str | None) -> None:
        cluster = Scripted([healthy()])
        state = AgentState(deployment_name=APP, namespace=NS)
        if outcome is not None:
            state["fix_outcome"] = outcome
        assert await verify(state, Settings(), _clients(cluster)) == {}

    @pytest.mark.anyio
    async def test_watches_the_deployment_the_fix_wrote_to(self) -> None:
        cluster = Scripted([healthy()] * 10)
        time = SimulatedTime(cluster)
        state = AgentState(
            deployment_name="other",
            namespace=NS,
            fix_outcome="applied",
            action_results=[
                {"status": "applied", "params": {"deployment_name": APP, "namespace": NS}}
            ],
        )
        settings = Settings(verify_timeout_seconds=60, verify_stable_seconds=10)

        result = await verify(
            state, settings, _clients(cluster), clock=time.clock, sleep=time.sleep
        )

        assert result["verification"] == {
            "outcome": "healthy",
            "seconds": 10.0,
            "detail": (
                "1 of 1 replicas updated, 1 ready, 1 available; revision 2: 1 pod(s); "
                "every pod running and ready"
            ),
        }

    @pytest.mark.anyio
    async def test_its_time_can_be_replaced_for_the_whole_application(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The defaults are looked up when the node runs, so a test of the
        whole application can simulate time without patching ``time``."""
        cluster = Scripted([crash_looping()] * 40)
        time = SimulatedTime(cluster)
        monkeypatch.setattr(verify_module, "_now", time.clock)
        monkeypatch.setattr(verify_module, "_pause", time.sleep)
        state = AgentState(deployment_name=APP, namespace=NS, fix_outcome="applied")

        result = await verify(state, Settings(), _clients(cluster))

        assert result["verification"]["outcome"] == "not_recovered"
        assert result["verification"]["seconds"] == 120.0


class TestRecordedCluster:
    @pytest.mark.anyio
    async def test_a_patched_deployment_recovers(self) -> None:
        cluster = kf.RecordedCluster(heals=True)
        from app.integrations.kubernetes_real import RealKubernetesClient

        live = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=[NS])
        client = RealKubernetesClient(live, core_api=cluster.core, apps_api=cluster.apps)
        assert not (await observe(client, "memory-zombie", NS)).healthy

        await client.set_memory_limit("memory-zombie", NS, "app", "128Mi")

        seen = await observe(client, "memory-zombie", NS)
        assert seen.healthy, seen.detail


# ── Property 5: resolved means healthy ────────────────────────────────────────

POLL = 5.0


def _expected(
    looks: list[tuple[bool, int, int]], timeout: float, stable: float
) -> tuple[str, float]:
    """The definition, stated independently: look k happens at k * POLL; the
    app is recovered at the first look k with an earlier look j such that
    every look from j to k is healthy with the same pod and restart count,
    and (k - j) * POLL >= stable; otherwise not recovered at the timeout."""
    k = 0
    while True:
        t = k * POLL
        if t > timeout:
            break
        for j in range(k + 1):
            window = looks[min(j, len(looks) - 1) : min(k, len(looks) - 1) + 1]
            same = {look[1:] for look in window}
            if all(look[0] for look in window) and len(same) == 1 and (k - j) * POLL >= stable:
                return "healthy", t
        if t == timeout:
            break
        k += 1
    return "not_recovered", timeout


@h_settings(max_examples=200, deadline=None)
@given(
    looks=st.lists(
        st.tuples(st.booleans(), st.integers(0, 1), st.integers(0, 2)), min_size=1, max_size=15
    ),
    stable=st.sampled_from([0, 5, 10, 20]),
    timeout=st.sampled_from([30, 45, 60]),
)
def test_property_5_resolved_means_healthy(
    looks: list[tuple[bool, int, int]], stable: int, timeout: int
) -> None:
    """Each look: healthy or not, which pod (0 or 1), how many restarts."""
    frames = [
        healthy(pods=[_pod(f"web-rs2-pod{pod_id}", restarts=restarts)])
        if ok
        else crash_looping(restarts)
        for ok, pod_id, restarts in looks
    ]
    # An unhealthy look's pod does not matter: it breaks the window anyway.
    model = [(ok, pod_id if ok else -1, restarts) for ok, pod_id, restarts in looks]

    result, _ = _watch(frames, timeout=timeout, stable=stable, poll=POLL)

    assert (result.outcome, result.seconds) == _expected(model, timeout, stable)
