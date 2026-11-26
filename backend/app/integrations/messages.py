"""What Argus says in a chat: an incident in plain words (P4-T11, R12).

``compose(incident, settings)`` turns a stored incident into a ``Message``: a
headline, a few labelled lines, whether it asks for a decision and whether it
follows up a decision.  The notifier's channels only format it: Slack as
mrkdwn, Telegram as HTML, the generic webhook as plain text.

=================  ===========================================================
Incident           Message
=================  ===========================================================
resolved, fixed    ✅ <app> in <ns> is healthy again: what happened, what I
                   did, why I did not ask, the result
awaiting approval  🟡 <app> in <ns> needs your OK: what happened, what I want
                   to do, why I ask
resolved after an  ✅ ... is healthy again: what I did, as approved by whom,
approval           the result (a follow-up)
rejected           👍 Left <app> in <ns> as it is: who rejected it; nothing
                   was changed (a follow-up)
escalated          🔴 <app> in <ns> needs a human: why I am not fixing it, I
                   changed nothing; or, after a fix, what I did or tried and
                   what came of it
failed             ⚠️ ...: what I tried and what the cluster answered, or that
                   the run stopped with an error
resolved, healthy  ✅ <app> in <ns> looks healthy: nothing needed fixing
dry run            🧪 Dry run for <app> in <ns>: what I would have done;
                   nothing was changed
=================  ===========================================================

What a message may carry is limited as in R8: every text that comes from the
model, the cluster or a person (the root cause, reasons, action and
verification messages, a decision's reason) goes through ``safe_text``:
redacted, made one line, cut to ``MAX_TEXT`` characters.  Nothing from logs or
event messages is ever used.  Escaping is the channel's job: a Message holds
plain text.

Two safe texts side by side can still read like a secret: a person called
"Authorization:" followed by Argus's "rejected the fix" looks like a header
and its value.  So every line, and every text a channel sends, passes through
``redact_secrets`` once more as its very last step (redaction is idempotent,
so nothing it sends has anything left to redact).

Every reason a message gives for asking comes from ``approval_reasons``, the
routing rule itself, so a message never gives a reason the router did not use.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.actions.registry import ApprovalReason, approval_reasons
from app.agents.diagnosis import NO_SAFE_FIX
from app.config import Settings
from app.db.models import Incident
from app.integrations.notify import ASK, NOTIFIED_STATUSES
from app.integrations.redaction import redact_secrets

__all__ = [
    "MAX_TEXT",
    "Line",
    "Message",
    "MessageKind",
    "compose",
    "safe_text",
]

MAX_TEXT = 300
"""Characters a message takes from any one text it did not write itself."""

MessageKind = Literal[
    "fixed",
    "approval",
    "rejected",
    "escalated",
    "not_recovered",
    "not_fixed",
    "failed",
    "healthy",
    "dry_run",
]

_ACTION_SUBJECTS = {
    "restart_deployment": "A restart",
    "rollback_deployment": "A rollback",
    "scale_deployment": "Scaling up",
    "set_memory_limit": "A memory limit change",
}


@dataclass(frozen=True)
class Line:
    """One line of a message: ``What happened: ...``.  No label: a plain sentence."""

    label: str
    text: str

    def plain(self) -> str:
        return f"{self.label}: {self.text}" if self.label else self.text


@dataclass(frozen=True)
class Message:
    """One message about one incident, in plain text."""

    incident_id: str
    status: str
    app: str
    namespace: str
    severity: str
    risk: str | None
    root_cause: str
    """Already through ``safe_text``; empty when there is no diagnosis."""

    kind: MessageKind
    headline: str
    lines: tuple[Line, ...]
    asks: bool = False
    """It waits for a decision: Telegram adds the buttons, the others ``ASK``."""

    follow_up: bool = False
    """It follows a human decision: in Telegram, a reply to the first message."""

    def plain(self, link: str | None) -> str:
        """The whole message as plain text, with a case file link when configured."""
        lines = [line.plain() for line in self.lines]
        if self.asks:
            lines.append(ASK)
        text = f"{self.headline}\n\n" + "\n".join(lines)
        if link:
            text += f"\n\nCase file: {link}"
        return redact_secrets(text)


def safe_text(text: object, limit: int = MAX_TEXT) -> str:
    """A text as a message may carry it: redacted, on one line, cut to *limit*
    characters, and redacted again.

    Redacting before the cut keeps a secret that crosses the limit from being
    cut into a part the patterns no longer recognise.  Redacting after it
    leaves nothing to redact (redaction is idempotent); when the cut ends
    right after a secret's name (``password=…``), that pass replaces the rest
    with ``[REDACTED]``, so the result can be up to ``len(REDACTED)``
    characters longer than *limit*.
    """
    flat = " ".join(redact_secrets(str(text)).split())
    if len(flat) <= limit:
        return flat
    return redact_secrets(flat[: limit - 1].rstrip() + "…")


# ── The incident as stored ────────────────────────────────────────────────────


def _loads_dict(text: str | None) -> dict[str, Any]:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _loads_list(text: str | None) -> list[dict[str, Any]]:
    try:
        value = json.loads(text) if text else []
    except ValueError:
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


@dataclass(frozen=True)
class _Stored:
    """The parts of the incident row a message is made of."""

    app: str
    diagnosis: dict[str, Any]
    evidence: dict[str, Any]
    records: list[dict[str, Any]]
    verification: dict[str, Any]
    held_back: dict[str, Any]

    @classmethod
    def of(cls, incident: Incident) -> _Stored:
        return cls(
            app=incident.deployment_name or incident.pod_name,
            diagnosis=_loads_dict(incident.diagnosis),
            evidence=_loads_dict(incident.evidence),
            records=_loads_list(incident.actions),
            verification=_loads_dict(incident.verification),
            held_back=_loads_dict(incident.held_back),
        )

    @property
    def proposals(self) -> list[dict[str, Any]]:
        value = self.diagnosis.get("proposed_actions")
        return [p for p in value if isinstance(p, dict)] if isinstance(value, list) else []

    @property
    def confidence(self) -> float:
        value = self.diagnosis.get("confidence")
        return float(value) if isinstance(value, int | float) else 0.0

    def with_status(self, *statuses: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r.get("status") in statuses]


# ── Sentences ─────────────────────────────────────────────────────────────────


def _containers(deployment: dict[str, Any]) -> list[dict[str, Any]]:
    value = deployment.get("containers")
    return [c for c in value if isinstance(c, dict)] if isinstance(value, list) else []


def _revisions(deployment: dict[str, Any]) -> list[dict[str, Any]]:
    value = deployment.get("revisions")
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def _images_of_revision(deployment: dict[str, Any], revision: object) -> list[str]:
    for item in _revisions(deployment):
        if item.get("revision") == revision:
            return [str(image) for image in item.get("images") or []]
    return []


def _previous_revision(deployment: dict[str, Any]) -> int | None:
    """The revision a rollback without one returns to, as ``check_bounds``
    picks it: the newest revision before the current one."""
    current = deployment.get("revision")
    if not isinstance(current, int):
        return None
    earlier = [
        r["revision"]
        for r in _revisions(deployment)
        if isinstance(r.get("revision"), int) and 0 < r["revision"] < current
    ]
    return max(earlier) if earlier else None


def _plan(proposal: dict[str, Any], app: str, evidence: dict[str, Any]) -> str:
    """What a proposed action would do, as an instruction."""
    name = str(proposal.get("type") or proposal.get("name") or "")
    raw_params = proposal.get("parameters") or proposal.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    raw_deployment = evidence.get("deployment")
    deployment: dict[str, Any] = raw_deployment if isinstance(raw_deployment, dict) else {}
    if name == "restart_deployment":
        return f"Restart {app} (a rolling restart: new pods replace the old ones)."
    if name == "set_memory_limit":
        container = str(params.get("container") or "")
        new = params.get("memory_limit")
        current = next(
            (c.get("memory_limit") for c in _containers(deployment) if c.get("name") == container),
            None,
        )
        if current:
            return f"Raise the memory limit of container {container} from {current} to {new}."
        return f"Set the memory limit of container {container} to {new}."
    if name == "scale_deployment":
        current = deployment.get("replicas")
        new = params.get("replicas")
        if current is not None:
            return f"Scale {app} from {current} to {new} replicas."
        return f"Scale {app} to {new} replicas."
    if name == "rollback_deployment":
        revision = params.get("revision")
        target = f"revision {revision}"
        if revision is None:
            revision = _previous_revision(deployment)
            target = (
                f"revision {revision} (the one before)"
                if revision is not None
                else "its previous revision"
            )
        now = [str(c.get("image")) for c in _containers(deployment) if c.get("image")]
        then = _images_of_revision(deployment, revision)
        if now and then and now != then:
            return f"Roll {app} back to {target}: image {', '.join(now)} → {', '.join(then)}."
        return f"Roll {app} back to {target}."
    return f"Run {name} on {app}."


def _change(record: dict[str, Any], words: str) -> tuple[str, str] | None:
    """The before and after of the first change whose field ends with *words*."""
    for change in record.get("changes") or []:
        if isinstance(change, dict) and str(change.get("field", "")).endswith(words):
            return str(change.get("before")), str(change.get("after"))
    return None


def _done(record: dict[str, Any], app: str) -> str:
    """What an applied action did, in the first person."""
    name = record.get("name")
    raw_params = record.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    if name == "restart_deployment":
        return f"I restarted {app} (a rolling restart)."
    if name == "set_memory_limit":
        text = f"I raised the memory limit of container {params.get('container')}"
        memory = _change(record, "memory limit")
        return text + (f" from {memory[0]} to {memory[1]}." if memory else ".")
    if name == "scale_deployment":
        replicas = _change(record, "replicas")
        if replicas:
            return f"I scaled {app} from {replicas[0]} to {replicas[1]} replicas."
        return f"I scaled {app} to {params.get('replicas')} replicas."
    if name == "rollback_deployment":
        text = f"I rolled {app} back to revision {params.get('revision')}"
        changed = [
            f"{change.get('field')} {change.get('before')} → {change.get('after')}"
            for change in record.get("changes") or []
            if isinstance(change, dict) and change.get("field") != "restarted at"
        ]
        return text + (": " + "; ".join(changed) + "." if changed else ".")
    return str(record.get("message") or f"I ran {name}.")


def _percent(value: float) -> str:
    return f"{round(value * 100)}%" if math.isfinite(value) else "unknown"


def _after(seconds: object) -> str:
    value = float(seconds) if isinstance(seconds, int | float) else 0.0
    return "right after the fix" if value < 1 else f"{value:.0f} s after the fix"


def _hold(held_back: dict[str, Any], app: str) -> str:
    """Why the fix is held back, from the hold that ``propose_fix`` stored."""
    if held_back.get("reason") == "cooldown":
        try:
            fixed_at = datetime.fromisoformat(str(held_back["fixed_at"]))
            minutes = int(held_back["minutes"])
        except (KeyError, TypeError, ValueError):
            return safe_text(held_back.get("note") or "The fix is held back by the cooldown.")
        action = _ACTION_SUBJECTS.get(str(held_back.get("action")), "A fix").lower()
        return (
            f"I already fixed {app} at {fixed_at:%H:%M} UTC ({action}), and when an app "
            f"breaks again within {minutes} minutes of a fix, a human decides."
        )
    if held_back.get("reason") == "pod_not_found":
        return (
            f"I could not see any pod of {app} for this alert, so I could not check "
            "its state before changing it."
        )
    return safe_text(held_back.get("note") or "The fix is held back.")


def _reason(reason: ApprovalReason, stored: _Stored, settings: Settings) -> str:
    if reason.kind == "held_back":
        return _hold(stored.held_back, stored.app)
    if reason.kind == "fallback":
        return (
            "The model could not be reached, so this diagnosis comes from my built-in "
            "rules, and I never act on those by myself."
        )
    if reason.kind == "nothing_proposed":
        return "There is nothing to apply."
    if reason.kind == "not_allowlisted":
        return f"{reason.action} is not one of the actions I may take."
    subject = _ACTION_SUBJECTS.get(str(reason.action), str(reason.action))
    if reason.kind == "risk":
        return f"{subject} is {reason.risk} risk, and {reason.risk} risk always waits for a human."
    if reason.kind == "risk_not_automatic":
        return (
            f"{subject} is {reason.risk} risk, but automatic fixes are switched off for it "
            "(AUTO_APPROVE_RISK_LEVELS)."
        )
    return (
        f"My confidence is {_percent(stored.confidence)}, and I act by myself only from "
        f"{_percent(settings.confidence_threshold)}."
    )


def _why_ask(stored: _Stored, settings: Settings) -> str:
    reasons = approval_reasons(
        [{"name": str(p.get("type") or "")} for p in stored.proposals],
        stored.confidence,
        settings,
        source=str(stored.diagnosis.get("source") or ""),
        held_back=bool(stored.held_back),
    )
    texts = list(dict.fromkeys(_reason(reason, stored, settings) for reason in reasons))
    return " ".join(texts) or "A human decides this one."


# ── The messages ──────────────────────────────────────────────────────────────


def compose(incident: Incident, settings: Settings) -> Message | None:
    """The message for *incident* as it is stored now, or None when its status
    is not one a message is sent for."""
    status = incident.status.value
    if status not in NOTIFIED_STATUSES:
        return None
    stored = _Stored.of(incident)
    root_cause = safe_text(stored.diagnosis.get("root_cause") or "")
    where = f"{stored.app} in {incident.namespace}"
    decided_by = safe_text(incident.decided_by or "", 80)
    what_happened = Line("What happened", root_cause or "I could not finish the diagnosis.")

    def message(
        kind: MessageKind, headline: str, *lines: Line, asks: bool = False
    ) -> Message:
        return Message(
            incident_id=incident.id,
            status=status,
            app=stored.app,
            namespace=incident.namespace,
            severity=incident.severity.value,
            risk=incident.risk.value if incident.risk else None,
            root_cause=root_cause,
            kind=kind,
            headline=headline,
            lines=tuple(Line(line.label, redact_secrets(line.text)) for line in lines),
            asks=asks,
            follow_up=incident.decision is not None,
        )

    def plans(proposals: list[dict[str, Any]]) -> str:
        return safe_text(" ".join(_plan(p, stored.app, stored.evidence) for p in proposals), 600)

    opening = () if incident.decision is not None else (what_happened,)

    if status == "awaiting_approval":
        return message(
            "approval",
            f"🟡 {where} needs your OK",
            what_happened,
            Line("What I want to do", plans(stored.proposals)),
            Line("Why I ask", safe_text(_why_ask(stored, settings), 900)),
            asks=True,
        )

    if status == "rejected":
        who = decided_by or "A human"
        reason = safe_text(incident.decision_reason or "")
        return message(
            "rejected",
            f"👍 Left {where} as it is",
            Line("", f"{who} rejected the fix" + (f": {reason}" if reason else ".")),
            Line("", "I changed nothing."),
        )

    escalation = safe_text(stored.diagnosis.get("escalation_reason") or "") or NO_SAFE_FIX
    applied = stored.with_status("applied")
    dry_runs = stored.with_status("dry_run")
    tried = stored.with_status("refused", "uncertain", "failed")
    by_whom = f", as approved by {decided_by}" if decided_by else ""

    if status == "resolved" and applied:
        did = safe_text(" ".join(_done(r, stored.app) for r in applied), 600)
        why: tuple[Line, ...] = ()
        if by_whom:
            did = did.rstrip(".") + by_whom + "."
        else:
            why = (
                Line(
                    "",
                    f"It is {incident.risk.value if incident.risk else 'low'} risk and my "
                    f"confidence was {_percent(stored.confidence)}, so I did it without asking.",
                ),
            )
        return message(
            "fixed",
            f"✅ {where} is healthy again",
            *opening,
            Line("What I did", did),
            *why,
            Line("Result", f"healthy and stable {_after(stored.verification.get('seconds'))}."),
        )

    if status == "resolved" and dry_runs:
        approved = (Line("", f"{decided_by} approved it."),) if decided_by else ()
        return message(
            "dry_run",
            f"🧪 Dry run for {where}",
            *opening,
            Line("What I would have done", plans(dry_runs)),
            *approved,
            Line("", "Nothing was changed: Argus runs in dry-run mode (DRY_RUN=true)."),
        )

    if status == "resolved":
        return message(
            "healthy",
            f"✅ {where} looks healthy",
            Line("What I found", root_cause or "The app is healthy."),
            Line("", "Nothing needed fixing, so I changed nothing."),
        )

    if status == "escalated" and applied:
        did = safe_text(" ".join(_done(r, stored.app) for r in applied), 600)
        return message(
            "not_recovered",
            f"🔴 {where} did not recover",
            *opening,
            Line("What I did", did.rstrip(".") + by_whom + "."),
            Line("Result", escalation),
            Line("", "I will not change anything else; a human has to look at it."),
        )

    if status == "escalated" and tried:
        return message(
            "not_fixed",
            f"🔴 {where} needs a human",
            *opening,
            Line("What I tried", plans(tried)),
            Line("Result", escalation),
            Line("", "Nothing more changes without a human."),
        )

    if status == "escalated":
        return message(
            "escalated",
            f"🔴 {where} needs a human",
            what_happened,
            Line("Why I am not fixing it", escalation),
            Line("", "I changed nothing."),
        )

    # failed
    failed = stored.with_status("failed")
    if failed:
        answer = safe_text(" ".join(str(r.get("message") or "") for r in failed))
        return message(
            "failed",
            f"⚠️ The fix for {where} failed",
            *opening,
            Line("What I tried", plans(failed)),
            Line("Result", answer or "The cluster rejected the change."),
            Line("", "Nothing more changes without a human."),
        )
    return message(
        "failed",
        f"⚠️ I could not finish with {where}",
        what_happened,
        Line(
            "Result",
            "My run stopped with an error. The case file says what, if anything, was changed.",
        ),
        Line("", "Nothing more changes without a human."),
    )
