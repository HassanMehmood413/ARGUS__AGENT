"""A recorded cluster for tests of the real Kubernetes client.

The objects below are built with the official client's own model classes and
copy what the kind cluster reported for the five demo victims on 2026-11-22
(names, container states, events).  ``FakeCoreApi`` and ``FakeAppsApi`` stand
in for ``CoreV1Api`` and ``AppsV1Api``: they answer from this data and record
every call, so no test opens a network connection.

``FakeAppsApi`` also takes a PATCH of a Deployment the way the API server
does: a strategic merge patch (lists of named items merged by name), a JSON
patch, or a merge patch, chosen by the content type, and with the content type
the official client sends when none is given.  A patch that changes the spec
raises the generation; the status is left as it was.  ``RecordedCluster``
puts both together and can make a Deployment recover after a patch, the way
a fixed app does: rolled out, its new pods running and ready.
"""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from kubernetes import client as k8s
from kubernetes.client.exceptions import ApiException

NAMESPACE = "crypt"
NODE = "argus-control-plane"
REVISION = "deployment.kubernetes.io/revision"
_T0 = datetime(2026, 11, 22, 9, 30, 0, tzinfo=UTC)

ZOMBIE_POD = "memory-zombie-7df6797bc5-7nhn8"
WRAITH_POD = "crash-wraith-84f7b6d68-qh8rw"
CURSED_BROKEN_POD = "cursed-release-65cc7879c5-wkkmj"
CURSED_HEALTHY_POD = "cursed-release-78f65f8f47-2jmfm"
GHOST_POD = "healthy-ghost-775fb9784d-kmw46"
SPECTER_POD = "frozen-specter-5bd869cd7b-dqkpq"

IMAGE_PULL_MESSAGE = (
    'Back-off pulling image "busybox:2.0-cursed": ErrImagePull: rpc error: code = NotFound '
    'desc = failed to pull and unpack image "docker.io/library/busybox:2.0-cursed": '
    "docker.io/library/busybox:2.0-cursed: not found"
)

READINESS_PROBE_MESSAGE = (
    'Readiness probe failed: Get "http://10.244.0.28:8080/": context deadline exceeded '
    "(Client.Timeout exceeded while awaiting headers)"
)


# ── Object builders ───────────────────────────────────────────────────────────


def api_error(status: int, message: str, reason: str = "") -> ApiException:
    """An ``ApiException`` shaped like the ones the API server sends."""
    exc = ApiException(status=status, reason=reason or message)
    exc.body = json.dumps({"kind": "Status", "message": message, "code": status})
    return exc


def owner(kind: str, name: str) -> k8s.V1OwnerReference:
    return k8s.V1OwnerReference(
        api_version="apps/v1", kind=kind, name=name, uid=f"uid-{name}", controller=True
    )


def container(
    name: str = "app",
    image: str = "busybox:1.36",
    memory_limit: str | None = "32Mi",
    memory_request: str | None = "16Mi",
) -> k8s.V1Container:
    limits = {"memory": memory_limit} if memory_limit else None
    requests = {"cpu": "10m", **({"memory": memory_request} if memory_request else {})}
    return k8s.V1Container(
        name=name,
        image=image,
        resources=k8s.V1ResourceRequirements(limits=limits, requests=requests),
    )


def waiting(reason: str, message: str | None = None) -> k8s.V1ContainerState:
    return k8s.V1ContainerState(waiting=k8s.V1ContainerStateWaiting(reason=reason, message=message))


def running() -> k8s.V1ContainerState:
    return k8s.V1ContainerState(running=k8s.V1ContainerStateRunning(started_at=_T0))


def terminated(reason: str, exit_code: int) -> k8s.V1ContainerState:
    return k8s.V1ContainerState(
        terminated=k8s.V1ContainerStateTerminated(reason=reason, exit_code=exit_code)
    )


def container_status(
    state: k8s.V1ContainerState,
    *,
    name: str = "app",
    image: str = "docker.io/library/busybox:1.36",
    restarts: int = 0,
    ready: bool = False,
    last_state: k8s.V1ContainerState | None = None,
) -> k8s.V1ContainerStatus:
    return k8s.V1ContainerStatus(
        name=name,
        image=image,
        image_id="",
        ready=ready,
        restart_count=restarts,
        state=state,
        last_state=last_state or k8s.V1ContainerState(),
    )


