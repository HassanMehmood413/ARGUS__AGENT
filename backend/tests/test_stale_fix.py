"""Tests for the rule that a fix is applied only to the Deployment as it was
diagnosed (app.actions.registry.execute_action, the apply_fix node).

A fix can wait for approval for hours.  When somebody deployed, restarted or
rolled back the Deployment in between, its pod template is another one (the
revision changed), and the fix is refused: nothing is written.

Covers:
- The same revision: the fix is applied.  Another one: refused, with both
  revisions in the sentence, and no write.  An unknown revision: not checked.
- The hazard this closes: a rollback "to the previous revision", approved after
  a person replaced the broken release, would return to that broken release.
- apply_fix takes the revision from the incident's evidence.
- A dry run reads nothing and is unchanged.

Hypothesis property test:
- For any diagnosed and live revision, the write happens exactly when they are
  the same.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from sqlalchemy import Engine
from sqlmodel import Session

from app.actions.registry import execute_action
from app.agents.nodes.apply_fix import apply_fix
from app.agents.state import AgentState, ProposedAction
from app.config import Settings
from app.db.models import Incident
from app.integrations.clients import Clients
from app.integrations.kubernetes_real import RealKubernetesClient
from app.integrations.prometheus import FakeMetricsClient
from tests import kube_fixtures as kf

LIVE = Settings(kubernetes_mode="real", dry_run=False, watched_namespaces=["crypt"])
DRY = Settings(kubernetes_mode="real", dry_run=True, watched_namespaces=["crypt"])

MEMORY = {
    "deployment_name": "memory-zombie",
    "namespace": "crypt",
    "container": "app",
    "memory_limit": "128Mi",
}
ROLLBACK = {"deployment_name": "cursed-release", "namespace": "crypt"}
RESTART = {"deployment_name": "frozen-specter", "namespace": "crypt"}


def _cluster() -> tuple[RealKubernetesClient, kf.FakeAppsApi]:
    apps = kf.FakeAppsApi()
    return RealKubernetesClient(LIVE, core_api=kf.FakeCoreApi(), apps_api=apps), apps


def _set_revision(apps: kf.FakeAppsApi, name: str, revision: int) -> None:
    """Somebody changed the Deployment's pod template: it is at another revision."""
    apps.deployment_named(name).metadata.annotations[kf.REVISION] = str(revision)


class TestExecuteAction:
    @pytest.mark.anyio
    async def test_the_deployment_as_it_was_diagnosed_is_fixed(self) -> None:
        client, apps = _cluster()
        record = await execute_action("set_memory_limit", MEMORY, LIVE, client, 1)
        assert record.status == "applied"
        assert len(apps.bodies()) == 1

    @pytest.mark.anyio
    async def test_a_deployment_that_changed_since_is_left_alone(self) -> None:
        client, apps = _cluster()
        _set_revision(apps, "memory-zombie", 3)

        record = await execute_action("set_memory_limit", MEMORY, LIVE, client, 1)

        assert record.status == "refused"
        assert record.message == (
            "memory-zombie changed after Argus diagnosed it: it was at revision 1 and is at "
            "revision 3 now. The fix was made for what was running then, so it was not "
            "applied. Nothing was changed."
        )
        assert apps.bodies() == []
        assert record.before is not None and record.after is None
        assert record.changes == []

    @pytest.mark.anyio
    @pytest.mark.parametrize("diagnosed", [None, 0])
    async def test_an_unknown_revision_is_not_checked(self, diagnosed: int | None) -> None:
        client, apps = _cluster()
        _set_revision(apps, "memory-zombie", 3)
        record = await execute_action("set_memory_limit", MEMORY, LIVE, client, diagnosed)
        assert record.status == "applied"

    @pytest.mark.anyio
    async def test_a_late_rollback_never_returns_to_the_broken_release(self) -> None:
        """cursed-release was diagnosed at revision 2 (the image that does not
        exist), and Argus proposed to return to the previous revision.  Before
        anyone approved, a person released a fixed image: revision 3.  The
        previous revision is now the broken one."""
        client, apps = _cluster()
        _set_revision(apps, "cursed-release", 3)
        apps.replica_sets.append(
            kf.replica_set("cursed-release-5d8f9c7b6a", "cursed-release", revision=3, ready=1)
        )

        record = await execute_action("rollback_deployment", ROLLBACK, LIVE, client, 2)

        assert record.status == "refused"
        assert "it was at revision 2 and is at revision 3 now" in record.message
        assert apps.bodies() == []

    @pytest.mark.anyio
    async def test_without_the_rule_that_rollback_would_have_gone_to_revision_2(self) -> None:
        # What the rule prevents, shown with the revision unknown: the write
        # goes to the newest earlier revision, which is the broken release.
        client, apps = _cluster()
        _set_revision(apps, "cursed-release", 3)
        apps.replica_sets.append(
            kf.replica_set("cursed-release-5d8f9c7b6a", "cursed-release", revision=3, ready=1)
        )
        record = await execute_action("rollback_deployment", ROLLBACK, LIVE, client, None)
        assert record.status == "applied"
        assert record.params["revision"] == 2

    @pytest.mark.anyio
    async def test_a_dry_run_reads_nothing_and_is_unchanged(self) -> None:
        client, apps = _cluster()
        _set_revision(apps, "memory-zombie", 3)
        record = await execute_action("set_memory_limit", MEMORY, DRY, client, 1)
        assert record.status == "dry_run"
        assert apps.calls == []


