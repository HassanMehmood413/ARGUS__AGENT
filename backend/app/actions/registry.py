"""Actions registry for Argus Agent.

Defines the allowlist of fix actions the agent may execute, the single source
of truth for each action's risk level, and the ``execute_action`` function
that enforces every safety invariant before dispatching.

Safety invariants enforced by execute_action (in order):
  1. Action name must be in ACTIONS allowlist → ActionNotAllowedError.
  2. Target namespace must be in settings.WATCHED_NAMESPACES → NamespaceNotWatchedError.
  3. If settings.DRY_RUN is true → a ``dry_run`` record.  No cluster call at all,
     not even a read.
  4. The parameters are complete and readable → InvalidActionParamsError.
  5. The live Deployment is read now; the action is checked against it
     (``app.actions.bounds.check_bounds``) → a ``refused`` record.
  6. One write, the Kubernetes client's → ``applied``, ``failed`` or ``uncertain``.

Steps 1, 2 and 4 raise: they catch a programming error, not a state of the
cluster.  Everything the cluster can answer is a record (``app.actions.records``).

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
from typing import Any, Literal

from app.actions.bounds import ActionRefusedError, as_int, check_bounds
from app.actions.records import ActionRecord, ActionStatus, now_iso
from app.config import AUTO_APPROVABLE_RISK_LEVELS, Settings
from app.integrations.clients import get_kubernetes_client
from app.integrations.kubernetes import (
    DeploymentSnapshot,
    KubernetesApiError,
    KubernetesClient,
    KubernetesTimeoutError,
    NamespaceNotWatchedError,
    RevisionNotFoundError,
    WriteOutcomeUnknownError,
    is_valid_object_name,
    parse_memory_quantity,
    snapshot_changes,
)
from app.integrations.redaction import redact_secrets

__all__ = [
    "ACTIONS",
    "ActionDef",
    "ActionNotAllowedError",
    "ApprovalReason",
    "ApprovalRequiredError",
    "InvalidActionParamsError",
    "NamespaceNotWatchedError",  # re-exported so callers import both errors from here
    "approval_reasons",
    "effective_risk",
    "execute_action",
    "highest_risk",
    "may_auto_apply",
    "should_auto_approve",
    "validate_action",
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
    """Raised when an allowlisted action is missing a parameter, or cannot read one."""

    def __init__(self, action_name: str, missing: str, problem: str | None = None) -> None:
        self.action_name = action_name
        self.missing = missing
        if problem is None:
            message = f"Action '{action_name}' requires parameter '{missing}'."
        else:
            message = f"Action '{action_name}': parameter '{missing}' {problem}."
        super().__init__(message)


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
    diagnosed_revision: int | None = None,
) -> ActionRecord:
    """Run one allowlisted action and return its record.

    Args:
        action_name: Must be a key in ACTIONS.
        params: Action parameters.  Must include ``"namespace"`` and
                ``"deployment_name"``.  Additional keys are action-specific
                (``"replicas"`` for scale_deployment; ``"container"`` and
                ``"memory_limit"`` for set_memory_limit; an optional
                ``"revision"`` for rollback_deployment, the previous one when
                it is missing).
        settings: Application settings (DRY_RUN, WATCHED_NAMESPACES, bounds).
        client: Kubernetes client to use: the application's client, passed
                down by the ``apply_fix`` node.  When omitted, the client for
                ``settings.kubernetes_mode`` is built.
        diagnosed_revision: The revision the Deployment had when Argus
                diagnosed it.  When the live Deployment is at another one, its
                pod template changed in between (somebody deployed, restarted
                or rolled it back while the fix waited for approval): the fix
                was made for what ran then, and it is refused.  None or 0: not
                known, not checked.

    Returns:
        An ``ActionRecord``.  With DRY_RUN=true its status is ``dry_run`` and
        its message ``would <action_name> <target> in <namespace>``; no cluster
        call is made.  Otherwise ``applied``, ``refused``, ``failed`` or
        ``uncertain`` (see ``app.actions.records``).

    Raises:
        ActionNotAllowedError: action_name is not in the allowlist.
        NamespaceNotWatchedError: namespace is outside WATCHED_NAMESPACES.
        InvalidActionParamsError: DRY_RUN=false and a parameter is missing or
            unreadable.  Raised before any cluster call.
    """
    started_at = now_iso()

    # 1 and 2. Allowlist and namespace guard.
    namespace = _watched_namespace(action_name, params, settings)

    # 3. Dry run: a record, and no cluster call at all.
    if settings.dry_run:
        target = params.get("deployment_name") or "unknown"
        message = f"would {action_name} {target} in {namespace}"
        logger.info("DRY_RUN execute_action: %s", message)
        return ActionRecord(
            name=action_name,
            params=dict(params),
            status="dry_run",
            message=message,
            started_at=started_at,
            finished_at=now_iso(),
        )

    # 4. Parameters, before anything is read.
    deployment, wanted = _validated(action_name, params)
    where = {"deployment_name": deployment, "namespace": namespace}
    kube = client or get_kubernetes_client(settings)

    def record(
        status: ActionStatus,
        message: str,
        written: Mapping[str, Any] = wanted,
        before: DeploymentSnapshot | None = None,
        after: DeploymentSnapshot | None = None,
    ) -> ActionRecord:
        result = ActionRecord(
            name=action_name,
            params={**where, **written},
            status=status,
            message=message,
            before=before,
            after=after,
            changes=snapshot_changes(before, after),
            started_at=started_at,
            finished_at=now_iso(),
        )
        log = logger.info if status == "applied" else logger.warning
        log("execute_action: %s %s/%s: %s: %s", action_name, namespace, deployment, status, message)
        return result

    # 5. The live Deployment, and the bounds against it.
    try:
        before = await kube.read_snapshot(deployment, namespace)
        revisions = (
            [rs.revision for rs in await kube.get_replicasets(namespace, deployment)]
            if action_name == "rollback_deployment" and before is not None
            else []
        )
    except (KubernetesApiError, KubernetesTimeoutError) as exc:
        return record(
            "failed",
            f"Could not read {deployment} in {namespace} before changing it, so nothing "
            f"was changed: {_detail(exc)}",
        )
    if before is None:
        return record(
            "refused",
            f"Deployment {deployment} no longer exists in {namespace}; nothing was changed.",
        )
    if diagnosed_revision and before.revision and before.revision != diagnosed_revision:
        # A rollback to "the previous revision" would otherwise return to the
        # broken release that a person has just replaced.
        return record(
            "refused",
            f"{deployment} changed after Argus diagnosed it: it was at revision "
            f"{diagnosed_revision} and is at revision {before.revision} now. The fix was "
            "made for what was running then, so it was not applied. Nothing was changed.",
            before=before,
        )
    try:
        resolved = check_bounds(action_name, wanted, before, revisions, settings)
    except ActionRefusedError as exc:
        return record("refused", f"{exc.reason} Nothing was changed.", before=before)

    # 6. The write.
    try:
        after = await _write(kube, action_name, deployment, namespace, resolved)
    except RevisionNotFoundError as exc:
        return record("refused", f"{exc} Nothing was changed.", resolved, before=before)
    except WriteOutcomeUnknownError as exc:
        return record(
            "uncertain",
            f"{_detail(exc)} Check {deployment} in {namespace} before changing it again.",
            resolved,
            before=before,
        )
    except (KubernetesApiError, KubernetesTimeoutError) as exc:
        return record(
            "failed", f"{action_name} was not applied: {_detail(exc)}", resolved, before=before
        )
    return record(
        "applied",
        _applied_message(action_name, deployment, namespace, resolved, before),
        resolved,
        before=before,
        after=after,
    )


def validate_action(action_name: str, params: Mapping[str, Any], settings: Settings) -> None:
    """Raise what ``execute_action`` would raise before any cluster call.

    The allowlist, the namespace guard and the parameters (steps 1, 2 and 4),
    so ``apply_fix`` claims an action only when it is about to be written.
    """
    _watched_namespace(action_name, params, settings)
    _validated(action_name, params)


def _watched_namespace(action_name: str, params: Mapping[str, Any], settings: Settings) -> str:
    """Steps 1 and 2: the action is allowlisted and its namespace is watched."""
    if action_name not in ACTIONS:
        raise ActionNotAllowedError(action_name)
    namespace = params.get("namespace")
    if not isinstance(namespace, str) or namespace not in settings.watched_namespaces:
        raise NamespaceNotWatchedError(str(namespace), settings.watched_namespaces)
    return namespace


def _detail(exc: Exception) -> str:
    """An error from the cluster, safe to show and to store."""
    return redact_secrets(str(exc))


def _required(params: Mapping[str, Any], key: str, action_name: str) -> Any:
    value = params.get(key)
    if value is None or value == "":
        raise InvalidActionParamsError(action_name, key)
    return value


def _validated(action_name: str, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The target Deployment and the action's own parameters, read and typed."""
    deployment = str(_required(params, "deployment_name", action_name))
    if not is_valid_object_name(deployment):
        raise InvalidActionParamsError(
            action_name, "deployment_name", "is not a valid Kubernetes object name"
        )

    if action_name == "rollback_deployment":
        raw = params.get("revision")
        revision = 0 if raw is None or raw == "" else as_int(raw)
        if revision is None or revision < 0:
            raise InvalidActionParamsError(action_name, "revision", "is not a revision number")
        return deployment, {"revision": revision}
    if action_name == "scale_deployment":
        replicas = as_int(_required(params, "replicas", action_name))
        if replicas is None or replicas < 0:
            raise InvalidActionParamsError(action_name, "replicas", "is not a number of replicas")
        return deployment, {"replicas": replicas}
    if action_name == "set_memory_limit":
        container = str(_required(params, "container", action_name)).strip()
        limit = str(_required(params, "memory_limit", action_name)).strip()
        amount = parse_memory_quantity(limit)
        if not container:
            raise InvalidActionParamsError(action_name, "container")
        if amount is None or amount <= 0:
            raise InvalidActionParamsError(
                action_name, "memory_limit", "is not a memory quantity such as 128Mi"
            )
        return deployment, {"container": container, "memory_limit": limit}
    return deployment, {}


