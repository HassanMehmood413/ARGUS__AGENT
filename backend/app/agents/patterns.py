"""Rule-based diagnosis from evidence.

A handful of Kubernetes failures have unmistakable signatures.  This module
recognises them without an LLM.  It is used three ways:

- ``FakeLLM`` returns its result directly (tests, offline demo).
- Providers without structured output use it for the category and the
  proposed actions, and add their own free-text reasoning.
- From Phase 3 on it gives the real LLM a hint and is the fallback when the
  LLM call fails.

Every rule reports the signals it matched, so the diagnosis can be checked
against the evidence by a human.

The rules read container state, not the pod phase: on a real cluster a
crash-looping pod has phase ``Running`` and one that cannot pull its image is
``Pending``.  What tells them apart is the container's waiting reason and its
last termination.
"""

from __future__ import annotations

from app.agents.diagnosis import Category, Diagnosis, IncidentContext, ProposedFix
from app.agents.evidence import Evidence, PodEvidence
from app.integrations.kubernetes import parse_memory_quantity

IMAGE_PULL_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull", "InvalidImageName"})

# Smallest limit proposed for an OOM-killed container, and the container name
# assumed when the evidence does not name one.
DEFAULT_MEMORY_LIMIT = "256Mi"
DEFAULT_CONTAINER = "app"

# Memory use at or above this share of the limit counts as "about to be killed".
MEMORY_PRESSURE_RATIO = 0.9

_MIB = 1024 * 1024


def pod_status(pod: PodEvidence) -> str:
    """The pod's one-word status (``CrashLoopBackOff``, ``Running``, ...).

    Evidence stored before the status field existed carries it in ``phase``.
    """
    return pod.status or pod.waiting_reason or pod.phase


def _event_reasons(evidence: Evidence) -> dict[str, int]:
    """Warning-event reasons mapped to how often they occurred."""
    reasons: dict[str, int] = {}
    for event in evidence.events:
        if event.type == "Warning":
            reasons[event.reason] = reasons.get(event.reason, 0) + event.count
    return reasons


def _container_name(evidence: Evidence) -> str:
    pod = evidence.pod
    if pod is not None and pod.container:
        return pod.container
    deployment = evidence.deployment
    if deployment is not None and len(deployment.containers) == 1:
        return deployment.containers[0].name
    return DEFAULT_CONTAINER


def _current_memory_limit(evidence: Evidence) -> str | None:
    """The memory limit of the affected container, as the Deployment declares it."""
    deployment = evidence.deployment
    if deployment is None:
        return None
    name = _container_name(evidence)
    for container in deployment.containers:
        if container.name == name:
            return container.memory_limit
    return None


def suggest_memory_limit(current: str | None) -> str:
    """Memory limit to propose for a container that ran out of memory.

    Twice the current limit, and never less than ``DEFAULT_MEMORY_LIMIT``.  An
    unknown or unreadable current limit gives the default.  (Phase 3 adds the
    upper bound MAX_MEMORY_LIMIT.)
    """
    floor = parse_memory_quantity(DEFAULT_MEMORY_LIMIT) or 0
    current_bytes = parse_memory_quantity(current)
    if current_bytes is None:
        return DEFAULT_MEMORY_LIMIT
    proposed = max(2 * current_bytes, floor)
    return f"{-(-proposed // _MIB)}Mi"


def _oom_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod.last_termination_reason == "OOMKilled":
        signals.append("last termination reason: OOMKilled")
    reasons = _event_reasons(evidence)
    if "OOMKilling" in reasons:
        signals.append(f"event OOMKilling x{reasons['OOMKilling']}")
    if signals:
        limit = _current_memory_limit(evidence)
        if limit:
            signals.append(f"memory limit of container {_container_name(evidence)}: {limit}")
    return signals


def _bad_release_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod_status(pod) in IMAGE_PULL_REASONS:
        signals.append(f"pod status: {pod_status(pod)} (image {pod.image})")
    for event in evidence.events:
        if event.type == "Warning" and "pull" in event.message.lower():
            signals.append(f"event {event.reason} x{event.count}: {event.message}")
    return signals


