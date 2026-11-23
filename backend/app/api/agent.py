"""Agent runner: starts and resumes graph runs and publishes SSE events.

``run_agent`` is started as a FastAPI background task by the Alertmanager
webhook; ``resume_agent`` is started by the ``/decision`` endpoint.

Event types emitted
-------------------
node_entered        — a graph node finished its work (payload: ``{"node": name}``)
llm_called          — one call to the LLM: model, prompt version, attempt,
                      duration, tokens, outcome (never prompt or answer text)
analysis_complete   — the analyze node finished
fix_proposed        — the propose_fix node chose actions
awaiting_approval   — the graph paused before await_approval; a human must decide
decision_recorded   — a human decided: decision, approver, reason, decided_at (the
                      first event of the resumed run)
fix_started         — apply_fix starts (status ``fixing``); payload: the action names
action_finished     — one action of the fix ended: its record, without the snapshots
fix_applied         — the apply_fix node completed
verification_started  — verify starts after an applied fix (status ``verifying``)
verification_finished — verify completed: outcome, seconds, detail
notification_sent   — a message went out (the incident needs a human): channel
notification_failed — a message could not be sent: channel, kind of failure
escalated           — Argus did not act; the payload says why (status ``escalated``)
report_written      — the summarize node completed; incident is terminal
error               — the run failed; incident status is ``failed``

Ordering guarantee
------------------
The graph is streamed with ``stream_mode=["updates", "tasks"]``: a task-start
event sets the statuses of work in progress (``fixing``, ``verifying``), an
update stores what a node produced.  The incident row is always updated BEFORE
the matching event is broadcast.
The dashboard re-fetches incidents on every event, so it must never be told
about a change the database does not show yet.

Event log
---------
Every event is also stored as an ``IncidentEvent`` row before it is broadcast.
That log is the incident's timeline (``GET /api/v1/incidents/{id}/events``) and
the base of the audit trail.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from sqlmodel import Session, col, select

import app.db.session as db_session_module
from app.actions.intents import intents_of, record_of
from app.actions.registry import effective_risk, highest_risk
from app.agents.graph import APPROVAL_NODE, build_graph, open_checkpointer
from app.agents.state import AgentState
from app.api.stream import AgentEvent, broadcaster
from app.config import Settings, get_settings
from app.db.models import (
    ActionIntent,
    Incident,
    IncidentEvent,
    IncidentStatus,
    IntentStatus,
    Risk,
)
from app.integrations.clients import Clients
from app.integrations.messages import Message, compose
from app.integrations.notify import Notifier

logger = logging.getLogger(__name__)

_TERMINAL_STATUS: dict[str, IncidentStatus] = {
    "resolved": IncidentStatus.resolved,
    "rejected": IncidentStatus.rejected,
    "escalated": IncidentStatus.escalated,
    "failed": IncidentStatus.failed,
}
"""Graph ``final_status`` → incident status.  Anything else means ``failed`` too."""

_DECISIONS = frozenset({"approved", "rejected"})


# ── Public entry points ───────────────────────────────────────────────────────


async def run_agent(
    incident_id: str,
    pod_name: str,
    namespace: str,
    settings: Settings | None = None,
    slots: asyncio.Semaphore | None = None,
    clients: Clients | None = None,
) -> None:
    """Run the agent graph for a new incident and publish SSE events.

    Never raises: any failure marks the incident ``failed`` and emits an
    ``error`` event, so a background task cannot crash silently.

    Args:
        incident_id: UUID of the Incident row already created by the caller.
        pod_name:    Pod / deployment name under investigation.
        namespace:   Kubernetes namespace.
        settings:    Settings to run with (environment default if None).
        slots:       Limits how many runs execute at once (MAX_CONCURRENT_RUNS).
                     The incident stays ``pending`` while it waits for a slot.
        clients:     The application's Kubernetes and metrics clients (built
                     from the settings if None).
    """
    resolved = settings or get_settings()
    notifier = _notifier(resolved, clients)

    try:
        async with _run_slot(slots):
            initial = AgentState(
                incident_id=incident_id,
                pod_name=pod_name,
                namespace=namespace,
                started_at=datetime.now(UTC).isoformat(),
            )
            await _update_incident(incident_id, status=IncidentStatus.investigating)
            await _publish("node_entered", incident_id, {"node": "start"})
            async with open_checkpointer(resolved) as checkpointer:
                graph = build_graph(resolved, checkpointer, clients)
                await _stream_run(graph, initial, incident_id, resolved)
    except Exception as exc:  # noqa: BLE001 — a background task must not raise
        await _fail(incident_id, exc)
    await _notify(incident_id, notifier, resolved)


async def resume_agent(
    incident_id: str,
    decision: str,
    reason: str | None,
    settings: Settings | None = None,
    slots: asyncio.Semaphore | None = None,
    clients: Clients | None = None,
    approver: str | None = None,
) -> None:
    """Resume a graph that is paused before ``await_approval``.

    The decision is written into the checkpointed state with
    ``aupdate_state`` and the run is continued with ``None`` as input.  The
    run is refused (incident ``failed``) if there is no checkpoint paused at
    the approval node, so a decision can never start a fresh investigation.

    Args:
        incident_id: UUID of the incident.
        decision:    ``"approved"`` or ``"rejected"``.
        reason:      Optional human-supplied reason string.
        settings:    Settings to run with (environment default if None).
        slots:       Limits how many runs execute at once (MAX_CONCURRENT_RUNS).
        clients:     The application's Kubernetes and metrics clients (built
                     from the settings if None).
        approver:    The name the human gave with the decision.
    """
    resolved = settings or get_settings()
    config = _config(incident_id)
    notifier = _notifier(resolved, clients)

    try:
        if decision not in _DECISIONS:
            raise ValueError(f"decision must be one of {sorted(_DECISIONS)}, got {decision!r}")
        async with _run_slot(slots), open_checkpointer(resolved) as checkpointer:
            graph = build_graph(resolved, checkpointer, clients)
            snapshot = await graph.aget_state(config)
            if tuple(snapshot.next) != (APPROVAL_NODE,):
                raise RuntimeError(
                    f"Incident {incident_id} has no run paused for approval "
                    f"(next nodes: {tuple(snapshot.next)!r})."
                )
            await graph.aupdate_state(
                config, {"decision": decision, "decision_reason": reason, "approver": approver}
            )
            decided_at = await asyncio.to_thread(_decided_at, incident_id)
            await _publish(
                "decision_recorded",
                incident_id,
                {
                    "decision": decision,
                    "approver": approver,
                    "reason": reason,
                    "decided_at": decided_at.isoformat() if decided_at else None,
                },
            )
            await _acknowledge(incident_id, decision, approver, notifier)
            await _stream_run(graph, None, incident_id, resolved)
    except Exception as exc:  # noqa: BLE001 — a background task must not raise
        await _fail(incident_id, exc)
    await _notify(incident_id, notifier, resolved)


def recover_interrupted_incidents() -> list[str]:
    """Close incidents that a previous process left in the middle of a run.

    Called once at startup.  A run lives in the process that started it, so an
    incident still ``pending``, ``investigating``, ``fixing`` or ``verifying``
    when Argus starts can never finish; without this it would look busy
    forever.  Such incidents become ``failed`` with a note saying why, and what
    the fix had done: built from the incident's intents, it names each action
    that was applied, each one that may or may not have been, and each one
    that was not made, and says when a verification did not finish.  Incidents
    in ``awaiting_approval`` are left alone: their run is checkpointed and
    resumes when a human decides.

    Returns the ids of the incidents that were closed.
    """
    recovered: list[str] = []
    with Session(db_session_module.engine) as session:
        stuck = session.exec(
            select(Incident).where(
                col(Incident.status).in_(
                    [
                        IncidentStatus.pending,
                        IncidentStatus.investigating,
                        IncidentStatus.fixing,
                        IncidentStatus.verifying,
                    ]
                )
            )
        ).all()
        for incident in stuck:
            intents = session.exec(
                select(ActionIntent)
                .where(col(ActionIntent.incident_id) == incident.id)
                .order_by(col(ActionIntent.id))
            ).all()
            message = _interrupted_note(incident, intents)
            incident.status = IncidentStatus.failed
            if not incident.report:
                incident.report = (
                    f"# Incident Report\n\n**Final status:** failed  \n\n{message}\n"
                )
            session.add(incident)
            session.add(
                IncidentEvent(
                    incident_id=incident.id,
                    type="error",
                    payload=json.dumps({"message": message}),
                )
            )
            recovered.append(incident.id)
        session.commit()

    if recovered:
        logger.warning(
            "Closed %d incident(s) interrupted by a restart: %s", len(recovered), recovered
        )
    return recovered


def _fix_notes(intents: Sequence[ActionIntent], before: str) -> list[str]:
    """What a fix had done, one sentence per action, from its intents.

    An action is claimed before it is written, so actions without an intent
    were not written.
    """
    notes: list[str] = []
    for intent in intents:
        record = record_of(intent)
        if intent.status is IntentStatus.applied and record is not None:
            notes.append(f"Applied before {before}: {record.message}")
        elif intent.status in {IntentStatus.started, IntentStatus.uncertain}:
            notes.append(
                f"{intent.action} may or may not have been applied: check "
                f"{intent.deployment_name} in {intent.namespace} before acting again."
            )
        elif record is not None:
            notes.append(f"Not applied: {record.message}")
    return notes


def _interrupted_note(incident: Incident, intents: Sequence[ActionIntent]) -> str:
    """Why an incident was closed at startup, and what its fix had done."""
    notes = [
        "Argus was restarted while this incident was being handled, so the run was lost.",
        *_fix_notes(intents, "the restart"),
    ]
    if not intents:
        notes.append(
            "A fix had been approved, but no change had been made yet."
            if incident.decision == "approved"
            else "No fix was applied by that run."
        )
    if incident.status is IncidentStatus.verifying:
        notes.append("The verification of the fix did not finish.")
    return " ".join(notes)


# ── Internal helpers ──────────────────────────────────────────────────────────


@asynccontextmanager
async def _run_slot(slots: asyncio.Semaphore | None) -> AsyncIterator[None]:
    """Hold one of the concurrent-run slots for the duration of a run."""
    if slots is None:
        yield
        return
    async with slots:
        yield


def _config(incident_id: str) -> RunnableConfig:
    """LangGraph run config: one checkpoint thread per incident."""
    return {"configurable": {"thread_id": incident_id}}


async def _publish(event_type: str, incident_id: str, payload: dict[str, Any]) -> None:
    """Record an agent event, then broadcast it to the dashboard.

    The event is stored first, so the timeline a client fetches after
    receiving an event already contains it.  The event log must never stop an
    investigation: if storing fails, the failure is logged and the event is
    still broadcast.
    """
    try:
        await asyncio.to_thread(_store_event, incident_id, event_type, payload)
    except Exception:  # noqa: BLE001 — the log is not allowed to break a run
        logger.exception(
            "Could not store event type=%s for incident_id=%s", event_type, incident_id
        )
    await broadcaster.broadcast(AgentEvent(event_type, incident_id, payload))


def _notifier(settings: Settings, clients: Clients | None) -> Notifier:
    if clients is not None and clients.notifier is not None:
        return clients.notifier
    return Notifier(settings)


def _message(incident_id: str, settings: Settings) -> tuple[Message | None, int | None]:
    """The message about the incident as it is stored now, and the Telegram
    message it replies to (blocking)."""
    with Session(db_session_module.engine) as session:
        incident = session.get(Incident, incident_id)
        if incident is None:
            return None, None
        return compose(incident, settings), _telegram_thread(session, incident_id)


async def _acknowledge(
    incident_id: str, decision: str, approver: str | None, notifier: Notifier
) -> None:
    """In Telegram: the request's buttons go, and an approval is answered in
    the thread, wherever the decision was made (dashboard or Telegram)."""
    if notifier.telegram is None:
        return
    try:
        thread = await asyncio.to_thread(_first_telegram_message, incident_id)
    except Exception:  # noqa: BLE001 - a notification must never break a run
        logger.exception("Could not read the Telegram thread of incident_id=%s", incident_id)
        return
    if thread is None:
        return
    outcome = await notifier.acknowledge(decision, approver, thread)
    if outcome is None:
        return
    if outcome.sent:
        await _publish(
            "notification_sent",
            incident_id,
            {"channel": outcome.channel, "message_id": outcome.message_id},
        )
    else:
        await _publish(
            "notification_failed", incident_id, {"channel": outcome.channel, "kind": outcome.kind}
        )


def _first_telegram_message(incident_id: str) -> int | None:
    """The incident's first Telegram message (blocking)."""
    with Session(db_session_module.engine) as session:
        return _telegram_thread(session, incident_id)


