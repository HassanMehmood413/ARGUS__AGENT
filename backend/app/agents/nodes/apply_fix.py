"""apply_fix node — runs the proposed remediation actions, one record each."""

from __future__ import annotations

import asyncio
import logging

from app.actions.intents import Claim, claim_intent, complete_intent
from app.actions.records import ActionRecord, now_iso
from app.actions.registry import (
    ApprovalRequiredError,
    execute_action,
    may_auto_apply,
    validate_action,
)
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.integrations.clients import Clients
from app.integrations.kubernetes import KubernetesClient

logger = logging.getLogger(__name__)

_DONE = frozenset({"dry_run", "applied"})
"""Record statuses after which the next action of the fix may run."""


async def apply_fix(
    state: AgentState, settings: Settings, clients: Clients | None = None
) -> AgentState:
    """Run every proposed action through the actions registry.

    Writes go to the Kubernetes client the graph was built with; without one
    ``execute_action`` builds the client for *settings*.

    Approval is re-checked here, independently of graph routing: the node
    refuses to run unless a human approved the fix or every proposed action
    qualifies for auto-approval.  This keeps the rule "medium and high risk
    always require human approval" true even if an edge is ever wired wrongly.

    With ``DRY_RUN=false`` each action is claimed before it is written
    (``app.actions.intents``), so it is written at most once for the incident:
    a second run finds the claim and reuses its record, or reports
    ``uncertain`` when the earlier run never finished.  A dry run claims
    nothing.

    ``execute_action`` returns a record for each action (``dry_run``,
    ``applied``, ``refused``, ``failed`` or ``uncertain``).  The node stops at
    the first action that was neither dry-run nor applied: a fix is one unit,
    and its next step is not run on a Deployment that did not take the
    previous one.  It sets ``action_results`` (the records) and
    ``fix_outcome`` (the status of the last record); ``summarize`` turns the
    outcome into the final status.  An exception from ``execute_action`` (a
    programming error, never a state of the cluster) fails the run and leaves
    the claim ``started``: whether the write was sent is then unknown.
    """
    incident_id = state.get("incident_id")
    logger.info("apply_fix: incident_id=%s", incident_id)

    proposed_actions = state.get("proposed_actions", [])
    approved_by_human = state.get("decision") == "approved"
    source = (state.get("diagnosis") or {}).get("source")
    held_back = bool(state.get("held_back"))
    if not approved_by_human and not may_auto_apply(
        proposed_actions, state.get("confidence", 0.0), settings, source, held_back
    ):
        raise ApprovalRequiredError([action["name"] for action in proposed_actions])
    if not settings.dry_run and not incident_id:
        raise ValueError("apply_fix needs the incident id to claim its actions before writing.")

    client = clients.kubernetes if clients is not None else None
    records: list[ActionRecord] = []
    # The fix was made for the Deployment as it was diagnosed.  Its approval can
    # come hours later; if the pod template changed in between, the first action
    # is refused.  A later action of the same fix follows Argus's own write,
    # whose new revision the cluster has not numbered yet, so it is not checked.
    expected_revision = _diagnosed_revision(state)
    for action in proposed_actions:
        logger.info("apply_fix: executing %s", action["name"])
        if settings.dry_run:
            record = await execute_action(action["name"], action["params"], settings, client)
        else:
            record = await _at_most_once(
                str(incident_id), action, settings, client, expected_revision
            )
        records.append(record)
        if record.status not in _DONE:
            break
        expected_revision = None

    result = AgentState(action_results=[r.model_dump(mode="json") for r in records])
    if records:
        result["fix_outcome"] = records[-1].status
    logger.info("apply_fix: outcome=%s", result.get("fix_outcome"))
    return result


def _diagnosed_revision(state: AgentState) -> int | None:
    """The revision the Deployment had in the evidence, or None when the
    evidence does not say (no Deployment was found, or its revision is unknown)."""
    deployment = (state.get("evidence") or {}).get("deployment") or {}
    revision = deployment.get("revision") if isinstance(deployment, dict) else None
    return revision if isinstance(revision, int) and revision > 0 else None


async def _at_most_once(
    incident_id: str,
    action: ProposedAction,
    settings: Settings,
    client: KubernetesClient | None,
    diagnosed_revision: int | None = None,
) -> ActionRecord:
    """Claim the action, write it if the claim is new, and complete the claim.

    The action is validated first, so a claim only ever exists for an action
    that was about to be written.
    """
    validate_action(action["name"], action["params"], settings)
    claim = await asyncio.to_thread(claim_intent, incident_id, action["name"], action["params"])
    if not claim.created:
        return _earlier(claim, action)
    record = await execute_action(
        action["name"], action["params"], settings, client, diagnosed_revision
    )
    await asyncio.to_thread(complete_intent, claim.intent_id, record)
    return record


def _earlier(claim: Claim, action: ProposedAction) -> ActionRecord:
    """The outcome of an action an earlier run of this incident already claimed.

    A finished claim has its record: an applied one is reused, a refused,
    failed or uncertain one is not retried.  A claim without a record is still
    ``started``: its run never finished.
    """
    if claim.record is not None:
        return claim.record
    params = action["params"]
    target = f"{params.get('deployment_name', 'the Deployment')} in {params.get('namespace')}"
    now = now_iso()
    message = (
        f"{action['name']} was already started for this incident by a run that did not "
        "finish (Argus may have stopped during the write), so the change may or may not "
        f"have been made. Check {target} before changing it again."
    )
    return ActionRecord(
        name=action["name"],
        params=dict(params),
        status="uncertain",
        message=message,
        started_at=now,
        finished_at=now,
    )
