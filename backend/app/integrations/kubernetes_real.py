"""Real Kubernetes client: reads a cluster through the official ``kubernetes`` package.

Used when ``KUBERNETES_MODE=real``.

Credentials
-----------
Tried in this order, once, when the client is built:

1. the in-cluster service account (Argus running as a pod);
2. the kubeconfig file, using ``KUBERNETES_CONTEXT`` when it is set and the
   file's current context otherwise.

If neither works the client raises ``KubernetesConfigError`` and the
application does not start.

Timeouts
--------
The official client is synchronous.  Every call runs on a worker thread, is
given ``KUBERNETES_TIMEOUT_SECONDS`` as its request timeout, and is awaited no
longer than that plus a small margin.  A call that takes longer raises
``KubernetesTimeoutError``; one the cluster rejects, or that cannot reach the
cluster, raises ``KubernetesApiError``.  Connection errors are not retried.

Writes
------
Each fix is one PATCH of the Deployment, with ``fieldManager=argus-agent`` and
``fieldValidation=Strict`` (an unknown field is an error, never silently
dropped).  The content type is always named: the installed client sends
``application/json-patch+json`` for any body unless told otherwise, so a
dictionary meant as a strategic merge patch would be rejected.

=====================  ==================================================  ===============
Action                 Patch                                               Content type
=====================  ==================================================  ===============
restart_deployment     pod template annotation ``restartedAt`` = now       strategic merge
rollback_deployment    ``replace /spec/template`` with the template of     JSON patch
                       the ReplicaSet of that revision, without its
                       ``pod-template-hash`` label
scale_deployment       ``spec.replicas``                                   strategic merge
set_memory_limit       ``resources.limits.memory`` of the named container  strategic merge
=====================  ==================================================  ===============

A write the cluster rejects raises ``KubernetesApiError`` with its status.  A
write that gets no answer (a timeout, a lost connection) raises
``WriteOutcomeUnknownError``: it may or may not have been applied.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from functools import cache
from typing import Any, TypeVar

import urllib3
from kubernetes import client as k8s
from kubernetes import config as k8s_config
from kubernetes.client.exceptions import ApiException
from kubernetes.config.config_exception import ConfigException

from app.config import Settings
from app.integrations.kubernetes import (
    FIELD_MANAGER,
    RESTARTED_AT_ANNOTATION,
    STARTING_REASONS,
    ContainerSpec,
    DeploymentInfo,
    KubernetesApiError,
    KubernetesClient,
    KubernetesConfigError,
    KubernetesTimeoutError,
    PodEvent,
    PodInfo,
    PreviousLogsUnavailableError,
    ReplicaSetInfo,
    RevisionNotFoundError,
    WriteOutcomeUnknownError,
    is_valid_object_name,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

REVISION_ANNOTATION = "deployment.kubernetes.io/revision"
POD_TEMPLATE_HASH_LABEL = "pod-template-hash"
"""The label a Deployment adds to each ReplicaSet's template; a rollback drops it."""

STRATEGIC_MERGE_PATCH = "application/strategic-merge-patch+json"
JSON_PATCH = "application/json-patch+json"

# Seconds added to the request timeout before the awaiting side gives up, so
# the HTTP client normally reports the timeout itself.
_AWAIT_MARGIN_SECONDS = 2.0

# Upper bound on what one list call returns.  A watched namespace is expected
# to be far smaller; the limit only stops a runaway response.
_LIST_LIMIT = 500

# ── Credentials ───────────────────────────────────────────────────────────────


def load_api_client(settings: Settings) -> Any:
    """Build an API client from the in-cluster account or the kubeconfig file."""
    configuration = k8s.Configuration()
    try:
        k8s_config.load_incluster_config(  # type: ignore[no-untyped-call]
            client_configuration=configuration
        )
        source = "in-cluster service account"
    except ConfigException:
        context = settings.kubernetes_context or None
        wanted = f"context '{context}'" if context else "the current context"
        try:
            k8s_config.load_kube_config(  # type: ignore[no-untyped-call]
                context=context, client_configuration=configuration
            )
        except Exception as exc:  # noqa: BLE001 - any failure here means "no credentials"
            raise KubernetesConfigError(
                "KUBERNETES_MODE=real, but no cluster credentials could be loaded: "
                "Argus is not running inside a cluster, and the kubeconfig file has no "
                f"usable {wanted} ({type(exc).__name__}: {exc}). "
                "Set KUBERNETES_CONTEXT to an existing context, or use KUBERNETES_MODE=fake."
            ) from exc
        source = f"kubeconfig, {wanted}"

    # Fail within the timeout instead of retrying a cluster that is not there.
    configuration.retries = 0
    logger.info("Kubernetes client: %s, API server %s", source, configuration.host)
    return k8s.ApiClient(configuration)


