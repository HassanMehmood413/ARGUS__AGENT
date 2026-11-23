"""Agent state definition for the Argus LangGraph.

``AgentState`` is the single TypedDict that flows through every node.
All fields that a node does not update are carried forward unchanged by
LangGraph's state-merging semantics.

Important invariants
--------------------
- ``decision`` must NEVER be set in initial state.  It starts as ``None``
  and is only ever written by the ``/decision`` endpoint after a human
  reviews the interrupt.
- ``proposed_actions`` is a list of dicts so a single investigation can
  propose multiple remediation steps.  Routing evaluates every entry.  An
  empty list means "nothing to fix": the graph goes straight to ``summarize``.
- ``confidence`` is set by the ``analyze`` node.  The routing function
  treats a missing confidence as 0.0 (always routes to human approval).
"""

from __future__ import annotations

from typing import Any, TypedDict


class ProposedAction(TypedDict):
    """A single remediation action proposed by the agent."""

    name: str
    """Action name from the ACTIONS allowlist."""

    risk: str
    """Risk level: 'low' | 'medium' | 'high'.

    Informational copy of the registry value.  Routing never trusts it to be
    lower than the registry's risk for ``name`` (see ``effective_risk``).
    """

    params: dict[str, Any]
    """Parameters to pass to execute_action (must include 'namespace')."""


class AgentState(TypedDict, total=False):
    """State carried through every node of the Argus agent graph.

    Fields are ``total=False`` so each node only needs to return the keys
    it actually updated; LangGraph merges the partial dict into the running
    state.
    """

    # ── Incident identity ─────────────────────────────────────────────────────
    incident_id: str
    """UUID of the Incident row in the database."""

    pod_name: str
    """Name of the pod under investigation."""

    namespace: str
    """Kubernetes namespace of the pod."""

    started_at: str
    """ISO timestamp of when the run started; used to report how long it took."""

    # ── Evidence collected by collect_evidence ────────────────────────────────
    deployment_name: str
    """Deployment that owns the pod; the target of every proposed action."""

    deployment_missing: bool
    """True when the cluster was asked and has no Deployment with that name
    (the target is a bare pod, a StatefulSet, ...).  Argus only changes
    Deployments, so ``propose_fix`` then proposes nothing."""

    evidence: dict[str, Any]
    """``app.agents.evidence.Evidence`` as plain data: pod state, the
    Deployment and its revisions, logs, events, metrics and warnings."""

    # ── Analysis produced by analyze ─────────────────────────────────────────
    analysis: str
    """Root cause and reasoning as text, for the report."""

    confidence: float
    """Diagnosis confidence in [0, 1].  Missing → treated as 0.0 by router."""

    diagnosis: dict[str, Any]
    """``app.agents.diagnosis.Diagnosis`` as plain data.  A suggestion only:
    ``propose_fix`` decides which of its actions may be proposed."""

    llm_calls: list[dict[str, Any]]
    """One entry per call to the LLM (``LLMCall.as_event``), for the
    ``llm_called`` events.  Empty when the built-in rules diagnosed."""

    # ── Fix proposed by propose_fix ───────────────────────────────────────────
    proposed_actions: list[ProposedAction]
    """Ordered list of remediation actions.  Routing checks all entries."""

    held_back: dict[str, Any]
    """Set by ``propose_fix`` when a fix that could run by itself must wait for a
    human: ``reason`` ('cooldown' or 'pod_not_found') and ``note`` (the reason
    in one sentence); for the cooldown also ``fixed_at``, ``incident_id``,
    ``action``, ``until`` and ``minutes``."""

    # ── Human decision (set ONLY by /decision endpoint) ──────────────────────
    decision: str | None
    """'approved' | 'rejected' | None.  Never pre-set in initial state."""

    decision_reason: str | None
    """Optional free-text reason supplied with the /decision request."""

    approver: str | None
    """The name the human gave with the decision.  A record, not an
    authentication."""

    # ── Outcome ───────────────────────────────────────────────────────────────
    action_results: list[dict[str, Any]]
    """The record of each action ``apply_fix`` ran (``app.actions.records.
    ActionRecord`` as plain data): status, message, snapshots and changes."""

    fix_outcome: str
    """Status of the last record: 'dry_run' | 'applied' | 'refused' | 'failed' |
    'uncertain'.  Absent when no fix ran.  ``summarize`` derives the final
    status from it."""

    verification: dict[str, Any]
    """``app.agents.nodes.verify.Verification`` as plain data, set by ``verify``
    after an applied fix: 'healthy' or 'not_recovered', how long, what it saw."""

    report: str
    """Markdown incident report written by the summarize node."""

    final_status: str
    """Terminal incident status: 'resolved' | 'rejected' | 'escalated' |
    'failed'.  The graph sets 'failed' only when the cluster rejected a write;
    the runner sets it when the run itself broke."""

    escalation_reason: str
    """Set by summarize when the status is 'escalated': why Argus did not act."""
