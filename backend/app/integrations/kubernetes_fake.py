"""Fake Kubernetes client: the five demo victims, with no cluster.

Used when ``KUBERNETES_MODE=fake`` (the default), by the test suite and by the
offline demo.  The data mirrors the real apps in ``cluster/victims/`` as they
look when they are broken, in the same shape a real cluster reports them: a
crash-looping pod has phase ``Running`` and the failure is in its container
state, and ``cursed-release`` has a healthy pod from revision 1 next to the
pod of revision 2 that cannot start.  The fake therefore exercises the same
code paths as real data.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.integrations.kubernetes import (
    ContainerSpec,
    DeploymentInfo,
    KubernetesClient,
    PodEvent,
    PodInfo,
    PreviousLogsUnavailableError,
    ReplicaSetInfo,
    deployment_name_for,
)

logger = logging.getLogger(__name__)

FAKE_NAMESPACE = "crypt"
_FAKE_NODE = "argus-control-plane"
_T0 = datetime(2026, 10, 31, 0, 0, 0, tzinfo=UTC)
_T5 = datetime(2026, 10, 31, 0, 5, 0, tzinfo=UTC)


# ── Building blocks ───────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _FakePod:
    """One pod with its log tail and its events."""

    info: PodInfo
    logs: str
    events: tuple[PodEvent, ...]


@dataclass(frozen=True)
class _FakeVictim:
    """One demo app: its Deployment, its revisions and its pods.

    The last pod is the one that shows the failure; a lookup by Deployment
    name answers with that pod's logs and events.
    """

    deployment: DeploymentInfo
    replicasets: tuple[ReplicaSetInfo, ...]
    pods: tuple[_FakePod, ...]

    @property
    def name(self) -> str:
        return self.deployment.name

    @property
    def primary(self) -> _FakePod:
        return self.pods[-1]


def _event(reason: str, message: str, count: int, type_: str) -> PodEvent:
    return PodEvent(
        reason=reason, message=message, count=count, first_time=_T0, last_time=_T5, type=type_
    )


def _labels(deployment: str) -> dict[str, str]:
    return {"app": deployment, "argus.dev/victim": "true"}


def _pod(
    deployment: str,
    template_hash: str,
    suffix: str,
    *,
    image: str,
    phase: str = "Running",
    state: str = "running",
    ready: bool = False,
    restarts: int = 0,
    waiting_reason: str | None = None,
    waiting_message: str | None = None,
    last_termination: str | None = None,
    last_exit_code: int | None = None,
) -> PodInfo:
    return PodInfo(
        name=f"{deployment}-{template_hash}-{suffix}",
        namespace=FAKE_NAMESPACE,
        phase=phase,
        restart_count=restarts,
        image=image,
        node=_FAKE_NODE,
        labels=_labels(deployment),
        last_termination_reason=last_termination,
        container="app",
        ready=ready,
        state=state,
        waiting_reason=waiting_reason,
        waiting_message=waiting_message,
        last_exit_code=last_exit_code,
        owner_kind="ReplicaSet",
        owner_name=f"{deployment}-{template_hash}",
    )


def _deployment(
    name: str,
    *,
    image: str,
    memory_limit: str,
    memory_request: str,
    revision: int = 1,
    ready_replicas: int = 0,
) -> DeploymentInfo:
    return DeploymentInfo(
        name=name,
        namespace=FAKE_NAMESPACE,
        revision=revision,
        replicas=1,
        ready_replicas=ready_replicas,
        updated_replicas=1,
        containers=(
            ContainerSpec(
                name="app",
                image=image,
                memory_limit=memory_limit,
                memory_request=memory_request,
                cpu_request="10m",
            ),
        ),
        labels=_labels(name),
    )


def _replicaset(
    deployment: str, template_hash: str, *, revision: int, image: str, replicas: int, ready: int
) -> ReplicaSetInfo:
    return ReplicaSetInfo(
        name=f"{deployment}-{template_hash}",
        namespace=FAKE_NAMESPACE,
        revision=revision,
        owner_deployment=deployment,
        images=(image,),
        replicas=replicas,
        ready_replicas=ready,
    )


def _back_off_message(pod_name: str) -> str:
    return f"back-off 5m0s restarting failed container=app pod={pod_name}_{FAKE_NAMESPACE}"


# ── The five victims (cluster/victims/), as they look when they are broken ────

_HEALTHY_GHOST = _FakeVictim(
    deployment=_deployment(
        "healthy-ghost",
        image="healthy-ghost:1.0",
        memory_limit="32Mi",
        memory_request="16Mi",
        ready_replicas=1,
    ),
    replicasets=(
        _replicaset(
            "healthy-ghost", "5d4f8c7b9", revision=1, image="healthy-ghost:1.0", replicas=1, ready=1
        ),
    ),
    pods=(
        _FakePod(
            info=_pod("healthy-ghost", "5d4f8c7b9", "zx8kq", image="healthy-ghost:1.0", ready=True),
            logs=(
                "[2026-10-31 00:00:01] INFO  Starting healthy-ghost...\n"
                "[2026-10-31 00:00:02] INFO  Listening on :8080\n"
            ),
            events=(_event("Started", "Started container app", 1, "Normal"),),
        ),
    ),
)

_MEMORY_ZOMBIE = _FakeVictim(
    deployment=_deployment(
        "memory-zombie", image="memory-zombie:1.0", memory_limit="64Mi", memory_request="32Mi"
    ),
    replicasets=(
        _replicaset(
            "memory-zombie",
            "6b474476c4",
            revision=1,
            image="memory-zombie:1.0",
            replicas=1,
            ready=0,
        ),
    ),
    pods=(
        _FakePod(
            info=_pod(
                "memory-zombie",
                "6b474476c4",
                "m7xqz",
                image="memory-zombie:1.0",
                state="waiting",
                restarts=7,
                waiting_reason="CrashLoopBackOff",
                waiting_message=_back_off_message("memory-zombie-6b474476c4-m7xqz"),
                last_termination="OOMKilled",
                last_exit_code=137,
            ),
            logs=(
                "[2026-10-31 00:04:40] INFO  Starting memory-zombie...\n"
                "[2026-10-31 00:04:41] INFO  Loading catalogue into memory (64Mi)\n"
                "[2026-10-31 00:04:43] INFO  Loading catalogue into memory (112Mi)\n"
                "[2026-10-31 00:04:44] INFO  Loading catalogue into memory (127Mi)\n"
            ),
            events=(
                _event(
                    "OOMKilling",
                    "Memory cgroup out of memory: Killed process 4242 (app)",
                    7,
                    "Warning",
                ),
                _event(
                    "BackOff",
                    "Back-off restarting failed container app in pod "
                    "memory-zombie-6b474476c4-m7xqz",
                    7,
                    "Warning",
                ),
            ),
        ),
    ),
)

_CRASH_WRAITH = _FakeVictim(
    deployment=_deployment(
        "crash-wraith", image="crash-wraith:1.0", memory_limit="32Mi", memory_request="16Mi"
    ),
    replicasets=(
        _replicaset(
            "crash-wraith", "7d9f8b6c5d", revision=1, image="crash-wraith:1.0", replicas=1, ready=0
        ),
    ),
    pods=(
        _FakePod(
            info=_pod(
                "crash-wraith",
                "7d9f8b6c5d",
                "x2k4q",
                image="crash-wraith:1.0",
                state="waiting",
                restarts=42,
                waiting_reason="CrashLoopBackOff",
                waiting_message=_back_off_message("crash-wraith-7d9f8b6c5d-x2k4q"),
                last_termination="Error",
                last_exit_code=1,
            ),
            logs=(
                "[2026-10-31 00:00:01] INFO  Starting crash-wraith...\n"
                "[2026-10-31 00:00:01] ERROR Lost connection to the spirit realm\n"
                "[2026-10-31 00:00:01] FATAL Unrecoverable startup error - exiting with code 1\n"
            ),
            events=(
                _event(
                    "BackOff",
                    "Back-off restarting failed container app in pod crash-wraith-7d9f8b6c5d-x2k4q",
                    42,
                    "Warning",
                ),
                _event("Pulled", "Successfully pulled image crash-wraith:1.0", 1, "Normal"),
            ),
        ),
    ),
)

# Revision 1 is healthy and still serving; revision 2 names an image that does
# not exist, so its pod never starts and the rollout never finishes.
_CURSED_RELEASE = _FakeVictim(
    deployment=_deployment(
        "cursed-release",
        image="cursed-release:2.0-cursed",
        memory_limit="32Mi",
        memory_request="16Mi",
        revision=2,
        ready_replicas=1,
    ),
    replicasets=(
        _replicaset(
            "cursed-release",
            "8c9d7f6b5",
            revision=2,
            image="cursed-release:2.0-cursed",
            replicas=1,
            ready=0,
        ),
        _replicaset(
            "cursed-release",
            "5f6d8c7b4",
            revision=1,
            image="cursed-release:1.0",
            replicas=1,
            ready=1,
        ),
    ),
    pods=(
        _FakePod(
            info=_pod(
                "cursed-release", "5f6d8c7b4", "h2j5k", image="cursed-release:1.0", ready=True
            ),
            logs=(
                "[2026-10-31 00:00:01] INFO  Starting cursed-release 1.0...\n"
                "[2026-10-31 00:00:02] INFO  Listening on :8080\n"
            ),
            events=(_event("Started", "Started container app", 1, "Normal"),),
        ),
        _FakePod(
            info=_pod(
                "cursed-release",
                "8c9d7f6b5",
                "q4w2n",
                image="cursed-release:2.0-cursed",
                phase="Pending",
                state="waiting",
                waiting_reason="ImagePullBackOff",
                waiting_message='Back-off pulling image "cursed-release:2.0-cursed"',
            ),
            logs="",
            events=(
                _event(
                    "ScalingReplicaSet",
                    "Scaled up replica set cursed-release-8c9d7f6b5 to 1",
                    1,
                    "Normal",
                ),
                _event(
                    "Failed",
                    "Failed to pull image cursed-release:2.0-cursed: not found",
                    12,
                    "Warning",
                ),
            ),
        ),
    ),
)

# The process is stopped, not dead: the container is running, it has never
# restarted, and only the readiness probe notices that nothing answers.
_FROZEN_SPECTER = _FakeVictim(
    deployment=_deployment(
        "frozen-specter", image="frozen-specter:1.0", memory_limit="32Mi", memory_request="16Mi"
    ),
    replicasets=(
        _replicaset(
            "frozen-specter",
            "6c8b7d9f54",
            revision=1,
            image="frozen-specter:1.0",
            replicas=1,
            ready=0,
        ),
    ),
    pods=(
        _FakePod(
            info=_pod("frozen-specter", "6c8b7d9f54", "t9v2c", image="frozen-specter:1.0"),
            logs=(
                "[2026-10-31 00:00:01] INFO  Starting frozen-specter...\n"
                "[2026-10-31 00:00:01] INFO  Listening on :8080\n"
                "[2026-10-31 00:00:01] INFO  Answering for 240s\n"
                "[2026-10-31 00:04:01] INFO  (the specter stops answering)\n"
            ),
            events=(
                _event("Started", "Started container app", 1, "Normal"),
                _event(
                    "Unhealthy",
                    'Readiness probe failed: Get "http://10.244.0.21:8080/": context deadline '
                    "exceeded (Client.Timeout exceeded while awaiting headers)",
                    24,
                    "Warning",
                ),
            ),
        ),
    ),
)

FAKE_VICTIMS: tuple[_FakeVictim, ...] = (
    _HEALTHY_GHOST,
    _MEMORY_ZOMBIE,
    _CRASH_WRAITH,
    _CURSED_RELEASE,
    _FROZEN_SPECTER,
)

# What the fake cluster reports for a workload it does not know: a plain crash
# loop.  Keeps every arbitrary alert target on a well-defined path.
_GENERIC_LOGS = (
    "[2026-10-31 00:00:01] INFO  Starting application...\n"
    "[2026-10-31 00:00:01] FATAL Unrecoverable startup error - exiting with code 1\n"
)


def _generic_events(name: str) -> tuple[PodEvent, ...]:
    return (
        _event("BackOff", f"Back-off restarting failed container app in pod {name}", 5, "Warning"),
    )


def _generic_deployment(name: str) -> DeploymentInfo:
    return _deployment(name, image=f"{name}:1.0", memory_limit="64Mi", memory_request="32Mi")


def _find_pod(name: str) -> _FakePod | None:
    """Match a pod, Deployment or Service name to one fake pod.

    A pod name answers with that pod; a Deployment name with the pod that
    shows the failure.
    """
    for victim in FAKE_VICTIMS:
        for pod in victim.pods:
            if pod.info.name == name:
                return pod
    deployment = deployment_name_for(name)
    for victim in FAKE_VICTIMS:
        if victim.name == deployment:
            return victim.primary
    return None


def _tail(text: str, tail_lines: int) -> str:
    lines = text.splitlines()[-tail_lines:] if tail_lines > 0 else []
    return "\n".join(lines) + ("\n" if lines else "")


# ── Client ────────────────────────────────────────────────────────────────────


class FakeKubernetesClient(KubernetesClient):
    """Returns the built-in demo data.  Never opens a network connection.

    The data is reported in whichever watched namespace is asked for, so the
    demo works with any ``WATCHED_NAMESPACES`` value.  Every call returns fresh
    objects; a caller can never change the shared data.
    """

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        logger.debug("list_pods namespace=%s (fake)", namespace)
        return [
            replace(pod.info, namespace=namespace, labels=dict(pod.info.labels))
            for victim in FAKE_VICTIMS
            for pod in victim.pods
        ]

    async def _get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        logger.debug("get_pod_logs pod=%s namespace=%s (fake)", pod_name, namespace)
        pod = _find_pod(pod_name)
        return _tail(_GENERIC_LOGS if pod is None else pod.logs, tail_lines)

    async def _get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        """A fake container crashes the same way every time, so the previous
        run's log equals the current one.  A container that never restarted
        has no previous run, exactly as on a real cluster."""
        logger.debug("get_pod_logs_previous pod=%s namespace=%s (fake)", pod_name, namespace)
        pod = _find_pod(pod_name)
        if pod is None:
            return _tail(_GENERIC_LOGS, tail_lines)
        if pod.info.restart_count == 0:
            raise PreviousLogsUnavailableError(pod.info.name, "the container has not restarted")
        return _tail(pod.logs, tail_lines)

    async def _get_events(
        self, namespace: str, field_selector: str | None, pod_name: str | None
    ) -> list[PodEvent]:
        logger.debug(
            "get_events namespace=%s selector=%s pod=%s (fake)", namespace, field_selector, pod_name
        )
        if pod_name is None:
            return [event for victim in FAKE_VICTIMS for pod in victim.pods for event in pod.events]
        pod = _find_pod(pod_name)
        return list(_generic_events(pod_name) if pod is None else pod.events)

    async def _get_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo | None:
        """An unknown name is reported as a plain single-replica Deployment, to
        match the generic crash loop its logs and events describe."""
        logger.debug("get_deployment name=%s namespace=%s (fake)", deployment_name, namespace)
        known = next((v.deployment for v in FAKE_VICTIMS if v.name == deployment_name), None)
        deployment = known or _generic_deployment(deployment_name)
        return replace(deployment, namespace=namespace, labels=dict(deployment.labels))

    async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]:
        logger.debug("get_replicasets namespace=%s (fake)", namespace)
        return [
            replace(replicaset, namespace=namespace)
            for victim in FAKE_VICTIMS
            for replicaset in victim.replicasets
        ]

    async def _list_deployments(self, namespace: str) -> list[DeploymentInfo]:
        logger.debug("list_deployments namespace=%s (fake)", namespace)
        return [
            replace(victim.deployment, namespace=namespace, labels=dict(victim.deployment.labels))
            for victim in FAKE_VICTIMS
        ]
