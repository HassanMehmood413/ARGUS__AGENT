"""The record of one action: what Argus did, or would have done, and why not.

``execute_action`` returns an ``ActionRecord`` for every action it is asked to
run.  The record is kept in the agent state, in the event that announces it,
and (from P4-T02) in the incident, so the dashboard can show exactly what was
changed, field by field.

==========  ===================================================================
Status      Meaning
==========  ===================================================================
dry_run     ``DRY_RUN=true``: nothing was read or written.
applied     The cluster accepted the write.  ``before`` and ``after`` are set.
refused     Out of bounds against the live Deployment, or the Deployment is
            gone.  Nothing was written.
failed      The cluster rejected the write, or the Deployment could not be
            read before it.  Nothing was written.
uncertain   The write got no answer: it may or may not have been applied.
==========  ===================================================================
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from app.integrations.kubernetes import DeploymentSnapshot, FieldChange
from app.schemas import CamelModel

__all__ = ["ActionRecord", "ActionStatus", "now_iso"]

ActionStatus = Literal["dry_run", "applied", "refused", "failed", "uncertain"]


def now_iso() -> str:
    """The current time, UTC, ISO 8601."""
    return datetime.now(UTC).isoformat()


class ActionRecord(CamelModel):
    """One action, as it was run."""

    name: str
    params: dict[str, Any]
    """The parameters the action ran with, including the target, and for a
    rollback the revision it returned to."""

    status: ActionStatus
    message: str
    """One sentence for a human: what was done, or why nothing was."""

    before: DeploymentSnapshot | None = None
    """The live Deployment, read just before the write."""

    after: DeploymentSnapshot | None = None
    """The Deployment as the cluster answered the write."""

    changes: list[FieldChange] = []
    started_at: str
    finished_at: str
