"""Evidence: what Argus observed about an incident, in one compact object.

The evidence is collected once by the ``collect_evidence`` node, stored on the
incident, shown to the human who approves a fix, and handed to the LLM.  A
diagnosis must be traceable to it: every conclusion cites the signals it is
based on (see ``app.agents.diagnosis``).

Two rules keep it safe and small:

- Free text from the cluster (logs, event messages, container messages) is
  passed through ``redact_secrets`` before it is stored.  Redaction happens
  before truncation, so cutting a text can never expose half of a secret.
- Logs are cut to the last ``MAX_LOG_LINES`` lines and ``MAX_LOG_CHARS``
  characters, events to the newest ``MAX_EVENTS``.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from app.integrations.kubernetes import (
    DEFAULT_TAIL_LINES,
    ContainerSnapshot,
    DeploymentInfo,
    PodEvent,
    PodInfo,
    ReplicaSetInfo,
    deployment_name_for,
    pods_of_deployment,
)
from app.integrations.prometheus import WorkloadMetrics
from app.integrations.redaction import redact_secrets
from app.schemas import CamelModel

# Keep the stored log excerpt bounded: it is shown in the UI and sent to the LLM.
MAX_LOG_LINES = DEFAULT_TAIL_LINES
MAX_LOG_CHARS = 16_000
MAX_EVENTS = 20
MAX_REVISIONS = 5
MAX_MESSAGE_CHARS = 500

LogSource = Literal["current", "previous", "none"]


class PodEvidence(CamelModel):
    """State of the pod the incident is about."""

    name: str
    namespace: str
    phase: str
    """Kubernetes pod phase.  A crash-looping pod is ``Running``."""

    status: str = ""
    """The pod in one word, as ``kubectl get pods`` shows it (e.g. ``CrashLoopBackOff``)."""

    restart_count: int
    image: str
    node: str
    container: str = ""
    ready: bool = False
    waiting_reason: str | None = None
    waiting_message: str | None = None
    last_termination_reason: str | None = None
    last_exit_code: int | None = None
    labels: dict[str, str] = {}


class EventEvidence(CamelModel):
    """One Kubernetes event related to the pod."""

    reason: str
    message: str
    count: int
    type: str
    first_time: str
    last_time: str


class ContainerEvidence(ContainerSnapshot):
    """One container of the Deployment's pod template, with its resources.

    The same fields as the container of a ``DeploymentSnapshot``, so the
    evidence and the record of a fix describe a container the same way.
    """


class RevisionEvidence(CamelModel):
    """One revision of the Deployment (a ReplicaSet)."""

    revision: int
    replica_set: str
    images: list[str] = []
    replicas: int = 0
    ready_replicas: int = 0


class DeploymentEvidence(CamelModel):
    """The Deployment every proposed fix is aimed at."""

    name: str
    revision: int
    replicas: int
    ready_replicas: int
    updated_replicas: int
    containers: list[ContainerEvidence] = []
    revisions: list[RevisionEvidence] = []
    """Revision history, newest first."""


class MetricsEvidence(CamelModel):
    """Prometheus metrics summed over the Deployment's pods.  None means no data."""

    cpu_usage_millicores: float | None = None
    memory_usage_bytes: float | None = None
    memory_limit_bytes: float | None = None
    restart_rate_per_minute: float | None = None


class Evidence(CamelModel):
    """Everything collected for one incident."""

    pod: PodEvidence | None = None
    """The affected pod, or None when no pod could be matched to the alert target."""

    deployment: DeploymentEvidence | None = None
    """The owning Deployment, or None when it could not be read."""

    logs: str = ""
    """Tail of the container log, secrets redacted."""

    log_source: LogSource = "current"
    """Which container run ``logs`` comes from: the current one, the previous
    one (the run that crashed), or none."""

    events: list[EventEvidence] = []

    metrics: MetricsEvidence | None = None

    warnings: list[str] = []
    """Things that could not be collected; the diagnosis must not assume them."""


# ── Helpers ───────────────────────────────────────────────────────────────────


def clean_log(text: str, max_lines: int = MAX_LOG_LINES, max_chars: int = MAX_LOG_CHARS) -> str:
    """Redact secrets, then keep the end of the log within both limits."""
    lines = redact_secrets(text).splitlines()[-max_lines:]
    kept: list[str] = []
    budget = max_chars
    for line in reversed(lines):
        if len(line) + 1 > budget:
            if not kept:
                kept.append(line[-max(budget - 1, 0) :])
            break
        kept.append(line)
        budget -= len(line) + 1
    return "\n".join(reversed(kept))