# ── Mapping from API objects ──────────────────────────────────────────────────


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _init_finished(status: Any) -> bool:
    terminated = status.state.terminated if status.state else None
    return terminated is not None and terminated.exit_code == 0


def _trouble(status: Any) -> tuple[int, int]:
    """Sort key: a container waiting with a problem first, then most restarts."""
    waiting = status.state.waiting if status.state else None
    waiting_badly = waiting is not None and (waiting.reason or "") not in STARTING_REASONS
    return (1 if waiting_badly else 0, _int(status.restart_count))


def _pick_container_status(pod_status: Any) -> Any | None:
    """The container status that best explains the state of the pod.

    An init container that has not finished blocks the pod, so it is
    considered together with the main containers.
    """
    unfinished_init = [
        s for s in (pod_status.init_container_statuses or []) if not _init_finished(s)
    ]
    candidates = unfinished_init + list(pod_status.container_statuses or [])
    return max(candidates, key=_trouble) if candidates else None


def _unschedulable(pod_status: Any) -> tuple[str | None, str | None]:
    """Reason and message when the scheduler could not place the pod."""
    for condition in pod_status.conditions or []:
        if condition.type == "PodScheduled" and condition.status == "False":
            return condition.reason, condition.message
    return None, None


def map_pod(pod: Any) -> PodInfo:
    """Convert a ``V1Pod`` into a ``PodInfo``."""
    meta, spec, status = pod.metadata, pod.spec, pod.status
    spec_containers = list(spec.containers or []) + list(spec.init_containers or [])
    spec_images = {c.name: c.image or "" for c in spec_containers}
    owner = next(
        (o for o in (meta.owner_references or []) if o.controller),
        next(iter(meta.owner_references or []), None),
    )

    chosen = _pick_container_status(status) if status is not None else None
    container = chosen.name if chosen is not None else next(iter(spec_images), "")
    state = "unknown"
    waiting_reason: str | None = None
    waiting_message: str | None = None
    terminated = None
    started_at: datetime | None = None

    if chosen is not None and chosen.state is not None:
        if chosen.state.running is not None:
            state = "running"
            started_at = chosen.state.running.started_at
        elif chosen.state.waiting is not None:
            state = "waiting"
            waiting_reason = chosen.state.waiting.reason
            waiting_message = chosen.state.waiting.message
        elif chosen.state.terminated is not None:
            state = "terminated"
            terminated = chosen.state.terminated
    if terminated is None and chosen is not None and chosen.last_state is not None:
        terminated = chosen.last_state.terminated
    if chosen is None and status is not None:
        waiting_reason, waiting_message = _unschedulable(status)

    return PodInfo(
        name=meta.name,
        namespace=meta.namespace or "",
        phase=(status.phase if status is not None else None) or "Unknown",
        restart_count=_int(chosen.restart_count) if chosen is not None else 0,
        image=spec_images.get(container) or (chosen.image if chosen is not None else "") or "",
        node=spec.node_name or "",
        labels=dict(meta.labels or {}),
        last_termination_reason=terminated.reason if terminated is not None else None,
        container=container,
        ready=bool(chosen.ready) if chosen is not None else False,
        state=state,
        waiting_reason=waiting_reason,
        waiting_message=waiting_message,
        last_exit_code=terminated.exit_code if terminated is not None else None,
        owner_kind=owner.kind if owner is not None else None,
        owner_name=owner.name if owner is not None else None,
        started_at=started_at if isinstance(started_at, datetime) else None,
        terminating=meta.deletion_timestamp is not None,
    )