def pod(
    name: str,
    app: str,
    *,
    phase: str = "Running",
    statuses: list[k8s.V1ContainerStatus] | None = None,
    init_statuses: list[k8s.V1ContainerStatus] | None = None,
    containers: list[k8s.V1Container] | None = None,
    conditions: list[k8s.V1PodCondition] | None = None,
    owner_name: str | None = None,
    namespace: str = NAMESPACE,
    node: str | None = NODE,
) -> k8s.V1Pod:
    replica_set = owner_name if owner_name is not None else name.rsplit("-", 1)[0]
    return k8s.V1Pod(
        metadata=k8s.V1ObjectMeta(
            name=name,
            namespace=namespace,
            labels={"app": app, "argus.dev/victim": "true"},
            owner_references=[owner("ReplicaSet", replica_set)] if replica_set else None,
        ),
        spec=k8s.V1PodSpec(containers=containers or [container()], node_name=node),
        status=k8s.V1PodStatus(
            phase=phase,
            container_statuses=statuses,
            init_container_statuses=init_statuses,
            conditions=conditions,
        ),
    )


def event(
    involved: str,
    reason: str,
    message: str,
    *,
    count: int | None = 1,
    type_: str = "Normal",
    minutes: int = 0,
    namespace: str = NAMESPACE,
) -> k8s.CoreV1Event:
    when = _T0 + timedelta(minutes=minutes)
    return k8s.CoreV1Event(
        metadata=k8s.V1ObjectMeta(name=f"{involved}.{reason}.{minutes}", namespace=namespace),
        involved_object=k8s.V1ObjectReference(name=involved, namespace=namespace),
        reason=reason,
        message=message,
        count=count,
        type=type_,
        first_timestamp=_T0,
        last_timestamp=when,
    )


def deployment(
    name: str,
    *,
    revision: int = 1,
    replicas: int = 1,
    ready: int | None = 0,
    updated: int | None = 1,
    containers: list[k8s.V1Container] | None = None,
    namespace: str = NAMESPACE,
    generation: int = 1,
) -> k8s.V1Deployment:
    return k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(
            name=name,
            namespace=namespace,
            labels={"app": name, "argus.dev/victim": "true"},
            annotations={REVISION: str(revision)},
            generation=generation,
        ),
        spec=k8s.V1DeploymentSpec(
            replicas=replicas,
            selector=k8s.V1LabelSelector(match_labels={"app": name}),
            template=k8s.V1PodTemplateSpec(
                metadata=k8s.V1ObjectMeta(labels={"app": name}),
                spec=k8s.V1PodSpec(containers=containers or [container()]),
            ),
        ),
        status=k8s.V1DeploymentStatus(
            ready_replicas=ready,
            updated_replicas=updated,
            available_replicas=ready,
            observed_generation=generation,
        ),
    )


def replica_set(
    name: str,
    deployment_name: str | None,
    *,
    revision: int = 1,
    image: str = "busybox:1.36",
    replicas: int = 1,
    ready: int | None = 0,
    namespace: str = NAMESPACE,
) -> k8s.V1ReplicaSet:
    return k8s.V1ReplicaSet(
        metadata=k8s.V1ObjectMeta(
            name=name,
            namespace=namespace,
            annotations={REVISION: str(revision)},
            owner_references=[owner("Deployment", deployment_name)] if deployment_name else None,
        ),
        spec=k8s.V1ReplicaSetSpec(
            replicas=replicas,
            selector=k8s.V1LabelSelector(match_labels={"app": deployment_name or name}),
            template=k8s.V1PodTemplateSpec(
                metadata=k8s.V1ObjectMeta(
                    labels={
                        "app": deployment_name or name,
                        "pod-template-hash": name.rsplit("-", 1)[-1],
                    }
                ),
                spec=k8s.V1PodSpec(containers=[container(image=image)]),
            ),
        ),
        status=k8s.V1ReplicaSetStatus(replicas=replicas, ready_replicas=ready),
    )


# ── The recorded cluster ──────────────────────────────────────────────────────


def _back_off(pod_name: str) -> str:
    return f"back-off 5m0s restarting failed container=app pod={pod_name}_crypt(uid)"


