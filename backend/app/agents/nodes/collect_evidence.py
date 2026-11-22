"""collect_evidence node — gathers the evidence for one incident."""

from __future__ import annotations

import logging

from app.agents.evidence import build_evidence, find_target_pod
from app.agents.state import AgentState
from app.config import Settings
from app.integrations.kubernetes import KubernetesClient, deployment_name_for

logger = logging.getLogger(__name__)


async def collect_evidence(state: AgentState, settings: Settings) -> AgentState:
    """Collect pod state, logs and Kubernetes events for the incident.

    Reads go through ``KubernetesClient``, so the namespace guard applies: an
    incident in a namespace outside WATCHED_NAMESPACES fails here with
    ``NamespaceNotWatchedError`` before anything else happens.  In this phase
    the client returns fake data; real Kubernetes reads arrive in Phase 2.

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

    client = KubernetesClient(settings)
    pods = await client.list_pods(namespace)
    deployment_name = deployment_name_for(target, pods)
    pod = find_target_pod(target, deployment_name, pods)
    lookup_name = pod.name if pod is not None else target

    logs = await client.get_pod_logs(lookup_name, namespace)
    events = await client.get_events(namespace, pod_name=lookup_name)
    evidence = build_evidence(target, pod, logs, events)

    return AgentState(deployment_name=deployment_name, evidence=evidence.model_dump())