def map_event(event: Any) -> PodEvent:
    """Convert a ``CoreV1Event`` into a ``PodEvent``.

    Older events carry first/last timestamps and a count; newer ones carry an
    event time and, when repeated, a series.
    """
    series = event.series
    created = event.metadata.creation_timestamp if event.metadata is not None else None
    last = (
        event.last_timestamp
        or (series.last_observed_time if series is not None else None)
        or event.event_time
        or event.first_timestamp
        or created
        or datetime.now(UTC)
    )
    first = event.first_timestamp or event.event_time or created or last
    count = event.count or (series.count if series is not None else None) or 1
    return PodEvent(
        reason=event.reason or "",
        message=event.message or "",
        count=_int(count, 1),
        first_time=first,
        last_time=last,
        type=event.type or "Normal",
    )


def _map_container(container: Any) -> ContainerSpec:
    resources = container.resources
    limits = (resources.limits or {}) if resources is not None else {}
    requests = (resources.requests or {}) if resources is not None else {}
    return ContainerSpec(
        name=container.name,
        image=container.image or "",
        memory_limit=limits.get("memory"),
        memory_request=requests.get("memory"),
        cpu_limit=limits.get("cpu"),
        cpu_request=requests.get("cpu"),
    )


def map_deployment(deployment: Any) -> DeploymentInfo:
    """Convert a ``V1Deployment`` into a ``DeploymentInfo``."""
    meta, spec, status = deployment.metadata, deployment.spec, deployment.status
    template_meta = spec.template.metadata
    template_annotations = (template_meta.annotations or {}) if template_meta is not None else {}
    return DeploymentInfo(
        name=meta.name,
        namespace=meta.namespace or "",
        revision=_int((meta.annotations or {}).get(REVISION_ANNOTATION)),
        replicas=_int(spec.replicas),
        ready_replicas=_int(status.ready_replicas) if status is not None else 0,
        updated_replicas=_int(status.updated_replicas) if status is not None else 0,
        containers=tuple(_map_container(c) for c in spec.template.spec.containers or []),
        labels=dict(meta.labels or {}),
        generation=_int(meta.generation),
        observed_generation=_int(status.observed_generation) if status is not None else 0,
        available_replicas=_int(status.available_replicas) if status is not None else 0,
        restarted_at=template_annotations.get(RESTARTED_AT_ANNOTATION),
    )


def map_replicaset(replicaset: Any) -> ReplicaSetInfo:
    """Convert a ``V1ReplicaSet`` into a ``ReplicaSetInfo``."""
    meta, spec, status = replicaset.metadata, replicaset.spec, replicaset.status
    owner = next((o for o in (meta.owner_references or []) if o.kind == "Deployment"), None)
    template_spec = spec.template.spec if spec.template is not None else None
    containers = (template_spec.containers or []) if template_spec is not None else []
    return ReplicaSetInfo(
        name=meta.name,
        namespace=meta.namespace or "",
        revision=_int((meta.annotations or {}).get(REVISION_ANNOTATION)),
        owner_deployment=owner.name if owner is not None else None,
        images=tuple(c.image or "" for c in containers),
        replicas=_int(spec.replicas),
        ready_replicas=_int(status.ready_replicas) if status is not None else 0,
    )


# ── Rollback: the template of an earlier revision ─────────────────────────────


@cache
def _serializer() -> Any:
    """The official client's serializer: model objects to the JSON the API takes.

    Only its ``sanitize_for_serialization`` is used; it opens no connection.
    """
    return k8s.ApiClient(k8s.Configuration())


def rollback_template(
    replicasets: Sequence[Any], deployment_name: str, revision: int
) -> dict[str, Any] | None:
    """The pod template of *revision* of the Deployment, ready to be patched in.

    The ``pod-template-hash`` label is dropped, as ``kubectl rollout undo``
    does: the Deployment controller sets it again.  None when no ReplicaSet of
    the Deployment carries that revision.
    """
    for replicaset in replicasets:
        info = map_replicaset(replicaset)
        if info.owner_deployment != deployment_name or info.revision != revision:
            continue
        template = replicaset.spec.template if replicaset.spec is not None else None
        if template is None:
            return None
        body: dict[str, Any] = _serializer().sanitize_for_serialization(template)
        metadata = dict(body.get("metadata") or {})
        labels = metadata.get("labels") or {}
        metadata["labels"] = {k: v for k, v in labels.items() if k != POD_TEMPLATE_HASH_LABEL}
        return {**body, "metadata": metadata}
    return None


# ── Error translation ─────────────────────────────────────────────────────────