def victim_pods() -> list[k8s.V1Pod]:
    """The six pods of namespace ``crypt``, four minutes after ``make victims-up``."""
    return [
        # Stopped, not dead: running, never restarted, and not ready.
        pod(
            SPECTER_POD,
            "frozen-specter",
            statuses=[container_status(running(), ready=False)],
        ),
        pod(
            WRAITH_POD,
            "crash-wraith",
            statuses=[
                container_status(
                    waiting("CrashLoopBackOff", _back_off(WRAITH_POD)),
                    restarts=13,
                    last_state=terminated("Error", 1),
                )
            ],
        ),
        pod(
            CURSED_BROKEN_POD,
            "cursed-release",
            phase="Pending",
            containers=[container(image="busybox:2.0-cursed")],
            statuses=[
                container_status(
                    waiting("ImagePullBackOff", IMAGE_PULL_MESSAGE), image="busybox:2.0-cursed"
                )
            ],
        ),
        pod(
            CURSED_HEALTHY_POD,
            "cursed-release",
            statuses=[container_status(running(), ready=True)],
        ),
        pod(GHOST_POD, "healthy-ghost", statuses=[container_status(running(), ready=True)]),
        pod(
            ZOMBIE_POD,
            "memory-zombie",
            containers=[
                container(image="python:3.11-alpine", memory_limit="64Mi", memory_request="32Mi")
            ],
            statuses=[
                container_status(
                    waiting("CrashLoopBackOff", _back_off(ZOMBIE_POD)),
                    image="docker.io/library/python:3.11-alpine",
                    restarts=13,
                    last_state=terminated("OOMKilled", 137),
                )
            ],
        ),
    ]


def victim_events() -> list[k8s.CoreV1Event]:
    return [
        event(
            "cursed-release",
            "ScalingReplicaSet",
            "Scaled up replica set cursed-release-65cc7879c5 from 0 to 1",
        ),
        event(CURSED_BROKEN_POD, "Pulling", 'Pulling image "busybox:2.0-cursed"', count=5),
        event(
            CURSED_BROKEN_POD,
            "Failed",
            'Failed to pull image "busybox:2.0-cursed": rpc error: code = NotFound',
            count=5,
            type_="Warning",
            minutes=1,
        ),
        event(
            CURSED_BROKEN_POD, "Failed", "Error: ErrImagePull", count=5, type_="Warning", minutes=2
        ),
        event(
            CURSED_BROKEN_POD,
            "BackOff",
            'Back-off pulling image "busybox:2.0-cursed"',
            count=196,
            minutes=40,
        ),
        event(
            CURSED_BROKEN_POD,
            "Failed",
            "Error: ImagePullBackOff",
            count=196,
            type_="Warning",
            minutes=41,
        ),
        event(ZOMBIE_POD, "Started", "Container started", count=9, minutes=30),
        event(
            ZOMBIE_POD,
            "BackOff",
            f"Back-off restarting failed container app in pod {ZOMBIE_POD}_crypt(uid)",
            count=43,
            type_="Warning",
            minutes=42,
        ),
        event(WRAITH_POD, "Started", "Container started", count=9, minutes=30),
        event(
            WRAITH_POD,
            "BackOff",
            f"Back-off restarting failed container app in pod {WRAITH_POD}_crypt(uid)",
            count=42,
            type_="Warning",
            minutes=43,
        ),
        event(GHOST_POD, "Started", "Container started"),
        event(SPECTER_POD, "Started", "Container started"),
        event(
            SPECTER_POD,
            "Unhealthy",
            READINESS_PROBE_MESSAGE,
            count=31,
            type_="Warning",
            minutes=7,
        ),
    ]


def victim_deployments() -> list[k8s.V1Deployment]:
    return [
        deployment("crash-wraith"),
        deployment(
            "cursed-release",
            revision=2,
            ready=1,
            containers=[container(image="busybox:2.0-cursed")],
        ),
        deployment("frozen-specter"),
        deployment("healthy-ghost", ready=1),
        deployment(
            "memory-zombie",
            containers=[
                container(image="python:3.11-alpine", memory_limit="64Mi", memory_request="32Mi")
            ],
        ),
    ]


