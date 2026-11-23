"""verify node — after an applied fix, watch the app until it is healthy or time is up.

A fix that the cluster accepted is not yet a fix that worked.  When
``apply_fix`` applied something (``fix_outcome == "applied"``) this node
polls the Deployment every ``POLL_SECONDS`` until ``VERIFY_TIMEOUT_SECONDS``:

1. The rollout is complete: ``observedGeneration >= generation``, and the
   updated, ready and available replicas all equal the desired count.
2. Every pod of the current revision (the ReplicaSet with the highest
   revision) is running and ready, and there are as many as desired.
3. Stable: 1 and 2 held without a break for ``VERIFY_STABLE_SECONDS``, with
   the same pods, and no container of them restarted in that time.

The stability window is what makes memory-zombie honest: a pod that is
OOM-killed is briefly running before it is killed again.  A read that fails
counts as "not yet healthy", and the verification says so.

Healthy → ``summarize`` ends the incident ``resolved``.  Time up → ``escalated``:
the fix was applied, but the app did not recover; the verification says
what the last poll saw.  When nothing was applied (a dry run, a refusal, a
failure) the node returns at once.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, get_kubernetes_client
from app.integrations.kubernetes import (
    DeploymentSnapshot,
    KubernetesClient,
    KubernetesError,
    PodInfo,
)
from app.integrations.redaction import redact_secrets
from app.schemas import CamelModel

__all__ = ["POLL_SECONDS", "Observation", "Verification", "observe", "verify", "watch"]

logger = logging.getLogger(__name__)

POLL_SECONDS = 5.0
"""Time between two looks at the app."""


def _now() -> float:
    return time.monotonic()


async def _pause(seconds: float) -> None:
    await asyncio.sleep(seconds)


class Verification(CamelModel):
    """What the watch after a fix found."""

    outcome: Literal["healthy", "not_recovered"]
    seconds: float
    """How long the verification took."""

    detail: str
    """What the last look saw, in words."""


@dataclass(frozen=True)
class Observation:
    """One look at the app."""

    healthy: bool
    detail: str
    restarts: Mapping[str, int] = field(default_factory=dict)
    """Restart count of each pod of the current revision, by pod name."""

    read_failed: bool = False


def _rollout(snapshot: DeploymentSnapshot) -> tuple[bool, str]:
    desired = snapshot.replicas
    done = (
        snapshot.observed_generation >= snapshot.generation
        and snapshot.updated_replicas == desired
        and snapshot.ready_replicas == desired
        and snapshot.available_replicas == desired
    )
    words = (
        f"{snapshot.updated_replicas} of {desired} replicas updated, "
        f"{snapshot.ready_replicas} ready, {snapshot.available_replicas} available"
    )
    if snapshot.observed_generation < snapshot.generation:
        words += "; the rollout has not started yet"
    return done, words


def _pod_ok(pod: PodInfo) -> bool:
    return pod.phase == "Running" and pod.state == "running" and pod.ready


def _pod_words(pod: PodInfo) -> str:
    restarts = f"{pod.restart_count} restart" + ("" if pod.restart_count == 1 else "s")
    state = pod.status if not _pod_ok(pod) else "running and ready"
    return f"pod {pod.name}: {state}, {restarts}"


async def observe(client: KubernetesClient, deployment: str, namespace: str) -> Observation:
    """Look at the app once: the rollout, and the pods of the current revision."""
    try:
        snapshot = await client.read_snapshot(deployment, namespace)
        if snapshot is None:
            return Observation(False, f"Deployment {deployment} no longer exists")
        revisions = await client.get_replicasets(namespace, deployment)
        pods = await client.list_pods(namespace)
    except KubernetesError as exc:
        return Observation(
            False, f"the cluster could not be read: {redact_secrets(str(exc))}", read_failed=True
        )

    rollout_done, words = _rollout(snapshot)
    current = revisions[0] if revisions else None  # newest revision first
    members: Sequence[PodInfo] = (
        [p for p in pods if p.owner_kind == "ReplicaSet" and p.owner_name == current.name]
        if current is not None
        else []
    )
    pods_ok = len(members) == snapshot.replicas and all(_pod_ok(p) for p in members)
    parts = [words]
    if current is not None:
        parts.append(f"revision {current.revision}: {len(members)} pod(s)")
    parts.extend(_pod_words(p) for p in sorted(members, key=lambda p: p.name) if not _pod_ok(p))
    restarts = {p.name: p.restart_count for p in members}
    if rollout_done and pods_ok:
        parts.append("every pod running and ready")
    return Observation(rollout_done and pods_ok, "; ".join(parts), restarts)


async def watch(
    client: KubernetesClient,
    deployment: str,
    namespace: str,
    *,
    timeout: float,
    stable: float,
    poll: float = POLL_SECONDS,
    clock: Callable[[], float] = _now,
    sleep: Callable[[float], Awaitable[Any]] = _pause,
) -> Verification:
    """Look at the app every *poll* seconds until it has been healthy for
    *stable* seconds without a break, or *timeout* seconds have passed.

    *clock* and *sleep* are replaced in tests, which simulate time.
    """
    start = clock()
    healthy_since: float | None = None
    window: Mapping[str, int] | None = None
    failed_reads = 0
    while True:
        now = clock()
        seen = await observe(client, deployment, namespace)
        if seen.read_failed:
            failed_reads += 1
        if not seen.healthy:
            healthy_since, window = None, None
        elif window is None or seen.restarts != window:
            # Healthy now; a new window starts (also when a pod was replaced or
            # a container restarted since the last look).
            healthy_since, window = now, seen.restarts
        elapsed = now - start
        if healthy_since is not None and now - healthy_since >= stable:
            return Verification(outcome="healthy", seconds=round(elapsed, 1), detail=seen.detail)
        if elapsed >= timeout:
            detail = seen.detail
            if failed_reads:
                detail += f" ({failed_reads} look(s) at the cluster failed)"
            return Verification(outcome="not_recovered", seconds=round(elapsed, 1), detail=detail)
        await sleep(min(poll, timeout - elapsed))


def _target(state: AgentState) -> tuple[str, str]:
    """The Deployment the fix wrote to: from the applied record, or the incident."""
    for record in state.get("action_results", []):
        params = record.get("params") or {}
        if record.get("status") == "applied" and params.get("deployment_name"):
            return str(params["deployment_name"]), str(params["namespace"])
    return str(state.get("deployment_name", "")), str(state.get("namespace", ""))


async def verify(
    state: AgentState,
    settings: Settings,
    clients: Clients | None = None,
    *,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], Awaitable[Any]] | None = None,
) -> AgentState:
    """Watch the app after an applied fix; set ``verification``.

    Returns no update when nothing was applied: a dry run, a refusal and a
    failure change nothing that could be verified.  *clock* and *sleep*
    default to the module's ``_now`` and ``_pause``, looked up at call time,
    so a test of the whole application can simulate time.
    """
    if state.get("fix_outcome") != "applied":
        logger.info("verify: nothing was applied (%s)", state.get("fix_outcome"))
        return AgentState()
    deployment, namespace = _target(state)
    client = clients.kubernetes if clients is not None else get_kubernetes_client(settings)
    logger.info(
        "verify: watching %s/%s for up to %ds (stable %ds)",
        namespace,
        deployment,
        settings.verify_timeout_seconds,
        settings.verify_stable_seconds,
    )
    result = await watch(
        client,
        deployment,
        namespace,
        timeout=settings.verify_timeout_seconds,
        stable=settings.verify_stable_seconds,
        clock=clock or _now,
        sleep=sleep or _pause,
    )
    logger.info("verify: %s after %.1fs: %s", result.outcome, result.seconds, result.detail)
    return AgentState(verification=result.model_dump(mode="json"))
