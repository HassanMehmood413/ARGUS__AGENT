"""Rule-based diagnosis from evidence.

A handful of Kubernetes failures have unmistakable signatures.  This module
recognises them without an LLM.  It is used three ways:

- ``FakeLLM`` returns its result directly (tests, offline demo).
- It gives the LLM a hint, which the LLM may overrule.
- It is the fallback diagnosis when the LLM call fails.

Every rule reports the signals it matched, so the diagnosis can be checked
against the evidence by a human.

The rules read container state, not the pod phase: on a real cluster a
crash-looping pod has phase ``Running`` and one that cannot pull its image is
``Pending``.  What tells them apart is the container's waiting reason and its
last termination.

The rules propose only what the guardrails allow (``app.agents.guardrails``),
so a diagnosis from the rules never depends on the guardrails to be safe:

- No crash loop is ever restarted.  Kubernetes is already restarting the
  container; one more restart changes nothing.  A restart is proposed for the
  case it helps: a process that hangs without exiting.
- A memory fix at most doubles the current limit and never goes above
  ``MAX_MEMORY_LIMIT``.  Without a current limit there is no memory fix.
- A scaling fix adds one replica, at most doubles the count, and stays within
  ``MIN_REPLICAS`` and ``MAX_REPLICAS``.

When no safe fix is known, the diagnosis asks for a human (``escalate``) and
says why.
"""

from __future__ import annotations

from app.agents.diagnosis import Category, Diagnosis, IncidentContext, ProposedFix
from app.agents.evidence import Evidence, PodEvidence
from app.config import (
    DEFAULT_MAX_MEMORY_LIMIT,
    DEFAULT_MAX_REPLICAS,
    DEFAULT_MIN_REPLICAS,
    Settings,
)
from app.integrations.kubernetes import (
    deployment_name_for,
    format_memory_quantity,
    parse_cpu_quantity,
    parse_memory_quantity,
)

IMAGE_PULL_REASONS = frozenset({"ImagePullBackOff", "ErrImagePull", "InvalidImageName"})

# The container name assumed when the evidence does not name one.
DEFAULT_CONTAINER = "app"

# Memory use at or above this share of the limit counts as "about to be killed".
MEMORY_PRESSURE_RATIO = 0.9

# CPU use at or above this share of the limit counts as saturated.
CPU_SATURATION_RATIO = 0.9

_MIB = 1024 * 1024
_DEFAULT_MAX_MEMORY_BYTES = parse_memory_quantity(DEFAULT_MAX_MEMORY_LIMIT) or 1024**3


# ── Evidence helpers (also used by the guardrails) ────────────────────────────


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


def affected_container(evidence: Evidence) -> str | None:
    """The container the incident is about, or None when the evidence does not say.

    The pod's failing container comes first; a Deployment with exactly one
    container names it too.
    """
    pod = evidence.pod
    if pod is not None and pod.container:
        return pod.container
    deployment = evidence.deployment
    if deployment is not None and len(deployment.containers) == 1:
        return deployment.containers[0].name
    return None


def _container_name(evidence: Evidence) -> str:
    return affected_container(evidence) or DEFAULT_CONTAINER


def current_memory_limit(evidence: Evidence, container: str | None = None) -> str | None:
    """The memory limit the Deployment declares for *container*, or None.

    *container* defaults to the affected container.  None means the limit is
    not known: no Deployment in the evidence, no such container, or no limit.
    """
    deployment = evidence.deployment
    if deployment is None:
        return None
    name = container or affected_container(evidence)
    if name is None:
        return None
    for spec in deployment.containers:
        if spec.name == name:
            return spec.memory_limit
    return None


def suggest_memory_limit(
    current: str | None, maximum: str = DEFAULT_MAX_MEMORY_LIMIT
) -> str | None:
    """The memory limit one fix may set: ``min(2 x current, maximum)``.

    None when *current* is unknown or unreadable, or already at *maximum*:
    then there is no safe increase.  The result is exact, never rounded up,
    so it can never exceed the bound.
    """
    current_bytes = parse_memory_quantity(current)
    # Settings only accept a readable quantity; the fallback is for direct calls.
    maximum_bytes = parse_memory_quantity(maximum) or _DEFAULT_MAX_MEMORY_BYTES
    if current_bytes is None or current_bytes <= 0 or current_bytes >= maximum_bytes:
        return None
    if 2 * current_bytes >= maximum_bytes:
        return format_memory_quantity(maximum_bytes)
    return format_memory_quantity(2 * current_bytes)


