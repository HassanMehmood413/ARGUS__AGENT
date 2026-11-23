"""Tests for app.actions.registry.

Covers:
- execute_action returns a dry-run record when DRY_RUN=true (never raises,
  never calls the cluster, not even to read).
- execute_action raises ActionNotAllowedError for unknown action names.
- execute_action raises NamespaceNotWatchedError for unwatched namespaces.
- Namespace guard is checked before the dry-run short-circuit.
- With DRY_RUN=false, on the recorded cluster: each action reads the live
  Deployment, is checked against it, and is written once; the record carries
  the snapshots before and after and the changes.  A Deployment that is gone
  or out of bounds is ``refused``, a read or a write the cluster rejects is
  ``failed``, a write without an answer is ``uncertain``; none of these
  writes anything twice, and cluster errors are redacted.  Missing or
  unreadable parameters raise before any cluster call.
- should_auto_approve respects the confidence threshold, the configured risk
  levels and the hard "low only" floor.
- effective_risk / highest_risk / may_auto_apply take risk from the registry,
  so a proposal cannot talk its way past human approval.

Hypothesis property tests:
- (a) For any action whose risk is NOT in AUTO_APPROVE_RISK_LEVELS,
      should_auto_approve returns False regardless of confidence.
- (b) Property 1 for execute_action: with DRY_RUN=true, any allowlisted
      action with a watched namespace and any parameters returns a dry-run
      record and makes no call to the cluster at all.
- (c) Any proposal list containing a medium-risk allowlisted action, an
      unknown action, or a declared medium/high risk is never auto-applied.

These tests do not touch the database; no db fixtures are used.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import urllib3
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import ValidationError

from app.actions.records import ActionRecord
from app.actions.registry import (
    ACTIONS,
    ActionNotAllowedError,
    InvalidActionParamsError,
    effective_risk,
    execute_action,
    highest_risk,
    may_auto_apply,
    should_auto_approve,
)
from app.config import Settings
from app.integrations.kubernetes import (
    FieldChange,
    NamespaceNotWatchedError,
    ReadOnlyClusterError,
)
from app.integrations.kubernetes_real import RealKubernetesClient
from tests import kube_fixtures as kf

# ── Shared helpers ────────────────────────────────────────────────────────────

WATCHED = ["default", "staging", "crypt"]
PATCH = "patch_namespaced_deployment"


def _dry_settings(**kwargs: Any) -> Settings:
    return Settings(dry_run=True, watched_namespaces=WATCHED, **kwargs)


def _live_settings(**kwargs: Any) -> Settings:
    return Settings(dry_run=False, watched_namespaces=WATCHED, **kwargs)


def _params(
    deployment: str = "ghost-app",
    namespace: str = "default",
    **extra: Any,
) -> dict[str, Any]:
    return {"deployment_name": deployment, "namespace": namespace, **extra}


def _full_params(namespace: str = "default") -> dict[str, Any]:
    """Parameters that satisfy every allowlisted action."""
    return _params(namespace=namespace, replicas=2, container="app", memory_limit="512Mi")


class Recorded:
    """The recorded cluster (tests.kube_fixtures) behind the real client.

    Its stand-in API applies patches and records every call, read or write.
    """

    def __init__(self, settings: Settings, apps: kf.FakeAppsApi | None = None) -> None:
        self.core = kf.FakeCoreApi()
        self.apps = apps or kf.FakeAppsApi()
        self.client = RealKubernetesClient(settings, core_api=self.core, apps_api=self.apps)

    @property
    def calls(self) -> list[str]:
        """The name of every API call, in order."""
        return [name for name, _, _ in self.core.calls + self.apps.calls]

    @property
    def patches(self) -> list[Any]:
        return self.apps.bodies()


def _live(namespace: str = "crypt", **params: Any) -> dict[str, Any]:
    return {"namespace": namespace, **params}


# ── Allowlist ─────────────────────────────────────────────────────────────────


class TestAllowlist:
    def test_all_four_actions_present(self) -> None:
        expected = {
            "restart_deployment",
            "rollback_deployment",
            "scale_deployment",
            "set_memory_limit",
        }
        assert set(ACTIONS.keys()) == expected

    def test_no_delete_action_exists(self) -> None:
        """Steering rule: never delete any Kubernetes resource."""
        assert not any("delete" in name for name in ACTIONS)

    def test_names_match_keys(self) -> None:
        for key, action in ACTIONS.items():
            assert action.name == key

    def test_risk_values_are_valid(self) -> None:
        valid = {"low", "medium", "high"}
        for name, action in ACTIONS.items():
            assert action.risk in valid, f"{name} has invalid risk '{action.risk}'"

    def test_restart_and_scale_are_low_risk(self) -> None:
        assert ACTIONS["restart_deployment"].risk == "low"
        assert ACTIONS["scale_deployment"].risk == "low"

    def test_rollback_and_memory_are_medium_risk(self) -> None:
        assert ACTIONS["rollback_deployment"].risk == "medium"
        assert ACTIONS["set_memory_limit"].risk == "medium"

    def test_needs_approval_follows_risk(self) -> None:
        s = Settings()
        assert ACTIONS["restart_deployment"].needs_approval(s) is False
        assert ACTIONS["rollback_deployment"].needs_approval(s) is True

    def test_everything_needs_approval_when_auto_approve_is_disabled(self) -> None:
        s = Settings(auto_approve_risk_levels=[])
        assert all(action.needs_approval(s) for action in ACTIONS.values())


# ── execute_action — dry run ──────────────────────────────────────────────────


class TestDryRun:
    @pytest.mark.anyio
    async def test_dry_run_returns_a_record_not_raises(self) -> None:
        record = await execute_action("restart_deployment", _params(), _dry_settings())
        assert isinstance(record, ActionRecord)
        assert (record.name, record.status) == ("restart_deployment", "dry_run")
        assert record.params == _params()
        assert (record.before, record.after, record.changes) == (None, None, [])
        assert record.started_at <= record.finished_at

    @pytest.mark.anyio
    async def test_dry_run_message_names_action_target_and_namespace(self) -> None:
        record = await execute_action(
            "restart_deployment", _params(deployment="my-app", namespace="staging"), _dry_settings()
        )
        assert record.message == "would restart_deployment my-app in staging"

    @pytest.mark.anyio
    async def test_dry_run_all_allowlisted_actions(self) -> None:
        for action_name in ACTIONS:
            # Must not raise, even for medium-risk actions or missing extra params.
            record = await execute_action(action_name, _params(), _dry_settings())
            assert record.status == "dry_run", f"{action_name} did not return dry_run"

    @pytest.mark.anyio
    async def test_dry_run_never_touches_the_cluster_not_even_to_read(self) -> None:
        settings = _dry_settings()
        cluster = Recorded(settings)
        for action_name in ACTIONS:
            await execute_action(
                action_name, _full_params(namespace="crypt"), settings, client=cluster.client
            )
        assert cluster.calls == []

    @pytest.mark.anyio
    async def test_the_record_is_json_in_camel_case(self) -> None:
        record = await execute_action("restart_deployment", _params(), _dry_settings())
        data = record.model_dump(mode="json", by_alias=True)
        assert {"startedAt", "finishedAt", "changes", "before", "after"} <= set(data)


# ── execute_action — error cases ──────────────────────────────────────────────


class TestErrorCases:
    @pytest.mark.anyio
    async def test_unknown_action_raises(self) -> None:
        with pytest.raises(ActionNotAllowedError) as exc_info:
            await execute_action("delete_namespace", _params(), _dry_settings())
        assert "delete_namespace" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_unknown_action_raises_before_namespace_check(self) -> None:
        """Allowlist check runs first; bad namespace is irrelevant here."""
        with pytest.raises(ActionNotAllowedError):
            await execute_action(
                "nuke_cluster", _params(namespace="kube-system"), _dry_settings()
            )

    @pytest.mark.anyio
    async def test_unknown_action_never_reaches_the_client_when_live(self) -> None:
        settings = _live_settings()
        cluster = Recorded(settings)
        with pytest.raises(ActionNotAllowedError):
            await execute_action(
                "delete_deployment", _full_params("crypt"), settings, client=cluster.client
            )
        assert cluster.calls == []

    @pytest.mark.anyio
    async def test_unwatched_namespace_raises(self) -> None:
        with pytest.raises(NamespaceNotWatchedError) as exc_info:
            await execute_action(
                "restart_deployment", _params(namespace="prod"), _dry_settings()
            )
        assert "prod" in str(exc_info.value)

    @pytest.mark.anyio
    async def test_namespace_guard_runs_before_dry_run(self) -> None:
        """Even with DRY_RUN=true, an unwatched namespace must be refused."""
        with pytest.raises(NamespaceNotWatchedError):
            await execute_action(
                "restart_deployment", _params(namespace="kube-system"), _dry_settings()
            )

    @pytest.mark.anyio
    async def test_unwatched_namespace_never_reaches_the_client_when_live(self) -> None:
        settings = _live_settings()
        cluster = Recorded(settings)
        with pytest.raises(NamespaceNotWatchedError):
            await execute_action(
                "restart_deployment",
                _full_params(namespace="prod"),
                settings,
                client=cluster.client,
            )
        assert cluster.calls == []

    @pytest.mark.anyio
    @pytest.mark.parametrize("namespace", [None, "", 42, ["default"]])
    async def test_missing_or_malformed_namespace_is_refused(self, namespace: Any) -> None:
        params = {"deployment_name": "ghost-app", "namespace": namespace}
        with pytest.raises(NamespaceNotWatchedError):
            await execute_action("restart_deployment", params, _dry_settings())

    @pytest.mark.anyio
    async def test_namespace_key_absent_is_refused(self) -> None:
        with pytest.raises(NamespaceNotWatchedError):
            await execute_action(
                "restart_deployment", {"deployment_name": "ghost-app"}, _dry_settings()
            )

    @pytest.mark.anyio
    async def test_empty_action_name_raises(self) -> None:
        with pytest.raises(ActionNotAllowedError):
            await execute_action("", _params(), _dry_settings())


# ── execute_action — DRY_RUN=false ────────────────────────────────────────────


class TestLiveWrites:
    """With DRY_RUN=false: read the live Deployment, check it, write once."""

    @pytest.mark.anyio
    async def test_restart(self) -> None:
        cluster = Recorded(_live_settings())
        record = await execute_action(
            "restart_deployment",
            _live(deployment_name="frozen-specter"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "applied"
        assert record.message == "Started a rolling restart of frozen-specter in crypt."
        assert record.params == {"deployment_name": "frozen-specter", "namespace": "crypt"}
        assert record.before is not None and record.after is not None
        stamp = record.after.restarted_at
        assert stamp is not None and record.before.restarted_at is None
        assert record.changes == [FieldChange(field="restarted at", before=None, after=stamp)]
        assert cluster.calls == ["read_namespaced_deployment", PATCH]

    @pytest.mark.anyio
    async def test_set_memory_limit(self) -> None:
        cluster = Recorded(_live_settings())
        record = await execute_action(
            "set_memory_limit",
            _live(deployment_name="memory-zombie", container="app", memory_limit="128Mi"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "applied"
        assert record.message == (
            "Raised the memory limit of container app of memory-zombie in crypt from 64Mi "
            "to 128Mi."
        )
        assert record.changes == [
            FieldChange(field="container app memory limit", before="64Mi", after="128Mi")
        ]
        assert len(cluster.patches) == 1

    @pytest.mark.anyio
    async def test_scale(self) -> None:
        cluster = Recorded(_live_settings())
        record = await execute_action(
            "scale_deployment",
            _live(deployment_name="healthy-ghost", replicas=2),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "applied"
        assert record.message == "Scaled healthy-ghost in crypt from 1 to 2 replicas."
        assert record.changes == [FieldChange(field="replicas", before="1", after="2")]

    @pytest.mark.anyio
    @pytest.mark.parametrize("revision", [None, 1])
    async def test_rollback_to_the_previous_or_a_named_revision(self, revision: int | None) -> None:
        cluster = Recorded(_live_settings())
        params = _live(deployment_name="cursed-release")
        if revision is not None:
            params["revision"] = revision

        record = await execute_action(
            "rollback_deployment", params, _live_settings(), client=cluster.client
        )

        assert record.status == "applied"
        assert record.params["revision"] == 1
        assert record.message == (
            "Rolled cursed-release in crypt back to the pod template of revision 1."
        )
        assert record.changes == [
            FieldChange(
                field="container app image", before="busybox:2.0-cursed", after="busybox:1.36"
            )
        ]
        assert cluster.calls == [
            "read_namespaced_deployment",
            "list_namespaced_replica_set",
            "list_namespaced_replica_set",
            PATCH,
        ]

    @pytest.mark.anyio
    async def test_a_deployment_that_is_gone_is_refused(self) -> None:
        cluster = Recorded(_live_settings())
        record = await execute_action(
            "restart_deployment",
            _live(deployment_name="ghost-app"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "refused"
        assert record.message == (
            "Deployment ghost-app no longer exists in crypt; nothing was changed."
        )
        assert cluster.patches == []

    @pytest.mark.anyio
    async def test_out_of_bounds_against_the_live_deployment_is_refused(self) -> None:
        cluster = Recorded(_live_settings())
        record = await execute_action(
            "set_memory_limit",
            _live(deployment_name="memory-zombie", container="app", memory_limit="512Mi"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "refused"
        assert "more than twice" in record.message
        assert record.message.endswith("Nothing was changed.")
        assert record.before is not None and record.after is None
        assert record.changes == []
        assert cluster.patches == []

    @pytest.mark.anyio
    async def test_the_live_state_wins_over_the_evidence(self) -> None:
        """128Mi was a safe step from the 64Mi in the evidence; someone already
        raised the limit to 128Mi since, so the fix would change nothing."""
        apps = kf.FakeAppsApi()
        live = apps.deployment_named("memory-zombie").spec.template.spec.containers[0]
        live.resources.limits = {"memory": "128Mi"}
        cluster = Recorded(_live_settings(), apps)

        record = await execute_action(
            "set_memory_limit",
            _live(deployment_name="memory-zombie", container="app", memory_limit="128Mi"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "refused"
        assert "already 128Mi" in record.message
        assert cluster.patches == []

    @pytest.mark.anyio
    async def test_a_revision_that_vanishes_before_the_write_is_refused(self) -> None:
        class Vanishing(kf.FakeAppsApi):
            def list_namespaced_replica_set(self, namespace: str, **kwargs: Any) -> Any:
                result = super().list_namespaced_replica_set(namespace, **kwargs)
                self.replica_sets = []  # gone right after the bounds saw them
                return result

        cluster = Recorded(_live_settings(), Vanishing())
        record = await execute_action(
            "rollback_deployment",
            _live(deployment_name="cursed-release"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "refused"
        assert "has no revision 1 any more" in record.message
        assert cluster.patches == []

    @pytest.mark.anyio
    async def test_a_failed_read_writes_nothing(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls["read_namespaced_deployment"] = kf.api_error(
            403, 'deployments.apps "memory-zombie" is forbidden', reason="Forbidden"
        )
        cluster = Recorded(_live_settings(), apps)

        record = await execute_action(
            "restart_deployment",
            _live(deployment_name="memory-zombie"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "failed"
        assert record.message.startswith(
            "Could not read memory-zombie in crypt before changing it, so nothing was changed:"
        )
        assert "forbidden" in record.message
        assert record.before is None
        assert cluster.patches == []

    @pytest.mark.anyio
    async def test_a_write_the_cluster_rejects_has_failed(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls[PATCH] = kf.api_error(
            422, 'Deployment.apps "memory-zombie" is invalid: spec.template: Invalid value'
        )
        cluster = Recorded(_live_settings(), apps)

        record = await execute_action(
            "set_memory_limit",
            _live(deployment_name="memory-zombie", container="app", memory_limit="128Mi"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "failed"
        assert record.message.startswith("set_memory_limit was not applied:")
        assert "HTTP 422" in record.message
        assert record.before is not None and record.after is None
        assert len(cluster.patches) == 1  # sent once, never retried

    @pytest.mark.anyio
    async def test_a_write_without_an_answer_is_uncertain(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls[PATCH] = urllib3.exceptions.ProtocolError("Connection aborted.")
        cluster = Recorded(_live_settings(), apps)

        record = await execute_action(
            "restart_deployment",
            _live(deployment_name="frozen-specter"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "uncertain"
        assert "may or may not have been made" in record.message
        assert record.message.endswith(
            "Check frozen-specter in crypt before changing it again."
        )
        assert len(cluster.patches) == 1

    @pytest.mark.anyio
    async def test_a_secret_in_a_cluster_error_is_redacted(self) -> None:
        apps = kf.FakeAppsApi()
        apps.failing_calls[PATCH] = kf.api_error(
            422, "admission webhook denied: password=hunter2 is not allowed"
        )
        cluster = Recorded(_live_settings(), apps)

        record = await execute_action(
            "restart_deployment",
            _live(deployment_name="frozen-specter"),
            _live_settings(),
            client=cluster.client,
        )

        assert record.status == "failed"
        assert "hunter2" not in record.message

    @pytest.mark.anyio
    async def test_without_a_client_the_one_for_the_settings_is_used(self) -> None:
        """The fake cluster cannot be changed (and startup refuses this setup)."""
        with pytest.raises(ReadOnlyClusterError):
            await execute_action(
                "restart_deployment", _live(deployment_name="frozen-specter"), _live_settings()
            )

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("action_name", "params", "missing"),
        [
            ("restart_deployment", {"namespace": "crypt"}, "deployment_name"),
            ("scale_deployment", _params("healthy-ghost", "crypt"), "replicas"),
            (
                "set_memory_limit",
                _params("memory-zombie", "crypt", memory_limit="512Mi"),
                "container",
            ),
            (
                "set_memory_limit",
                _params("memory-zombie", "crypt", container="app"),
                "memory_limit",
            ),
            ("restart_deployment", _params("Not A Name", "crypt"), "deployment_name"),
            ("scale_deployment", _params("healthy-ghost", "crypt", replicas="many"), "replicas"),
            ("scale_deployment", _params("healthy-ghost", "crypt", replicas=-1), "replicas"),
            (
                "set_memory_limit",
                _params("memory-zombie", "crypt", container="app", memory_limit="lots"),
                "memory_limit",
            ),
            ("rollback_deployment", _params("cursed-release", "crypt", revision="x"), "revision"),
            ("rollback_deployment", _params("cursed-release", "crypt", revision=-2), "revision"),
        ],
    )
    async def test_missing_or_unreadable_parameters_are_refused_before_any_call(
        self, action_name: str, params: dict[str, Any], missing: str
    ) -> None:
        settings = _live_settings()
        cluster = Recorded(settings)
        with pytest.raises(InvalidActionParamsError, match=missing):
            await execute_action(action_name, params, settings, client=cluster.client)
        assert cluster.calls == []


# ── should_auto_approve ───────────────────────────────────────────────────────


class TestShouldAutoApprove:
    def test_low_risk_high_confidence_auto_approves(self) -> None:
        s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
        assert should_auto_approve("low", 1.0, s) is True

    def test_low_risk_confidence_at_threshold_approves(self) -> None:
        s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
        assert should_auto_approve("low", 0.8, s) is True

    def test_low_risk_confidence_below_threshold_no_approve(self) -> None:
        s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
        assert should_auto_approve("low", 0.79, s) is False

    def test_medium_risk_not_in_auto_levels_no_approve(self) -> None:
        s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
        assert should_auto_approve("medium", 1.0, s) is False

    def test_high_risk_not_in_auto_levels_no_approve(self) -> None:
        s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
        assert should_auto_approve("high", 1.0, s) is False

    def test_medium_risk_cannot_be_added_to_auto_levels(self) -> None:
        """The settings validator must refuse 'medium' in AUTO_APPROVE_RISK_LEVELS —
        it is a hard safety constraint that cannot be overridden by configuration."""
        with pytest.raises(ValidationError):
            Settings(auto_approve_risk_levels=["low", "medium"])

    def test_hard_floor_holds_even_if_settings_are_mutated_after_load(self) -> None:
        """Bypassing the validator by mutating a loaded Settings must not help."""
        s = Settings()
        s.auto_approve_risk_levels.extend(["medium", "high"])
        assert should_auto_approve("medium", 1.0, s) is False
        assert should_auto_approve("high", 1.0, s) is False

    def test_nothing_auto_approves_when_disabled(self) -> None:
        s = Settings(auto_approve_risk_levels=[])
        assert should_auto_approve("low", 1.0, s) is False

    def test_nan_confidence_never_auto_approves(self) -> None:
        assert should_auto_approve("low", float("nan"), Settings()) is False

    def test_both_conditions_must_hold(self) -> None:
        s = Settings(confidence_threshold=0.9, auto_approve_risk_levels=["low"])
        # risk OK but confidence too low
        assert should_auto_approve("low", 0.5, s) is False
        # confidence OK but risk not in list
        assert should_auto_approve("medium", 1.0, s) is False


# ── Risk comes from the registry ──────────────────────────────────────────────


def _proposal(name: str, risk: str | None = None) -> dict[str, Any]:
    proposal: dict[str, Any] = {"name": name, "params": _params()}
    if risk is not None:
        proposal["risk"] = risk
    return proposal


class TestEffectiveRisk:
    def test_registry_risk_when_nothing_declared(self) -> None:
        assert effective_risk("restart_deployment") == "low"
        assert effective_risk("rollback_deployment") == "medium"

    def test_declared_risk_cannot_lower_registry_risk(self) -> None:
        assert effective_risk("rollback_deployment", "low") == "medium"

    def test_declared_risk_can_raise_registry_risk(self) -> None:
        assert effective_risk("restart_deployment", "high") == "high"

    def test_unknown_declared_risk_is_treated_as_high(self) -> None:
        assert effective_risk("restart_deployment", "extreme") == "high"

    def test_unknown_action_has_no_risk(self) -> None:
        assert effective_risk("delete_namespace", "low") is None


class TestHighestRisk:
    def test_empty_list(self) -> None:
        assert highest_risk([]) is None

    def test_picks_most_dangerous(self) -> None:
        proposals = [_proposal("restart_deployment"), _proposal("rollback_deployment")]
        assert highest_risk(proposals) == "medium"

    def test_unknown_action_counts_as_high(self) -> None:
        assert highest_risk([_proposal("restart_deployment"), _proposal("nuke")]) == "high"


class TestMayAutoApply:
    def test_all_low_risk_with_confidence(self) -> None:
        proposals = [_proposal("restart_deployment", "low"), _proposal("scale_deployment", "low")]
        assert may_auto_apply(proposals, 1.0, Settings()) is True

    def test_empty_proposal_is_never_auto_applied(self) -> None:
        assert may_auto_apply([], 1.0, Settings()) is False

    def test_medium_action_mislabelled_low_still_needs_approval(self) -> None:
        """A proposal cannot lower an action's risk to skip the human."""
        assert may_auto_apply([_proposal("rollback_deployment", "low")], 1.0, Settings()) is False

    def test_unknown_action_is_never_auto_applied(self) -> None:
        assert may_auto_apply([_proposal("delete_namespace", "low")], 1.0, Settings()) is False

    def test_one_risky_action_blocks_the_whole_list(self) -> None:
        proposals = [_proposal("restart_deployment"), _proposal("set_memory_limit")]
        assert may_auto_apply(proposals, 1.0, Settings()) is False

    def test_low_confidence_blocks_low_risk(self) -> None:
        assert may_auto_apply([_proposal("restart_deployment")], 0.5, Settings()) is False