def _incident(engine: Engine) -> str:
    with Session(engine) as session:
        incident = Incident(pod_name="memory-zombie", namespace="crypt")
        session.add(incident)
        session.commit()
        return incident.id


def _state(incident_id: str, revision: Any, *actions: ProposedAction) -> AgentState:
    state = AgentState(
        incident_id=incident_id,
        proposed_actions=list(actions),
        confidence=1.0,
        decision="approved",
    )
    if revision != "no evidence":
        state["evidence"] = {"deployment": {"name": "memory-zombie", "revision": revision}}
    return state


class TestApplyFix:
    ACTION = ProposedAction(name="set_memory_limit", risk="medium", params=MEMORY)

    def _clients(self) -> tuple[Clients, kf.FakeAppsApi]:
        client, apps = _cluster()
        return Clients(kubernetes=client, metrics=FakeMetricsClient(LIVE)), apps

    @pytest.mark.anyio
    async def test_the_revision_of_the_evidence_is_the_one_that_counts(
        self, db_engine: Engine
    ) -> None:
        clients, apps = self._clients()
        _set_revision(apps, "memory-zombie", 4)

        result = await apply_fix(_state(_incident(db_engine), 1, self.ACTION), LIVE, clients)

        assert result["fix_outcome"] == "refused"
        (record,) = result["action_results"]
        assert "it was at revision 1 and is at revision 4 now" in record["message"]
        assert apps.bodies() == []

    @pytest.mark.anyio
    async def test_an_unchanged_deployment_is_fixed(self, db_engine: Engine) -> None:
        clients, apps = self._clients()
        result = await apply_fix(_state(_incident(db_engine), 1, self.ACTION), LIVE, clients)
        assert result["fix_outcome"] == "applied"
        assert len(apps.bodies()) == 1

    @pytest.mark.anyio
    @pytest.mark.parametrize("revision", ["no evidence", 0, None, "1"])
    async def test_evidence_without_a_usable_revision_does_not_block_the_fix(
        self, db_engine: Engine, revision: Any
    ) -> None:
        clients, apps = self._clients()
        _set_revision(apps, "memory-zombie", 4)
        result = await apply_fix(_state(_incident(db_engine), revision, self.ACTION), LIVE, clients)
        assert result["fix_outcome"] == "applied"

    @pytest.mark.anyio
    async def test_the_second_action_of_a_fix_follows_its_own_first_write(
        self, db_engine: Engine
    ) -> None:
        # After Argus's own write the cluster numbers a new revision; the next
        # action of the same fix must not be refused for that.
        clients, apps = self._clients()
        restart = ProposedAction(
            name="restart_deployment",
            risk="low",
            params={"deployment_name": "memory-zombie", "namespace": "crypt"},
        )
        apps.after_patch = lambda patched: patched.metadata.annotations.update({kf.REVISION: "2"})

        result = await apply_fix(
            _state(_incident(db_engine), 1, self.ACTION, restart), LIVE, clients
        )

        assert [record["status"] for record in result["action_results"]] == ["applied", "applied"]
        assert len(apps.bodies()) == 2


@h_settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(diagnosed=st.integers(1, 40), live=st.integers(1, 40))
def test_property_a_fix_is_written_only_to_the_revision_it_was_made_for(
    diagnosed: int, live: int
) -> None:
    client, apps = _cluster()
    _set_revision(apps, "frozen-specter", live)

    record = asyncio.run(execute_action("restart_deployment", RESTART, LIVE, client, diagnosed))

    written = len(apps.bodies())
    assert written == (1 if diagnosed == live else 0)
    assert record.status == ("applied" if diagnosed == live else "refused")
