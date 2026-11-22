"""collect_evidence node — gathers the evidence for one incident."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import TypeVar

from app.agents.evidence import LogSource, build_evidence, find_target_pod
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.clients import Clients, build_clients
from app.integrations.kubernetes import (
    KubernetesClient,
    KubernetesError,
    NamespaceNotWatchedError,
    PodEvent,
    PodInfo,
    ReplicaSetInfo,
    pods_of_deployment,
    resolve_deployment,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")


async def _attempt(read: Awaitable[T], default: T, what: str) -> tuple[T, str | None]:
    """Run one optional read.  A failure becomes a warning, not an exception.

    The namespace guard is the exception: a read outside WATCHED_NAMESPACES is
    never "optional" and always stops the run.
    """
    try:
        return await read, None
    except NamespaceNotWatchedError:
        raise
    except KubernetesError as exc:
        logger.warning("collect_evidence: %s: %s", what, exc)
        return default, f"{what}: {exc}"
    except Exception as exc:  # noqa: BLE001 - one bad read must not end the investigation
        logger.exception("collect_evidence: %s", what)
        return default, f"{what}: unexpected error ({type(exc).__name__})."


async def _read_logs(
    client: KubernetesClient, pod: PodInfo | None, lookup_name: str, namespace: str
) -> tuple[str, LogSource, list[str]]:
    """Return the most useful log for the incident, where it came from, and warnings.

    What explains a crash is the log of the run that crashed:

    - A container that is waiting or terminated: its current log is that run.
    - A container that has restarted and is running again: the crash is in the
      previous run.  If that log cannot be read (it happens on kind), the
      current log is used and the evidence says so.
    - A container that never started has no log at all.
    """
    container = (pod.container or None) if pod is not None else None
    warnings: list[str] = []

    if pod is not None and pod.state == "waiting" and pod.restart_count == 0:
        reason = pod.waiting_reason or "waiting"
        return "", "none", [f"The container has not started ({reason}), so it has no log."]

    restarted = pod is not None and pod.restart_count > 0
    crash_is_in_previous_run = restarted and pod is not None and pod.state == "running"

    if crash_is_in_previous_run:
        try:
            previous = await client.get_pod_logs_previous(
                lookup_name, namespace, container=container
            )
        except KubernetesError as exc:
            logger.warning("collect_evidence: previous log unavailable: %s", exc)
            warnings.append(
                "The log of the container run that crashed could not be read; "
                "the log shown is from the current run."
            )
        else:
            if previous.strip():
                return previous, "previous", warnings

    try:
        current = await client.get_pod_logs(lookup_name, namespace, container=container)
    except KubernetesError as exc:
        if pod is None and getattr(exc, "status", None) == 404:
            # No pod matched the target and there is no pod of that name: the
            # evidence already says that no pod was found.
            return "", "none", warnings
        logger.warning("collect_evidence: log unavailable: %s", exc)
        return "", "none", [*warnings, f"The container log could not be read: {exc}"]

    if not current.strip() and restarted and not crash_is_in_previous_run:
        try:
            previous = await client.get_pod_logs_previous(
                lookup_name, namespace, container=container
            )
        except KubernetesError:
            previous = ""
        if previous.strip():
            return previous, "previous", warnings

    return current, "current", warnings


async def collect_evidence(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Collect pod state, logs, events, the Deployment and metrics for the incident.

    Reads go through the clients the graph was built with (``build_graph``
    passes the application's own; a direct call without them builds a set from
    *settings*).  The namespace guard applies to every read: an incident in a
    namespace outside WATCHED_NAMESPACES fails here with
    ``NamespaceNotWatchedError`` before anything else happens.

    Failure policy:

    - The pod list is the base of the evidence.  If it cannot be read, the run
      fails with the cluster's error; there is nothing to investigate.
    - Every other read is optional.  If it fails, the evidence carries a
      warning naming what is missing and the investigation continues.

    Also resolves the Deployment that owns the alert target.  Every proposed
    fix is aimed at that Deployment and nothing else.
    """
    target = state.get("pod_name", "")
    namespace = state.get("namespace", "")
    logger.info(
        "collect_evidence: incident_id=%s target=%s namespace=%s",
        state.get("incident_id"),
        target,
        namespace,
    )

    resolved = clients or build_clients(settings)
    kubernetes = resolved.kubernetes
    warnings: list[str] = []

    pods = await kubernetes.list_pods(namespace)
    no_replicasets: list[ReplicaSetInfo] = []
    replicasets, warning = await _attempt(
        kubernetes.get_replicasets(namespace),
        no_replicasets,
        "The revision history could not be read",
    )
    if warning:
        warnings.append(warning)

    deployment_name = resolve_deployment(target, pods, replicasets)
    pod = find_target_pod(target, deployment_name, pods, replicasets)
    lookup_name = pod.name if pod is not None else target
    members = pods_of_deployment(deployment_name, pods, replicasets)

    no_events: list[PodEvent] = []
    (deployment, deployment_warning), (logs, log_source, log_warnings), (events, events_warning) = (
        await asyncio.gather(
            _attempt(
                kubernetes.get_deployment(deployment_name, namespace),
                None,
                "The Deployment could not be read",
            ),
            _read_logs(kubernetes, pod, lookup_name, namespace),
            _attempt(
                kubernetes.get_events(namespace, pod_name=lookup_name),
                no_events,
                "Events could not be read",
            ),
        )
    )
    metrics = await resolved.metrics.get_metrics(
        deployment_name, namespace, [member.name for member in members]
    )

    deployment_missing = deployment is None and deployment_warning is None
    if deployment_missing:
        warnings.append(
            f"No Deployment named '{deployment_name}' exists in namespace '{namespace}'. "
            "Argus only changes Deployments, so no fix can be proposed."
        )
    for item in (deployment_warning, *log_warnings, events_warning, *metrics.warnings):
        if item:
            warnings.append(item)

    evidence = build_evidence(
        target,
        pod,
        logs,
        events,
        metrics.metrics,
        warnings,
        deployment=deployment,
        replicasets=replicasets,
        log_source=log_source,
    )
    logger.info(
        "collect_evidence: deployment=%s pod=%s status=%s warnings=%d",
        deployment_name,
        pod.name if pod is not None else None,
        pod.status if pod is not None else None,
        len(evidence.warnings),
    )

    return AgentState(
        deployment_name=deployment_name,
        deployment_missing=deployment_missing,
        evidence=evidence.model_dump(),
    )