def suggest_replicas(
    current: int | None,
    min_replicas: int = DEFAULT_MIN_REPLICAS,
    max_replicas: int = DEFAULT_MAX_REPLICAS,
) -> int | None:
    """The replica count one scaling fix may set, or None when there is none.

    The allowed range is ``max(current + 1, min_replicas)`` to
    ``min(2 x current, max_replicas)``; the lowest value is proposed.
    """
    if current is None or current < 1:
        return None
    lowest = max(current + 1, min_replicas)
    highest = min(2 * current, max_replicas)
    return lowest if lowest <= highest else None


def shows_crash_loop(evidence: Evidence) -> bool:
    """True when Kubernetes is restarting the container in a loop.

    A restart of the Deployment can never help then: it only does again what
    Kubernetes is already doing.
    """
    pod = evidence.pod
    if pod is not None and pod_status(pod) == "CrashLoopBackOff":
        return True
    return "BackOff" in _event_reasons(evidence)


def is_app_caused_crash_loop(evidence: Evidence) -> bool:
    """True when the container keeps exiting on its own.

    A crash loop, a last termination with reason ``Error`` and an exit code
    other than 0, and no sign of an OOM kill or a failed image pull.  The
    cause is in the application or its configuration.
    """
    pod = evidence.pod
    return (
        pod is not None
        and shows_crash_loop(evidence)
        and pod.last_termination_reason == "Error"
        and pod.last_exit_code not in (None, 0)
        and not _oom_signals(evidence)
        and not _bad_release_signals(evidence)
    )


# ── Signals per category ──────────────────────────────────────────────────────


def _oom_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod.last_termination_reason == "OOMKilled":
        signals.append("last termination reason: OOMKilled")
    reasons = _event_reasons(evidence)
    if "OOMKilling" in reasons:
        signals.append(f"event OOMKilling x{reasons['OOMKilling']}")
    if signals:
        limit = current_memory_limit(evidence)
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

    All four must hold: the container is running, it is not ready, it is not
    in a crash loop, and its readiness probe is reported as failing.  A
    crash-looping container can be running for a moment between two crashes;
    its status or its BackOff events give it away.  Restarts alone do not: a
    node restart gives every container one (seen on the kind cluster, with
    reason Unknown and exit code 255), and the frozen app is still frozen.  A
    container that is not ready without a failing probe may still be starting.
    """
    pod = evidence.pod
    if pod is None or pod_status(pod) != "Running" or pod.ready or shows_crash_loop(evidence):
        return []
    failures = _readiness_failures(evidence)
    if not failures:
        return []
    return [f"pod status: Running, not ready ({pod.restart_count} restarts)", *failures]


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


def _cpu_limit_millicores(evidence: Evidence) -> float | None:
    deployment = evidence.deployment
    name = affected_container(evidence)
    if deployment is None or name is None:
        return None
    for spec in deployment.containers:
        if spec.name == name:
            return parse_cpu_quantity(spec.cpu_limit)
    return None


def _cpu_saturation_signals(evidence: Evidence) -> list[str]:
    """CPU use at 90% or more of the CPU limit of all replicas together.

    Needs both numbers: the usage from the metrics (summed over the pods) and
    the CPU limit from the Deployment.  Without a limit there is nothing to be
    saturated against.
    """
    metrics, deployment = evidence.metrics, evidence.deployment
    usage = metrics.cpu_usage_millicores if metrics is not None else None
    per_pod = _cpu_limit_millicores(evidence)
    if usage is None or not per_pod or deployment is None:
        return []
    total = per_pod * max(deployment.replicas, 1)
    ratio = usage / total
    if ratio < CPU_SATURATION_RATIO:
        return []
    return [
        f"CPU usage: {usage:.0f}m of {total:.0f}m limit ({ratio:.0%}) "
        f"over {deployment.replicas} replica(s)"
    ]


def detect(evidence: Evidence) -> tuple[Category, list[str]]:
    """Return the failure category and the signals that identify it.

    Order matters: an OOM-killed or unpullable container also crash-loops,
    and a crash-looping one also fails its readiness probe, so the more
    specific causes are checked first.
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

    signals = _cpu_saturation_signals(evidence)
    if signals:
        return "cpu_saturation", signals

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


# ── Diagnoses ─────────────────────────────────────────────────────────────────


def _escalation(
    root_cause: str,
    category: Category,
    reasoning: str,
    signals: list[str],
    reason: str,
    confidence: float = 1.0,
) -> Diagnosis:
    """A diagnosis that proposes nothing and asks for a human."""
    return Diagnosis(
        root_cause=root_cause,
        category=category,
        confidence=confidence,
        reasoning=reasoning,
        evidence_refs=signals,
        escalate=True,
        escalation_reason=reason,
    )


