"""Kubernetes integration client.

In this phase every read method returns hardcoded fake data for a
crash-looping pod named ``ghost-app-xyz``.  Write methods are present as
stubs that raise ``DryRunError`` when ``DRY_RUN=true`` — this is the
last-resort safety net.  Normal flow never reaches them because
``execute_action`` in the actions registry handles dry-run before calling
this client.

Namespace guard:  every method checks the requested namespace against
``settings.WATCHED_NAMESPACES`` and raises ``NamespaceNotWatchedError``
before doing anything else.  This applies to both reads and writes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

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
            "This is a programming error — execute_action should have "
            "intercepted this before reaching the client."
        )


# ── Data shapes returned by read methods ──────────────────────────────────────


@dataclass
class PodInfo:
    name: str
    namespace: str
    phase: str                        # e.g. "Running", "CrashLoopBackOff"
    restart_count: int
    image: str
    node: str
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class PodEvent:
    reason: str                       # e.g. "BackOff", "OOMKilling"
    message: str
    count: int
    first_time: datetime
    last_time: datetime
    type: str                         # "Normal" | "Warning"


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
        first_time=datetime(2026, 10, 31, 0, 0, 0, tzinfo=timezone.utc),
        last_time=datetime(2026, 10, 31, 0, 5, 0, tzinfo=timezone.utc),
        type="Warning",
    ),
    PodEvent(
        reason="Pulled",
        message="Successfully pulled image ghost-app:latest",
        count=1,
        first_time=datetime(2026, 10, 30, 23, 59, 0, tzinfo=timezone.utc),
        last_time=datetime(2026, 10, 30, 23, 59, 0, tzinfo=timezone.utc),
        type="Normal",
    ),
]


# ── Client ────────────────────────────────────────────────────────────────────


class KubernetesClient:
    """Async Kubernetes client.

    All read methods return fake data in this phase.
    All write methods raise DryRunError when DRY_RUN=true.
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

        In this phase returns a single fake crash-looping pod.
        """
        self._check_namespace(namespace)
        logger.debug("list_pods namespace=%s (fake)", namespace)
        return [_FAKE_POD]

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
        return _FAKE_EVENTS

    # ── Write stubs ───────────────────────────────────────────────────────────
    # These methods exist so the type-checker and tests can verify the
    # DryRunError backstop.  Normal flow never calls them when DRY_RUN=true
    # because execute_action returns early before reaching here.

    async def restart_deployment(
        self, deployment_name: str, namespace: str
    ) -> dict[str, Any]:
        self._check_namespace(namespace)
        self._check_dry_run("restart_deployment")
        logger.info("restart_deployment %s/%s", namespace, deployment_name)
        return {"status": "patched", "deployment": deployment_name}

    async def rollback_deployment(
        self, deployment_name: str, namespace: str, revision: int = 0
    ) -> dict[str, Any]:
        self._check_namespace(namespace)
        self._check_dry_run("rollback_deployment")
        logger.info(
            "rollback_deployment %s/%s revision=%d",
            namespace,
            deployment_name,
            revision,
        )
        return {"status": "rolled_back", "deployment": deployment_name}

    async def scale_deployment(
        self, deployment_name: str, namespace: str, replicas: int
    ) -> dict[str, Any]:
        self._check_namespace(namespace)
        self._check_dry_run("scale_deployment")
        logger.info(
            "scale_deployment %s/%s replicas=%d",
            namespace,
            deployment_name,
            replicas,
        )
        return {"status": "scaled", "deployment": deployment_name, "replicas": replicas}

    async def set_memory_limit(
        self,
        deployment_name: str,
        namespace: str,
        container: str,
        memory_limit: str,
    ) -> dict[str, Any]:
        self._check_namespace(namespace)
        self._check_dry_run("set_memory_limit")
        logger.info(
            "set_memory_limit %s/%s container=%s limit=%s",
            namespace,
            deployment_name,
            container,
            memory_limit,
        )
        return {
            "status": "patched",
            "deployment": deployment_name,
            "container": container,
            "memory_limit": memory_limit,
        }
