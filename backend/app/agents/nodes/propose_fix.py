"""propose_fix node — turns the diagnosis into the actions Argus may take."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.actions.intents import last_applied_fix
from app.actions.registry import ACTIONS
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.db.models import ActionIntent
from app.integrations.kubernetes import deployment_name_for

logger = logging.getLogger(__name__)

# Parameters that decide WHERE an action runs.  They always come from the
# incident, never from the diagnosis.
_TARGET_KEYS = frozenset({"deployment_name", "namespace"})


def _as_utc(value: datetime) -> datetime:
    """SQLite returns stored UTC times without a zone."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _held_back(deployment: str, minutes: int, last: ActionIntent) -> dict[str, Any]:
    fixed_at = _as_utc(last.finished_at or last.created_at)
    return {
        "reason": "cooldown",
        "fixed_at": fixed_at.isoformat(),
        "incident_id": last.incident_id,
        "action": last.action,
        "until": (fixed_at + timedelta(minutes=minutes)).isoformat(),
        "minutes": minutes,
        "note": (
            f"Not applied automatically: {deployment} was fixed at {fixed_at:%H:%M} UTC "
            f"({last.action}, incident {last.incident_id}); within {minutes} minutes of a "
            "fix a human decides."
        ),
    }


async def _cooldown(
    state: AgentState, settings: Settings, deployment: str, namespace: str
) -> dict[str, Any] | None:
    """Why the fix must wait for a human, or None: the Deployment was fixed by
    another incident within FIX_COOLDOWN_MINUTES.

    Checked only when fixes are real: a dry run writes nothing, so it neither
    starts a cooldown nor needs one.
    """
    minutes = settings.fix_cooldown_minutes
    if minutes == 0 or settings.dry_run:
        return None
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    incident_id = str(state.get("incident_id", ""))
    last = await asyncio.to_thread(last_applied_fix, namespace, deployment, since, incident_id)
    if last is None:
        return None
    held_back = _held_back(deployment, minutes, last)
    logger.info("propose_fix: held back by the cooldown: %s", held_back["note"])
    return held_back


def _pod_unseen(state: AgentState, deployment: str) -> dict[str, Any] | None:
    """Why the fix must wait for a human, or None: no pod could be seen for the
    alert, so Argus could not check the state of what it would change.

    It happens when the alert names a pod that no longer exists and the
    Deployment has no pod at that moment (it is being created or replaced),
    for example when Alertmanager delivers an alert that is no longer true.
    The evidence then holds at most the old pod's events; an automatic write
    on that is not justified, whatever the diagnosis says.
    """
    if (state.get("evidence") or {}).get("pod"):
        return None
    target = state.get("pod_name") or deployment
    held_back = {
        "reason": "pod_not_found",
        "note": (
            f"Not applied automatically: no pod of {deployment} could be seen for this "
            f"alert (it named {target}), so Argus could not check the app's state; "
            "a human decides."
        ),
    }
    logger.info("propose_fix: held back, no pod seen: %s", held_back["note"])
    return held_back


async def propose_fix(state: AgentState, settings: Settings) -> AgentState:
    """Build the list of proposed actions from the diagnosis.

    A diagnosis is a suggestion from an LLM or a rule engine, so nothing in it
    is trusted:

    - An action type that is not in the ACTIONS allowlist is dropped.
    - The risk recorded on each proposal is copied from the registry.
    - The target is forced to the incident's own Deployment and namespace.  A
      diagnosis cannot point a fix at another workload or namespace.

    - Every allowlisted action changes a Deployment.  When the cluster has no
      Deployment for the target, nothing is proposed at all.

    A diagnosis that proposes nothing (a healthy pod, an unknown failure) leads
    to an empty list; the graph then goes straight to ``summarize`` and no fix
    is attempted.  Unless the workload is healthy, the incident then ends
    ``escalated``: a human has to look at it.

    A fix that could run by itself waits for a human (the state gets
    ``held_back``, with a ``reason`` and a sentence saying why, and
    ``may_auto_apply`` then refuses, whatever the risk) when:

    - ``cooldown``: the Deployment was fixed by another incident within
      FIX_COOLDOWN_MINUTES (when, by which incident, until when);
    - ``pod_not_found``: no pod could be seen for the alert, so the state of
      what the fix would change is unknown.
    """
    logger.info("propose_fix: incident_id=%s", state.get("incident_id"))

    if state.get("deployment_missing"):
        logger.warning(
            "propose_fix: incident_id=%s has no Deployment to act on - proposing nothing",
            state.get("incident_id"),
        )
        return AgentState(proposed_actions=[])

    namespace = state.get("namespace", "")
    # collect_evidence resolves the owning Deployment; fall back to the same
    # rule if this node is ever run on a state without it.
    deployment_name = state.get("deployment_name") or deployment_name_for(
        state.get("pod_name", "")
    )
    diagnosis: dict[str, Any] = state.get("diagnosis") or {}

    proposed_actions: list[ProposedAction] = []
    for fix in diagnosis.get("proposed_actions", []):
        name = str(fix.get("type", ""))
        definition = ACTIONS.get(name)
        if definition is None:
            logger.warning("propose_fix: dropping action '%s' - not in the allowlist", name)
            continue
        extra = {
            key: value
            for key, value in (fix.get("parameters") or {}).items()
            if key not in _TARGET_KEYS
        }
        proposed_actions.append(
            ProposedAction(
                name=name,
                risk=definition.risk,
                params={**extra, "deployment_name": deployment_name, "namespace": namespace},
            )
        )

    logger.info(
        "propose_fix: proposed %d action(s): %s",
        len(proposed_actions),
        [a["name"] for a in proposed_actions],
    )

    result = AgentState(proposed_actions=proposed_actions)
    if proposed_actions:
        held_back = await _cooldown(state, settings, deployment_name, namespace)
        held_back = held_back or _pod_unseen(state, deployment_name)
        if held_back is not None:
            result["held_back"] = held_back
    return result