def _crash_loop_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod_status(pod) == "CrashLoopBackOff":
        signals.append(f"pod status: CrashLoopBackOff ({pod.restart_count} restarts)")
    reasons = _event_reasons(evidence)
    if "BackOff" in reasons:
        signals.append(f"event BackOff x{reasons['BackOff']}")
    if signals and pod is not None and pod.last_exit_code is not None:
        signals.append(f"last exit code: {pod.last_exit_code}")
    return signals


def _readiness_failures(evidence: Evidence) -> list[str]:
    """Warning events that report a failed readiness probe."""
    return [
        f"event {event.reason} x{event.count}: {event.message}"
        for event in evidence.events
        if event.type == "Warning"
        and event.reason == "Unhealthy"
        and "readiness probe" in event.message.lower()
    ]


def _not_responding_signals(evidence: Evidence) -> list[str]:
    """A process that is alive and answers nothing.

    All four must hold: the container is running, it is not ready, it has
    never restarted, and its readiness probe is reported as failing.  A
    container that has restarted is in a crash loop, even while it happens to
    be running; one that is not ready without a failing probe may simply still
    be starting.
    """
    pod = evidence.pod
    if pod is None or pod_status(pod) != "Running" or pod.ready or pod.restart_count != 0:
        return []
    failures = _readiness_failures(evidence)
    if not failures:
        return []
    return ["pod status: Running, not ready (0 restarts)", *failures]


def _memory_pressure_signals(evidence: Evidence) -> list[str]:
    metrics = evidence.metrics
    if metrics is None:
        return []
    usage, limit = metrics.memory_usage_bytes, metrics.memory_limit_bytes
    if usage is None or not limit:
        return []
    ratio = usage / limit
    if ratio < MEMORY_PRESSURE_RATIO:
        return []
    return [f"memory usage: {usage / _MIB:.0f}Mi of {limit / _MIB:.0f}Mi limit ({ratio:.0%})"]


def _previous_revision(evidence: Evidence) -> tuple[bool, str | None]:
    """Whether a rollback has somewhere to go, and a description of that revision.

    Returns ``(True, None)`` when the revision history is unknown: the rollback
    is still proposed and a human decides.
    """
    deployment = evidence.deployment
    if deployment is None or not deployment.revisions:
        return True, None
    older = [r for r in deployment.revisions if r.revision < deployment.revision]
    if not older:
        return False, None
    previous = max(older, key=lambda r: r.revision)
    images = ", ".join(previous.images) or "unknown image"
    return True, (
        f"previous revision {previous.revision}: image {images}, "
        f"{previous.ready_replicas} ready replica(s)"
    )


def detect(evidence: Evidence) -> tuple[Category, list[str]]:
    """Return the failure category and the signals that identify it.

    Order matters: an OOM-killed or unpullable container also crash-loops, so
    the more specific causes are checked first.
    """
    signals = _oom_signals(evidence)
    if signals:
        return "oom", signals

    signals = _bad_release_signals(evidence)
    if signals:
        return "bad_release", signals

    signals = _crash_loop_signals(evidence)
    if signals:
        return "crash_loop", signals

    signals = _not_responding_signals(evidence)
    if signals:
        return "not_responding", signals

    signals = _memory_pressure_signals(evidence)
    if signals:
        return "oom", signals

    # Ready, not only running: a process that hangs is still "Running".
    pod = evidence.pod
    if (
        pod is not None
        and pod_status(pod) == "Running"
        and pod.ready
        and not _event_reasons(evidence)
    ):
        return "healthy", [
            f"pod status: Running and ready ({pod.restart_count} restarts, no warnings)"
        ]

    return "unknown", []


def _memory_fix(evidence: Evidence) -> ProposedFix:
    limit = suggest_memory_limit(_current_memory_limit(evidence))
    return ProposedFix(
        type="set_memory_limit",
        parameters={"container": _container_name(evidence), "memory_limit": limit},
        reason=(
            f"Raises the memory limit to {limit} so the container is no longer "
            "killed. Changes the pod spec, so it needs approval."
        ),
    )