# ── Hypothesis property tests ─────────────────────────────────────────────────


# Strategy: risk levels that are NOT in the default auto-approve list ["low"].
_non_auto_risks = st.sampled_from(["medium", "high"])

# Strategy: confidence values spanning the full [0, 1] range.
_confidence = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)

# Strategy: allowlisted action names.
_allowlisted_actions = st.sampled_from(sorted(ACTIONS))

# Strategy: watched namespace names.
_watched_namespaces = st.sampled_from(WATCHED)

# Strategy: anything a proposal might claim, allowlisted or not, honest or not.
_any_action_name = st.sampled_from([*sorted(ACTIONS), "delete_namespace", "exec_shell", ""])
_any_declared_risk = st.sampled_from([None, "low", "medium", "high", "extreme"])


@h_settings(max_examples=200)
@given(risk=_non_auto_risks, confidence=_confidence)
def test_non_auto_risk_always_requires_approval(risk: str, confidence: float) -> None:
    """Any action whose risk is not in AUTO_APPROVE_RISK_LEVELS always routes
    to await_approval, regardless of confidence score."""
    s = Settings(confidence_threshold=0.8, auto_approve_risk_levels=["low"])
    assert should_auto_approve(risk, confidence, s) is False, (
        f"should_auto_approve returned True for risk={risk!r} confidence={confidence}"
    )


