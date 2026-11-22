"""collect_evidence node — gathers pod logs and Kubernetes events."""

from __future__ import annotations

import logging
from typing import Any

from app.agents.state import AgentState
from app.config import Settings
from app.integrations.kubernetes import KubernetesClient, PodEvent, deployment_name_for

logger = logging.getLogger(__name__)


def _event_to_dict(event: PodEvent) -> dict[str, Any]:
    """Serialise a PodEvent into plain JSON-friendly values for the graph state."""
    return {
        "reason": event.reason,
        "message": event.message,
        "count": event.count,
        "type": event.type,
        "first_time": event.first_time.isoformat(),
        "last_time": event.last_time.isoformat(),
    }


async def collect_evidence(state: AgentState, settings: Settings) -> AgentState:
    """Collect pod logs and Kubernetes events for the incident.

    Reads go through ``KubernetesClient``, so the namespace guard applies: an
    incident in a namespace outside WATCHED_NAMESPACES fails here with
    ``NamespaceNotWatchedError`` before anything else happens.  In this phase
    the client returns fake data; real Kubernetes reads arrive in a later phase.
    """
    pod_name = state.get("pod_name", "")
    namespace = state.get("namespace", "")
    logger.info(
        "collect_evidence: incident_id=%s pod=%s namespace=%s",
        state.get("incident_id"),
        pod_name,
        namespace,
    )

    client = KubernetesClient(settings)
    pods = await client.list_pods(namespace)
    logs = await client.get_pod_logs(pod_name, namespace)
    events = await client.get_events(namespace)

    return AgentState(
        deployment_name=deployment_name_for(pod_name, pods),
        logs=logs,
        events=[_event_to_dict(event) for event in events],
    )