def victim_replica_sets() -> list[k8s.V1ReplicaSet]:
    return [
        replica_set("crash-wraith-84f7b6d68", "crash-wraith"),
        replica_set(
            "cursed-release-65cc7879c5", "cursed-release", revision=2, image="busybox:2.0-cursed"
        ),
        replica_set("cursed-release-78f65f8f47", "cursed-release", revision=1, ready=1),
        replica_set("frozen-specter-5bd869cd7b", "frozen-specter"),
        replica_set("healthy-ghost-775fb9784d", "healthy-ghost", ready=1),
        replica_set("memory-zombie-7df6797bc5", "memory-zombie", image="python:3.11-alpine"),
    ]


VICTIM_LOGS: dict[str, str] = {
    WRAITH_POD: (
        "Starting crash-wraith...\n"
        "ERROR Lost connection to the spirit realm\n"
        "FATAL Unrecoverable startup error - exiting with code 1\n"
    ),
    ZOMBIE_POD: "Starting memory-zombie...\nLoading catalogue into memory (96 MiB)\n",
    CURSED_HEALTHY_POD: "Starting cursed-release 1.0...\nListening on :8080\n",
    GHOST_POD: "Starting healthy-ghost...\nListening on :8080\n",
    SPECTER_POD: (
        "Starting frozen-specter...\nListening on :8080\nAnswering for 240s\n"
        "(the specter stops answering)\n"
    ),
}


# ── Stand-ins for the official API objects ────────────────────────────────────


class FakeCoreApi:
    """Answers like ``CoreV1Api`` from in-memory objects and records each call.

    ``logs`` maps a pod name to its current log; ``previous_logs`` does the
    same for the previous container run.  A value that is an exception is
    raised.  A pod without an entry answers the way the API server does.
    Set ``delay`` to make every call slow, or ``failure`` to make every call
    raise.
    """

    def __init__(
        self,
        pods: list[k8s.V1Pod] | None = None,
        events: list[k8s.CoreV1Event] | None = None,
        logs: dict[str, Any] | None = None,
        previous_logs: dict[str, Any] | None = None,
    ) -> None:
        self.pods = victim_pods() if pods is None else pods
        self.events = victim_events() if events is None else events
        self.logs: dict[str, Any] = dict(VICTIM_LOGS) if logs is None else logs
        self.previous_logs: dict[str, Any] = previous_logs or {}
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.delay = 0.0
        self.failure: BaseException | None = None
        self.failing_calls: dict[str, BaseException] = {}

    def _record(self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        self.calls.append((name, args, kwargs))
        if self.delay:
            time.sleep(self.delay)
        if self.failure is not None:
            raise self.failure
        if name in self.failing_calls:
            raise self.failing_calls[name]

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, _, kwargs in self.calls if call == name]

    def list_namespaced_pod(self, namespace: str, **kwargs: Any) -> Any:
        self._record("list_namespaced_pod", (namespace,), kwargs)
        return SimpleNamespace(items=[p for p in self.pods if p.metadata.namespace == namespace])

    def read_namespaced_pod_log(self, name: str, namespace: str, **kwargs: Any) -> str:
        self._record("read_namespaced_pod_log", (name, namespace), kwargs)
        source = self.previous_logs if kwargs.get("previous") else self.logs
        if name not in source:
            if kwargs.get("previous"):
                raise api_error(
                    400, f'previous terminated container "app" in pod "{name}" not found'
                )
            raise api_error(
                400,
                f'container "app" in pod "{name}" is waiting to start: '
                "trying and failing to pull image",
            )
        value = source[name]
        if isinstance(value, BaseException):
            raise value
        lines = str(value).splitlines()[-int(kwargs.get("tail_lines", 10**6)) :]
        return "\n".join(lines) + ("\n" if lines else "")

    def list_namespaced_event(self, namespace: str, **kwargs: Any) -> Any:
        self._record("list_namespaced_event", (namespace,), kwargs)
        selector = str(kwargs.get("field_selector") or "")
        wanted = dict(part.split("=", 1) for part in selector.split(",") if "=" in part)
        name = wanted.get("involvedObject.name")
        return SimpleNamespace(
            items=[
                e
                for e in self.events
                if e.metadata.namespace == namespace
                and (name is None or e.involved_object.name == name)
            ]
        )


_SERIALIZER = k8s.ApiClient(k8s.Configuration())

STRATEGIC_MERGE_PATCH = "application/strategic-merge-patch+json"
JSON_PATCH = "application/json-patch+json"
MERGE_PATCH = "application/merge-patch+json"
CLIENT_DEFAULT_PATCH = JSON_PATCH
"""What the official client (37.0.3) sends for a PATCH when no content type is given."""


