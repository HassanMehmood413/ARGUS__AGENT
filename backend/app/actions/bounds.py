"""Bounds against the live Deployment, checked right before a write.

The guardrails bound every action against the evidence, and the evidence can
be minutes old by the time a human approves the fix.  ``check_bounds`` repeats
those bounds against the Deployment as it is now, read a moment before the
write, so a fix never goes further than one step from what is really running:

=====================  =========================================================
Action                 Refused when, against the live Deployment
=====================  =========================================================
set_memory_limit       the container does not exist; its current limit is not
                       known; the new limit is not above it, is more than twice
                       it, or is above MAX_MEMORY_LIMIT
scale_deployment       the new count is not above the current one, is more than
                       twice it, or is outside MIN_REPLICAS..MAX_REPLICAS
rollback_deployment    no earlier revision exists; a named revision is not an
                       earlier one
restart_deployment     never here (the guardrails already refused a crash loop)
=====================  =========================================================

A refusal is not a failure of Argus: the Deployment changed after the evidence
was taken, and a human has to look again.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.config import Settings
from app.integrations.kubernetes import DeploymentSnapshot, parse_memory_quantity

__all__ = ["ActionRefusedError", "as_int", "check_bounds"]


class ActionRefusedError(Exception):
    """The action is out of bounds against the live Deployment; nothing was written."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def as_int(value: Any) -> int | None:
    """An integer from a proposal, or None.  ``True`` is not a number here."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        digits = value.strip()
        if digits.isdecimal():
            try:
                return int(digits)
            except ValueError:
                return None
    return None


def _memory(
    params: Mapping[str, Any], before: DeploymentSnapshot, settings: Settings
) -> dict[str, Any]:
    container, limit = str(params["container"]), str(params["memory_limit"])
    spec = before.container(container)
    if spec is None:
        raise ActionRefusedError(
            f"Container {container} is no longer a container of {before.name}."
        )
    current = parse_memory_quantity(spec.memory_limit)
    if current is None or current <= 0:
        raise ActionRefusedError(
            f"Container {container} of {before.name} has no readable memory limit now, so "
            "a safe increase cannot be checked."
        )
    wanted = parse_memory_quantity(limit)
    ceiling = parse_memory_quantity(settings.max_memory_limit)
    if wanted is None or wanted <= current:
        raise ActionRefusedError(
            f"The memory limit of container {container} of {before.name} is already "
            f"{spec.memory_limit}; {limit} would not raise it."
        )
    if wanted > 2 * current:
        raise ActionRefusedError(
            f"{limit} is more than twice the memory limit container {container} of "
            f"{before.name} has now ({spec.memory_limit}); one fix at most doubles it."
        )
    if ceiling is None or wanted > ceiling:
        raise ActionRefusedError(f"{limit} is above MAX_MEMORY_LIMIT={settings.max_memory_limit}.")
    return {"container": container, "memory_limit": limit}


def _scale(
    params: Mapping[str, Any], before: DeploymentSnapshot, settings: Settings
) -> dict[str, Any]:
    replicas, current = int(params["replicas"]), before.replicas
    if current <= 0:
        raise ActionRefusedError(
            f"{before.name} is scaled to zero; Argus does not start a stopped Deployment."
        )
    if replicas <= current:
        raise ActionRefusedError(
            f"{before.name} runs {current} replica(s) now; Argus only scales up, and "
            f"{replicas} is not more."
        )
    if replicas > 2 * current:
        raise ActionRefusedError(
            f"{replicas} replicas is more than twice the {current} {before.name} runs now; "
            "one fix at most doubles them."
        )
    if not settings.min_replicas <= replicas <= settings.max_replicas:
        raise ActionRefusedError(
            f"{replicas} replicas is outside MIN_REPLICAS={settings.min_replicas} to "
            f"MAX_REPLICAS={settings.max_replicas}."
        )
    return {"replicas": replicas}


def _rollback(
    params: Mapping[str, Any], before: DeploymentSnapshot, revisions: Iterable[int]
) -> dict[str, Any]:
    earlier = sorted({r for r in revisions if 0 < r < before.revision}, reverse=True)
    if not earlier:
        raise ActionRefusedError(
            f"{before.name} has no earlier revision to return to (it is at revision "
            f"{before.revision})."
        )
    requested = int(params.get("revision") or 0)
    if requested and requested not in earlier:
        listed = ", ".join(str(r) for r in earlier)
        raise ActionRefusedError(
            f"Revision {requested} is not an earlier revision of {before.name} (it is at "
            f"revision {before.revision}; earlier revisions: {listed})."
        )
    return {"revision": requested or earlier[0]}


def check_bounds(
    action: str,
    params: Mapping[str, Any],
    before: DeploymentSnapshot,
    revisions: Iterable[int],
    settings: Settings,
) -> dict[str, Any]:
    """Check *action* against the live Deployment *before*; return what to write.

    *params* are the action's parameters, already validated for type
    (``execute_action`` does that); *revisions* are the revisions of the
    Deployment's ReplicaSets, needed only for a rollback.  The result is the
    parameters the write uses: for a rollback without a revision, the
    revision it returns to.

    Raises ``ActionRefusedError`` with a reason a human can read.
    """
    if action == "set_memory_limit":
        return _memory(params, before, settings)
    if action == "scale_deployment":
        return _scale(params, before, settings)
    if action == "rollback_deployment":
        return _rollback(params, before, revisions)
    if action == "restart_deployment":
        return {}
    raise ValueError(f"No bounds are defined for action {action!r}")
