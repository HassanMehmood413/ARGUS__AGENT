"""Tests for the messages: an incident in plain words (Phase 4, P4-T11, R12).

Covers every row of the message table in the design, from incidents as they
are stored (no database, no network):

- A fix applied by itself: what happened, what was changed, why Argus did not
  ask, the result.
- A fix that waits for approval: what Argus wants to change, with the current
  and the new value, and every reason why it asks: risk, confidence, the
  fallback diagnosis, AUTO_APPROVE_RISK_LEVELS, the cooldown, an unseen pod.
- The follow-ups of a decision: resolved "as approved by", rejected.
- Escalated with nothing done, after a fix that did not recover, after a fix
  that was refused; failed after a rejected write, and after an error.
- Healthy (nothing to fix); a dry run, also after an approval.
- No message while a run is still going.
- What a message may carry: redacted, one line, cut; a secret that crosses the
  cut is never cut into a part the patterns miss.

Property 8 (Hypothesis): for any proposed fix, confidence, source, hold and
settings, ``approval_reasons`` is empty exactly when ``may_auto_apply`` is
true, ``may_auto_apply`` routes as the rule did before it was built on the
reasons, and a message that asks names each reason.
"""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.registry import (
    ACTIONS,
    approval_reasons,
    effective_risk,
    may_auto_apply,
    should_auto_approve,
)
from app.config import Settings
from app.db.models import Incident, IncidentStatus, Risk, Severity
from app.integrations.messages import MAX_TEXT, compose, safe_text
from app.integrations.notify import ASK
from app.integrations.redaction import REDACTED, redact_secrets

LINK = "https://argus.example.org/incidents/inc-1"
SETTINGS = Settings(_env_file=None)  # type: ignore[call-arg]


# ── Stored incidents ──────────────────────────────────────────────────────────


def _deployment(**overrides: Any) -> dict[str, Any]:
    return {
        "name": "memory-zombie",
        "revision": 2,
        "replicas": 2,
        "ready_replicas": 0,
        "updated_replicas": 2,
        "containers": [
            {"name": "app", "image": "busybox:2.0-cursed", "memory_limit": "64Mi"},
        ],
        "revisions": [
            {"revision": 2, "replica_set": "rs-2", "images": ["busybox:2.0-cursed"]},
            {"revision": 1, "replica_set": "rs-1", "images": ["busybox:1.36"]},
        ],
        **overrides,
    }


def _fix(type_: str, **parameters: Any) -> dict[str, Any]:
    return {"type": type_, "parameters": parameters, "reason": "because"}


def _record(
    name: str,
    status: str = "applied",
    changes: list[dict[str, Any]] | None = None,
    message: str = "",
    **params: Any,
) -> dict[str, Any]:
    return {
        "name": name,
        "params": {"deployment_name": "memory-zombie", "namespace": "crypt", **params},
        "status": status,
        "message": message or f"{name} {status}",
        "before": None,
        "after": None,
        "changes": changes or [],
        "started_at": "2026-11-23T09:18:00Z",
        "finished_at": "2026-11-23T09:18:01Z",
    }


def _incident(
    status: str,
    *,
    fixes: list[dict[str, Any]] | None = None,
    records: list[dict[str, Any]] | None = None,
    verification: dict[str, Any] | None = None,
    held_back: dict[str, Any] | None = None,
    deployment: dict[str, Any] | None = None,
    risk: str | None = "medium",
    **diagnosis: Any,
) -> Incident:
    values: dict[str, Any] = {
        "root_cause": "The container app was killed for using more than its 64Mi memory limit.",
        "category": "oom",
        "confidence": 0.95,
        "proposed_actions": fixes if fixes is not None else [],
        "source": "llm",
        "escalate": False,
        "escalation_reason": "",
        **diagnosis,
    }
    return Incident(
        id="inc-1",
        pod_name="memory-zombie-7df6797bc5-7nhn8",
        namespace="crypt",
        deployment_name="memory-zombie",
        status=IncidentStatus(status),
        severity=Severity.high,
        risk=Risk(risk) if risk else None,
        diagnosis=json.dumps(values),
        evidence=json.dumps({"deployment": deployment or _deployment(), "warnings": []}),
        actions=json.dumps(records) if records is not None else None,
        verification=json.dumps(verification) if verification is not None else None,
        held_back=json.dumps(held_back) if held_back is not None else None,
    )


