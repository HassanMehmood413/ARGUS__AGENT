"""Actions registry for Argus Agent.

Defines the allowlist of fix actions the agent may execute, and the
``execute_action`` function that enforces every safety invariant before
dispatching.

Safety invariants enforced by execute_action (in order):
  1. Action name must be in ACTIONS allowlist → ActionNotAllowedError.
  2. Target namespace must be in settings.WATCHED_NAMESPACES → NamespaceNotWatchedError.
  3. If settings.DRY_RUN is true → return a dry-run result dict (never raises,
     never calls the Kubernetes client).
  4. Dispatch to the stub implementation.

The Kubernetes client's own DryRunError is a last-resort backstop that normal
flow must never reach.  It exists only to catch programming errors where step 3
is bypassed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings

# Re-export so callers can import both errors from one place.
from app.integrations.kubernetes import NamespaceNotWatchedError  # noqa: F401

logger = logging.getLogger(__name__)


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
        """Return True when this action's risk is not in AUTO_APPROVE_RISK_LEVELS."""
        return self.risk not in settings.auto_approve_risk_levels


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


def execute_action(
    action_name: str,
    params: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    """Execute an allowlisted action, enforcing all safety invariants.

    Args:
        action_name: Must be a key in ACTIONS.
        params: Action parameters.  Must include ``"namespace"`` and
                ``"deployment_name"`` at minimum.  Additional keys are
                action-specific (e.g. ``"replicas"`` for scale_deployment).
        settings: Application settings used for DRY_RUN, WATCHED_NAMESPACES,
                  and AUTO_APPROVE_RISK_LEVELS checks.

    Returns:
        A result dict.  When DRY_RUN=true the dict has the shape::

            {"status": "dry_run", "message": "would <action_name> <target>"}

        When DRY_RUN=false the dict is whatever the stub implementation returns.

    Raises:
        ActionNotAllowedError: action_name is not in the allowlist.
        NamespaceNotWatchedError: namespace is outside WATCHED_NAMESPACES.
    """
    # 1. Allowlist check.
    if action_name not in ACTIONS:
        raise ActionNotAllowedError(action_name)

    # 2. Namespace guard.
    namespace: str = params.get("namespace", "")
    if namespace not in settings.watched_namespaces:
        raise NamespaceNotWatchedError(namespace, settings.watched_namespaces)

    # 3. Dry-run early return — never contacts the Kubernetes client.
    if settings.dry_run:
        target = params.get("deployment_name", params.get("target", "unknown"))
        message = f"would {action_name} {target} in {namespace}"
        logger.info("DRY_RUN execute_action: %s", message)
        return {"status": "dry_run", "message": message}

    # 4. Dispatch to stub implementation.
    logger.info("execute_action: %s params=%s", action_name, params)
    return _dispatch(action_name, params, settings)


def _dispatch(
    action_name: str,
    params: dict[str, Any],
    settings: Settings,  # noqa: ARG001  (will be used in real implementations)
) -> dict[str, Any]:
    """Stub dispatcher — returns a placeholder result for every action.

    Real implementations that call the Kubernetes client will be added in a
    later phase when DRY_RUN=false is supported end-to-end.
    """
    deployment = params.get("deployment_name", "unknown")
    namespace = params.get("namespace", "unknown")

    if action_name == "restart_deployment":
        return {
            "status": "restarted",
            "deployment": deployment,
            "namespace": namespace,
        }
    if action_name == "rollback_deployment":
        return {
            "status": "rolled_back",
            "deployment": deployment,
            "namespace": namespace,
            "revision": params.get("revision", 0),
        }
    if action_name == "scale_deployment":
        return {
            "status": "scaled",
            "deployment": deployment,
            "namespace": namespace,
            "replicas": params.get("replicas", 1),
        }
    if action_name == "set_memory_limit":
        return {
            "status": "patched",
            "deployment": deployment,
            "namespace": namespace,
            "container": params.get("container", "app"),
            "memory_limit": params.get("memory_limit", "256Mi"),
        }
    # Should never reach here because the allowlist check runs first.
    raise ActionNotAllowedError(action_name)  # pragma: no cover


# ── Routing helper (used by the agent graph) ──────────────────────────────────


def should_auto_approve(risk: str, confidence: float, settings: Settings) -> bool:
    """Return True when the graph may skip human approval for this action.

    Both conditions must hold:
      - confidence >= settings.CONFIDENCE_THRESHOLD
      - risk is in settings.AUTO_APPROVE_RISK_LEVELS

    This is the single source of truth for the routing rule so both the graph
    and the Hypothesis tests call the same function.
    """
    return (
        confidence >= settings.confidence_threshold
        and risk in settings.auto_approve_risk_levels
    )
