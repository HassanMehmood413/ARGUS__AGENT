"""Tests for app.actions.registry.

Covers:
- execute_action returns a dry-run dict when DRY_RUN=true (never raises).
- execute_action raises ActionNotAllowedError for unknown action names.
- execute_action raises NamespaceNotWatchedError for unwatched namespaces.
- Namespace guard is checked before the dry-run short-circuit.
- With DRY_RUN=false, execute_action dispatches to the matching
  KubernetesClient write method with the right arguments, and — because the
  real client's writes are stubs in this phase — fails with
  NotImplementedError instead of reporting a fix that was never made.
- should_auto_approve respects the confidence threshold, the configured risk
  levels and the hard "low only" floor.
- effective_risk / highest_risk / may_auto_apply take risk from the registry,
  so a proposal cannot talk its way past human approval.

Hypothesis property tests:
- (a) For any action whose risk is NOT in AUTO_APPROVE_RISK_LEVELS,
      should_auto_approve returns False regardless of confidence.
- (b) With DRY_RUN=true, execute_action on any allowlisted action with a
      watched namespace returns a dry-run dict and never calls a Kubernetes
      write method.
- (c) Any proposal list containing a medium-risk allowlisted action, an
      unknown action, or a declared medium/high risk is never auto-applied.

These tests do not touch the database; no db fixtures are used.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st
from pydantic import ValidationError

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
from app.integrations.kubernetes import NamespaceNotWatchedError
from app.integrations.kubernetes_fake import FakeKubernetesClient

# ── Shared helpers ────────────────────────────────────────────────────────────

WATCHED = ["default", "staging"]
PHASE_4 = "real writes arrive in Phase 4"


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


class SpyClient(FakeKubernetesClient):
    """Kubernetes client whose writes are recorded instead of performed."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def restart_deployment(self, deployment_name: str, namespace: str) -> dict[str, Any]:
        self.calls.append(("restart_deployment", (deployment_name, namespace)))
        return {"status": "spy"}

    async def rollback_deployment(
        self, deployment_name: str, namespace: str, revision: int = 0
    ) -> dict[str, Any]:
        self.calls.append(("rollback_deployment", (deployment_name, namespace, revision)))
        return {"status": "spy"}

    async def scale_deployment(
        self, deployment_name: str, namespace: str, replicas: int
    ) -> dict[str, Any]:
        self.calls.append(("scale_deployment", (deployment_name, namespace, replicas)))
        return {"status": "spy"}

    async def set_memory_limit(
        self, deployment_name: str, namespace: str, container: str, memory_limit: str
    ) -> dict[str, Any]:
        self.calls.append(
            ("set_memory_limit", (deployment_name, namespace, container, memory_limit))
        )
        return {"status": "spy"}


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
    async def test_dry_run_returns_dict_not_raises(self) -> None:
        result = await execute_action("restart_deployment", _params(), _dry_settings())
        assert isinstance(result, dict)

    @pytest.mark.anyio
    async def test_dry_run_status_is_dry_run(self) -> None:
        result = await execute_action("restart_deployment", _params(), _dry_settings())
        assert result["status"] == "dry_run"

    @pytest.mark.anyio
    async def test_dry_run_message_names_action_target_and_namespace(self) -> None:
        result = await execute_action(
            "restart_deployment", _params(deployment="my-app", namespace="staging"), _dry_settings()
        )
        assert result["message"] == "would restart_deployment my-app in staging"

    @pytest.mark.anyio
    async def test_dry_run_all_allowlisted_actions(self) -> None:
        for action_name in ACTIONS:
            # Must not raise, even for medium-risk actions or missing extra params.
            result = await execute_action(action_name, _params(), _dry_settings())
            assert result["status"] == "dry_run", f"{action_name} did not return dry_run"

    @pytest.mark.anyio
    async def test_dry_run_never_touches_the_client(self) -> None:
        settings = _dry_settings()
        spy = SpyClient(settings)
        for action_name in ACTIONS:
            await execute_action(action_name, _full_params(), settings, client=spy)
        assert spy.calls == []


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
        spy = SpyClient(settings)
        with pytest.raises(ActionNotAllowedError):
            await execute_action("delete_deployment", _full_params(), settings, client=spy)
        assert spy.calls == []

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
        spy = SpyClient(settings)
        with pytest.raises(NamespaceNotWatchedError):
            await execute_action(
                "restart_deployment", _full_params(namespace="prod"), settings, client=spy
            )
        assert spy.calls == []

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


