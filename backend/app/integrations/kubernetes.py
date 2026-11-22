"""Kubernetes integration client.

In this phase every read method returns hardcoded fake data for a
crash-looping pod named ``ghost-app-xyz``.  Write methods are present as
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


@dataclass(frozen=True)
class PodEvent:
    reason: str                       # e.g. "BackOff", "OOMKilling"
    message: str
    count: int
    first_time: datetime
    last_time: datetime
    type: str                         # "Normal" | "Warning"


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


# ── Fake data constants ───────────────────────────────────────────────────────

_FAKE_POD = PodInfo(
    name="ghost-app-xyz",
    namespace="default",
    phase="CrashLoopBackOff",
    restart_count=42,
    image="ghost-app:latest",
    node="argus-local-control-plane",
    labels={"app": "ghost-app", "version": "latest"},
)

_FAKE_LOGS = """\
[2026-10-31 00:00:01] INFO  Starting ghost-app...
[2026-10-31 00:00:01] ERROR Missing required environment variable: GHOST_SECRET
[2026-10-31 00:00:01] FATAL Unrecoverable startup error — exiting with code 1
"""

_FAKE_EVENTS = [
    PodEvent(
        reason="BackOff",
        message="Back-off restarting failed container ghost-app in pod ghost-app-xyz",
        count=42,
        first_time=datetime(2026, 10, 31, 0, 0, 0, tzinfo=UTC),
        last_time=datetime(2026, 10, 31, 0, 5, 0, tzinfo=UTC),
        type="Warning",
    ),
    PodEvent(
        reason="Pulled",
        message="Successfully pulled image ghost-app:latest",
        count=1,
        first_time=datetime(2026, 10, 30, 23, 59, 0, tzinfo=UTC),
        last_time=datetime(2026, 10, 30, 23, 59, 0, tzinfo=UTC),
        type="Normal",
    ),
]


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

        In this phase returns a single fake crash-looping pod, reported in
        the namespace that was asked for.
        """
        self._check_namespace(namespace)
        logger.debug("list_pods namespace=%s (fake)", namespace)
        # Fresh copy each call so callers can never mutate the shared fake data.
        return [replace(_FAKE_POD, namespace=namespace, labels=dict(_FAKE_POD.labels))]

    async def get_pod_logs(
        self,
        pod_name: str,
        namespace: str,
        tail_lines: int = 100,
    ) -> str:
        """Return recent log lines for *pod_name* in *namespace*.

        In this phase returns a canned log snippet.
        """
        self._check_namespace(namespace)
        logger.debug(
            "get_pod_logs pod=%s namespace=%s tail=%d (fake)",
            pod_name,
            namespace,
            tail_lines,
        )
        return _FAKE_LOGS

    async def get_events(
        self,
        namespace: str,
        field_selector: str | None = None,
    ) -> list[PodEvent]:
        """Return recent events in *namespace*.

        In this phase returns two canned events.
        """
        self._check_namespace(namespace)
        logger.debug(
            "get_events namespace=%s selector=%s (fake)", namespace, field_selector
        )
        return list(_FAKE_EVENTS)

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