async def _write(
    client: KubernetesClient,
    action_name: str,
    deployment: str,
    namespace: str,
    params: Mapping[str, Any],
) -> DeploymentSnapshot:
    """Call the KubernetesClient write method that implements *action_name*."""
    if action_name == "restart_deployment":
        return await client.restart_deployment(deployment, namespace)
    if action_name == "rollback_deployment":
        return await client.rollback_deployment(
            deployment, namespace, revision=int(params["revision"])
        )
    if action_name == "scale_deployment":
        return await client.scale_deployment(
            deployment, namespace, replicas=int(params["replicas"])
        )
    if action_name == "set_memory_limit":
        return await client.set_memory_limit(
            deployment,
            namespace,
            container=str(params["container"]),
            memory_limit=str(params["memory_limit"]),
        )
    # Unreachable: the allowlist check in execute_action runs first.
    raise ActionNotAllowedError(action_name)  # pragma: no cover


def _applied_message(
    action_name: str,
    deployment: str,
    namespace: str,
    params: Mapping[str, Any],
    before: DeploymentSnapshot,
) -> str:
    """What the write did, in one sentence."""
    if action_name == "restart_deployment":
        return f"Started a rolling restart of {deployment} in {namespace}."
    if action_name == "rollback_deployment":
        return (
            f"Rolled {deployment} in {namespace} back to the pod template of revision "
            f"{params['revision']}."
        )
    if action_name == "scale_deployment":
        return (
            f"Scaled {deployment} in {namespace} from {before.replicas} to "
            f"{params['replicas']} replicas."
        )
    container = str(params["container"])
    spec = before.container(container)
    old = spec.memory_limit if spec is not None else None
    return (
        f"Raised the memory limit of container {container} of {deployment} in {namespace} "
        f"from {old} to {params['memory_limit']}."
    )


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


