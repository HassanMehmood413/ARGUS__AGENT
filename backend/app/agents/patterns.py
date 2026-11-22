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
"""

from __future__ import annotations

from app.agents.diagnosis import Category, Diagnosis, IncidentContext, ProposedFix
from app.agents.evidence import Evidence

IMAGE_PULL_PHASES = frozenset({"ImagePullBackOff", "ErrImagePull"})

# Suggested limit when a container is OOM-killed.  Phase 3 derives it from the
# current limit and clamps it to MAX_MEMORY_LIMIT.
DEFAULT_MEMORY_LIMIT = "256Mi"
DEFAULT_CONTAINER = "app"


def _event_reasons(evidence: Evidence) -> dict[str, int]:
    """Warning-event reasons mapped to how often they occurred."""
    reasons: dict[str, int] = {}
    for event in evidence.events:
        if event.type == "Warning":
            reasons[event.reason] = reasons.get(event.reason, 0) + event.count
    return reasons


def _oom_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod.last_termination_reason == "OOMKilled":
        signals.append("last termination reason: OOMKilled")
    reasons = _event_reasons(evidence)
    if "OOMKilling" in reasons:
        signals.append(f"event OOMKilling x{reasons['OOMKilling']}")
    return signals


def _bad_release_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod.phase in IMAGE_PULL_PHASES:
        signals.append(f"pod phase: {pod.phase} (image {pod.image})")
    for event in evidence.events:
        if event.type == "Warning" and "pull" in event.message.lower():
            signals.append(f"event {event.reason} x{event.count}: {event.message}")
    return signals


def _crash_loop_signals(evidence: Evidence) -> list[str]:
    signals: list[str] = []
    pod = evidence.pod
    if pod is not None and pod.phase == "CrashLoopBackOff":
        signals.append(f"pod phase: CrashLoopBackOff ({pod.restart_count} restarts)")
    reasons = _event_reasons(evidence)
    if "BackOff" in reasons:
        signals.append(f"event BackOff x{reasons['BackOff']}")
    return signals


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

    pod = evidence.pod
    if pod is not None and pod.phase == "Running" and not _event_reasons(evidence):
        return "healthy", [f"pod phase: Running ({pod.restart_count} restarts, no warnings)"]

    return "unknown", []


def diagnose_from_patterns(context: IncidentContext) -> Diagnosis:
    """Build a complete Diagnosis for *context* from the rules above."""
    category, signals = detect(context.evidence)
    deployment = context.deployment_name

    if category == "oom":
        return Diagnosis(
            root_cause=(
                f"{deployment} is killed by the kernel for exceeding its memory limit."
            ),
            category=category,
            confidence=1.0,
            reasoning=(
                "The container's last termination reason is OOMKilled, so it is not "
                "crashing on its own: it is being stopped for using more memory than "
                "its limit allows. Restarting would only repeat the cycle."
            ),
            evidence_refs=signals,
            proposed_actions=[
                ProposedFix(
                    type="set_memory_limit",
                    parameters={
                        "container": DEFAULT_CONTAINER,
                        "memory_limit": DEFAULT_MEMORY_LIMIT,
                    },
                    reason=(
                        f"Raises the memory limit to {DEFAULT_MEMORY_LIMIT} so the "
                        "container is no longer killed. Changes the pod spec, so it "
                        "needs approval."
                    ),
                )
            ],
        )

    if category == "bad_release":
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

    if category == "healthy":
        return Diagnosis(
            root_cause=f"No problem found: {deployment} is running normally.",
            category=category,
            confidence=1.0,
            reasoning="The pod is Running and there are no warning events.",
            evidence_refs=signals,
        )

    return Diagnosis(
        root_cause=f"The evidence for {deployment} does not match a known failure pattern.",
        category="unknown",
        confidence=0.0,
        reasoning="No known signature was found, so no fix is proposed.",
    )