def _api_detail(exc: ApiException) -> str:
    """The server's message for a rejected call, or its HTTP reason."""
    body = getattr(exc, "body", None)
    if body:
        try:
            message = json.loads(body).get("message")
        except (ValueError, AttributeError, TypeError):
            message = None
        if message:
            return str(message)
    return str(getattr(exc, "reason", None) or "unknown error")


def _is_timeout(exc: BaseException) -> bool:
    """True for a connect or read timeout, also when wrapped in MaxRetryError.

    urllib3 derives ``NewConnectionError`` ("connection refused") from its
    connect-timeout class; that one is an unreachable cluster, not a slow one.
    """
    for candidate in (exc, getattr(exc, "reason", None)):
        if isinstance(candidate, urllib3.exceptions.NewConnectionError):
            return False
        if isinstance(candidate, urllib3.exceptions.TimeoutError):
            return True
    return False


# ── Client ────────────────────────────────────────────────────────────────────


class RealKubernetesClient(KubernetesClient):
    """Reads pods, logs, events, Deployments and ReplicaSets; patches Deployments."""

    def __init__(
        self,
        settings: Settings,
        core_api: Any | None = None,
        apps_api: Any | None = None,
    ) -> None:
        """Connect to the cluster.

        *core_api* and *apps_api* replace the official API objects in tests;
        when both are given no credentials are loaded.
        """
        super().__init__(settings)
        self._timeout = float(settings.kubernetes_timeout_seconds)
        if core_api is None or apps_api is None:
            api_client = load_api_client(settings)
            core_api = core_api or k8s.CoreV1Api(api_client)
            apps_api = apps_api or k8s.AppsV1Api(api_client)
        self._core = core_api
        self._apps = apps_api

    async def _call(self, operation: str, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run one blocking API call on a worker thread, bounded by the timeout."""

        def run() -> T:
            return fn(*args, _request_timeout=self._timeout, **kwargs)

        try:
            return await asyncio.wait_for(
                asyncio.to_thread(run), timeout=self._timeout + _AWAIT_MARGIN_SECONDS
            )
        except TimeoutError as exc:
            raise KubernetesTimeoutError(operation, self._timeout) from exc
        except ApiException as exc:
            raise KubernetesApiError(operation, _api_detail(exc), status=exc.status) from exc
        except urllib3.exceptions.HTTPError as exc:
            if _is_timeout(exc):
                raise KubernetesTimeoutError(operation, self._timeout) from exc
            raise KubernetesApiError(
                operation, f"the cluster could not be reached ({type(exc).__name__})"
            ) from exc

    # ── Reads ─────────────────────────────────────────────────────────────────

    async def _list_pods(self, namespace: str) -> list[PodInfo]:
        result = await self._call(
            "list_pods", self._core.list_namespaced_pod, namespace, limit=_LIST_LIMIT
        )
        return [map_pod(pod) for pod in result.items or []]

    async def _read_log(
        self,
        operation: str,
        pod_name: str,
        namespace: str,
        tail_lines: int,
        container: str | None,
        previous: bool,
    ) -> str:
        if not is_valid_object_name(pod_name):
            raise KubernetesApiError(operation, f"'{pod_name}' is not a valid pod name")
        kwargs: dict[str, Any] = {"tail_lines": tail_lines, "previous": previous}
        if container:
            kwargs["container"] = container
        text = await self._call(
            operation, self._core.read_namespaced_pod_log, pod_name, namespace, **kwargs
        )
        return text if isinstance(text, str) else str(text or "")

    async def _get_pod_logs(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        return await self._read_log(
            "get_pod_logs", pod_name, namespace, tail_lines, container, previous=False
        )

    async def _get_pod_logs_previous(
        self, pod_name: str, namespace: str, tail_lines: int, container: str | None
    ) -> str:
        try:
            return await self._read_log(
                "get_pod_logs_previous", pod_name, namespace, tail_lines, container, previous=True
            )
        except KubernetesApiError as exc:
            raise PreviousLogsUnavailableError(pod_name, str(exc)) from exc

    async def _get_events(
        self, namespace: str, field_selector: str | None, pod_name: str | None
    ) -> list[PodEvent]:
        selectors = [field_selector] if field_selector else []
        if pod_name is not None:
            if not is_valid_object_name(pod_name):
                raise KubernetesApiError(
                    "get_events", f"'{pod_name}' is not a valid object name"
                )
            selectors.append(f"involvedObject.name={pod_name}")
        kwargs: dict[str, Any] = {"limit": _LIST_LIMIT}
        if selectors:
            kwargs["field_selector"] = ",".join(selectors)
        result = await self._call(
            "get_events", self._core.list_namespaced_event, namespace, **kwargs
        )
        return sorted((map_event(e) for e in result.items or []), key=lambda e: e.last_time)

    async def _get_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo | None:
        if not is_valid_object_name(deployment_name):
            return None
        try:
            deployment = await self._call(
                "get_deployment",
                self._apps.read_namespaced_deployment,
                deployment_name,
                namespace,
            )
        except KubernetesApiError as exc:
            if exc.status == 404:
                return None
            raise
        return map_deployment(deployment)

    async def _get_replicasets(self, namespace: str) -> list[ReplicaSetInfo]:
        result = await self._call(
            "get_replicasets",
            self._apps.list_namespaced_replica_set,
            namespace,
            limit=_LIST_LIMIT,
        )
        return [map_replicaset(rs) for rs in result.items or []]

    async def _list_deployments(self, namespace: str) -> list[DeploymentInfo]:
        result = await self._call(
            "list_deployments",
            self._apps.list_namespaced_deployment,
            namespace,
            limit=_LIST_LIMIT,
        )
        return [map_deployment(deployment) for deployment in result.items or []]

    # ── Writes ────────────────────────────────────────────────────────────────

    async def _patch(
        self,
        operation: str,
        deployment_name: str,
        namespace: str,
        body: dict[str, Any] | list[dict[str, Any]],
        content_type: str,
    ) -> DeploymentInfo:
        """Send one PATCH of the Deployment; return the Deployment the cluster answers."""
        logger.info(
            "PATCH deployment %s/%s (%s, %s)", namespace, deployment_name, operation, content_type
        )
        try:
            deployment = await self._call(
                operation,
                self._apps.patch_namespaced_deployment,
                deployment_name,
                namespace,
                body,
                field_manager=FIELD_MANAGER,
                field_validation="Strict",
                _content_type=content_type,
            )
        except KubernetesTimeoutError as exc:
            raise WriteOutcomeUnknownError(operation, exc) from exc
        except KubernetesApiError as exc:
            if exc.status is None:  # perhaps sent, and no answer came back
                raise WriteOutcomeUnknownError(operation, exc) from exc
            raise
        return map_deployment(deployment)

    async def _restart_deployment(self, deployment_name: str, namespace: str) -> DeploymentInfo:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = {"spec": {"template": {"metadata": {"annotations": {RESTARTED_AT_ANNOTATION: now}}}}}
        return await self._patch(
            "restart_deployment", deployment_name, namespace, body, STRATEGIC_MERGE_PATCH
        )

    async def _rollback_deployment(
        self, deployment_name: str, namespace: str, revision: int
    ) -> DeploymentInfo:
        result = await self._call(
            "rollback_deployment",
            self._apps.list_namespaced_replica_set,
            namespace,
            limit=_LIST_LIMIT,
        )
        template = rollback_template(result.items or [], deployment_name, revision)
        if template is None:
            raise RevisionNotFoundError(deployment_name, revision)
        body = [{"op": "replace", "path": "/spec/template", "value": template}]
        return await self._patch(
            "rollback_deployment", deployment_name, namespace, body, JSON_PATCH
        )

    async def _scale_deployment(
        self, deployment_name: str, namespace: str, replicas: int
    ) -> DeploymentInfo:
        body = {"spec": {"replicas": replicas}}
        return await self._patch(
            "scale_deployment", deployment_name, namespace, body, STRATEGIC_MERGE_PATCH
        )

    async def _set_memory_limit(
        self, deployment_name: str, namespace: str, container: str, memory_limit: str
    ) -> DeploymentInfo:
        # Containers are merged by name: only this container's memory limit changes.
        patched = {"name": container, "resources": {"limits": {"memory": memory_limit}}}
        body = {"spec": {"template": {"spec": {"containers": [patched]}}}}
        return await self._patch(
            "set_memory_limit", deployment_name, namespace, body, STRATEGIC_MERGE_PATCH
        )
