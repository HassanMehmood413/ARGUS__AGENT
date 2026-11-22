"""Kubernetes integration: the client interface and the data it returns.

``KubernetesClient`` is the one door to a cluster.  Two implementations exist,
chosen by ``KUBERNETES_MODE`` (see ``app.integrations.clients``):

- ``FakeKubernetesClient`` (``kubernetes_fake``) returns built-in data for the
  five demo victims, so tests and the offline demo never need a cluster.
- ``RealKubernetesClient`` (``kubernetes_real``) reads a cluster through the
  official ``kubernetes`` client.

Namespace guard
---------------
Every public method checks the requested namespace against
``settings.WATCHED_NAMESPACES`` and raises ``NamespaceNotWatchedError`` before
anything else happens.  The guard lives in this base class: the public read
methods are final and delegate to the ``_``-prefixed methods an implementation
provides, so no implementation can forget it.

Writes
------
The four write methods exist with their final signatures, but no real write is
implemented in either client yet.  They raise ``DryRunError`` when
``DRY_RUN=true`` — a last-resort safety net, because ``execute_action`` in the
actions registry returns a dry-run result before it ever reaches a client —
and ``NotImplementedError`` when ``DRY_RUN=false`` (real writes arrive in
Phase 4).  A stub never reports a success it did not perform.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NoReturn, final

from app.config import Settings

logger = logging.getLogger(__name__)

DEFAULT_TAIL_LINES = 200
"""How many log lines a read returns unless the caller asks for fewer."""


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


class KubernetesError(Exception):
    """Base class for a cluster read that did not succeed."""


class KubernetesConfigError(KubernetesError):
    """No usable cluster credentials were found (in-cluster or kubeconfig)."""


class KubernetesTimeoutError(KubernetesError):
    """A cluster call did not answer within KUBERNETES_TIMEOUT_SECONDS."""

    def __init__(self, operation: str, seconds: float) -> None:
        self.operation = operation
        self.seconds = seconds
        super().__init__(f"Kubernetes call '{operation}' timed out after {seconds:g} s.")


class KubernetesApiError(KubernetesError):
    """The cluster answered with an error, or could not be reached."""

    def __init__(self, operation: str, detail: str, status: int | None = None) -> None:
        self.operation = operation
        self.status = status
        code = f" (HTTP {status})" if status is not None else ""
        super().__init__(f"Kubernetes call '{operation}' failed{code}: {detail}")


class PreviousLogsUnavailableError(KubernetesError):
    """The log of a container's previous run cannot be read.

    Normal for a container that never restarted.  It also happens on kind for
    containers that did: the runtime sometimes drops the old log.
    """

    def __init__(self, pod_name: str, detail: str = "") -> None:
        self.pod_name = pod_name
        suffix = f": {detail}" if detail else ""
        super().__init__(f"No previous container log for pod '{pod_name}'{suffix}")


# ── Data shapes returned by read methods ──────────────────────────────────────

# Waiting reasons that only mean "still starting", not "something is wrong".
STARTING_REASONS = frozenset({"ContainerCreating", "PodInitializing"})


@dataclass(frozen=True)
class PodInfo:
    """One pod, described through the container that best explains its state."""

    name: str
    namespace: str
    phase: str
    """The pod phase as Kubernetes reports it: Pending, Running, Succeeded,
    Failed or Unknown.  A crash-looping pod is ``Running``; the failure is in
    the container fields below."""

    restart_count: int
    image: str
    node: str
    labels: dict[str, str] = field(default_factory=dict)
    last_termination_reason: str | None = None   # e.g. "OOMKilled", "Error"

    container: str = ""
    """Name of the container the container fields describe."""

    ready: bool = False
    state: str = "unknown"
    """Current container state: "running", "waiting", "terminated" or "unknown"."""

    waiting_reason: str | None = None            # e.g. "CrashLoopBackOff", "ImagePullBackOff"
    waiting_message: str | None = None
    last_exit_code: int | None = None

    owner_kind: str | None = None                # e.g. "ReplicaSet"
    owner_name: str | None = None

    @property
    def status(self) -> str:
        """The pod in one word, as ``kubectl get pods`` shows it in STATUS."""
        if self.waiting_reason:
            return self.waiting_reason
        if self.state == "terminated" and self.last_termination_reason:
            return self.last_termination_reason
        return self.phase

    @property
    def troubled(self) -> bool:
        """True when the pod shows a sign of failure."""
        waiting_badly = (
            self.waiting_reason is not None and self.waiting_reason not in STARTING_REASONS
        )
        return waiting_badly or self.restart_count > 0 or self.phase in {"Failed", "Unknown"}


@dataclass(frozen=True)
class PodEvent:
    reason: str                       # e.g. "BackOff", "Failed"
    message: str
    count: int
    first_time: datetime
    last_time: datetime
    type: str                         # "Normal" | "Warning"


@dataclass(frozen=True)
class ContainerSpec:
    """One container of a Deployment's pod template."""

    name: str
    image: str
    memory_limit: str | None = None   # Kubernetes quantity, e.g. "64Mi"
    memory_request: str | None = None
    cpu_limit: str | None = None
    cpu_request: str | None = None