def _clean_message(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = redact_secrets(text)
    if len(cleaned) <= MAX_MESSAGE_CHARS:
        return cleaned
    return cleaned[: MAX_MESSAGE_CHARS - 3] + "..."


def _trouble(pod: PodInfo) -> tuple[int, int, int]:
    """Sort key: the pod most likely to be the reason for an alert comes first."""
    return (1 if pod.troubled else 0, 0 if pod.ready else 1, pod.restart_count)


def find_target_pod(
    target: str,
    deployment_name: str,
    pods: Sequence[PodInfo],
    replicasets: Sequence[ReplicaSetInfo] = (),
) -> PodInfo | None:
    """Return the pod an incident is about, or None.

    *target* is what the alert named (a pod, Deployment or Service name).  An
    exact pod-name match wins.  Otherwise the Deployment's pod that shows the
    most trouble is chosen: a Deployment in a failed rollout still has healthy
    pods from the old revision, and those explain nothing.
    """
    for pod in pods:
        if pod.name == target:
            return pod
    members = pods_of_deployment(deployment_name, pods, replicasets)
    return max(members, key=_trouble) if members else None


def _pod_evidence(pod: PodInfo) -> PodEvidence:
    return PodEvidence(
        name=pod.name,
        namespace=pod.namespace,
        phase=pod.phase,
        status=pod.status,
        restart_count=pod.restart_count,
        image=pod.image,
        node=pod.node,
        container=pod.container,
        ready=pod.ready,
        waiting_reason=pod.waiting_reason,
        waiting_message=_clean_message(pod.waiting_message),
        last_termination_reason=pod.last_termination_reason,
        last_exit_code=pod.last_exit_code,
        labels=dict(pod.labels),
    )


def _deployment_evidence(
    deployment: DeploymentInfo, replicasets: Sequence[ReplicaSetInfo]
) -> DeploymentEvidence:
    history = sorted(
        (rs for rs in replicasets if rs.owner_deployment == deployment.name),
        key=lambda rs: (rs.revision, rs.name),
        reverse=True,
    )
    return DeploymentEvidence(
        name=deployment.name,
        revision=deployment.revision,
        replicas=deployment.replicas,
        ready_replicas=deployment.ready_replicas,
        updated_replicas=deployment.updated_replicas,
        containers=[ContainerEvidence.from_spec(c) for c in deployment.containers],
        revisions=[
            RevisionEvidence(
                revision=rs.revision,
                replica_set=rs.name,
                images=list(rs.images),
                replicas=rs.replicas,
                ready_replicas=rs.ready_replicas,
            )
            for rs in history[:MAX_REVISIONS]
        ],
    )


def _metrics_evidence(metrics: WorkloadMetrics) -> MetricsEvidence:
    return MetricsEvidence(
        cpu_usage_millicores=metrics.cpu_usage_millicores,
        memory_usage_bytes=metrics.memory_usage_bytes,
        memory_limit_bytes=metrics.memory_limit_bytes,
        restart_rate_per_minute=metrics.restart_rate_per_minute,
    )


# ── Builder ───────────────────────────────────────────────────────────────────


def build_evidence(
    target: str,
    pod: PodInfo | None,
    logs: str,
    events: Sequence[PodEvent],
    metrics: WorkloadMetrics | None = None,
    extra_warnings: Sequence[str] = (),
    *,
    deployment: DeploymentInfo | None = None,
    replicasets: Sequence[ReplicaSetInfo] = (),
    log_source: LogSource = "current",
) -> Evidence:
    """Assemble the evidence object from raw Kubernetes and Prometheus data.

    *extra_warnings* are the problems met while collecting (a read that
    failed, a fallback that was taken).  The builder adds its own for a pod
    that was not found, for an alert about a pod that was replaced, and for a
    log that is empty.
    """
    warnings: list[str] = []
    if pod is None:
        warnings.append(
            f"No pod was found for '{target}'; pod state is unknown and the "
            "diagnosis relies on logs and events only."
        )
    elif pod.name != target and deployment_name_for(target) != target:
        # The alert named a pod (the name has the generated suffixes) that is
        # not among the pods now, and a current pod of its Deployment stands
        # in.  Alertmanager can deliver an alert minutes after the pod it is
        # about was replaced, for example by a fix.
        warnings.append(
            f"The pod in the alert ({target}) no longer exists; this evidence is about "
            f"{pod.name}, a current pod of the same Deployment. The alert may describe "
            "a state that is already over."
        )
    cleaned_logs = clean_log(logs)
    # ``log_source == "none"`` means no log was read at all; whoever decided
    # that has already said why in *extra_warnings*.
    if not cleaned_logs.strip() and log_source != "none":
        warnings.append("The container produced no log output.")
    warnings.extend(extra_warnings)

    # Oldest first; the newest MAX_EVENTS are kept.
    newest_events = sorted(events, key=lambda e: e.last_time.timestamp())[-MAX_EVENTS:]

    return Evidence(
        pod=None if pod is None else _pod_evidence(pod),
        deployment=None if deployment is None else _deployment_evidence(deployment, replicasets),
        logs=cleaned_logs,
        log_source=log_source if cleaned_logs.strip() else "none",
        events=[
            EventEvidence(
                reason=event.reason,
                message=_clean_message(event.message) or "",
                count=event.count,
                type=event.type,
                first_time=event.first_time.isoformat(),
                last_time=event.last_time.isoformat(),
            )
            for event in newest_events
        ],
        metrics=None if metrics is None else _metrics_evidence(metrics),
        warnings=warnings,
    )
