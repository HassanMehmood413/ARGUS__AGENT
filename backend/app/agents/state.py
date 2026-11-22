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
  propose multiple remediation steps.  Routing evaluates every entry.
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

    # ── Evidence collected by collect_evidence ────────────────────────────────
    deployment_name: str
    """Deployment that owns the pod; the target of every proposed action."""

    logs: str
    """Raw log lines retrieved from the pod."""

    events: list[dict[str, Any]]
    """Kubernetes events associated with the pod, serialised to dicts."""

    # ── Analysis produced by analyze ─────────────────────────────────────────
    analysis: str
    """Free-text root-cause analysis returned by the LLM."""

    confidence: float
    """LLM confidence score in [0, 1].  Missing → treated as 0.0 by router."""

    # ── Fix proposed by propose_fix ───────────────────────────────────────────
    proposed_actions: list[ProposedAction]
    """Ordered list of remediation actions.  Routing checks all entries."""

    # ── Human decision (set ONLY by /decision endpoint) ──────────────────────
    decision: str | None
    """'approved' | 'rejected' | None.  Never pre-set in initial state."""

    decision_reason: str | None
    """Optional free-text reason supplied with the /decision request."""

    # ── Outcome ───────────────────────────────────────────────────────────────
    action_results: list[dict[str, Any]]
    """Results returned by execute_action for each applied action."""

    report: str
    """Markdown incident report written by the summarize node."""

    final_status: str
    """Terminal incident status: 'resolved' | 'rejected' | 'failed'."""
