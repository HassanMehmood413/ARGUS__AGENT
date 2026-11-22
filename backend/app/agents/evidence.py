"""Evidence: what Argus observed about an incident, in one compact object.

The evidence is collected once by the ``collect_evidence`` node, stored on the
incident, shown to the human who approves a fix, and handed to the LLM.  A
diagnosis must be traceable to it: every conclusion cites the signals it is
based on (see ``app.agents.diagnosis``).
"""

from __future__ import annotations

from collections.abc import Sequence

from app.integrations.kubernetes import PodEvent, PodInfo
from app.schemas import CamelModel

# Keep the stored log excerpt small: it is shown in the UI and sent to the LLM.
MAX_LOG_LINES = 50


class PodEvidence(CamelModel):
    """State of the pod the incident is about."""

    name: str
    namespace: str
    phase: str
    restart_count: int
    image: str
    node: str
    last_termination_reason: str | None = None
    labels: dict[str, str] = {}


class EventEvidence(CamelModel):
    """One Kubernetes event related to the pod."""

    reason: str
    message: str
    count: int
    type: str
    first_time: str
    last_time: str


class Evidence(CamelModel):
    """Everything collected for one incident."""

    pod: PodEvidence | None = None
    """The affected pod, or None when no pod could be matched to the alert target."""

    logs: str = ""
    """Tail of the container log."""

    events: list[EventEvidence] = []

    warnings: list[str] = []
    """Things that could not be collected; the diagnosis must not assume them."""


def _tail(text: str, max_lines: int = MAX_LOG_LINES) -> str:
    lines = text.splitlines()
    return "\n".join(lines[-max_lines:])


def find_target_pod(target: str, deployment_name: str, pods: Sequence[PodInfo]) -> PodInfo | None:
    """Return the pod an incident is about, or None.

    *target* is what the alert named (a pod, Deployment or Service name).  An
    exact pod-name match wins; otherwise the first pod of the Deployment.
    """
    for pod in pods:
        if pod.name == target:
            return pod
    for pod in pods:
        if pod.labels.get("app") == deployment_name:
            return pod
    return None


def build_evidence(
    target: str,
    pod: PodInfo | None,
    logs: str,
    events: Sequence[PodEvent],
) -> Evidence:
    """Assemble the evidence object from raw Kubernetes data."""
    warnings: list[str] = []
    if pod is None:
        warnings.append(
            f"No pod was found for '{target}'; pod state is unknown and the "
            "diagnosis relies on logs and events only."
        )
    if not logs.strip():
        warnings.append("The container produced no log output.")

    return Evidence(
        pod=None
        if pod is None
        else PodEvidence(
            name=pod.name,
            namespace=pod.namespace,
            phase=pod.phase,
            restart_count=pod.restart_count,
            image=pod.image,
            node=pod.node,
            last_termination_reason=pod.last_termination_reason,
            labels=dict(pod.labels),
        ),
        logs=_tail(logs),
        events=[
            EventEvidence(
                reason=event.reason,
                message=event.message,
                count=event.count,
                type=event.type,
                first_time=event.first_time.isoformat(),
                last_time=event.last_time.isoformat(),
            )
            for event in events
        ],
        warnings=warnings,
    )