def _oom_diagnosis(
    context: IncidentContext, signals: list[str], max_memory_limit: str
) -> Diagnosis:
    evidence = context.evidence
    deployment = context.deployment_name
    killed = evidence.pod is not None and evidence.pod.last_termination_reason == "OOMKilled"
    killed = killed or "OOMKilling" in _event_reasons(evidence)
    if killed:
        root_cause = f"{deployment} is killed by the kernel for exceeding its memory limit."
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

    container = _container_name(evidence)
    current = current_memory_limit(evidence)
    if current is None or parse_memory_quantity(current) is None:
        return _escalation(
            root_cause,
            "oom",
            reasoning,
            signals,
            f"The current memory limit of container {container} is not known, so no "
            "safe increase can be computed. A human has to decide the new limit.",
        )
    limit = suggest_memory_limit(current, max_memory_limit)
    if limit is None:
        return _escalation(
            root_cause,
            "oom",
            reasoning,
            signals,
            f"The memory limit of container {container} is already {current}, the most "
            f"Argus may set (MAX_MEMORY_LIMIT={max_memory_limit}). A human has to decide "
            "whether the app may use more, or fix its memory use.",
        )
    return Diagnosis(
        root_cause=root_cause,
        category="oom",
        confidence=1.0,
        reasoning=reasoning,
        evidence_refs=signals,
        proposed_actions=[
            ProposedFix(
                type="set_memory_limit",
                parameters={"container": container, "memory_limit": limit},
                reason=(
                    f"Raises the memory limit of container {container} from {current} to "
                    f"{limit} (one fix at most doubles it) so the container is no longer "
                    "killed. Changes the pod spec, so it needs approval."
                ),
            )
        ],
    )