def _decided(incident: Incident, decision: str, by: str = "Ada", reason: str = "") -> Incident:
    incident.decision = decision
    incident.decided_by = by
    incident.decision_reason = reason or None
    return incident


MEMORY_CHANGE = [{"field": "container app memory limit", "before": "64Mi", "after": "128Mi"}]
HEALTHY = {"outcome": "healthy", "seconds": 25.1, "detail": "1 of 1 replicas ready"}


def _text(incident: Incident, settings: Settings = SETTINGS) -> str:
    message = compose(incident, settings)
    assert message is not None
    return message.plain(LINK)


# ── A fix applied by itself ───────────────────────────────────────────────────


class TestFixedByItself:
    def test_the_whole_message(self) -> None:
        incident = _incident(
            "resolved",
            fixes=[_fix("restart_deployment")],
            records=[
                _record(
                    "restart_deployment",
                    changes=[{"field": "restarted at", "before": None, "after": "09:19"}],
                )
            ],
            verification=HEALTHY,
            risk="low",
            root_cause="The app stopped answering its readiness probe.",
            category="not_responding",
        )
        incident.deployment_name = "frozen-specter"

        message = compose(incident, SETTINGS)

        assert message is not None
        assert (message.kind, message.asks, message.follow_up) == ("fixed", False, False)
        assert message.plain(LINK) == (
            "✅ frozen-specter in crypt is healthy again\n"
            "\n"
            "What happened: The app stopped answering its readiness probe.\n"
            "What I did: I restarted frozen-specter (a rolling restart).\n"
            "It is low risk and my confidence was 95%, so I did it without asking.\n"
            "Result: healthy and stable 25 s after the fix.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_it_names_each_changed_value(self) -> None:
        incident = _incident(
            "resolved",
            records=[
                _record("scale_deployment", replicas=3, changes=[
                    {"field": "replicas", "before": "2", "after": "3"},
                ])
            ],
            verification={"outcome": "healthy", "seconds": 0.0, "detail": ""},
            risk="low",
        )
        text = _text(incident)
        assert "What I did: I scaled memory-zombie from 2 to 3 replicas." in text
        assert "Result: healthy and stable right after the fix." in text


# ── A fix that waits for approval ─────────────────────────────────────────────


class TestApproval:
    def test_the_whole_message(self) -> None:
        incident = _incident(
            "awaiting_approval",
            fixes=[_fix("set_memory_limit", container="app", memory_limit="128Mi")],
            confidence=1.0,
        )

        message = compose(incident, SETTINGS)

        assert message is not None
        assert (message.kind, message.asks, message.follow_up) == ("approval", True, False)
        assert message.plain(LINK) == (
            "🟡 memory-zombie in crypt needs your OK\n"
            "\n"
            "What happened: The container app was killed for using more than its 64Mi "
            "memory limit.\n"
            "What I want to do: Raise the memory limit of container app from 64Mi to 128Mi.\n"
            "Why I ask: A memory limit change is medium risk, and medium risk always waits "
            "for a human.\n"
            f"{ASK}\n"
            "\n"
            f"Case file: {LINK}"
        )

    @pytest.mark.parametrize(
        ("fix", "plan"),
        [
            (
                _fix("restart_deployment"),
                "Restart memory-zombie (a rolling restart: new pods replace the old ones).",
            ),
            (
                _fix("rollback_deployment", revision=1),
                "Roll memory-zombie back to revision 1: image busybox:2.0-cursed → busybox:1.36.",
            ),
            (
                _fix("rollback_deployment"),
                "Roll memory-zombie back to revision 1 (the one before): "
                "image busybox:2.0-cursed → busybox:1.36.",
            ),
            (_fix("scale_deployment", replicas=3), "Scale memory-zombie from 2 to 3 replicas."),
            (
                _fix("set_memory_limit", container="sidecar", memory_limit="96Mi"),
                "Set the memory limit of container sidecar to 96Mi.",
            ),
        ],
    )
    def test_what_it_wants_to_do(self, fix: dict[str, Any], plan: str) -> None:
        text = _text(_incident("awaiting_approval", fixes=[fix]))
        assert f"What I want to do: {plan}\n" in text

    def test_a_rollback_with_no_revision_before_the_current_one(self) -> None:
        deployment = _deployment(revision=1, revisions=[{"revision": 1, "images": ["a:1"]}])
        incident = _incident(
            "awaiting_approval", fixes=[_fix("rollback_deployment")], deployment=deployment
        )
        assert "What I want to do: Roll memory-zombie back to its previous revision.\n" in _text(
            incident
        )

    def test_a_confidence_below_the_threshold(self) -> None:
        incident = _incident(
            "awaiting_approval", fixes=[_fix("restart_deployment")], risk="low", confidence=0.6
        )
        assert "Why I ask: My confidence is 60%, and I act by myself only from 80%.\n" in _text(
            incident
        )

    def test_the_fallback_diagnosis(self) -> None:
        incident = _incident(
            "awaiting_approval", fixes=[_fix("restart_deployment")], risk="low", source="fallback"
        )
        assert (
            "Why I ask: The model could not be reached, so this diagnosis comes from my "
            "built-in rules, and I never act on those by myself.\n"
        ) in _text(incident)

    def test_automatic_fixes_switched_off(self) -> None:
        settings = Settings(_env_file=None, auto_approve_risk_levels=[])  # type: ignore[call-arg]
        incident = _incident("awaiting_approval", fixes=[_fix("restart_deployment")], risk="low")
        assert (
            "Why I ask: A restart is low risk, but automatic fixes are switched off for it "
            "(AUTO_APPROVE_RISK_LEVELS).\n"
        ) in _text(incident, settings)

    def test_the_cooldown(self) -> None:
        held = {
            "reason": "cooldown",
            "fixed_at": "2026-11-23T09:19:01.526997+00:00",
            "incident_id": "inc-0",
            "action": "restart_deployment",
            "until": "2026-11-23T09:49:01.526997+00:00",
            "minutes": 30,
            "note": "Not applied automatically: ...",
        }
        incident = _incident(
            "awaiting_approval", fixes=[_fix("restart_deployment")], risk="low", held_back=held
        )
        assert (
            "Why I ask: I already fixed memory-zombie at 09:19 UTC (a restart), and when an "
            "app breaks again within 30 minutes of a fix, a human decides.\n"
        ) in _text(incident)

    def test_a_pod_it_could_not_see(self) -> None:
        held = {"reason": "pod_not_found", "note": "Not applied automatically: ..."}
        incident = _incident(
            "awaiting_approval", fixes=[_fix("restart_deployment")], risk="low", held_back=held
        )
        assert (
            "Why I ask: I could not see any pod of memory-zombie for this alert, so I could "
            "not check its state before changing it.\n"
        ) in _text(incident)

    def test_every_reason_is_given_once(self) -> None:
        incident = _incident(
            "awaiting_approval",
            fixes=[
                _fix("rollback_deployment", revision=1),
                _fix("set_memory_limit", container="app", memory_limit="128Mi"),
            ],
            confidence=0.5,
        )
        why = next(line for line in _text(incident).splitlines() if line.startswith("Why I ask"))
        assert why == (
            "Why I ask: A rollback is medium risk, and medium risk always waits for a human. "
            "A memory limit change is medium risk, and medium risk always waits for a human. "
            "My confidence is 50%, and I act by myself only from 80%."
        )


# ── After a decision ──────────────────────────────────────────────────────────


class TestFollowUps:
    def test_resolved_after_an_approval(self) -> None:
        incident = _decided(
            _incident(
                "resolved",
                records=[
                    _record(
                        "set_memory_limit",
                        container="app",
                        memory_limit="128Mi",
                        changes=MEMORY_CHANGE,
                    )
                ],
                verification=HEALTHY,
            ),
            "approved",
            by="Ada (Telegram)",
        )

        message = compose(incident, SETTINGS)

        assert message is not None
        assert (message.kind, message.asks, message.follow_up) == ("fixed", False, True)
        assert message.plain(LINK) == (
            "✅ memory-zombie in crypt is healthy again\n"
            "\n"
            "What I did: I raised the memory limit of container app from 64Mi to 128Mi, "
            "as approved by Ada (Telegram).\n"
            "Result: healthy and stable 25 s after the fix.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_a_rollback_names_the_image_it_brought_back(self) -> None:
        record = _record(
            "rollback_deployment",
            revision=1,
            changes=[
                {"field": "container app image", "before": "busybox:2.0-cursed",
                 "after": "busybox:1.36"},
            ],
        )
        incident = _decided(
            _incident("resolved", records=[record], verification=HEALTHY), "approved"
        )
        assert (
            "What I did: I rolled memory-zombie back to revision 1: container app image "
            "busybox:2.0-cursed → busybox:1.36, as approved by Ada.\n"
        ) in _text(incident)

    def test_rejected(self) -> None:
        incident = _decided(
            _incident("rejected", fixes=[_fix("restart_deployment")]),
            "rejected",
            reason="It is a batch job; leave it.",
        )

        message = compose(incident, SETTINGS)

        assert message is not None
        assert (message.kind, message.follow_up) == ("rejected", True)
        assert message.plain(LINK) == (
            "👍 Left memory-zombie in crypt as it is\n"
            "\n"
            "Ada rejected the fix: It is a batch job; leave it.\n"
            "I changed nothing.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_rejected_without_a_reason(self) -> None:
        incident = _decided(_incident("rejected"), "rejected")
        assert "Ada rejected the fix.\nI changed nothing." in _text(incident)


# ── When Argus stops ──────────────────────────────────────────────────────────


class TestStops:
    def test_escalated_with_nothing_done(self) -> None:
        incident = _incident(
            "escalated",
            risk=None,
            root_cause="crash-wraith exits with code 1 at startup.",
            category="crash_loop",
            escalate=True,
            escalation_reason="crash-wraith exits by itself with code 1; a restart cannot help.",
        )
        incident.deployment_name = "crash-wraith"

        message = compose(incident, SETTINGS)

        assert message is not None
        assert message.kind == "escalated"
        assert message.plain(LINK) == (
            "🔴 crash-wraith in crypt needs a human\n"
            "\n"
            "What happened: crash-wraith exits with code 1 at startup.\n"
            "Why I am not fixing it: crash-wraith exits by itself with code 1; a restart "
            "cannot help.\n"
            "I changed nothing.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_escalated_without_a_reason_says_no_safe_fix_is_known(self) -> None:
        text = _text(_incident("escalated", risk=None, escalate=True))
        assert "Why I am not fixing it: No safe automatic fix is known for this problem." in text

    def test_a_fix_that_did_not_recover(self) -> None:
        reason = "The fix was applied, but the app did not recover within 120 seconds: 0 ready"
        incident = _incident(
            "escalated",
            records=[_record("restart_deployment")],
            verification={"outcome": "not_recovered", "seconds": 120, "detail": "0 ready"},
            risk="low",
            escalate=True,
            escalation_reason=reason,
        )
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.kind == "not_recovered"
        assert message.headline == "🔴 memory-zombie in crypt did not recover"
        assert [line.plain() for line in message.lines] == [
            "What happened: The container app was killed for using more than its 64Mi "
            "memory limit.",
            "What I did: I restarted memory-zombie (a rolling restart).",
            f"Result: {reason}",
            "I will not change anything else; a human has to look at it.",
        ]

    @pytest.mark.parametrize("status", ["refused", "uncertain"])
    def test_a_fix_that_was_not_applied(self, status: str) -> None:
        reason = "Refused against the live Deployment: the limit is already 128Mi."
        incident = _decided(
            _incident(
                "escalated",
                records=[
                    _record(
                        "set_memory_limit", status=status, container="app", memory_limit="128Mi"
                    )
                ],
                escalate=True,
                escalation_reason=reason,
            ),
            "approved",
        )
        message = compose(incident, SETTINGS)
        assert message is not None
        assert (message.kind, message.follow_up) == ("not_fixed", True)
        assert [line.plain() for line in message.lines] == [
            "What I tried: Raise the memory limit of container app from 64Mi to 128Mi.",
            f"Result: {reason}",
            "Nothing more changes without a human.",
        ]

    def test_a_write_the_cluster_rejected(self) -> None:
        rejected = "The cluster rejected the patch: HTTP 422, spec.template is invalid."
        incident = _incident(
            "failed",
            records=[
                _record(
                    "set_memory_limit",
                    status="failed",
                    message=rejected,
                    container="app",
                    memory_limit="128Mi",
                )
            ],
        )
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.kind == "failed"
        assert message.headline == "⚠️ The fix for memory-zombie in crypt failed"
        assert f"Result: {rejected}" in message.plain(LINK)

    def test_a_run_that_stopped_with_an_error(self) -> None:
        incident = _incident("failed", risk=None)
        incident.diagnosis = None
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.headline == "⚠️ I could not finish with memory-zombie in crypt"
        assert [line.plain() for line in message.lines] == [
            "What happened: I could not finish the diagnosis.",
            "Result: My run stopped with an error. The case file says what, if anything, "
            "was changed.",
            "Nothing more changes without a human.",
        ]


# ── Nothing to fix, and dry runs ──────────────────────────────────────────────


class TestNothingChanged:
    def test_healthy(self) -> None:
        incident = _incident(
            "resolved",
            risk=None,
            category="healthy",
            root_cause="healthy-ghost is running and ready; the alert is over.",
        )
        incident.deployment_name = "healthy-ghost"
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.kind == "healthy"
        assert message.plain(LINK) == (
            "✅ healthy-ghost in crypt looks healthy\n"
            "\n"
            "What I found: healthy-ghost is running and ready; the alert is over.\n"
            "Nothing needed fixing, so I changed nothing.\n"
            "\n"
            f"Case file: {LINK}"
        )

    def test_a_dry_run(self) -> None:
        incident = _incident(
            "resolved", records=[_record("restart_deployment", status="dry_run")], risk="low"
        )
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.kind == "dry_run"
        assert message.headline == "🧪 Dry run for memory-zombie in crypt"
        assert [line.plain() for line in message.lines] == [
            "What happened: The container app was killed for using more than its 64Mi "
            "memory limit.",
            "What I would have done: Restart memory-zombie (a rolling restart: new pods "
            "replace the old ones).",
            "Nothing was changed: Argus runs in dry-run mode (DRY_RUN=true).",
        ]

    def test_a_dry_run_after_an_approval(self) -> None:
        record = _record(
            "set_memory_limit", status="dry_run", container="app", memory_limit="128Mi"
        )
        incident = _decided(_incident("resolved", records=[record]), "approved")
        assert [line.plain() for line in (compose(incident, SETTINGS) or _never()).lines] == [
            "What I would have done: Raise the memory limit of container app from 64Mi to 128Mi.",
            "Ada approved it.",
            "Nothing was changed: Argus runs in dry-run mode (DRY_RUN=true).",
        ]

    @pytest.mark.parametrize("status", ["pending", "investigating", "fixing", "verifying"])
    def test_no_message_while_a_run_is_going(self, status: str) -> None:
        assert compose(_incident(status), SETTINGS) is None


def _never() -> Any:
    raise AssertionError("no message")


# ── What a message may carry ──────────────────────────────────────────────────


class TestSafeText:
    def test_secrets_are_redacted_everywhere(self) -> None:
        incident = _decided(
            _incident(
                "escalated",
                root_cause="Login failed with password=hunter2 for the app.",
                escalate=True,
                escalation_reason="It printed Authorization: Bearer notarealtoken0123456789.",
            ),
            "approved",
            by="Ada password=hunter3",
        )
        text = _text(incident)
        assert "hunter2" not in text
        assert "hunter3" not in text
        assert "notarealtoken0123456789" not in text
        assert redact_secrets(text) == text

    def test_two_safe_texts_side_by_side_are_safe_too(self) -> None:
        """Found by Property 6: a person called "AUTHORIZATION:" followed by
        Argus's own "rejected the fix" reads like a header and its value."""
        incident = _decided(
            _incident("rejected"), "rejected", by="AUTHORIZATION:", reason="AUTHORIZATION:"
        )
        message = compose(incident, SETTINGS)
        assert message is not None
        text = message.plain(LINK)
        assert redact_secrets(text) == text
        assert all(redact_secrets(line.text) == line.text for line in message.lines)

    def test_a_long_text_is_cut_to_one_line(self) -> None:
        cut = safe_text("first line\nsecond line " + "x" * 1000)
        assert "\n" not in cut
        assert cut.startswith("first line second line")
        assert len(cut) == MAX_TEXT
        assert cut.endswith("…")

    def test_a_secret_across_the_cut_is_never_cut_into_a_part_the_patterns_miss(self) -> None:
        """Cutting first would leave "sk-" and 15 characters: too short for the
        key pattern, so a part of the key would be shown."""
        key = "sk" + "-" + "A1b2C3d4E5f6G7h8" * 3
        text = "x" * (MAX_TEXT - 20) + " " + key
        assert key[:12] not in safe_text(text)

    def test_the_root_cause_is_safe_in_the_message(self) -> None:
        incident = _incident("escalated", root_cause="api_key=notarealkey0123456789abcdef " * 40)
        message = compose(incident, SETTINGS)
        assert message is not None
        assert "notarealkey0123456789abcdef" not in message.root_cause
        # The cut ends inside "api_key=[REDACTED]"; the second pass completes it.
        assert len(message.root_cause) <= MAX_TEXT + len(REDACTED)
        assert redact_secrets(message.root_cause) == message.root_cause

    def test_a_record_message_from_the_cluster_is_safe(self) -> None:
        record = _record(
            "set_memory_limit",
            status="failed",
            message="rejected: token=notarealtoken0123456789 " + "y" * 600,
            container="app",
            memory_limit="128Mi",
        )
        text = _text(_incident("failed", records=[record]))
        assert "notarealtoken0123456789" not in text
        assert max(len(line) for line in text.splitlines()) <= MAX_TEXT + 20

    def test_a_broken_column_is_read_as_empty(self) -> None:
        incident = _incident("resolved", risk=None)
        incident.actions = "{not json"
        incident.evidence = "[]"
        incident.diagnosis = '"just a string"'
        message = compose(incident, SETTINGS)
        assert message is not None
        assert message.kind == "healthy"


# ── Property 8: a message gives the reasons the router used ───────────────────


def _rule_before_the_reasons(
    proposed: list[dict[str, Any]],
    confidence: float,
    settings: Settings,
    source: str | None,
    held_back: bool,
) -> bool:
    """``may_auto_apply`` as it was written before ``approval_reasons``."""
    if held_back or source == "fallback":
        return False
    if not proposed:
        return False
    for action in proposed:
        risk = effective_risk(str(action.get("name", "")), action.get("risk"))
        if risk is None or not should_auto_approve(risk, confidence, settings):
            return False
    return True


_PHRASES = {
    "held_back": "I already fixed",
    "fallback": "built-in rules",
    "not_allowlisted": "is not one of the actions I may take",
    "risk": "always waits for a human",
    "risk_not_automatic": "automatic fixes are switched off",
    "confidence": "My confidence is",
}

_NAMES = st.sampled_from([*ACTIONS, "delete_namespace"])
_CONFIDENCE = st.one_of(st.floats(min_value=0.0, max_value=1.0), st.just(math.nan))


@h_settings(max_examples=300, deadline=None)
@given(
    names=st.lists(_NAMES, max_size=3),
    declared=st.sampled_from([None, "low", "medium", "high", "bogus"]),
    confidence=_CONFIDENCE,
    threshold=st.floats(min_value=0.0, max_value=1.0),
    levels=st.sampled_from([[], ["low"]]),
    source=st.sampled_from([None, "llm", "rules", "fallback"]),
    held=st.booleans(),
)
def test_property_8_a_message_gives_the_reasons_the_router_used(
    names: list[str],
    declared: str | None,
    confidence: float,
    threshold: float,
    levels: list[str],
    source: str | None,
    held: bool,
) -> None:
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, confidence_threshold=threshold, auto_approve_risk_levels=levels
    )
    proposed = [{"name": name, "risk": declared} for name in names]

    reasons = approval_reasons(proposed, confidence, settings, source, held)
    auto = may_auto_apply(proposed, confidence, settings, source, held)

    assert auto == (reasons == [])
    assert auto == _rule_before_the_reasons(proposed, confidence, settings, source, held)

    # A message that asks names every reason (the registry's risk, as stored).
    if auto or not names or declared is not None or math.isnan(confidence):
        return
    hold = {
        "reason": "cooldown",
        "fixed_at": "2026-11-23T09:19:01+00:00",
        "action": "restart_deployment",
        "minutes": 30,
    }
    incident = _incident(
        "awaiting_approval",
        fixes=[_fix(name) for name in names],
        confidence=confidence,
        source=source or "llm",
        held_back=hold if held else None,
    )
    text = _text(incident, settings)
    for reason in reasons:
        if reason.kind != "nothing_proposed":
            assert _PHRASES[reason.kind] in text