class TestLiveDispatch:
    """With DRY_RUN=false the registry hands the action to the Kubernetes client."""

    @pytest.mark.anyio
    @pytest.mark.parametrize("action_name", sorted(ACTIONS))
    async def test_live_action_fails_loudly_until_phase_4(self, action_name: str) -> None:
        """No stub may report success for a change it did not make."""
        with pytest.raises(NotImplementedError, match=PHASE_4) as exc_info:
            await execute_action(action_name, _full_params(), _live_settings())
        assert action_name in str(exc_info.value)

    @pytest.mark.anyio
    async def test_restart_dispatches_to_client(self) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        result = await execute_action("restart_deployment", _params(), settings, client=spy)
        assert result == {"status": "spy"}
        assert spy.calls == [("restart_deployment", ("ghost-app", "default"))]

    @pytest.mark.anyio
    async def test_rollback_dispatches_with_revision(self) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        await execute_action("rollback_deployment", _params(revision=3), settings, client=spy)
        assert spy.calls == [("rollback_deployment", ("ghost-app", "default", 3))]

    @pytest.mark.anyio
    async def test_rollback_defaults_to_previous_revision(self) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        await execute_action("rollback_deployment", _params(), settings, client=spy)
        assert spy.calls == [("rollback_deployment", ("ghost-app", "default", 0))]

    @pytest.mark.anyio
    async def test_scale_dispatches_with_replicas(self) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        await execute_action(
            "scale_deployment", _params(namespace="staging", replicas=3), settings, client=spy
        )
        assert spy.calls == [("scale_deployment", ("ghost-app", "staging", 3))]

    @pytest.mark.anyio
    async def test_set_memory_limit_dispatches_with_container_and_limit(self) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        await execute_action(
            "set_memory_limit",
            _params(container="app", memory_limit="512Mi"),
            settings,
            client=spy,
        )
        assert spy.calls == [("set_memory_limit", ("ghost-app", "default", "app", "512Mi"))]

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        ("action_name", "params", "missing"),
        [
            ("restart_deployment", {"namespace": "default"}, "deployment_name"),
            ("scale_deployment", _params(), "replicas"),
            ("set_memory_limit", _params(memory_limit="512Mi"), "container"),
            ("set_memory_limit", _params(container="app"), "memory_limit"),
        ],
    )
    async def test_missing_parameter_is_rejected_before_any_write(
        self, action_name: str, params: dict[str, Any], missing: str
    ) -> None:
        settings = _live_settings()
        spy = SpyClient(settings)
        with pytest.raises(InvalidActionParamsError, match=missing):
            await execute_action(action_name, params, settings, client=spy)
        assert spy.calls == []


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


@h_settings(max_examples=200)
@given(action_name=_allowlisted_actions, namespace=_watched_namespaces)
def test_dry_run_never_calls_the_write_client(action_name: str, namespace: str) -> None:
    """With DRY_RUN=true, execute_action on any allowlisted action in a
    watched namespace always returns a dry-run dict and never calls a
    Kubernetes write method."""
    settings = _dry_settings()
    spy = SpyClient(settings)

    # Must not raise under any circumstances.
    result = asyncio.run(
        execute_action(action_name, _full_params(namespace=namespace), settings, client=spy)
    )

    assert spy.calls == [], "A Kubernetes write was attempted during a dry run"
    assert result["status"] == "dry_run", "Status must be 'dry_run'"
    assert isinstance(result["message"], str), "Message must be a string"
    assert action_name in result["message"]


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
