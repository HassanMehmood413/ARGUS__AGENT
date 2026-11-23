"""At most one write per action of an incident.

``apply_fix`` claims each action before it writes it and completes the claim
afterwards.  A claim is a row of ``action_intent`` with a unique constraint on
(incident, action), inserted before anything reaches the cluster.  Whatever
happens next (the graph resumed twice, a second run, Argus restarted in the
middle of the write), no second write of that action can follow:

=================  ============================================================
The claim finds    What ``apply_fix`` does
=================  ============================================================
no row             inserts it (``started``), writes, completes it
``applied``        no write; the stored record is reused, the fix counts as
                   applied
``started``        no write; an earlier run claimed it and never finished
                   (Argus stopped during the write), so the change may or may
                   not have been made: ``uncertain``, a human has to look
``refused``,       no write; not retried
``failed``,
``uncertain``
=================  ============================================================

A dry run claims nothing: it writes nothing, so there is nothing to protect.

The functions are blocking (one short SQLite transaction each); a run calls
them through ``asyncio.to_thread``, like all its database work.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select, update

import app.db.session as db_session_module
from app.actions.records import ActionRecord
from app.db.models import ActionIntent, IntentStatus

__all__ = [
    "Claim",
    "claim_intent",
    "complete_intent",
    "intents_of",
    "last_applied_fix",
    "record_of",
]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Claim:
    """The answer to a claim: a new row, or the one an earlier run left."""

    intent_id: int
    created: bool
    """True when this claim inserted the row: the caller may write."""

    status: IntentStatus
    record: ActionRecord | None
    """The record of the earlier run, when it finished."""


def _id(intent: ActionIntent) -> int:
    if intent.id is None:  # only before the row is stored
        raise RuntimeError("The intent has no id: it was not stored.")
    return intent.id


def record_of(intent: ActionIntent) -> ActionRecord | None:
    """The stored record of an intent, or None while it is unfinished."""
    return ActionRecord.model_validate_json(intent.record) if intent.record else None


def claim_intent(incident_id: str, action: str, params: Mapping[str, Any]) -> Claim:
    """Claim *action* for *incident_id* before it is written.

    Inserts a ``started`` row.  When the incident already has a row for the
    action, nothing is inserted and that row is returned (``created`` False):
    the caller must not write.
    """
    intent = ActionIntent(
        incident_id=incident_id,
        action=action,
        namespace=str(params.get("namespace", "")),
        deployment_name=str(params.get("deployment_name", "")),
        params=json.dumps(dict(params), sort_keys=True, default=str),
    )
    with Session(db_session_module.engine) as session:
        session.add(intent)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
        else:
            session.refresh(intent)
            logger.info("intent %d claimed: %s for incident %s", _id(intent), action, incident_id)
            return Claim(_id(intent), created=True, status=IntentStatus.started, record=None)

        existing = session.exec(
            select(ActionIntent).where(
                col(ActionIntent.incident_id) == incident_id, col(ActionIntent.action) == action
            )
        ).one()
        logger.warning(
            "intent %d for %s of incident %s exists (%s): no second write",
            _id(existing),
            action,
            incident_id,
            existing.status.value,
        )
        return Claim(
            _id(existing), created=False, status=existing.status, record=record_of(existing)
        )


def complete_intent(intent_id: int, record: ActionRecord) -> None:
    """Store how the claimed action ended.

    The intent's status becomes the record's (``applied``, ``refused``,
    ``failed`` or ``uncertain``).  Only a ``started`` intent can be completed,
    and only once.
    """
    if record.status == "dry_run":
        raise ValueError("A dry run claims no intent, so it cannot complete one.")
    with Session(db_session_module.engine) as session:
        result = session.exec(
            update(ActionIntent)
            .where(
                col(ActionIntent.id) == intent_id,
                col(ActionIntent.status) == IntentStatus.started,
            )
            .values(
                status=IntentStatus(record.status),
                record=record.model_dump_json(),
                finished_at=datetime.now(UTC),
            )
        )
        session.commit()
    if result.rowcount != 1:
        raise RuntimeError(f"Intent {intent_id} is not a started intent; it was not completed.")
    logger.info("intent %d completed: %s", intent_id, record.status)


def intents_of(incident_id: str) -> list[ActionIntent]:
    """The intents of an incident, in the order they were claimed."""
    with Session(db_session_module.engine) as session:
        return list(
            session.exec(
                select(ActionIntent)
                .where(col(ActionIntent.incident_id) == incident_id)
                .order_by(col(ActionIntent.id))
            ).all()
        )


def last_applied_fix(
    namespace: str, deployment_name: str, since: datetime, other_than: str
) -> ActionIntent | None:
    """The newest action applied to the Deployment since *since* by an incident
    other than *other_than*, or None.

    The history the cooldown reads.  Only applied actions count: a refused,
    failed or uncertain one changed nothing that could need a pause, and a dry
    run claims nothing.
    """
    with Session(db_session_module.engine) as session:
        return session.exec(
            select(ActionIntent)
            .where(
                col(ActionIntent.status) == IntentStatus.applied,
                col(ActionIntent.namespace) == namespace,
                col(ActionIntent.deployment_name) == deployment_name,
                col(ActionIntent.incident_id) != other_than,
                col(ActionIntent.finished_at) >= since,
            )
            .order_by(col(ActionIntent.finished_at).desc())
            .limit(1)
        ).first()