def _telegram_thread(session: Session, incident_id: str) -> int | None:
    """The incident's first Telegram message, which its later ones reply to."""
    events = session.exec(
        select(IncidentEvent)
        .where(
            col(IncidentEvent.incident_id) == incident_id,
            col(IncidentEvent.type) == "notification_sent",
        )
        .order_by(col(IncidentEvent.id))
    ).all()
    for event in events:
        try:
            payload = json.loads(event.payload)
        except ValueError:
            continue
        if not isinstance(payload, dict) or payload.get("channel") != "telegram":
            continue
        message_id = payload.get("message_id")
        if isinstance(message_id, int):
            return message_id
    return None


async def _notify(incident_id: str, notifier: Notifier, settings: Settings) -> None:
    """Tell people where the run stopped or paused, in plain words.

    Called when a run ends or pauses, after the incident is stored: a fix
    applied by itself, a fix that waits for approval, an escalation, a failure,
    the end of the run that follows a decision.  The notifier never raises and
    takes at most a few seconds; each channel's outcome becomes an event, with
    Telegram's message id, so a later message about the incident replies to
    the first one.  Nothing is sent when no channel is configured.
    """
    if not notifier.channels:
        return
    try:
        message, reply_to = await asyncio.to_thread(_message, incident_id, settings)
    except Exception:  # noqa: BLE001 - a notification must never break a run
        logger.exception("Could not read incident_id=%s to notify", incident_id)
        return
    if message is None:
        return
    for outcome in await notifier.notify(message, reply_to):
        if outcome.sent:
            sent: dict[str, Any] = {"channel": outcome.channel}
            if outcome.message_id is not None:
                sent["message_id"] = outcome.message_id
            await _publish("notification_sent", incident_id, sent)
        else:
            await _publish(
                "notification_failed",
                incident_id,
                {"channel": outcome.channel, "kind": outcome.kind},
            )


