"""Kubernetes integration client.

In this phase every read method returns hardcoded fake data: the four demo
victims (healthy-ghost, memory-zombie, crash-wraith, cursed-release) as they
look when they are broken.  Write methods are present as
stubs that raise ``DryRunError`` when ``DRY_RUN=true`` — this is the
last-resort safety net.  Normal flow never reaches them because
``execute_action`` in the actions registry handles dry-run before calling
this client.  When ``DRY_RUN=false`` the write stubs raise
``NotImplementedError`` (real writes arrive in Phase 4) rather than
pretending a change was made.

Namespace guard:  every method checks the requested namespace against
``settings.WATCHED_NAMESPACES`` and raises ``NamespaceNotWatchedError``
before doing anything else.  This applies to both reads and writes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, NoReturn

from app.config import Settings

logger = logging.getLogger(__name__)


# ── Exceptions ────────────────────────────────────────────────────────────────


class NamespaceNotWatchedError(Exception):
    """Raised when an operation targets a namespace outside WATCHED_NAMESPACES."""

    def __init__(self, namespace: str, watched: list[str]) -> None:
        self.namespace = namespace
        self.watched = watched
        super().__init__(
            f"Namespace '{namespace}' is not in WATCHED_NAMESPACES {watched}. "
            "Refusing to act."
        )


class DryRunError(Exception):
    """Last-resort guard raised by write stubs when DRY_RUN=true.

    Normal flow must never reach this — ``execute_action`` handles dry-run
    before calling the Kubernetes client.  If this exception is raised in
    production it indicates a programming error (the registry check was
    bypassed).
    """

    def __init__(self, action: str) -> None:
        self.action = action
        super().__init__(
            f"DRY_RUN=true: Kubernetes write '{action}' was called directly. "
            "This is a programming error - execute_action should have "
            "intercepted this before reaching the client."
        )


# ── Data shapes returned by read methods ──────────────────────────────────────


@dataclass(frozen=True)
class PodInfo:
    name: str
    namespace: str
    phase: str                        # e.g. "Running", "CrashLoopBackOff"
    restart_count: int
    image: str
    node: str
    labels: dict[str, str] = field(default_factory=dict)
    last_termination_reason: str | None = None   # e.g. "OOMKilled", "Error"


@dataclass(frozen=True)
class PodEvent:
    reason: str                       # e.g. "BackOff", "OOMKilling"
    message: str
    count: int
    first_time: datetime
    last_time: datetime
    type: str                         # "Normal" | "Warning"


# ── Names ─────────────────────────────────────────────────────────────────────

# Kubernetes object names (RFC 1123 subdomain, at most 253 characters).
_OBJECT_NAME_RE = re.compile(r"[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?")


def is_valid_object_name(name: str) -> bool:
    """True when *name* could be the name of a Kubernetes object.

    Names reach Argus in alert labels, which anyone who can post an alert
    controls.  A name is checked with this before it is put into a field
    selector or a Prometheus query.
    """
    # fullmatch, not match with "$": "$" would accept a trailing newline.
    return _OBJECT_NAME_RE.fullmatch(name) is not None


# ── Deployment name resolution ────────────────────────────────────────────────

# Pods created by a Deployment are named <deployment>-<pod-template-hash>-<suffix>.
# Both generated parts use Kubernetes' "safe" alphabet (no vowels, no 0/1/3).
_SAFE = "bcdfghjklmnpqrstvwxz2456789"
_DEPLOYMENT_POD_RE = re.compile(rf"^(?P<deployment>.+)-[{_SAFE}]{{5,10}}-[{_SAFE}]{{5}}$")


def deployment_name_for(target: str, pods: Sequence[PodInfo] = ()) -> str:
    """Return the name of the Deployment that *target* refers to.

    *target* is whatever the alert named: a Deployment or Service name
    (Alertmanager ``deployment`` / ``service`` label) or a pod name.

    Resolution order:
      1. A pod in *pods* with exactly this name and an ``app`` label → that label.
      2. A name shaped like a Deployment-managed pod
         (``web-7d9f8b6c5d-x2k4q``) → the part before the generated suffixes.
      3. Anything else is returned unchanged; it is already a Deployment name.
    """
    for pod in pods:
        if pod.name == target and pod.labels.get("app"):
            return pod.labels["app"]
    match = _DEPLOYMENT_POD_RE.match(target)
    if match:
        return match.group("deployment")
    return target


# ── Fake cluster ──────────────────────────────────────────────────────────────
# The four demo victims (cluster/victims/), as they look when they are broken.
# The fake data mirrors the real apps so the whole flow, and the dashboard, can
# be developed and demonstrated without a cluster.

_T0 = datetime(2026, 10, 31, 0, 0, 0, tzinfo=UTC)
_T5 = datetime(2026, 10, 31, 0, 5, 0, tzinfo=UTC)
_FAKE_NODE = "argus-control-plane"


def _event(reason: str, message: str, count: int, type_: str) -> PodEvent:
    return PodEvent(
        reason=reason, message=message, count=count, first_time=_T0, last_time=_T5, type=type_
    )


@dataclass(frozen=True)
class _FakeVictim:
    """One demo app: its pod, its log tail and its events."""

    pod: PodInfo
    logs: str
    events: tuple[PodEvent, ...]

    @property
    def deployment(self) -> str:
        return self.pod.labels["app"]


def _victim(
    deployment: str,
    pod_suffix: str,
    *,
    phase: str,
    restarts: int,
    image: str,
    last_termination: str | None,
    logs: str,
    events: tuple[PodEvent, ...],
) -> _FakeVictim:
    pod = PodInfo(
        name=f"{deployment}-{pod_suffix}",
        namespace="crypt",
        phase=phase,
        restart_count=restarts,
        image=image,
        node=_FAKE_NODE,
        labels={"app": deployment, "argus.dev/victim": "true"},
        last_termination_reason=last_termination,
    )
    return _FakeVictim(pod=pod, logs=logs, events=events)


_FAKE_VICTIMS: tuple[_FakeVictim, ...] = (
    _victim(
        "healthy-ghost",
        "5d4f8c7b9-zx8kq",
        phase="Running",
        restarts=0,
        image="healthy-ghost:1.0",
        last_termination=None,
        logs=(
            "[2026-10-31 00:00:01] INFO  Starting healthy-ghost...\n"
            "[2026-10-31 00:00:02] INFO  Listening on :8080\n"
        ),
        events=(_event("Started", "Started container app", 1, "Normal"),),
    ),
    _victim(
        "memory-zombie",
        "6b474476c4-m7xqz",
        phase="CrashLoopBackOff",
        restarts=7,
        image="memory-zombie:1.0",
        last_termination="OOMKilled",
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
                "Back-off restarting failed container app in pod memory-zombie-6b474476c4-m7xqz",
                7,
                "Warning",
            ),
        ),
    ),
    _victim(
        "crash-wraith",
        "7d9f8b6c5d-x2k4q",
        phase="CrashLoopBackOff",
        restarts=42,
        image="crash-wraith:1.0",
        last_termination="Error",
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
    _victim(
        "cursed-release",
        "8c9d7f6b5-q4w2n",
        phase="ImagePullBackOff",
        restarts=0,
        image="cursed-release:2.0-cursed",
        last_termination=None,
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


def _find_victim(name: str) -> _FakeVictim | None:
    """Match a pod, Deployment or Service name to one of the fake victims."""
    deployment = deployment_name_for(name)
    for victim in _FAKE_VICTIMS:
        if name == victim.pod.name or deployment == victim.deployment:
            return victim
    return None


# ── Client ────────────────────────────────────────────────────────────────────


class KubernetesClient:
    """Async Kubernetes client.

    All read methods return fake data in this phase.
    All write methods raise DryRunError when DRY_RUN=true and
    NotImplementedError when DRY_RUN=false (real writes arrive in Phase 4).
    Every method enforces the namespace guard before doing anything else.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    # ── Namespace guard ───────────────────────────────────────────────────────

    def _check_namespace(self, namespace: str) -> None:
        """Raise NamespaceNotWatchedError if namespace is not watched."""
        if namespace not in self._settings.watched_namespaces:
            raise NamespaceNotWatchedError(
                namespace, self._settings.watched_namespaces
            )

    def _check_dry_run(self, action: str) -> None:
        """Raise DryRunError if DRY_RUN=true (last-resort backstop)."""
        if self._settings.dry_run:
            raise DryRunError(action)

    # ── Read methods ──────────────────────────────────────────────────────────

    async def list_pods(self, namespace: str) -> list[PodInfo]:
        """Return all pods in *namespace*.

        In this phase returns one pod per fake victim, reported in the
        namespace that was asked for.
        """
        self._check_namespace(namespace)
        logger.debug("list_pods namespace=%s (fake)", namespace)
        # Fresh copies each call so callers can never mutate the shared fake data.
        return [
            replace(victim.pod, namespace=namespace, labels=dict(victim.pod.labels))
            for victim in _FAKE_VICTIMS
        ]

    async def get_pod_logs(
        self,
        pod_name: str,
        namespace: str,
        tail_lines: int = 100,
    ) -> str:
        """Return recent log lines for *pod_name* in *namespace*.

        *pod_name* may also be a Deployment name.  In this phase returns the
        canned log of the matching fake victim, or a generic crash log.
        """
        self._check_namespace(namespace)
        logger.debug(
            "get_pod_logs pod=%s namespace=%s tail=%d (fake)",
            pod_name,
            namespace,
            tail_lines,
        )
        victim = _find_victim(pod_name)
        logs = _GENERIC_LOGS if victim is None else victim.logs
        return "\n".join(logs.splitlines()[-tail_lines:]) + ("\n" if logs else "")

    async def get_events(
        self,
        namespace: str,
        field_selector: str | None = None,
        pod_name: str | None = None,
    ) -> list[PodEvent]:
        """Return recent events in *namespace*.

        With *pod_name* (a pod or Deployment name) only that workload's events
        are returned; without it, the events of every workload.  In this phase
        returns the canned events of the fake victims.
        """
        self._check_namespace(namespace)
        logger.debug(
            "get_events namespace=%s selector=%s pod=%s (fake)",
            namespace,
            field_selector,
            pod_name,
        )
        if pod_name is None:
            return [event for victim in _FAKE_VICTIMS for event in victim.events]
        victim = _find_victim(pod_name)
        return list(_generic_events(pod_name) if victim is None else victim.events)

    # ── Write stubs ───────────────────────────────────────────────────────────
    # The signatures are final; the bodies are not.  Every write runs the same
    # three steps, in this order:
    #   1. namespace guard          → NamespaceNotWatchedError
    #   2. DRY_RUN=true backstop    → DryRunError (execute_action normally
    #                                 returns a dry-run result before this)
    #   3. DRY_RUN=false            → NotImplementedError, because no real
    #                                 Kubernetes write exists yet.  A stub must
    #                                 never report a success it did not perform.

    def _refuse_write(self, action: str, namespace: str) -> NoReturn:
        """Run the write guards, then refuse: no real write is implemented."""
        self._check_namespace(namespace)
        self._check_dry_run(action)
        logger.error(
            "%s requested in namespace=%s with DRY_RUN=false, but real writes "
            "are not implemented yet",
            action,
            namespace,
        )
        raise NotImplementedError(
            f"Kubernetes write '{action}' is not implemented: "
            "real writes arrive in Phase 4"
        )

    async def restart_deployment(
        self, deployment_name: str, namespace: str
    ) -> dict[str, Any]:
        self._refuse_write("restart_deployment", namespace)

    async def rollback_deployment(
        self, deployment_name: str, namespace: str, revision: int = 0
    ) -> dict[str, Any]:
        self._refuse_write("rollback_deployment", namespace)

    async def scale_deployment(
        self, deployment_name: str, namespace: str, replicas: int
    ) -> dict[str, Any]:
        self._refuse_write("scale_deployment", namespace)

    async def set_memory_limit(
        self,
        deployment_name: str,
        namespace: str,
        container: str,
        memory_limit: str,
    ) -> dict[str, Any]:
        self._refuse_write("set_memory_limit", namespace)
