"""Diagnosis: the structured result of analysing an incident.

Whatever produces it (the LLM with structured output, the rule-based patterns
behind ``FakeLLM``, or those patterns as the fallback when the LLM fails), the
rest of the agent only ever sees a ``Diagnosis``.  It is a *claim*, not an
instruction:

- ``evidence_refs`` lists the observed signals the conclusion rests on, so a
  human can check it in seconds.
- ``proposed_actions`` are suggestions.  The guardrails bound or drop them,
  and ``propose_fix`` takes the risk from the ACTIONS registry and always
  targets the incident's own Deployment and namespace.

``LLMDiagnosis`` and ``LLMAction`` are the shape the LLM must answer in.  They
have no risk field and no target field, every action parameter is named, and
an unknown field makes the answer invalid.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.agents.evidence import Evidence
from app.schemas import CamelModel

NO_SAFE_FIX = "No safe automatic fix is known for this problem."
"""Reason given when a diagnosis that does nothing does not say why."""

Category = Literal[
    "crash_loop", "oom", "bad_release", "not_responding", "cpu_saturation", "healthy", "unknown"
]


Source = Literal["llm", "rules", "fallback"]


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

    source: Source = "rules"
    """Who produced it: the LLM, the rules (``FakeLLM``), or the rules because
    the LLM failed (``fallback``, never applied without a human)."""

    model: str | None = None
    """The LLM model that answered; None for the rules."""

    prompt_version: str | None = None
    """The prompt template the LLM was asked with; None for the rules."""


@dataclass(frozen=True)
class IncidentContext:
    """What an LLM provider is given to diagnose an incident."""

    pod_name: str
    deployment_name: str
    namespace: str
    evidence: Evidence


# ── What the LLM must answer in ───────────────────────────────────────────────


class LLMAction(BaseModel):
    """One action as the LLM proposes it.

    ``type`` is a plain string on purpose: an enumeration would let the schema
    do the guardrails' job.  There is no risk and no target: the registry and
    the incident decide those.
    """

    model_config = ConfigDict(extra="forbid")

    type: str
    reason: str
    container: str | None
    memory_limit: str | None
    replicas: int | None
    revision: int | None


class LLMDiagnosis(BaseModel):
    """The structured answer of the LLM.  Every field is required."""

    model_config = ConfigDict(extra="forbid")

    root_cause: str
    category: Category
    confidence: float
    reasoning: str
    evidence_refs: list[str]
    proposed_actions: list[LLMAction]
    escalate: bool
    escalation_reason: str


_ACTION_PARAMETERS = ("container", "memory_limit", "replicas", "revision")


def from_llm(answer: LLMDiagnosis, model: str, prompt_version: str) -> Diagnosis:
    """The LLM's answer as a Diagnosis with ``source="llm"``.

    Only parameters the LLM filled in are kept.  A confidence outside 0..1 (or
    not a number) counts as 0, and the diagnosis says so.
    """
    notes: list[str] = []
    confidence = answer.confidence
    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        notes.append("The confidence was outside 0 to 1, so it counts as 0.")
        confidence = 0.0
    return Diagnosis(
        root_cause=answer.root_cause,
        category=answer.category,
        confidence=confidence,
        reasoning=answer.reasoning,
        evidence_refs=list(answer.evidence_refs),
        proposed_actions=[
            ProposedFix(
                type=action.type,
                parameters={
                    name: value
                    for name in _ACTION_PARAMETERS
                    if (value := getattr(action, name)) is not None
                },
                reason=action.reason,
            )
            for action in answer.proposed_actions
        ],
        escalate=answer.escalate,
        escalation_reason=answer.escalation_reason,
        guardrail_notes=notes,
        source="llm",
        model=model,
        prompt_version=prompt_version,
    )
