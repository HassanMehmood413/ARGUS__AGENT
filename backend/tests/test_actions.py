"""Tests for app.actions.registry.

Covers:
- execute_action returns a dry-run dict when DRY_RUN=true (never raises).
- execute_action raises ActionNotAllowedError for unknown action names.
- execute_action raises NamespaceNotWatchedError for unwatched namespaces.
- execute_action dispatches and returns a result dict when DRY_RUN=false.
- Namespace guard is checked before the dry-run short-circuit.
- should_auto_approve respects both confidence threshold and risk level.

Hypothesis property tests:
- (a) For any action whose risk is NOT in AUTO_APPROVE_RISK_LEVELS,
      should_auto_approve returns False regardless of confidence.
- (b) With DRY_RUN=true, execute_action on any allowlisted action with a
      watched namespace always returns a dry-run dict and never raises.

These tests do not touch the database; no db fixtures are used.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import settings as h_settings
from hypothesis import strategies as st

from app.actions.registry import (
    ACTIONS,
    ActionNotAllowedError,
    execute_action,
    should_auto_approve,
)
from app.config import Settings
from app.integrations.kubernetes import NamespaceNotWatchedError

# ── Shared settings helpers ───────────────────────────────────────────────────

WATCHED = ["default", "staging"]


def _dry_settings(**kwargs: object) -> Settings:
    return Settings(dry_run=True, watched_namespaces=WATCHED, **kwargs)  # type: ignore[arg-type]


def _live_settings(**kwargs: object) -> Settings:
    return Settings(dry_run=False, watched_namespaces=WATCHED, **kwargs)  # type: ignore[arg-type]


def _params(
    deployment: str = "ghost-app",
    namespace: str = "default",
    **extra: object,
) -> dict[str, object]:
    return {"deployment_name": deployment, "namespace": namespace, **extra}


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


# ── execute_action — dry run ──────────────────────────────────────────────────


class TestDryRun:
    def test_dry_run_returns_dict_not_raises(self) -> None:
        result = execute_action("restart_deployment", _params(), _dry_settings())
        assert isinstance(result, dict)

    def test_dry_run_status_is_dry_run(self) -> None:
        result = execute_action("restart_deployment", _params(), _dry_settings())
        assert result["status"] == "dry_run"

    def test_dry_run_message_mentions_action(self) -> None:
        result = execute_action("restart_deployment", _params(), _dry_settings())
        assert "restart_deployment" in result["message"]

    def test_dry_run_message_mentions_target(self) -> None:
        result = execute_action(
            "restart_deployment",
            _params(deployment="my-app"),
            _dry_settings(),
        )
        assert "my-app" in result["message"]

    def test_dry_run_all_allowlisted_actions(self) -> None:
        for action_name in ACTIONS:
            result = execute_action(action_name, _params(), _dry_settings())
            assert result["status"] == "dry_run", f"{action_name} did not return dry_run"

    def test_dry_run_never_raises_for_allowlisted(self) -> None:
        for action_name in ACTIONS:
            # Must not raise, even for medium-risk actions.
            execute_action(action_name, _params(), _dry_settings())


# ── execute_action — error cases ──────────────────────────────────────────────


class TestErrorCases:
    def test_unknown_action_raises(self) -> None:
        with pytest.raises(ActionNotAllowedError) as exc_info:
            execute_action("delete_namespace", _params(), _dry_settings())
        assert "delete_namespace" in str(exc_info.value)

    def test_unknown_action_raises_before_namespace_check(self) -> None:
        """Allowlist check runs first; bad namespace is irrelevant here."""
        with pytest.raises(ActionNotAllowedError):
            execute_action(
                "nuke_cluster",
                _params(namespace="kube-system"),
                _dry_settings(),
            )

    def test_unwatched_namespace_raises(self) -> None:
        with pytest.raises(NamespaceNotWatchedError) as exc_info:
            execute_action("restart_deployment", _params(namespace="prod"), _dry_settings())
        assert "prod" in str(exc_info.value)

    def test_namespace_guard_runs_before_dry_run(self) -> None:
        """Even with DRY_RUN=true, an unwatched namespace must be refused."""
        with pytest.raises(NamespaceNotWatchedError):
            execute_action(
                "restart_deployment",
                _params(namespace="kube-system"),
                _dry_settings(),
            )

    def test_empty_action_name_raises(self) -> None:
        with pytest.raises(ActionNotAllowedError):
            execute_action("", _params(), _dry_settings())


# ── execute_action — live dispatch ────────────────────────────────────────────


class TestLiveDispatch:
    def test_restart_returns_result(self) -> None:
        result = execute_action("restart_deployment", _params(), _live_settings())
        assert result["status"] == "restarted"
        assert result["deployment"] == "ghost-app"

    def test_rollback_returns_result(self) -> None:
        result = execute_action("rollback_deployment", _params(), _live_settings())
        assert result["status"] == "rolled_back"

    def test_scale_returns_result_with_replicas(self) -> None:
        result = execute_action(
            "scale_deployment", _params(replicas=3), _live_settings()
        )
        assert result["status"] == "scaled"
        assert result["replicas"] == 3

    def test_set_memory_limit_returns_result(self) -> None:
        result = execute_action(
            "set_memory_limit",
            _params(container="app", memory_limit="512Mi"),
            _live_settings(),
        )
        assert result["status"] == "patched"
        assert result["memory_limit"] == "512Mi"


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
        with pytest.raises(Exception):  # pydantic ValidationError
            Settings(auto_approve_risk_levels=["low", "medium"])

    def test_both_conditions_must_hold(self) -> None:
        s = Settings(confidence_threshold=0.9, auto_approve_risk_levels=["low"])
        # risk OK but confidence too low
        assert should_auto_approve("low", 0.5, s) is False
        # confidence OK but risk not in list
        assert should_auto_approve("medium", 1.0, s) is False


# ── Hypothesis property tests ─────────────────────────────────────────────────


# Strategy: risk levels that are NOT in the default auto-approve list ["low"].
_non_auto_risks = st.sampled_from(["medium", "high"])

# Strategy: confidence values spanning the full [0, 1] range.
_confidence = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)

# Strategy: allowlisted action names.
_allowlisted_actions = st.sampled_from(list(ACTIONS.keys()))

# Strategy: watched namespace names.
_watched_namespaces = st.sampled_from(WATCHED)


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
def test_dry_run_never_raises_for_any_allowlisted_action(
    action_name: str, namespace: str
) -> None:
    """With DRY_RUN=true, execute_action on any allowlisted action in a
    watched namespace always returns a dry-run dict and never calls the
    Kubernetes write client."""
    s = _dry_settings()
    params = _params(namespace=namespace)

    # Must not raise under any circumstances.
    result = execute_action(action_name, params, s)

    assert isinstance(result, dict), "Result must be a dict"
    assert result["status"] == "dry_run", "Status must be 'dry_run'"
    assert isinstance(result["message"], str), "Message must be a string"
    assert len(result["message"]) > 0, "Message must be non-empty"
