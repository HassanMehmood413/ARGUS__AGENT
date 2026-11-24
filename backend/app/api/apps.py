"""The graveyard: every app of every watched namespace, with its grave.

Endpoint:
    GET /api/v1/apps: one entry per Deployment, its grave state and the latest
    incident about it; the namespaces that could not be read, with the reason.

The cluster is read through a short cache: ten open dashboards cost the cluster
one read per namespace every few seconds, not ten.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session, col, select

from app.api.deps import ClientsDep, SessionDep, SettingsDep
from app.api.schemas import AppIncident, AppResponse, AppsResponse, NamespaceProblem
from app.db.models import Incident
from app.graveyard import LatestIncident, grave_state
from app.integrations.kubernetes import (
    DeploymentInfo,
    KubernetesApiError,
    KubernetesClient,
    KubernetesError,
    KubernetesTimeoutError,
    PodInfo,
    ReplicaSetInfo,
    pods_of_deployment,
    resolve_deployment,
)

router = APIRouter(prefix="/api/v1", tags=["apps"])

CACHE_SECONDS = 3.0
INCIDENTS_PER_NAMESPACE = 300
VICTIM_LABEL = "argus.dev/victim"


@dataclass(frozen=True)
class NamespaceRead:
    """What the graveyard needs of one namespace, read at one moment."""

    deployments: list[DeploymentInfo]
    pods: list[PodInfo]
    replicasets: list[ReplicaSetInfo]


@dataclass
class ClusterReads:
    """Each namespace's Deployments, pods and ReplicaSets, cached for a few seconds.

    A failed read is cached too, so a namespace Argus may not read is not asked
    again on every request.  One lock per namespace: concurrent requests for the
    same namespace wait for one read instead of making their own.
    """

    ttl_seconds: float = CACHE_SECONDS
    clock: Callable[[], float] = time.monotonic
    _cache: dict[str, tuple[float, NamespaceRead | KubernetesError]] = field(default_factory=dict)
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)

    async def read(
        self, kubernetes: KubernetesClient, namespace: str
    ) -> NamespaceRead | KubernetesError:
        """The namespace's objects, or the error that kept them from being read."""
        lock = self._locks.setdefault(namespace, asyncio.Lock())
        async with lock:
            cached = self._cache.get(namespace)
            if cached is not None and self.clock() - cached[0] < self.ttl_seconds:
                return cached[1]
            result: NamespaceRead | KubernetesError
            try:
                deployments, pods, replicasets = await asyncio.gather(
                    kubernetes.list_deployments(namespace),
                    kubernetes.list_pods(namespace),
                    kubernetes.get_replicasets(namespace),
                )
                result = NamespaceRead(deployments, pods, replicasets)
            except KubernetesError as exc:
                result = exc
            self._cache[namespace] = (self.clock(), result)
            return result


def get_cluster_reads(request: Request) -> ClusterReads:
    reads = getattr(request.app.state, "cluster_reads", None)
    if not isinstance(reads, ClusterReads):
        reads = ClusterReads()
        request.app.state.cluster_reads = reads
    return reads


ClusterReadsDep = Annotated[ClusterReads, Depends(get_cluster_reads)]


def problem_message(exc: KubernetesError) -> str:
    """What a person can do about a namespace that could not be read."""
    if isinstance(exc, KubernetesTimeoutError):
        return "The cluster did not answer in time. Argus will try again."
    if not isinstance(exc, KubernetesApiError):
        return "The cluster could not be read. Argus will try again."
    if exc.status == 403:
        return (
            "Argus may not read this namespace. Bind the argus-agent ClusterRole there "
            "with a RoleBinding (see deploy/argus-rbac.yaml)."
        )
    if exc.status == 404:
        return "This namespace does not exist in the cluster."
    if exc.status is None:
        return "The cluster could not be reached. Argus will try again."
    return f"The cluster could not be read (HTTP {exc.status}). Argus will try again."


def _escalation_reason(diagnosis: Any) -> str:
    try:
        data = json.loads(diagnosis) if isinstance(diagnosis, str) else diagnosis
    except ValueError:
        return ""
    if isinstance(data, dict):
        reason = data.get("escalation_reason") or data.get("escalationReason") or ""
        return str(reason)
    return ""


def latest_incidents(session: Session, namespace: str, data: NamespaceRead) -> dict[str, Incident]:
    """The newest incident of each app of *namespace*, by Deployment name.

    An incident names its Deployment once the agent has resolved it; before
    that, its alert target is followed through the pods and ReplicaSets.
    """
    rows = session.exec(
        select(Incident)
        .where(col(Incident.namespace) == namespace)
        .order_by(col(Incident.created_at).desc())
        .limit(INCIDENTS_PER_NAMESPACE)
    ).all()
    latest: dict[str, Incident] = {}
    for row in rows:
        app = row.deployment_name or resolve_deployment(row.pod_name, data.pods, data.replicasets)
        latest.setdefault(app, row)
    return latest


def _fix_applied(actions: str | None) -> bool:
    """Whether an action of the incident really changed the cluster."""
    try:
        records = json.loads(actions) if actions else []
    except ValueError:
        return False
    return isinstance(records, list) and any(
        isinstance(record, dict) and record.get("status") == "applied" for record in records
    )


def _latest_view(row: Incident) -> LatestIncident:
    return LatestIncident(
        status=row.status,
        severity=row.severity,
        updated_at=row.updated_at,
        proposed_action=row.proposed_action,
        risk=row.risk,
        escalation_reason=_escalation_reason(row.diagnosis),
        fix_applied=_fix_applied(row.actions),
    )


@router.get("/apps", response_model=AppsResponse)
async def list_apps(
    settings: SettingsDep,
    clients: ClientsDep,
    session: SessionDep,
    reads: ClusterReadsDep,
) -> AppsResponse:
    """Every app of every watched namespace, with its grave (spec phase-5-haunted-ui, R1)."""
    if clients is None:
        raise HTTPException(status_code=503, detail="Argus is still starting.")
    now = datetime.now(UTC)
    apps: list[AppResponse] = []
    problems: list[NamespaceProblem] = []
    for namespace in settings.watched_namespaces:
        data = await reads.read(clients.kubernetes, namespace)
        if isinstance(data, KubernetesError):
            problems.append(NamespaceProblem(namespace=namespace, message=problem_message(data)))
            continue
        latest = latest_incidents(session, namespace, data)
        for deployment in data.deployments:
            pods = pods_of_deployment(deployment.name, data.pods, data.replicasets)
            row = latest.get(deployment.name)
            memory_limit = next(
                (c.memory_limit for c in deployment.containers if c.memory_limit), None
            )
            grave = grave_state(
                pods,
                _latest_view(row) if row is not None else None,
                now,
                replicas=deployment.replicas,
                ready_replicas=deployment.ready_replicas,
                memory_limit=memory_limit,
            )
            apps.append(
                AppResponse(
                    name=deployment.name,
                    namespace=namespace,
                    state=grave.state,
                    detail=grave.detail,
                    severity=grave.severity,
                    replicas=deployment.replicas,
                    ready_replicas=deployment.ready_replicas,
                    restarts=sum(pod.restart_count for pod in pods),
                    victim=deployment.labels.get(VICTIM_LABEL) == "true",
                    incident=AppIncident.model_validate(row) if row is not None else None,
                )
            )
    return AppsResponse(apps=apps, problems=problems, checked_at=now)