def as_json(obj: Any) -> Any:
    """A model object as the JSON the API server would see (camelCase, no nulls)."""
    return _SERIALIZER.sanitize_for_serialization(obj)


def _named_list(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, dict) and "name" in item for item in value
    )


def strategic_merge(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """The parts of a strategic merge patch Argus uses: maps merge, null removes,
    and a list of named items (containers) is merged item by item by name."""
    result = copy.deepcopy(target)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = strategic_merge(result[key], value)
        elif _named_list(value) and _named_list(result.get(key)):
            merged = {item["name"]: item for item in result[key]}
            for item in value:
                old = merged.get(item["name"])
                merged[item["name"]] = (
                    strategic_merge(old, item) if old is not None else copy.deepcopy(item)
                )
            result[key] = list(merged.values())
        else:
            result[key] = copy.deepcopy(value)
    return result


def merge_patch(target: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """RFC 7386: maps merge, null removes, anything else (lists too) replaces."""
    result = copy.deepcopy(target)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_patch(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def json_patch(target: dict[str, Any], operations: list[dict[str, Any]]) -> dict[str, Any]:
    """RFC 6902 ``replace``, ``add``, ``remove`` and ``test`` on object members."""
    result = copy.deepcopy(target)
    for operation in operations:
        parts = [
            part.replace("~1", "/").replace("~0", "~")
            for part in str(operation["path"]).lstrip("/").split("/")
        ]
        parent = result
        for part in parts[:-1]:
            if not isinstance(parent, dict) or part not in parent:
                raise api_error(422, f"the server rejected our request: path {operation['path']}")
            parent = parent[part]
        last, op = parts[-1], operation["op"]
        if op in {"replace", "remove", "test"} and last not in parent:
            raise api_error(
                422, f"the server rejected our request: {op} of a missing {operation['path']}"
            )
        if op == "test":
            if parent[last] != operation["value"]:
                raise api_error(
                    422, f"the server rejected our request: test of {operation['path']}"
                )
        elif op == "remove":
            del parent[last]
        elif op in {"replace", "add"}:
            parent[last] = copy.deepcopy(operation["value"])
        else:
            raise api_error(422, f"the server rejected our request: unknown op {op!r}")
    return result


class FakeAppsApi:
    """Answers like ``AppsV1Api`` from in-memory objects and records each call.

    Set ``delay`` to make every call slow (seconds, on the worker thread), or
    put an exception in ``failing_calls`` to make one call raise it.
    """

    def __init__(
        self,
        deployments: list[k8s.V1Deployment] | None = None,
        replica_sets: list[k8s.V1ReplicaSet] | None = None,
    ) -> None:
        self.deployments = victim_deployments() if deployments is None else deployments
        self.replica_sets = victim_replica_sets() if replica_sets is None else replica_sets
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.failing_calls: dict[str, BaseException] = {}
        self.delay = 0.0
        self.after_patch: Callable[[Any], None] | None = None
        """Called with the patched Deployment, before the patch answers."""

    def _record(self, name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        self.calls.append((name, args, kwargs))
        if self.delay:
            time.sleep(self.delay)
        if name in self.failing_calls:
            raise self.failing_calls[name]

    def read_namespaced_deployment(self, name: str, namespace: str, **kwargs: Any) -> Any:
        self._record("read_namespaced_deployment", (name, namespace), kwargs)
        for item in self.deployments:
            if item.metadata.name == name and item.metadata.namespace == namespace:
                return item
        raise api_error(404, f'deployments.apps "{name}" not found', reason="Not Found")

    def list_namespaced_replica_set(self, namespace: str, **kwargs: Any) -> Any:
        self._record("list_namespaced_replica_set", (namespace,), kwargs)
        return SimpleNamespace(
            items=[rs for rs in self.replica_sets if rs.metadata.namespace == namespace]
        )

    def list_namespaced_deployment(self, namespace: str, **kwargs: Any) -> Any:
        self._record("list_namespaced_deployment", (namespace,), kwargs)
        return SimpleNamespace(
            items=[d for d in self.deployments if d.metadata.namespace == namespace]
        )

    def patch_namespaced_deployment(
        self, name: str, namespace: str, body: Any, **kwargs: Any
    ) -> Any:
        """Apply the patch to the stored Deployment and answer with the result."""
        self._record("patch_namespaced_deployment", (name, namespace, body), kwargs)
        index = next(
            (
                i
                for i, item in enumerate(self.deployments)
                if item.metadata.name == name and item.metadata.namespace == namespace
            ),
            None,
        )
        if index is None:
            raise api_error(404, f'deployments.apps "{name}" not found', reason="Not Found")
        current = as_json(self.deployments[index])
        content_type = kwargs.get("_content_type") or CLIENT_DEFAULT_PATCH
        if content_type == JSON_PATCH:
            if not isinstance(body, list):
                raise api_error(
                    400,
                    "json: cannot unmarshal object into Go value of type []handlers.jsonPatchOp",
                    reason="Bad Request",
                )
            patched = json_patch(current, body)
        elif content_type in {STRATEGIC_MERGE_PATCH, MERGE_PATCH}:
            if not isinstance(body, dict):
                raise api_error(400, "the patch must be an object", reason="Bad Request")
            merge = strategic_merge if content_type == STRATEGIC_MERGE_PATCH else merge_patch
            patched = merge(current, body)
        else:
            raise api_error(415, f"unsupported media type {content_type!r}")
        if patched.get("spec") != current.get("spec"):
            metadata = patched.setdefault("metadata", {})
            metadata["generation"] = int(metadata.get("generation") or 0) + 1
        result = k8s.V1Deployment.from_dict(patched)
        self.deployments[index] = result
        if self.after_patch is not None:
            self.after_patch(result)
        return result

    def deployment_named(self, name: str, namespace: str = NAMESPACE) -> Any:
        """The stored Deployment, without recording a call."""
        return next(
            item
            for item in self.deployments
            if item.metadata.name == name and item.metadata.namespace == namespace
        )

    def called(self, name: str) -> list[dict[str, Any]]:
        return [kwargs for call, _, kwargs in self.calls if call == name]

    def bodies(self, name: str = "patch_namespaced_deployment") -> list[Any]:
        """The bodies of the recorded calls to *name* (the third argument)."""
        return [args[2] for call, args, _ in self.calls if call == name]


class RecordedCluster:
    """The recorded core and apps APIs together.

    With ``heals`` set, a Deployment recovers as soon as it is patched: the
    controller has acted on the new generation, a ReplicaSet with the next
    revision runs the patched template, and its pods (as many as desired)
    are running and ready; the pods of the earlier revisions are gone.  The
    patch itself still answers with the status of before, as the API server
    does.  Leave it unset for an app that does not recover.
    """

    def __init__(self, heals: bool = True) -> None:
        self.core = FakeCoreApi()
        self.apps = FakeAppsApi()
        self.heals = heals
        self.apps.after_patch = self._recover

    def _recover(self, patched: Any) -> None:
        if not self.heals:
            return
        name = patched.metadata.name
        namespace = patched.metadata.namespace
        desired = int(patched.spec.replicas or 0)
        owned = [
            rs
            for rs in self.apps.replica_sets
            if any(o.name == name for o in rs.metadata.owner_references or [])
        ]
        revision = max((int(rs.metadata.annotations[REVISION]) for rs in owned), default=0) + 1
        rs_name = f"{name}-healed{revision}"
        image = patched.spec.template.spec.containers[0].image
        self.apps.replica_sets.append(
            replica_set(
                rs_name,
                name,
                revision=revision,
                image=image,
                replicas=desired,
                ready=desired,
                namespace=namespace,
            )
        )
        self.core.pods = [p for p in self.core.pods if p.metadata.labels.get("app") != name] + [
            pod(
                f"{rs_name}-pod{i}",
                name,
                statuses=[container_status(running(), ready=True, image=image)],
                containers=list(patched.spec.template.spec.containers),
                owner_name=rs_name,
                namespace=namespace,
            )
            for i in range(desired)
        ]
        healed = self.apps.deployment_named(name, namespace)
        annotations = healed.metadata.annotations or {}
        healed.metadata.annotations = {**annotations, REVISION: str(revision)}
        healed.status = k8s.V1DeploymentStatus(
            observed_generation=healed.metadata.generation,
            replicas=desired,
            updated_replicas=desired,
            ready_replicas=desired,
            available_replicas=desired,
        )