@dataclass(frozen=True)
class DeploymentInfo:
    name: str
    namespace: str
    revision: int
    """Current revision (``deployment.kubernetes.io/revision``); 0 if unknown."""

    replicas: int
    ready_replicas: int
    updated_replicas: int
    containers: tuple[ContainerSpec, ...] = ()
    labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ReplicaSetInfo:
    """One ReplicaSet.  A Deployment keeps one per revision."""

    name: str
    namespace: str
    revision: int
    owner_deployment: str | None
    images: tuple[str, ...] = ()
    replicas: int = 0
    ready_replicas: int = 0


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


# ── Quantities ────────────────────────────────────────────────────────────────

_MEMORY_UNITS: dict[str, int] = {
    "": 1,
    "k": 1000,
    "M": 1000**2,
    "G": 1000**3,
    "T": 1000**4,
    "Ki": 1024,
    "Mi": 1024**2,
    "Gi": 1024**3,
    "Ti": 1024**4,
}
_QUANTITY_RE = re.compile(r"(?P<number>\d+(?:\.\d+)?)(?P<unit>[A-Za-z]*)")


def parse_memory_quantity(quantity: str | None) -> int | None:
    """Bytes of a Kubernetes memory quantity such as ``64Mi`` or ``1G``.

    Returns None for a missing value and for forms this parser does not read
    (exponents, milli-units); the caller then treats the amount as unknown.
    """
    if not quantity:
        return None
    match = _QUANTITY_RE.fullmatch(quantity.strip())
    if match is None or match.group("unit") not in _MEMORY_UNITS:
        return None
    return int(float(match.group("number")) * _MEMORY_UNITS[match.group("unit")])


def format_memory_quantity(amount: int) -> str:
    """Bytes as the largest binary unit that holds them exactly: ``128Mi``, ``1Gi``.

    Never rounds: an amount that is not a whole number of Ki is written in
    bytes.  A limit computed from a bound can therefore never exceed it.
    """
    for unit, size in (("Ti", 1024**4), ("Gi", 1024**3), ("Mi", 1024**2), ("Ki", 1024)):
        if amount > 0 and amount % size == 0:
            return f"{amount // size}{unit}"
    return str(amount)


def parse_cpu_quantity(quantity: str | None) -> float | None:
    """Millicores of a Kubernetes CPU quantity such as ``500m``, ``1`` or ``0.5``.

    Returns None for a missing value and for forms this parser does not read.
    """
    if not quantity:
        return None
    match = _QUANTITY_RE.fullmatch(quantity.strip())
    if match is None:
        return None
    number, unit = float(match.group("number")), match.group("unit")
    if unit == "m":
        return number
    if unit == "":
        return number * 1000
    return None


# ── Deployment name resolution ────────────────────────────────────────────────

# Pods created by a Deployment are named <deployment>-<pod-template-hash>-<suffix>.
# Both generated parts use Kubernetes' "safe" alphabet (no vowels, no 0/1/3).
_SAFE = "bcdfghjklmnpqrstvwxz2456789"
_DEPLOYMENT_POD_RE = re.compile(rf"(?P<deployment>.+)-[{_SAFE}]{{5,10}}-[{_SAFE}]{{5}}")


def deployment_name_for(target: str, pods: Sequence[PodInfo] = ()) -> str:
    """Return the name of the Deployment that *target* refers to, from names alone.

    *target* is whatever the alert named: a Deployment or Service name
    (Alertmanager ``deployment`` / ``service`` label) or a pod name.

    Resolution order:
      1. A pod in *pods* with exactly this name and an ``app`` label → that label.
      2. A name shaped like a Deployment-managed pod
         (``web-7d9f8b6c5d-x2k4q``) → the part before the generated suffixes.
      3. Anything else is returned unchanged; it is already a Deployment name.

    This needs no cluster call, so the webhook uses it to recognise two alerts
    about the same Deployment.  ``resolve_deployment`` is the precise version.
    """
    for pod in pods:
        if pod.name == target and pod.labels.get("app"):
            return pod.labels["app"]
    match = _DEPLOYMENT_POD_RE.fullmatch(target)
    if match:
        return match.group("deployment")
    return target


def resolve_deployment(
    target: str,
    pods: Sequence[PodInfo],
    replicasets: Sequence[ReplicaSetInfo] = (),
) -> str:
    """Return the Deployment that owns *target*, following owner references.

    A pod is owned by a ReplicaSet, which is owned by a Deployment.  When the
    target is a listed pod and that chain can be followed, its end is the
    answer.  Otherwise (the target is already a Deployment or Service name, a
    bare pod, or the ReplicaSets could not be read) the name-based
    ``deployment_name_for`` decides.
    """
    pod = next((p for p in pods if p.name == target), None)
    if pod is not None and pod.owner_kind == "ReplicaSet" and pod.owner_name:
        for replicaset in replicasets:
            if replicaset.name == pod.owner_name and replicaset.owner_deployment:
                return replicaset.owner_deployment
    return deployment_name_for(target, pods)