def _decided_at(incident_id: str) -> datetime | None:
    """When the decision was recorded (by the decision endpoint), in UTC."""
    with Session(db_session_module.engine) as session:
        incident = session.get(Incident, incident_id)
        if incident is None or incident.decided_at is None:
            return None
        decided_at = incident.decided_at
        return decided_at.replace(tzinfo=UTC) if decided_at.tzinfo is None else decided_at


def _store_event(incident_id: str, event_type: str, payload: dict[str, Any]) -> None:
    """Append one row to the incident's event log (blocking)."""
    with Session(db_session_module.engine) as session:
        if session.get(Incident, incident_id) is None:
            return  # Nothing to attach the event to.
        session.add(
            IncidentEvent(incident_id=incident_id, type=event_type, payload=json.dumps(payload))
        )
        session.commit()


def _action_summaries(actions: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Name and registry-derived risk of each proposed action, for event payloads."""
    return [
        {
            "name": str(action.get("name", "")),
            "risk": effective_risk(str(action.get("name", "")), action.get("risk")) or "high",
        }
        for action in actions
    ]


async def _stream_run(
    graph: CompiledStateGraph[Any, Any, Any, Any],
    graph_input: AgentState | None,
    incident_id: str,
    settings: Settings,
) -> None:
    """Drive the graph until it finishes or pauses, publishing each step.

    *graph_input* is the initial state for a new run, or ``None`` to continue
    a paused run from its checkpoint.  A task-start event marks work in
    progress; an update is what a node produced.
    """
    config = _config(incident_id)
    finished = False

    async for mode, chunk in graph.astream(
        graph_input, config=config, stream_mode=["updates", "tasks"]
    ):
        if mode == "tasks":
            task = cast(Mapping[str, Any], chunk)
            if "input" in task:  # a task starts; its result arrives as an update
                state = cast(Mapping[str, Any], task["input"] or {})
                await _on_node_started(incident_id, str(task["name"]), state, settings)
            continue
        for node_name, node_output in cast(Mapping[str, Any], chunk).items():
            if node_name.startswith("__"):
                # Internal markers such as "__interrupt__" carry no node output.
                continue
            await _on_node_finished(incident_id, node_name, node_output or {})
            finished = finished or node_name == "summarize"

    if finished:
        return

    snapshot = await graph.aget_state(config)
    if APPROVAL_NODE in snapshot.next:
        actions = snapshot.values.get("proposed_actions", [])
        await _update_incident(incident_id, status=IncidentStatus.awaiting_approval)
        await _publish(
            "awaiting_approval",
            incident_id,
            {
                "message": "Human approval required before applying fix.",
                "proposed_actions": _action_summaries(actions),
            },
        )
        return

    raise RuntimeError(
        f"Agent run for incident {incident_id} stopped before the report was written "
        f"(next nodes: {tuple(snapshot.next)!r})."
    )


async def _on_node_started(
    incident_id: str, node_name: str, state: Mapping[str, Any], settings: Settings
) -> None:
    """Statuses of work in progress, set when a node starts (before its events)."""
    if node_name == "apply_fix":
        await _update_incident(incident_id, status=IncidentStatus.fixing)
        names = [str(action.get("name", "")) for action in state.get("proposed_actions", [])]
        await _publish("fix_started", incident_id, {"actions": names})
    elif node_name == "verify" and state.get("fix_outcome") == "applied":
        await _update_incident(incident_id, status=IncidentStatus.verifying)
        await _publish(
            "verification_started",
            incident_id,
            {"timeout_seconds": settings.verify_timeout_seconds},
        )


async def _on_node_finished(
    incident_id: str,
    node_name: str,
    node_output: Mapping[str, Any],
) -> None:
    """Persist what a node produced, then broadcast the matching events."""
    fields: dict[str, Any] = {}
    typed_event: tuple[str, dict[str, Any]] | None = None
    llm_calls: list[dict[str, Any]] = []
    finished: list[dict[str, Any]] = []

    if node_name == "collect_evidence":
        evidence = node_output.get("evidence")
        fields = {
            "deployment_name": node_output.get("deployment_name"),
            "evidence": json.dumps(evidence) if evidence is not None else None,
        }

    elif node_name == "analyze":
        diagnosis = node_output.get("diagnosis") or {}
        llm_calls = list(node_output.get("llm_calls") or [])
        fields = {
            "confidence": node_output.get("confidence"),
            "diagnosis": json.dumps(diagnosis) if diagnosis else None,
        }
        typed_event = (
            "analysis_complete",
            {
                "analysis": node_output.get("analysis", ""),
                "confidence": node_output.get("confidence", 0.0),
                "category": diagnosis.get("category", "unknown"),
                "root_cause": diagnosis.get("root_cause", ""),
                "escalate": bool(diagnosis.get("escalate", False)),
                "source": diagnosis.get("source", "rules"),
            },
        )

    elif node_name == "propose_fix":
        actions = node_output.get("proposed_actions", [])
        risk = highest_risk(actions)
        held_back = node_output.get("held_back")
        fields = {
            "proposed_action": ", ".join(str(a.get("name", "")) for a in actions) or None,
            "risk": Risk(risk) if risk else None,
            "held_back": json.dumps(held_back) if held_back else None,
        }
        typed_event = (
            "fix_proposed",
            {
                "proposed_actions": _action_summaries(actions),
                "risk": risk,
                "held_back": held_back.get("note") if held_back else None,
            },
        )

    elif node_name == "apply_fix":
        results = node_output.get("action_results", [])
        fields = {"actions": json.dumps(results)}
        typed_event = ("fix_applied", {"results": results})
        finished = [
            {key: value for key, value in record.items() if key not in {"before", "after"}}
            for record in results
        ]

    elif node_name == "verify":
        verification = node_output.get("verification")
        if verification:
            fields = {"verification": json.dumps(verification)}
            typed_event = (
                "verification_finished",
                {
                    "outcome": verification.get("outcome"),
                    "seconds": verification.get("seconds"),
                    "detail": verification.get("detail"),
                },
            )

    elif node_name == "summarize":
        status = _TERMINAL_STATUS.get(
            str(node_output.get("final_status", "")), IncidentStatus.failed
        )
        report = node_output.get("report")
        # An escalated incident's diagnosis carries the reason (see summarize).
        diagnosis = node_output.get("diagnosis")
        fields = {
            "status": status,
            "report": report,
            "diagnosis": json.dumps(diagnosis) if diagnosis else None,
        }
        typed_event = (
            "report_written",
            {"status": status.value, "report_length": len(report or "")},
        )

    if fields:
        await _update_incident(incident_id, **fields)
    for record in finished:
        await _publish("action_finished", incident_id, record)
    await _publish("node_entered", incident_id, {"node": node_name})
    for call in llm_calls:
        await _publish("llm_called", incident_id, call)
    if node_name == "summarize" and node_output.get("final_status") == "escalated":
        await _publish(
            "escalated", incident_id, {"reason": str(node_output.get("escalation_reason", ""))}
        )
    if typed_event is not None:
        await _publish(typed_event[0], incident_id, typed_event[1])


async def _fail(incident_id: str, exc: Exception) -> None:
    """Mark the incident failed, keep a short failure note, and emit ``error``.

    The note says what the fix had done when the error came: built from the
    incident's intents, as after a restart.  It never claims that nothing was
    changed when something may have been.
    """
    logger.error("Agent run failed for incident_id=%s", incident_id, exc_info=exc)
    message = f"{type(exc).__name__}: {exc}"
    try:
        intents = await asyncio.to_thread(intents_of, incident_id)
    except Exception:  # noqa: BLE001 - the note is still written, more cautiously
        logger.exception("Could not read the intents of incident_id=%s", incident_id)
        notes = ["Whether a fix had been applied could not be read: check the Deployment."]
    else:
        notes = _fix_notes(intents, "the error") or ["No change was made to the cluster."]
    failure_note = (
        "# Incident Report\n\n"
        "**Final status:** failed  \n\n"
        f"The agent run stopped with an error. {' '.join(notes)}\n\n"
        f"```\n{message}\n```\n"
    )
    try:
        await _update_incident(
            incident_id, status=IncidentStatus.failed, report_if_missing=failure_note
        )
    except Exception:  # noqa: BLE001 — still tell the dashboard about the failure
        logger.exception("Could not mark incident_id=%s as failed", incident_id)
    await _publish("error", incident_id, {"message": message})


async def _update_incident(
    incident_id: str,
    *,
    report_if_missing: str | None = None,
    **fields: Any,
) -> None:
    """Update incident columns in the database without blocking the event loop.

    The incident table and the LangGraph checkpoints share one SQLite file.
    The checkpointer commits through the event loop, so a blocking write made
    on the loop thread while a checkpoint is in flight deadlocks until SQLite
    gives up with "database is locked".  Running the write on a worker thread
    lets the checkpoint finish first.
    """
    await asyncio.to_thread(
        _write_incident, incident_id, report_if_missing=report_if_missing, **fields
    )


def _write_incident(
    incident_id: str,
    *,
    report_if_missing: str | None = None,
    **fields: Any,
) -> None:
    """Blocking part of ``_update_incident``.

    ``None`` values are skipped, so callers can pass optional data straight
    through.  ``report_if_missing`` sets the report only when none exists.
    """
    # Looked up at call time so init_db() and test fixtures can swap the engine.
    with Session(db_session_module.engine) as session:
        incident = session.get(Incident, incident_id)
        if incident is None:
            logger.warning("_write_incident: incident_id=%s not found", incident_id)
            return
        for name, value in fields.items():
            if value is not None:
                setattr(incident, name, value)
        if report_if_missing is not None and not incident.report:
            incident.report = report_if_missing
        session.add(incident)
        session.commit()
