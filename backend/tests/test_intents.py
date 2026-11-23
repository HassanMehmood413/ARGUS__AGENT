"""Tests for app.actions.intents and the at-most-once write in apply_fix (P4-T05).

Covers:
- claim_intent inserts a ``started`` row once per (incident, action); a second
  claim finds it and must not write.  complete_intent stores the outcome and
  the record, once; a dry-run record cannot complete a claim.
- apply_fix on the recorded cluster with DRY_RUN=false: the first run claims,
  writes and completes; a second run reuses the applied record without a
  write; a claim left ``started`` (Argus stopped during the write) is never
  written again and ends ``uncertain``; a refused action is not retried; two
  runs at once write once; a dry run claims nothing; an unexpected error
  leaves the claim ``started``.

Property 3 (Hypothesis): for any sequence of apply_fix runs for one incident
(repeated, two at once, after a crash before or after the write), each action
is written at most once, and an action reported applied was written exactly
once.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from sqlalchemy import Engine
from sqlmodel import Session

from app.actions.intents import claim_intent, complete_intent, intents_of, record_of
from app.actions.records import ActionRecord, now_iso
from app.actions.registry import execute_action
from app.agents.nodes.apply_fix import apply_fix
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.db.models import Incident, IntentStatus
from app.integrations.clients import Clients
from app.integrations.kubernetes import ReadOnlyClusterError
from app.integrations.kubernetes_fake import FakeKubernetesClient
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from tests import kube_fixtures as kf

LIVE = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=["crypt"])

MEMORY = ProposedAction(
    name="set_memory_limit",
    risk="medium",
    params={
        "deployment_name": "memory-zombie",
        "namespace": "crypt",
        "container": "app",
        "memory_limit": "128Mi",
    },
)
TOO_MUCH_MEMORY = ProposedAction(
    name="set_memory_limit",
    risk="medium",
    params={**MEMORY["params"], "memory_limit": "512Mi"},
)
SCALE = ProposedAction(
    name="scale_deployment",
    risk="low",
    params={"deployment_name": "healthy-ghost", "namespace": "crypt", "replicas": 2},
)
RESTART = ProposedAction(
    name="restart_deployment",
    risk="low",
    params={"deployment_name": "healthy-ghost", "namespace": "crypt"},
)


def _incident(engine: Engine) -> str:
    with Session(engine) as session:
        incident = Incident(pod_name="memory-zombie", namespace="crypt")
        session.add(incident)
        session.commit()
        return incident.id


def _cluster(apps: kf.FakeAppsApi | None = None) -> tuple[Clients, kf.FakeAppsApi]:
    apps = apps or kf.FakeAppsApi()
    client = RealKubernetesClient(LIVE, core_api=kf.FakeCoreApi(), apps_api=apps)
    return Clients(kubernetes=client, metrics=FakeMetricsClient(LIVE)), apps


def _state(incident_id: str | None, *actions: ProposedAction) -> AgentState:
    state = AgentState(proposed_actions=list(actions), confidence=1.0, decision="approved")
    if incident_id is not None:
        state["incident_id"] = incident_id
    return state


def _record(status: str = "applied", message: str = "Done.") -> ActionRecord:
    now = now_iso()
    return ActionRecord(
        name="set_memory_limit",
        params=MEMORY["params"],
        status=status,  # type: ignore[arg-type]
        message=message,
        started_at=now,
        finished_at=now,
    )


# ── Claims ────────────────────────────────────────────────────────────────────


class TestClaims:
    def test_a_first_claim_is_new(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)

        claim = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])

        assert (claim.created, claim.status, claim.record) == (True, IntentStatus.started, None)
        (intent,) = intents_of(incident_id)
        assert intent.id == claim.intent_id
        assert (intent.action, intent.namespace, intent.deployment_name) == (
            "set_memory_limit",
            "crypt",
            "memory-zombie",
        )
        assert intent.status is IntentStatus.started
        assert '"memory_limit": "128Mi"' in intent.params
        assert intent.finished_at is None

    def test_a_second_claim_finds_the_first(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        first = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])

        second = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])

        assert (second.created, second.intent_id) == (False, first.intent_id)
        assert second.status is IntentStatus.started
        assert len(intents_of(incident_id)) == 1

    def test_completing_stores_the_outcome_for_the_next_claim(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        claim = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])
        record = _record("applied", "Raised the memory limit.")

        complete_intent(claim.intent_id, record)

        (intent,) = intents_of(incident_id)
        assert intent.status is IntentStatus.applied
        assert intent.finished_at is not None
        assert record_of(intent) == record
        again = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])
        assert (again.created, again.status, again.record) == (
            False,
            IntentStatus.applied,
            record,
        )

    @pytest.mark.parametrize("status", ["refused", "failed", "uncertain"])
    def test_every_outcome_of_a_write_can_be_stored(self, db_engine: Engine, status: str) -> None:
        incident_id = _incident(db_engine)
        claim = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])
        complete_intent(claim.intent_id, _record(status))
        assert intents_of(incident_id)[0].status is IntentStatus(status)

    def test_claims_are_per_incident_and_per_action(self, db_engine: Engine) -> None:
        first, second = _incident(db_engine), _incident(db_engine)

        claims = [
            claim_intent(first, "set_memory_limit", MEMORY["params"]),
            claim_intent(first, "restart_deployment", RESTART["params"]),
            claim_intent(second, "set_memory_limit", MEMORY["params"]),
        ]

        assert all(claim.created for claim in claims)
        assert [i.action for i in intents_of(first)] == ["set_memory_limit", "restart_deployment"]
        assert [i.action for i in intents_of(second)] == ["set_memory_limit"]

    def test_a_dry_run_record_cannot_complete_a_claim(self, db_engine: Engine) -> None:
        claim = claim_intent(_incident(db_engine), "set_memory_limit", MEMORY["params"])
        with pytest.raises(ValueError, match="dry run"):
            complete_intent(claim.intent_id, _record("dry_run"))

    def test_a_claim_is_completed_once(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        claim = claim_intent(incident_id, "set_memory_limit", MEMORY["params"])
        complete_intent(claim.intent_id, _record("applied", "First."))

        with pytest.raises(RuntimeError, match="not a started intent"):
            complete_intent(claim.intent_id, _record("failed", "Second."))
        (intent,) = intents_of(incident_id)
        stored = record_of(intent)
        assert intent.status is IntentStatus.applied
        assert stored is not None and stored.message == "First."


# ── apply_fix writes each action at most once ─────────────────────────────────


class TestApplyFixAtMostOnce:
    @pytest.mark.anyio
    async def test_the_first_run_claims_writes_and_completes(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        clients, apps = _cluster()

        result = await apply_fix(_state(incident_id, MEMORY), LIVE, clients)

        assert result["fix_outcome"] == "applied"
        assert len(apps.bodies()) == 1
        (intent,) = intents_of(incident_id)
        assert intent.status is IntentStatus.applied
        stored = record_of(intent)
        assert stored is not None
        assert stored.model_dump(mode="json") == result["action_results"][0]

    @pytest.mark.anyio
    async def test_a_second_run_reuses_the_applied_record_and_writes_nothing(
        self, db_engine: Engine
    ) -> None:
        incident_id = _incident(db_engine)
        clients, apps = _cluster()
        first = await apply_fix(_state(incident_id, MEMORY), LIVE, clients)

        second = await apply_fix(_state(incident_id, MEMORY), LIVE, clients)

        assert len(apps.bodies()) == 1
        assert second["fix_outcome"] == "applied"
        assert second["action_results"] == first["action_results"]

    @pytest.mark.anyio
    async def test_a_claim_left_started_is_never_written_again(self, db_engine: Engine) -> None:
        """Argus stopped during the write: whether it went through is unknown."""
        incident_id = _incident(db_engine)
        claim_intent(incident_id, "set_memory_limit", MEMORY["params"])
        clients, apps = _cluster()

        result = await apply_fix(_state(incident_id, MEMORY), LIVE, clients)

        assert apps.calls == []
        assert result["fix_outcome"] == "uncertain"
        (record,) = result["action_results"]
        assert record["status"] == "uncertain"
        assert "may or may not have been made" in record["message"]
        assert "Check memory-zombie in crypt before changing it again." in record["message"]
        assert intents_of(incident_id)[0].status is IntentStatus.started

    @pytest.mark.anyio
    async def test_a_refused_action_is_not_retried(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        clients, apps = _cluster()
        first = await apply_fix(_state(incident_id, TOO_MUCH_MEMORY), LIVE, clients)
        assert first["fix_outcome"] == "refused"

        second = await apply_fix(_state(incident_id, TOO_MUCH_MEMORY), LIVE, clients)

        assert second["fix_outcome"] == "refused"
        assert second["action_results"] == first["action_results"]
        assert apps.bodies() == []
        assert len([c for c in apps.calls if c[0] == "read_namespaced_deployment"]) == 1

    @pytest.mark.anyio
    async def test_the_fix_stops_at_the_first_action_not_applied(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        clients, apps = _cluster()

        result = await apply_fix(_state(incident_id, TOO_MUCH_MEMORY, RESTART), LIVE, clients)

        assert result["fix_outcome"] == "refused"
        assert [r["name"] for r in result["action_results"]] == ["set_memory_limit"]
        assert [i.action for i in intents_of(incident_id)] == ["set_memory_limit"]
        assert apps.bodies() == []

    @pytest.mark.anyio
    async def test_two_runs_at_once_write_once(self, db_engine: Engine) -> None:
        """The second run claims while the first is still writing (each call to
        the cluster takes 0.1 s), so it finds the claim started."""
        incident_id = _incident(db_engine)
        clients, apps = _cluster()
        apps.delay = 0.1
        state = _state(incident_id, MEMORY)

        results = await asyncio.gather(
            apply_fix(state, LIVE, clients), apply_fix(state, LIVE, clients)
        )

        assert len(apps.bodies()) == 1
        assert sorted(r["fix_outcome"] for r in results) == ["applied", "uncertain"]

    @pytest.mark.anyio
    async def test_a_dry_run_claims_nothing(self, db_engine: Engine) -> None:
        incident_id = _incident(db_engine)
        dry = LIVE.model_copy(update={"dry_run": True})
        clients, apps = _cluster()

        result = await apply_fix(_state(incident_id, MEMORY, RESTART), dry, clients)

        assert result["fix_outcome"] == "dry_run"
        assert intents_of(incident_id) == []
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_a_live_fix_needs_the_incident(self, db_engine: Engine) -> None:
        clients, apps = _cluster()
        with pytest.raises(ValueError, match="incident id"):
            await apply_fix(_state(None, MEMORY), LIVE, clients)
        assert apps.calls == []

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("action", "error"),
        [
            (
                ProposedAction(name="delete_deployment", risk="low", params=RESTART["params"]),
                "allowlist",
            ),
            (
                ProposedAction(
                    name="restart_deployment",
                    risk="low",
                    params={"deployment_name": "healthy-ghost", "namespace": "kube-system"},
                ),
                "WATCHED_NAMESPACES",
            ),
            (
                ProposedAction(name="scale_deployment", risk="low", params=RESTART["params"]),
                "replicas",
            ),
        ],
        ids=["not-allowlisted", "unwatched-namespace", "missing-parameter"],
    )
    async def test_an_action_that_cannot_run_is_never_claimed(
        self, db_engine: Engine, action: ProposedAction, error: str
    ) -> None:
        incident_id = _incident(db_engine)
        clients, apps = _cluster()
        with pytest.raises(Exception, match=error):
            await apply_fix(_state(incident_id, action), LIVE, clients)
        assert intents_of(incident_id) == []
        assert apps.calls == []

    @pytest.mark.anyio
    async def test_an_unexpected_error_leaves_the_claim_started(self, db_engine: Engine) -> None:
        """Whether the write was sent is then unknown, so it is never repeated."""
        incident_id = _incident(db_engine)
        read_only = Clients(kubernetes=FakeKubernetesClient(LIVE), metrics=FakeMetricsClient(LIVE))
        with pytest.raises(ReadOnlyClusterError):
            await apply_fix(_state(incident_id, MEMORY), LIVE, read_only)
        assert intents_of(incident_id)[0].status is IntentStatus.started

        clients, apps = _cluster()
        result = await apply_fix(_state(incident_id, MEMORY), LIVE, clients)
        assert result["fix_outcome"] == "uncertain"
        assert apps.bodies() == []


# ── Property 3: a fix runs at most once ───────────────────────────────────────


def _kind(body: Any) -> str:
    """Which action a recorded patch body belongs to."""
    if isinstance(body, list):
        return "rollback_deployment"
    if "replicas" in body.get("spec", {}):
        return "scale_deployment"
    template = body["spec"]["template"]
    return "restart_deployment" if "metadata" in template else "set_memory_limit"


_FIXES = {"memory": [MEMORY], "scale then restart": [SCALE, RESTART], "restart": [RESTART]}
_STEPS = st.sampled_from(["run", "two at once", "crash before the write", "crash after the write"])


@h_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(fix=st.sampled_from(sorted(_FIXES)), steps=st.lists(_STEPS, min_size=1, max_size=5))
def test_property_3_a_fix_runs_at_most_once(db_engine: Engine, fix: str, steps: list[str]) -> None:
    actions = _FIXES[fix]
    incident_id = _incident(db_engine)
    clients, apps = _cluster()
    state = _state(incident_id, *actions)

    async def scenario() -> AgentState:
        for step in steps:
            if step == "run":
                await apply_fix(state, LIVE, clients)
            elif step == "two at once":
                await asyncio.gather(
                    apply_fix(state, LIVE, clients), apply_fix(state, LIVE, clients)
                )
            else:
                # Argus stops between the claim and its completion.
                first = actions[0]
                claim = claim_intent(incident_id, first["name"], first["params"])
                if claim.created and step == "crash after the write":
                    await execute_action(first["name"], first["params"], LIVE, clients.kubernetes)
        return await apply_fix(state, LIVE, clients)

    final = asyncio.run(scenario())

    writes = Counter(_kind(body) for body in apps.bodies())
    assert all(count <= 1 for count in writes.values()), writes
    for record in final["action_results"]:
        if record["status"] == "applied":
            assert writes[record["name"]] == 1, (record["name"], writes)