def pods_of_deployment(
    deployment_name: str,
    pods: Sequence[PodInfo],
    replicasets: Sequence[ReplicaSetInfo] = (),
) -> list[PodInfo]:
    """Return the pods that belong to *deployment_name*.

    A pod belongs when its ReplicaSet is owned by the Deployment.  Pods whose
    ownership cannot be established that way are matched by their ``app`` label.
    """
    owned_sets = {rs.name for rs in replicasets if rs.owner_deployment == deployment_name}
    known_sets = {rs.name for rs in replicasets}
    members: list[PodInfo] = []
    for pod in pods:
        if pod.owner_kind == "ReplicaSet" and pod.owner_name in known_sets:
            if pod.owner_name in owned_sets:
                members.append(pod)
        elif pod.labels.get("app") == deployment_name:
            members.append(pod)
    return members


# ── Client interface ──────────────────────────────────────────────────────────


class KubernetesClient(ABC):
    """Async access to one cluster.

    Read methods are final: each checks the namespace guard and then calls the
    implementation's ``_``-prefixed method.  A read that fails raises a
    ``KubernetesError`` subclass.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    # ── Guards ────────────────────────────────────────────────────────────────

    def _check_namespace(self, namespace: str) -> None:
        """Raise NamespaceNotWatchedError if namespace is not watched."""
        if namespace not in self._settings.watched_namespaces:
            raise NamespaceNotWatchedError(namespace, self._settings.watched_namespaces)

    def _check_dry_run(self, action: str) -> None:
        """Raise DryRunError if DRY_RUN=true (last-resort backstop)."""
        if self._settings.dry_run:
            raise DryRunError(action)

    # ── Reads ─────────────────────────────────────────────────────────────────

    @final
    async def list_pods(self, namespace: str) -> list[PodInfo]:
        """Return all pods in *namespace*."""
        self._check_namespace(namespace)
        return await self._list_pods(namespace)

    @final
    async def get_pod_logs(
        self,
        pod_name: str,
        namespace: str,
        tail_lines: int = DEFAULT_TAIL_LINES,
        container: str | None = None,
    ) -> str:
        """Return the last *tail_lines* log lines of the pod's current container run."""
        self._check_namespace(namespace)
        return await self._get_pod_logs(pod_name, namespace, tail_lines, container)

    @final
    async def get_pod_logs_previous(
        self,
        pod_name: str,
        namespace: str,
        tail_lines: int = DEFAULT_TAIL_LINES,
        container: str | None = None,
    ) -> str:
        """Return the log of the container's previous run (the one that crashed).

        Raises ``PreviousLogsUnavailableError`` when there is none to read.
        """
        self._check_namespace(namespace)
        return await self._get_pod_logs_previous(pod_name, namespace, tail_lines, container)

    @final
    async def get_events(
        self,
        namespace: str,
        field_selector: str | None = None,
        pod_name: str | None = None,
    ) -> list[PodEvent]:
        """Return events in *namespace*, oldest first.

        With *pod_name* only the events about that object are returned.
        """
        self._check_namespace(namespace)
        return await self._get_events(namespace, field_selector, pod_name)

    @final
    async def get_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo | None:
        """Return the Deployment, or None when no Deployment has that name."""
        self._check_namespace(namespace)
        return await self._get_deployment(deployment_name, namespace)

    @final
    async def get_replicasets(
        self, namespace: str, deployment_name: str | None = None
    ) -> list[ReplicaSetInfo]:
        """Return the ReplicaSets in *namespace*, newest revision first.

        With *deployment_name* only the ReplicaSets that Deployment owns: its
        revision history.
        """
        self._check_namespace(namespace)
        replicasets = await self._get_replicasets(namespace)
        if deployment_name is not None:
            replicasets = [rs for rs in replicasets if rs.owner_deployment == deployment_name]
        return sorted(replicasets, key=lambda rs: (rs.revision, rs.name), reverse=True)

    # ── What an implementation provides ───────────────────────────────────────

    @abstractmethod
    async def _list_pods(self, namespace: str) -> list[PodInfo]: ...

    @abstractmethod
    async def _get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str: ...

    @abstractmethod
    async def _get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str: ...

    @abstractmethod
    async def _get_events(
        self, namespace: str, field_selector: str | None, pod_name: str | None
    ) -> list[PodEvent]: ...

    @abstractmethod
    async def _get_deployment(
        self, deployment_name: str, namespace: str
    ) -> DeploymentInfo | None: ...

    @abstractmethod
    async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]: ...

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
