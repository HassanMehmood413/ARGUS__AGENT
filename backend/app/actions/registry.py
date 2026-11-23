"""Actions registry for Argus Agent.

Defines the allowlist of fix actions the agent may execute, the single source
of truth for each action's risk level, and the ``execute_action`` function
that enforces every safety invariant before dispatching.

Safety invariants enforced by execute_action (in order):
  1. Action name must be in ACTIONS allowlist → ActionNotAllowedError.
  2. Target namespace must be in settings.WATCHED_NAMESPACES → NamespaceNotWatchedError.
  3. If settings.DRY_RUN is true → return a dry-run result dict (never raises,
     never calls the Kubernetes client).
  4. Dispatch to the matching KubernetesClient write method.

In this phase the client's write methods are stubs that raise
``NotImplementedError`` ("real writes arrive in Phase 4"), so with
``DRY_RUN=false`` an action fails loudly instead of reporting a fix that was
never made.

The Kubernetes client's own DryRunError is a last-resort backstop that normal
flow must never reach.  It exists only to catch programming errors where step 3
is bypassed.

Approval rule
-------------
``may_auto_apply`` is the one place that decides whether a set of proposed
actions may run without a human.  The graph router and the ``apply_fix`` node
both call it.  An action's risk always comes from this registry; a proposal can
raise it but can never lower it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.config import AUTO_APPROVABLE_RISK_LEVELS, Settings
from app.integrations.clients import get_kubernetes_client
from app.integrations.kubernetes import KubernetesClient, NamespaceNotWatchedError

__all__ = [
    "ACTIONS",
    "ActionDef",
    "ActionNotAllowedError",
    "ApprovalRequiredError",
    "InvalidActionParamsError",
    "NamespaceNotWatchedError",  # re-exported so callers import both errors from here
    "effective_risk",
    "execute_action",
    "highest_risk",
    "may_auto_apply",
    "should_auto_approve",
]

logger = logging.getLogger(__name__)

# Higher number = more dangerous.
_RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}


# ── Exceptions ────────────────────────────────────────────────────────────────


class ActionNotAllowedError(Exception):
    """Raised when the requested action is not in the ACTIONS allowlist."""

    def __init__(self, action_name: str) -> None:
        self.action_name = action_name
        allowed = list(ACTIONS.keys())
        super().__init__(
            f"Action '{action_name}' is not in the allowlist. "
            f"Allowed actions: {allowed}"
        )


class InvalidActionParamsError(ValueError):
    """Raised when an allowlisted action is missing a parameter it needs."""

    def __init__(self, action_name: str, missing: str) -> None:
        self.action_name = action_name
        self.missing = missing
        super().__init__(f"Action '{action_name}' requires parameter '{missing}'.")


class ApprovalRequiredError(Exception):
    """Raised when a fix is about to run without the approval it needs."""

    def __init__(self, action_names: Sequence[str]) -> None:
        self.action_names = list(action_names)
        super().__init__(
            f"Refusing to apply {self.action_names}: these actions need human "
            "approval and no approval was recorded."
        )


# ── ActionDef ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ActionDef:
    """Metadata for a single allowlisted action.

    ``requires_approval`` is derived at runtime from the action's risk level
    and ``settings.AUTO_APPROVE_RISK_LEVELS``; it is not stored here because
    it depends on configuration.  Use ``needs_approval(settings)`` instead.
    """

    name: str
    description: str
    risk: str  # "low" | "medium" | "high"

    def needs_approval(self, settings: Settings) -> bool:
        """Return True when this action can never be auto-approved."""
        return not should_auto_approve(self.risk, 1.0, settings)


# ── Allowlist ─────────────────────────────────────────────────────────────────

ACTIONS: dict[str, ActionDef] = {
    "restart_deployment": ActionDef(
        name="restart_deployment",
        description="Trigger a rolling restart of the deployment by patching its "
                    "pod template annotation. Clears transient state without changing "
                    "replicas or image.",
        risk="low",
    ),
    "rollback_deployment": ActionDef(
        name="rollback_deployment",
        description="Roll the deployment back to the previous revision using the "
                    "Kubernetes rollout history.",
        risk="medium",
    ),
    "scale_deployment": ActionDef(
        name="scale_deployment",
        description="Adjust the replica count of the deployment.",
        risk="low",
    ),
    "set_memory_limit": ActionDef(
        name="set_memory_limit",
        description="Patch the memory limit on a named container within the deployment.",
        risk="medium",
    ),
}


# ── execute_action ────────────────────────────────────────────────────────────


async def execute_action(
    action_name: str,
    params: Mapping[str, Any],
    settings: Settings,
    client: KubernetesClient | None = None,
) -> dict[str, Any]:
    """Execute an allowlisted action, enforcing all safety invariants.

    Args:
        action_name: Must be a key in ACTIONS.
        params: Action parameters.  Must include ``"namespace"`` and
                ``"deployment_name"``.  Additional keys are action-specific
                (``"replicas"`` for scale_deployment; ``"container"`` and
                ``"memory_limit"`` for set_memory_limit).
        settings: Application settings (DRY_RUN and WATCHED_NAMESPACES).
        client: Kubernetes client to dispatch to: the application's client,
                passed down by the ``apply_fix`` node.  When omitted, the client
                for ``settings.kubernetes_mode`` is built; tests pass a spy.

    Returns:
        When DRY_RUN=true::

            {"status": "dry_run", "message": "would <action_name> <target> in <namespace>"}

        When DRY_RUN=false, whatever the Kubernetes client write returns.

    Raises:
        ActionNotAllowedError: action_name is not in the allowlist.
        NamespaceNotWatchedError: namespace is outside WATCHED_NAMESPACES.
        InvalidActionParamsError: DRY_RUN=false and a required parameter is missing.
        NotImplementedError: DRY_RUN=false in this phase (real writes arrive in Phase 4).
    """
    # 1. Allowlist check.
    if action_name not in ACTIONS:
        raise ActionNotAllowedError(action_name)

    # 2. Namespace guard.
    namespace = params.get("namespace")
    if not isinstance(namespace, str) or namespace not in settings.watched_namespaces:
        raise NamespaceNotWatchedError(str(namespace), settings.watched_namespaces)

    # 3. Dry-run early return — never contacts the Kubernetes client.
    if settings.dry_run:
        target = params.get("deployment_name") or "unknown"
        message = f"would {action_name} {target} in {namespace}"
        logger.info("DRY_RUN execute_action: %s", message)
        return {"status": "dry_run", "message": message}

    # 4. Dispatch to the Kubernetes client.
    logger.info("execute_action: %s params=%s", action_name, dict(params))
    return await _dispatch(
        action_name, params, namespace, client or get_kubernetes_client(settings)
    )


def _required(params: Mapping[str, Any], key: str, action_name: str) -> Any:
    value = params.get(key)
    if value is None or value == "":
        raise InvalidActionParamsError(action_name, key)
    return value


async def _dispatch(
    action_name: str,
    params: Mapping[str, Any],
    namespace: str,
    client: KubernetesClient,
) -> dict[str, Any]:
    """Call the KubernetesClient write method that implements *action_name*."""
    deployment = str(_required(params, "deployment_name", action_name))

    if action_name == "restart_deployment":
        return await client.restart_deployment(deployment, namespace)
    if action_name == "rollback_deployment":
        return await client.rollback_deployment(
            deployment, namespace, revision=int(params.get("revision", 0))
        )
    if action_name == "scale_deployment":
        replicas = int(_required(params, "replicas", action_name))
        return await client.scale_deployment(deployment, namespace, replicas=replicas)
    if action_name == "set_memory_limit":
        return await client.set_memory_limit(
            deployment,
            namespace,
            container=str(_required(params, "container", action_name)),
            memory_limit=str(_required(params, "memory_limit", action_name)),
        )
    # Unreachable: the allowlist check in execute_action runs first.
    raise ActionNotAllowedError(action_name)  # pragma: no cover


# ── Approval rule (used by the agent graph and the apply_fix node) ────────────


def should_auto_approve(risk: str, confidence: float, settings: Settings) -> bool:
    """Return True when an action of this risk may skip human approval.

    All three conditions must hold:
      - confidence >= settings.CONFIDENCE_THRESHOLD
      - risk is in settings.AUTO_APPROVE_RISK_LEVELS
      - risk is in AUTO_APPROVABLE_RISK_LEVELS (hard floor: only "low")

    The third check repeats what the settings validator already enforces, so
    the steering rule "medium and high risk always require human approval"
    holds even if a Settings object is mutated after it was loaded.
    """
    return (
        confidence >= settings.confidence_threshold
        and risk in settings.auto_approve_risk_levels
        and risk in AUTO_APPROVABLE_RISK_LEVELS
    )


def effective_risk(action_name: str, declared_risk: str | None = None) -> str | None:
    """Return the risk to use for *action_name*, or None if it is not allowlisted.

    The registry is authoritative.  A proposal may declare a *higher* risk than
    the registry (it is honoured), never a lower one.  A declared risk that is
    not a known level is treated as "high".
    """
    definition = ACTIONS.get(action_name)
    if definition is None:
        return None
    if declared_risk is None:
        return definition.risk
    declared = declared_risk if declared_risk in _RISK_ORDER else "high"
    if _RISK_ORDER[declared] > _RISK_ORDER[definition.risk]:
        return declared
    return definition.risk


def highest_risk(proposed_actions: Sequence[Mapping[str, Any]]) -> str | None:
    """Return the most dangerous effective risk among *proposed_actions*.

    Returns None for an empty list.  An action that is not allowlisted counts
    as "high".
    """
    risks = [
        effective_risk(str(action.get("name", "")), action.get("risk")) or "high"
        for action in proposed_actions
    ]
    return max(risks, key=_RISK_ORDER.__getitem__) if risks else None


def may_auto_apply(
    proposed_actions: Sequence[Mapping[str, Any]],
    confidence: float,
    settings: Settings,
    source: str | None = None,
) -> bool:
    """Return True only when EVERY proposed action may run without a human.

    False when the diagnosis is a fallback (the LLM failed and the built-in
    rules stood in: a human approves, whatever CONFIDENCE_THRESHOLD is), when
    the list is empty, when any action is not allowlisted, or when any
    action's effective risk fails ``should_auto_approve``.

    The severity of the incident is not an argument: it never changes the route.
    """
    if source == "fallback":
        return False
    if not proposed_actions:
        return False
    for action in proposed_actions:
        risk = effective_risk(str(action.get("name", "")), action.get("risk"))
        if risk is None or not should_auto_approve(risk, confidence, settings):
            return False
    return True