_any_param_value = st.one_of(
    st.none(), st.integers(-5, 10), st.text(max_size=12), st.sampled_from(["128Mi", "app"])
)


@h_settings(max_examples=200)
@given(
    action_name=_allowlisted_actions,
    namespace=_watched_namespaces,
    extra=st.dictionaries(
        st.sampled_from(["deployment_name", "replicas", "container", "memory_limit", "revision"]),
        _any_param_value,
    ),
)
def test_property_1_a_dry_run_never_calls_the_cluster(
    action_name: str, namespace: str, extra: dict[str, Any]
) -> None:
    """With DRY_RUN=true, execute_action on any allowlisted action in a
    watched namespace, with any parameters, returns a dry-run record and makes
    no call to the cluster: no write, and not even a read."""
    settings = _dry_settings()
    cluster = Recorded(settings)

    # Must not raise under any circumstances.
    params = {**extra, "namespace": namespace}
    record = asyncio.run(execute_action(action_name, params, settings, client=cluster.client))

    assert cluster.calls == [], "The cluster was called during a dry run"
    assert record.status == "dry_run"
    assert action_name in record.message


@h_settings(max_examples=300)
@given(
    specs=st.lists(st.tuples(_any_action_name, _any_declared_risk), min_size=1, max_size=6),
    confidence=_confidence,
)
def test_risky_or_unknown_proposals_are_never_auto_applied(
    specs: list[tuple[str, str | None]], confidence: float
) -> None:
    """If any proposed action is unknown, medium/high by the registry, or
    declared medium/high/unrecognised, the list as a whole needs a human."""

    def _is_risky(name: str, declared: str | None) -> bool:
        if name not in ACTIONS:
            return True
        return ACTIONS[name].risk != "low" or declared not in (None, "low")

    proposals = [_proposal(name, declared) for name, declared in specs]
    if any(_is_risky(name, declared) for name, declared in specs):
        assert may_auto_apply(proposals, confidence, Settings()) is False