def diagnose_from_patterns(context: IncidentContext) -> Diagnosis:
    """Build a complete Diagnosis for *context* from the rules above."""
    evidence = context.evidence
    category, signals = detect(evidence)
    deployment = context.deployment_name

    if category == "oom":
        killed = evidence.pod is not None and evidence.pod.last_termination_reason == "OOMKilled"
        killed = killed or "OOMKilling" in _event_reasons(evidence)
        if killed:
            root_cause = (
                f"{deployment} is killed by the kernel for exceeding its memory limit."
            )
            reasoning = (
                "The container's last termination reason is OOMKilled, so it is not "
                "crashing on its own: it is being stopped for using more memory than "
                "its limit allows. Restarting would only repeat the cycle."
            )
        else:
            root_cause = f"{deployment} is close to its memory limit and about to be killed."
            reasoning = (
                "Memory use is at or above 90% of the limit. Nothing has been killed "
                "yet, but the kernel stops the container as soon as it reaches the limit."
            )
        return Diagnosis(
            root_cause=root_cause,
            category=category,
            confidence=1.0,
            reasoning=reasoning,
            evidence_refs=signals,
            proposed_actions=[_memory_fix(evidence)],
        )

    if category == "bad_release":
        can_roll_back, previous = _previous_revision(evidence)
        if previous:
            signals = [*signals, previous]
        if not can_roll_back:
            return Diagnosis(
                root_cause=f"The only release of {deployment} cannot start.",
                category=category,
                confidence=1.0,
                reasoning=(
                    "The pods fail before the application runs, which points at the "
                    "release itself (image or configuration). The Deployment has no "
                    "earlier revision to return to, so a rollback is not possible: "
                    "the release has to be corrected by a human."
                ),
                evidence_refs=signals,
            )
        return Diagnosis(
            root_cause=f"The newest release of {deployment} cannot start.",
            category=category,
            confidence=1.0,
            reasoning=(
                "The pods of the latest revision fail before the application runs, "
                "which points at the release itself (image or configuration), not at "
                "load or data. The previous revision was running."
            ),
            evidence_refs=signals,
            proposed_actions=[
                ProposedFix(
                    type="rollback_deployment",
                    parameters={},
                    reason=(
                        "Returns the Deployment to its previous revision, which was "
                        "healthy. Undoes a release, so it needs approval."
                    ),
                )
            ],
        )

    if category == "crash_loop":
        return Diagnosis(
            root_cause=f"{deployment} exits shortly after starting and is restarted in a loop.",
            category=category,
            confidence=1.0,
            reasoning=(
                "The container starts, fails and is backed off repeatedly. There is "
                "no sign of memory pressure or of a failed image pull."
            ),
            evidence_refs=signals,
            proposed_actions=[
                ProposedFix(
                    type="restart_deployment",
                    parameters={},
                    reason=(
                        "A rolling restart clears transient state without changing "
                        "the image, replicas or configuration."
                    ),
                )
            ],
        )

    if category == "not_responding":
        return Diagnosis(
            root_cause=f"{deployment} is running but has stopped responding.",
            category=category,
            confidence=1.0,
            reasoning=(
                "The container is running and has never restarted, but its readiness "
                "probe fails, so it serves nothing. The process is alive and stuck. "
                "Kubernetes restarts a container only when it exits or fails a "
                "liveness probe; neither happens here, so the app stays stuck until "
                "it is restarted."
            ),
            evidence_refs=signals,
            proposed_actions=[
                ProposedFix(
                    type="restart_deployment",
                    parameters={},
                    reason=(
                        "Replaces the stuck process with a fresh one. Changes nothing "
                        "in the image, the replicas or the configuration."
                    ),
                )
            ],
        )

    if category == "healthy":
        return Diagnosis(
            root_cause=f"No problem found: {deployment} is running normally.",
            category=category,
            confidence=1.0,
            reasoning="The pod is Running and ready, and there are no warning events.",
            evidence_refs=signals,
        )

    return Diagnosis(
        root_cause=f"The evidence for {deployment} does not match a known failure pattern.",
        category="unknown",
        confidence=0.0,
        reasoning="No known signature was found, so no fix is proposed.",
    )