def _bad_release_diagnosis(context: IncidentContext, signals: list[str]) -> Diagnosis:
    deployment = context.deployment_name
    can_roll_back, previous = _previous_revision(context.evidence)
    if previous:
        signals = [*signals, previous]
    if not can_roll_back:
        return _escalation(
            f"The only release of {deployment} cannot start.",
            "bad_release",
            "The pods fail before the application runs, which points at the release "
            "itself (image or configuration). The Deployment has no earlier revision "
            "to return to, so a rollback is not possible.",
            signals,
            "The Deployment has no earlier revision to return to, so the release has to "
            "be corrected by a human.",
        )
    return Diagnosis(
        root_cause=f"The newest release of {deployment} cannot start.",
        category="bad_release",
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


def _crash_loop_diagnosis(context: IncidentContext, signals: list[str]) -> Diagnosis:
    evidence = context.evidence
    deployment = context.deployment_name
    pod = evidence.pod
    if is_app_caused_crash_loop(evidence) and pod is not None:
        code = pod.last_exit_code
        return _escalation(
            f"{deployment} exits by itself with code {code} shortly after starting.",
            "crash_loop",
            f"The container's last run ended with reason Error and exit code {code}: the "
            "application stopped on its own. There is no sign of an OOM kill or of a "
            "failed image pull. Kubernetes is already restarting the container and it "
            "fails the same way every time, so another restart cannot help. The log of "
            "the run that crashed shows where it stops.",
            signals,
            f"{deployment} exits by itself with code {code}; a restart cannot help. The "
            "cause is in the application or its configuration, so a human has to fix it.",
        )
    return _escalation(
        f"{deployment} keeps exiting and is restarted in a loop.",
        "crash_loop",
        "Kubernetes is already restarting the container, and the evidence does not show "
        "why it exits: there is no readable exit code, and no sign of an OOM kill or of a "
        "failed image pull.",
        signals,
        "The container keeps exiting, but the evidence does not show why. Kubernetes is "
        "already restarting it, so another restart cannot help; a human has to find the "
        "cause.",
    )


def _not_responding_diagnosis(context: IncidentContext, signals: list[str]) -> Diagnosis:
    return Diagnosis(
        root_cause=f"{context.deployment_name} is running but has stopped responding.",
        category="not_responding",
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


def _cpu_saturation_diagnosis(
    context: IncidentContext, signals: list[str], min_replicas: int, max_replicas: int
) -> Diagnosis:
    deployment = context.deployment_name
    root_cause = f"{deployment} uses nearly all the CPU it is allowed."
    reasoning = (
        "CPU usage is at or above 90% of the CPU limit, so the container is throttled "
        "and answers slowly. Another replica shares the load without changing the "
        "image or the configuration."
    )
    current = context.evidence.deployment.replicas if context.evidence.deployment else None
    replicas = suggest_replicas(current, min_replicas, max_replicas)
    if replicas is None:
        return _escalation(
            root_cause,
            "cpu_saturation",
            reasoning,
            signals,
            f"The Deployment already runs {current} replica(s), and one more would go "
            f"beyond what Argus may set (MAX_REPLICAS={max_replicas}). A human has to "
            "decide on more capacity.",
        )
    return Diagnosis(
        root_cause=root_cause,
        category="cpu_saturation",
        confidence=1.0,
        reasoning=reasoning,
        evidence_refs=signals,
        proposed_actions=[
            ProposedFix(
                type="scale_deployment",
                parameters={"replicas": replicas},
                reason=f"Scales the Deployment from {current} to {replicas} replicas.",
            )
        ],
    )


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


def alert_already_over(context: IncidentContext) -> Diagnosis | None:
    """A healthy diagnosis for an alert whose cause is already gone, or None.

    Alertmanager can deliver an alert after its cause is over.  Found in the
    Phase 4 exit check: an alert about the memory-zombie pod that the fix had
    just replaced arrived a minute after the fix; the model called the app
    healthy and still proposed a fix, and the incident went to a human for an
    app that was fine.

    Over means all of this, from the evidence alone: the alert names a pod
    that no longer exists (the evidence is about a current pod of the same
    Deployment); that pod is running and ready, has never restarted and has
    no warning events; and the Deployment's rollout is complete with every
    replica ready.  Then nothing is wrong now, and the model is not asked.  If
    the problem comes back, its next alert names the current pod and is
    diagnosed as usual.
    """
    evidence = context.evidence
    pod, deployment = evidence.pod, evidence.deployment
    target = context.pod_name
    if pod is None or deployment is None:
        return None
    if pod.name == target or deployment_name_for(target) == target:
        return None  # The alert's own pod, or an alert about the Deployment.
    if not (pod_status(pod) == "Running" and pod.ready and pod.restart_count == 0):
        return None
    if _event_reasons(evidence):
        return None
    replicas = deployment.replicas
    if replicas < 1 or not (deployment.ready_replicas == deployment.updated_replicas == replicas):
        return None
    return Diagnosis(
        root_cause=(
            f"The alert is about pod {target}, which no longer exists. The current pod "
            f"{pod.name} is running and ready and has not restarted, and every replica "
            f"of {deployment.name} is ready: what the alert describes is already over."
        ),
        category="healthy",
        confidence=1.0,
        reasoning=(
            "Alertmanager can deliver an alert after its cause is gone. If the problem "
            "comes back, a new alert names the current pod."
        ),
        evidence_refs=[
            f"pod {target}: no longer exists",
            f"pod {pod.name}: Running and ready, 0 restarts, no warning events",
            f"Deployment {deployment.name}: {deployment.ready_replicas} of {replicas} "
            "replicas ready, rollout complete",
        ],
        source="rules",
    )


def diagnose_from_patterns(
    context: IncidentContext, settings: Settings | None = None
) -> Diagnosis:
    """Build a complete Diagnosis for *context* from the rules above.

    *settings* supplies the bounds of a fix (``MAX_MEMORY_LIMIT``,
    ``MIN_REPLICAS``, ``MAX_REPLICAS``); without it their defaults apply.
    """
    max_memory_limit = settings.max_memory_limit if settings else DEFAULT_MAX_MEMORY_LIMIT
    min_replicas = settings.min_replicas if settings else DEFAULT_MIN_REPLICAS
    max_replicas = settings.max_replicas if settings else DEFAULT_MAX_REPLICAS

    category, signals = detect(context.evidence)
    deployment = context.deployment_name

    if category == "oom":
        return _oom_diagnosis(context, signals, max_memory_limit)
    if category == "bad_release":
        return _bad_release_diagnosis(context, signals)
    if category == "crash_loop":
        return _crash_loop_diagnosis(context, signals)
    if category == "not_responding":
        return _not_responding_diagnosis(context, signals)
    if category == "cpu_saturation":
        return _cpu_saturation_diagnosis(context, signals, min_replicas, max_replicas)
    if category == "healthy":
        return Diagnosis(
            root_cause=f"No problem found: {deployment} is running normally.",
            category=category,
            confidence=1.0,
            reasoning="The pod is Running and ready, and there are no warning events.",
            evidence_refs=signals,
        )
    return _escalation(
        f"The evidence for {deployment} does not match a known failure pattern.",
        "unknown",
        "No known signature was found, so no fix is proposed.",
        signals,
        "The evidence does not match a known failure pattern; a human has to find the "
        "cause.",
        confidence=0.0,
    )