ApprovalReasonKind = Literal[
    "held_back",
    "fallback",
    "nothing_proposed",
    "not_allowlisted",
    "risk",
    "risk_not_automatic",
    "confidence",
]


@dataclass(frozen=True)
class ApprovalReason:
    """One reason why a fix waits for a human (see ``approval_reasons``)."""

    kind: ApprovalReasonKind
    action: str | None = None
    """The action the reason is about, for ``not_allowlisted``, ``risk`` and
    ``risk_not_automatic``."""
    risk: str | None = None


def approval_reasons(
    proposed_actions: Sequence[Mapping[str, Any]],
    confidence: float,
    settings: Settings,
    source: str | None = None,
    held_back: bool = False,
) -> list[ApprovalReason]:
    """Every reason why these actions wait for a human; empty when they may run
    by themselves.

    This is the routing rule itself: ``may_auto_apply`` is ``not
    approval_reasons(...)``, so a message that gives these reasons
    (``app.integrations.messages``) can never give one the router did not use.

    - ``held_back``: held back by the cooldown (the Deployment was fixed within
      FIX_COOLDOWN_MINUTES) or because no pod of the app could be seen
    - ``fallback``: the LLM failed and the built-in rules stood in; a human
      approves, whatever CONFIDENCE_THRESHOLD is
    - ``nothing_proposed``: the list is empty
    - ``not_allowlisted``: an action that is not in ``ACTIONS``
    - ``risk``: an action whose effective risk is above the hard floor
      (medium, high): always a human
    - ``risk_not_automatic``: a low-risk action, but AUTO_APPROVE_RISK_LEVELS
      leaves it out
    - ``confidence``: below CONFIDENCE_THRESHOLD

    The severity of the incident is not an argument: it never changes the route.
    """
    reasons: list[ApprovalReason] = []
    if held_back:
        reasons.append(ApprovalReason("held_back"))
    if source == "fallback":
        reasons.append(ApprovalReason("fallback"))
    if not proposed_actions:
        reasons.append(ApprovalReason("nothing_proposed"))
    for action in proposed_actions:
        name = str(action.get("name", ""))
        risk = effective_risk(name, action.get("risk"))
        if risk is None:
            reasons.append(ApprovalReason("not_allowlisted", action=name))
        elif risk not in AUTO_APPROVABLE_RISK_LEVELS:
            reasons.append(ApprovalReason("risk", action=name, risk=risk))
        elif risk not in settings.auto_approve_risk_levels:
            reasons.append(ApprovalReason("risk_not_automatic", action=name, risk=risk))
    # Written as in should_auto_approve, so a NaN confidence is never automatic either.
    if proposed_actions and not confidence >= settings.confidence_threshold:
        reasons.append(ApprovalReason("confidence"))
    return reasons


def may_auto_apply(
    proposed_actions: Sequence[Mapping[str, Any]],
    confidence: float,
    settings: Settings,
    source: str | None = None,
    held_back: bool = False,
) -> bool:
    """Return True only when EVERY proposed action may run without a human.

    False when there is any reason in ``approval_reasons``: the fix is held
    back, the diagnosis is a fallback, the list is empty, an action is not
    allowlisted, or an action's effective risk fails ``should_auto_approve``.
    """
    return not approval_reasons(proposed_actions, confidence, settings, source, held_back)
