"""Guardrails: deterministic checks on every diagnosis.

The LLM proposes; code decides.  ``apply_guardrails`` runs on every Diagnosis,
whether it came from the LLM, the pattern rules or the fallback, before any
action is proposed.  It is subtractive: it drops an action, lowers a value, or
escalates.  It never adds an action and never raises a value above what was
proposed, with one exception that stays inside the bounds: a memory limit that
is missing, unreadable or not an increase is set to the step limit.

Order (design, "Guardrails"):

1. A confidence outside 0..1 counts as 0; so does one without any cited
   evidence.
2. An app-caused crash loop keeps no action (R6.3): the app exits by
   itself, and no restart, memory or replica change can fix that.  Its
   escalation reason is always the one the evidence gives.  A diagnosis that
   asks for a human (``escalate``) keeps no action either, with its own reason.
3. Each action on its own: not allowlisted, a second action of the same type,
   a restart of a crash loop or of a pod that is ready, a memory or replica
   change outside its bounds, a rollback with nowhere to go.  Parameters an
   action does not use are removed.
4. Nothing left and the workload is not healthy: escalate, with the most
   specific reason known.  "Healthy" with a fix is a contradiction: escalate.
5. Every drop and every change is written to ``guardrail_notes`` in words a
   human can read.

``propose_fix`` still checks the allowlist, takes the risk from the registry
and forces the target to the incident's Deployment: the guardrails make the
Diagnosis itself honest, so the report and the dashboard never show a dropped
action as proposed.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from app.actions.bounds import as_int
from app.actions.registry import ACTIONS
from app.agents.diagnosis import NO_SAFE_FIX, Diagnosis, IncidentContext, ProposedFix
from app.agents.evidence import Evidence
from app.agents.patterns import (
    affected_container,
    current_memory_limit,
    is_app_caused_crash_loop,
    shows_crash_loop,
)
from app.config import Settings
from app.integrations.kubernetes import format_memory_quantity, parse_memory_quantity

logger = logging.getLogger(__name__)

ALLOWED_PARAMETERS: Mapping[str, frozenset[str]] = {
    "restart_deployment": frozenset(),
    "rollback_deployment": frozenset({"revision"}),
    "scale_deployment": frozenset({"replicas"}),
    "set_memory_limit": frozenset({"container", "memory_limit"}),
}
"""The parameters each allowlisted action uses.  Anything else is removed."""

# Where an action runs is never up to the diagnosis (see propose_fix).
_TARGET_KEYS = frozenset({"deployment_name", "namespace"})


@dataclass
class _Review:
    """What the checks found, collected while the actions are reviewed."""

    notes: list[str] = field(default_factory=list)
    drop_reasons: list[str] = field(default_factory=list)
    escalation: str | None = None

    def drop(self, action: str, reason: str) -> None:
        """*reason* is a complete sentence: it can become the escalation reason."""
        self.notes.append(f"Dropped {action}: {reason}")
        self.drop_reasons.append(reason)

    def change(self, action: str, what: str) -> None:
        self.notes.append(f"Changed {action}: {what}")

    def escalate(self, action: str, reason: str) -> None:
        self.drop(action, reason)
        if self.escalation is None:
            self.escalation = reason


# ── One check per action type ─────────────────────────────────────────────────


def _restart(fix: ProposedFix, evidence: Evidence, review: _Review) -> ProposedFix | None:
    """A restart only for a pod that does not answer.

    No crash loop is ever restarted (an app-caused one never gets here):
    Kubernetes is already restarting it.  And no pod that is ready: it answers
    its readiness probe, so the evidence does not show a hung app, whatever
    the diagnosis says.  (Found in the Phase 4 exit check: the model called a
    healthy pod "not responding" with confidence 0.8.)
    """
    if shows_crash_loop(evidence):
        review.drop(
            fix.type,
            "Kubernetes is already restarting this container; another restart changes nothing.",
        )
        return None
    pod = evidence.pod
    if pod is not None and pod.ready:
        review.drop(
            fix.type,
            f"Pod {pod.name} is running and ready: it answers its readiness probe, so the "
            "evidence does not show a hung app, and a restart cannot be justified by it.",
        )
        return None
    return fix


def app_caused_reason(context: IncidentContext) -> str | None:
    """The escalation reason for an app-caused crash loop, or None if it is not one."""
    pod = context.evidence.pod
    if pod is None or not is_app_caused_crash_loop(context.evidence):
        return None
    return (
        f"{context.deployment_name} exits by itself with code {pod.last_exit_code}; a "
        "restart cannot help. The cause is in the application or its configuration, so "
        "a human has to fix it."
    )


def _memory(
    fix: ProposedFix, evidence: Evidence, settings: Settings, review: _Review
) -> ProposedFix | None:
    deployment = evidence.deployment
    named = fix.parameters.get("container")
    if deployment is None:
        review.drop(
            fix.type,
            "The current memory limit is not known (the Deployment could not be read), "
            "so no safe increase can be computed.",
        )
        return None

    containers = {spec.name for spec in deployment.containers}
    if named is None or (isinstance(named, str) and not named.strip()):
        container = affected_container(evidence)
        if container is None or container not in containers:
            review.drop(
                fix.type,
                "No container was named, and the evidence does not show which one ran "
                "out of memory.",
            )
            return None
    elif isinstance(named, str) and named in containers:
        container = named
    else:
        review.drop(fix.type, f"Container {named!r} is not a container of the Deployment.")
        return None

    current_text = current_memory_limit(evidence, container)
    current = parse_memory_quantity(current_text)
    if current is None or current <= 0:
        review.drop(
            fix.type,
            f"The current memory limit of container {container} is not known, so no safe "
            "increase can be computed.",
        )
        return None

    ceiling = parse_memory_quantity(settings.max_memory_limit)
    if ceiling is None or current >= ceiling:
        review.escalate(
            fix.type,
            f"The memory limit of container {container} is already {current_text}, the "
            f"most Argus may set (MAX_MEMORY_LIMIT={settings.max_memory_limit}).",
        )
        return None

    bound = min(2 * current, ceiling)
    bound_text = (
        settings.max_memory_limit if bound == ceiling else format_memory_quantity(bound)
    )
    raw = fix.parameters.get("memory_limit")
    raw_text = str(raw).strip() if isinstance(raw, str | int) and not isinstance(raw, bool) else ""
    proposed = parse_memory_quantity(raw_text)
    if proposed is None or proposed <= current:
        shown = f"{raw_text!r}" if raw_text else "no value"
        review.change(
            fix.type,
            f"memory limit set to {bound_text}: {shown} was proposed, which is not an "
            f"increase over the current {current_text}.",
        )
        value = bound_text
    elif proposed > bound:
        review.change(
            fix.type,
            f"memory limit lowered from {raw_text} to {bound_text}: one fix at most "
            f"doubles the current {current_text}, and never goes above "
            f"MAX_MEMORY_LIMIT={settings.max_memory_limit}.",
        )
        value = bound_text
    else:
        value = raw_text
    return fix.model_copy(update={"parameters": {"container": container, "memory_limit": value}})


def _scale(
    fix: ProposedFix, evidence: Evidence, settings: Settings, review: _Review
) -> ProposedFix | None:
    deployment = evidence.deployment
    if deployment is None:
        review.drop(fix.type, "The current number of replicas is not known.")
        return None
    current = deployment.replicas
    lowest = max(current + 1, settings.min_replicas)
    highest = min(2 * current, settings.max_replicas)
    if lowest > highest:
        review.drop(
            fix.type,
            f"The Deployment runs {current} replica(s); one fix may set between "
            f"{current + 1} and {2 * current} (at most double), within "
            f"MIN_REPLICAS={settings.min_replicas} and MAX_REPLICAS={settings.max_replicas}, "
            "and no number meets all of these.",
        )
        return None
    replicas = as_int(fix.parameters.get("replicas"))
    if replicas is None:
        review.drop(fix.type, "No readable replica count was proposed.")
        return None
    if replicas < lowest:
        review.drop(
            fix.type,
            f"{replicas} replica(s) were proposed; Argus only scales up, to between "
            f"{lowest} and {highest}.",
        )
        return None
    if replicas > highest:
        review.change(
            fix.type,
            f"replicas lowered from {replicas} to {highest}: one fix at most doubles them "
            f"({current} now), and never goes above MAX_REPLICAS={settings.max_replicas}.",
        )
        replicas = highest
    return fix.model_copy(update={"parameters": {"replicas": replicas}})


def _rollback(fix: ProposedFix, evidence: Evidence, review: _Review) -> ProposedFix | None:
    deployment = evidence.deployment
    requested = fix.parameters.get("revision")
    if deployment is None or not deployment.revisions:
        if requested is not None:
            review.change(
                fix.type,
                "the revision history is not known, so the named revision is ignored and "
                "the previous revision is used.",
            )
        return fix.model_copy(update={"parameters": {}})

    older = {r.revision for r in deployment.revisions if r.revision < deployment.revision}
    if not older:
        review.drop(fix.type, "The Deployment has no earlier revision to return to.")
        return None
    revision = as_int(requested)
    if requested is not None and (revision is None or revision not in older):
        review.change(
            fix.type,
            f"revision {requested!r} is not an earlier revision of the Deployment; the "
            "previous revision is used.",
        )
        return fix.model_copy(update={"parameters": {}})
    return fix.model_copy(update={"parameters": {} if revision is None else {"revision": revision}})


def _review_action(
    fix: ProposedFix, context: IncidentContext, settings: Settings, review: _Review
) -> ProposedFix | None:
    """Check one action.  Returns the action as it may be proposed, or None."""
    name = fix.type
    allowed = ALLOWED_PARAMETERS.get(name)
    if name not in ACTIONS or allowed is None:
        review.drop(repr(name), f"{name!r} is not one of the actions Argus may take.")
        return None

    ignored = sorted(set(fix.parameters) - allowed)
    if ignored:
        where = [key for key in ignored if key in _TARGET_KEYS]
        other = [key for key in ignored if key not in _TARGET_KEYS]
        if where:
            review.change(
                name,
                f"ignored {', '.join(where)}: a fix always targets the incident's own "
                "Deployment and namespace.",
            )
        if other:
            review.change(name, f"ignored parameter(s) it does not use: {', '.join(other)}.")
        fix = fix.model_copy(
            update={"parameters": {k: v for k, v in fix.parameters.items() if k in allowed}}
        )

    if name == "restart_deployment":
        return _restart(fix, context.evidence, review)
    if name == "set_memory_limit":
        return _memory(fix, context.evidence, settings, review)
    if name == "scale_deployment":
        return _scale(fix, context.evidence, settings, review)
    return _rollback(fix, context.evidence, review)


# ── Entry point ───────────────────────────────────────────────────────────────


def apply_guardrails(
    diagnosis: Diagnosis, context: IncidentContext, settings: Settings
) -> Diagnosis:
    """Return *diagnosis* with only the actions Argus may take, and why.

    The result has the allowed actions with bounded parameters, a confidence
    that is 0 when it cannot be trusted, ``escalate`` and its reason when
    nothing is left, and every change recorded in ``guardrail_notes``.
    """
    review = _Review(notes=list(diagnosis.guardrail_notes))

    # 1. Confidence.
    confidence = diagnosis.confidence
    if not isinstance(confidence, int | float) or math.isnan(confidence) or not (
        0.0 <= confidence <= 1.0
    ):
        review.notes.append("The confidence was outside 0 to 1, so it counts as 0.")
        confidence = 0.0
    if not diagnosis.evidence_refs and confidence > 0:
        review.notes.append("The diagnosis cites no evidence, so its confidence counts as 0.")
        confidence = 0.0

    escalate = diagnosis.escalate
    reason = diagnosis.escalation_reason.strip()
    kept: list[ProposedFix] = []
    names = ", ".join(fix.type for fix in diagnosis.proposed_actions)
    app_caused = app_caused_reason(context)

    # 2. An app-caused crash loop gets no fix at all, and the reason is the one
    #    the evidence gives, whatever words the diagnosis used.  Otherwise a
    #    diagnosis that asks for a human keeps no action, and its own reason.
    if app_caused is not None:
        if diagnosis.proposed_actions:
            review.notes.append(f"Dropped {names}: {app_caused}")
        escalate, reason = True, app_caused
    elif escalate:
        if diagnosis.proposed_actions:
            review.notes.append(
                f"Dropped {names}: the diagnosis asks for a human, so nothing is done."
            )
    else:
        # 3. Each action on its own.
        seen: set[str] = set()
        for fix in diagnosis.proposed_actions:
            if fix.type in seen:
                review.drop(
                    fix.type, f"{fix.type} was proposed more than once; the first one counts."
                )
                continue
            seen.add(fix.type)
            checked = _review_action(fix, context, settings, review)
            if checked is not None:
                kept.append(checked)

        if review.escalation is not None:
            if kept:
                kept_names = ", ".join(fix.type for fix in kept)
                review.notes.append(
                    f"Dropped {kept_names} as well: a human has to look at this incident."
                )
            kept = []
            escalate, reason = True, review.escalation

        # 4. A fix for a healthy workload contradicts itself.
        if kept and diagnosis.category == "healthy":
            kept_names = ", ".join(fix.type for fix in kept)
            review.notes.append(
                f"Dropped {kept_names}: the diagnosis calls the workload healthy and still "
                "proposes a fix; the two contradict each other."
            )
            kept = []
            escalate = True
            reason = (
                "The diagnosis calls the workload healthy but proposes a fix; a human has "
                "to look."
            )

    # 4. Nothing left for a workload that is not healthy: a human has to look.
    if not kept and diagnosis.category != "healthy":
        escalate = True
    if escalate and not reason:
        reason = review.drop_reasons[0] if review.drop_reasons else NO_SAFE_FIX

    result = diagnosis.model_copy(
        update={
            "confidence": confidence,
            "proposed_actions": kept,
            "escalate": escalate,
            "escalation_reason": reason if escalate else "",
            "guardrail_notes": review.notes,
        }
    )
    if review.notes:
        logger.info(
            "guardrails: deployment=%s kept=%s escalate=%s notes=%d",
            context.deployment_name,
            [fix.type for fix in kept],
            escalate,
            len(review.notes),
        )
    return result
