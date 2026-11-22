"""Diagnosis: the structured result of analysing an incident.

Whatever produces it — the rule-based patterns behind ``FakeLLM`` today, a real
LLM with structured output in Phase 3 — the rest of the agent only ever sees a
``Diagnosis``.  It is a *claim*, not an instruction:

- ``evidence_refs`` lists the observed signals the conclusion rests on, so a
  human can check it in seconds.
- ``proposed_actions`` are suggestions.  ``propose_fix`` drops any type that is
  not allowlisted, takes the risk from the ACTIONS registry, and always targets
  the incident's own Deployment and namespace, whatever the parameters say.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field

from app.agents.evidence import Evidence
from app.schemas import CamelModel

NO_SAFE_FIX = "No safe automatic fix is known for this problem."
"""Reason given when a diagnosis that does nothing does not say why."""

Category = Literal[
    "crash_loop", "oom", "bad_release", "not_responding", "cpu_saturation", "healthy", "unknown"
]


class ProposedFix(CamelModel):
    """One suggested remediation."""

    type: str
    """Action name.  Only names in the ACTIONS allowlist survive ``propose_fix``."""

    parameters: dict[str, Any] = {}
    """Action-specific parameters (snake_case keys, passed to ``execute_action``)."""

    reason: str = ""
    """Why this action fixes the root cause, in one sentence."""


class Diagnosis(CamelModel):
    """Root-cause analysis of one incident."""

    root_cause: str
    """What is wrong, in plain language."""

    category: Category = "unknown"

    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    """Certainty in [0, 1].  Below CONFIDENCE_THRESHOLD a human must approve."""

    reasoning: str = ""
    """How the evidence leads to the root cause."""

    evidence_refs: list[str] = []
    """The observed signals this diagnosis is based on."""

    proposed_actions: list[ProposedFix] = []

    escalate: bool = False
    """True when Argus must not act and a human has to look at the incident."""

    escalation_reason: str = ""
    """Why Argus did not act, in plain language.  Empty when it acted."""

    guardrail_notes: list[str] = []
    """What the guardrails dropped or changed in this diagnosis, and why."""


@dataclass(frozen=True)
class IncidentContext:
    """What an LLM provider is given to diagnose an incident."""

    pod_name: str
    deployment_name: str
    namespace: str
    evidence: Evidence


# ── Free-text helpers (providers without structured output) ───────────────────

# Free-text providers are prompted to end with "Confidence: <0.0-1.0>".
_CONFIDENCE_RE = re.compile(r"Confidence:\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)


def parse_confidence(analysis: str) -> float:
    """Extract the confidence score from the last ``Confidence: X`` in *analysis*.

    Returns 0.0 — which always forces human approval — when the marker is
    missing or the value is outside [0, 1].  An out-of-range value such as
    ``Confidence: 95`` is treated as unusable rather than rounded up to 1.0.
    """
    matches = _CONFIDENCE_RE.findall(analysis)
    if not matches:
        return 0.0
    value = float(matches[-1])
    return value if 0.0 <= value <= 1.0 else 0.0


def render_prompt(context: IncidentContext) -> str:
    """Render the incident as a plain-text prompt for a free-text provider."""
    evidence = context.evidence
    pod = evidence.pod
    pod_lines = (
        "Pod state: unknown (no pod matched the alert target)."
        if pod is None
        else (
            f"Pod state: status={pod.status or pod.phase}, phase={pod.phase}, "
            f"restarts={pod.restart_count}, image={pod.image}, "
            f"last termination={pod.last_termination_reason or 'n/a'}, "
            f"exit code={pod.last_exit_code if pod.last_exit_code is not None else 'n/a'}."
        )
    )
    deployment = evidence.deployment
    deployment_lines = (
        "Deployment state: unknown."
        if deployment is None
        else (
            f"Deployment state: revision {deployment.revision}, "
            f"{deployment.ready_replicas}/{deployment.replicas} replicas ready; containers: "
            + ", ".join(
                f"{c.name} (image {c.image}, memory limit {c.memory_limit or 'none'})"
                for c in deployment.containers
            )
            + "."
        )
    )
    metrics = evidence.metrics
    metrics_lines = (
        "Metrics: none."
        if metrics is None
        else (
            f"Metrics: cpu={metrics.cpu_usage_millicores} millicores, "
            f"memory={metrics.memory_usage_bytes} of {metrics.memory_limit_bytes} bytes, "
            f"restarts per minute={metrics.restart_rate_per_minute}."
        )
    )
    event_lines = "\n".join(
        f"- [{event.type}] {event.reason} x{event.count}: {event.message}"
        for event in evidence.events
    )
    warning_lines = "\n".join(f"- {warning}" for warning in evidence.warnings)
    return (
        f"Deployment: {context.deployment_name} in namespace {context.namespace}\n"
        f"Alert target: {context.pod_name}\n"
        f"{pod_lines}\n"
        f"{deployment_lines}\n"
        f"{metrics_lines}\n\n"
        f"Logs ({evidence.log_source} container run):\n{evidence.logs or '(none)'}\n\n"
        f"Events:\n{event_lines or '(none)'}\n\n"
        f"Not collected:\n{warning_lines or '(nothing missing)'}\n\n"
        "Analyse the root cause and recommend a fix."
    )
