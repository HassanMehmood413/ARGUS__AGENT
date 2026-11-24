"""Tests for app.config.Settings.

Covers:
- All defaults are correct.
- Each key setting can be overridden via keyword argument.
- Each key setting can be overridden via a real environment variable and via
  a `.env` file (values arrive as strings, exactly as in production).
- `.env.example` loads cleanly and matches the coded defaults.
- List fields accept comma-separated strings and JSON arrays.
- Validators reject out-of-range confidence_threshold, unknown llm_provider
  and unknown risk levels.
- Safety rule: settings fail to load if AUTO_APPROVE_RISK_LEVELS contains
  "medium" or "high" (keyword, environment variable or `.env` file), plus a
  Hypothesis property that loaded settings only ever auto-approve "low".
- The OpenAI API key is never exposed by repr() or model_dump().

The autouse `_isolated_settings_env` fixture in conftest.py guarantees these
tests see neither the developer's environment nor a local `.env` file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.config import Settings
from app.integrations.kubernetes import parse_memory_quantity

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


class TestDefaults:
    def test_dry_run_default_is_true(self) -> None:
        s = Settings()
        assert s.dry_run is True

    def test_watched_namespaces_default(self) -> None:
        s = Settings()
        assert s.watched_namespaces == ["default"]

    def test_llm_provider_default(self) -> None:
        s = Settings()
        assert s.llm_provider == "fake"

    def test_confidence_threshold_default(self) -> None:
        s = Settings()
        assert s.confidence_threshold == 0.8

    def test_auto_approve_risk_levels_default(self) -> None:
        s = Settings()
        assert s.auto_approve_risk_levels == ["low"]

    def test_database_url_default(self) -> None:
        s = Settings()
        assert s.database_url == "sqlite:///argus.db"

    def test_prometheus_url_default(self) -> None:
        s = Settings()
        assert s.prometheus_url == "http://localhost:9090"

    def test_openai_model_default(self) -> None:
        s = Settings()
        assert s.openai_model == "gpt-4o-mini"

    def test_openai_api_key_default_is_empty(self) -> None:
        s = Settings()
        assert s.openai_api_key.get_secret_value() == ""


class TestKeywordOverrides:
    def test_dry_run_can_be_disabled(self) -> None:
        s = Settings(dry_run=False)
        assert s.dry_run is False

    def test_llm_provider_openai(self) -> None:
        s = Settings(llm_provider="openai")
        assert s.llm_provider == "openai"

    def test_confidence_threshold_override(self) -> None:
        s = Settings(confidence_threshold=0.5)
        assert s.confidence_threshold == 0.5

    def test_auto_approve_can_be_disabled(self) -> None:
        """An empty list means every fix needs human approval."""
        s = Settings(auto_approve_risk_levels=[])
        assert s.auto_approve_risk_levels == []

    def test_watched_namespaces_override(self) -> None:
        s = Settings(watched_namespaces=["default", "prod"])
        assert s.watched_namespaces == ["default", "prod"]

    def test_prometheus_url_override(self) -> None:
        s = Settings(prometheus_url="http://prometheus.monitoring.svc:9090")
        assert s.prometheus_url == "http://prometheus.monitoring.svc:9090"


class TestEnvironmentOverrides:
    """Values arriving as real environment variables (always strings)."""

    def test_dry_run_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DRY_RUN", "false")
        assert Settings().dry_run is False

    def test_llm_provider_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PROVIDER", "openai")
        assert Settings().llm_provider == "openai"

    def test_confidence_threshold_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("CONFIDENCE_THRESHOLD", "0.5")
        assert Settings().confidence_threshold == 0.5

    def test_single_value_list_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A bare word such as `AUTO_APPROVE_RISK_LEVELS=low` is a one-item list."""
        monkeypatch.setenv("AUTO_APPROVE_RISK_LEVELS", "low")
        assert Settings().auto_approve_risk_levels == ["low"]

    def test_watched_namespaces_csv_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WATCHED_NAMESPACES", "default, prod ,staging")
        assert Settings().watched_namespaces == ["default", "prod", "staging"]

    def test_watched_namespaces_json_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("WATCHED_NAMESPACES", '["default", "prod"]')
        assert Settings().watched_namespaces == ["default", "prod"]

    def test_empty_list_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An empty value disables auto-approval entirely (the safe direction)."""
        monkeypatch.setenv("AUTO_APPROVE_RISK_LEVELS", "")
        assert Settings().auto_approve_risk_levels == []

    def test_openai_api_key_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "test-key-not-a-real-key")
        assert Settings().openai_api_key.get_secret_value() == "test-key-not-a-real-key"

    def test_unknown_env_vars_are_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("SOME_UNRELATED_VARIABLE", "1")
        assert Settings().dry_run is True


class TestDotenvFile:
    def test_dotenv_file_is_read(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "DRY_RUN=false\n"
            "WATCHED_NAMESPACES=default,prod\n"
            "AUTO_APPROVE_RISK_LEVELS=low\n"
            "CONFIDENCE_THRESHOLD=0.9\n",
            encoding="utf-8",
        )
        s = Settings(_env_file=env_file)  # type: ignore[call-arg]
        assert s.dry_run is False
        assert s.watched_namespaces == ["default", "prod"]
        assert s.auto_approve_risk_levels == ["low"]
        assert s.confidence_threshold == 0.9

    def test_env_example_loads_and_matches_defaults(self) -> None:
        """Copying .env.example to .env must start the app with the safe defaults."""
        assert ENV_EXAMPLE.is_file()
        from_example = Settings(_env_file=ENV_EXAMPLE)  # type: ignore[call-arg]
        assert from_example.model_dump() == Settings().model_dump()


class TestClusterSettings:
    """KUBERNETES_MODE, KUBERNETES_CONTEXT, the two timeouts and WEBHOOK_TOKEN."""

    def test_defaults_need_no_cluster(self) -> None:
        s = Settings()
        assert s.kubernetes_mode == "fake"
        assert s.kubernetes_context == ""
        assert s.kubernetes_timeout_seconds == 10
        assert s.prometheus_timeout_seconds == 10
        assert s.webhook_token.get_secret_value() == ""

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("KUBERNETES_MODE", "real")
        monkeypatch.setenv("KUBERNETES_CONTEXT", " kind-argus ")
        monkeypatch.setenv("KUBERNETES_TIMEOUT_SECONDS", "5")
        monkeypatch.setenv("PROMETHEUS_TIMEOUT_SECONDS", "3")
        monkeypatch.setenv("WEBHOOK_TOKEN", "from-the-environment")
        s = Settings()
        assert (s.kubernetes_mode, s.kubernetes_context) == ("real", "kind-argus")
        assert (s.kubernetes_timeout_seconds, s.prometheus_timeout_seconds) == (5, 3)
        assert s.webhook_token.get_secret_value() == "from-the-environment"

    def test_mode_is_normalised(self) -> None:
        assert Settings(kubernetes_mode=" Real ").kubernetes_mode == "real"

    @pytest.mark.parametrize("mode", ["", "live", "true", "kind", "fake,real"])
    def test_unknown_mode_is_rejected(self, mode: str) -> None:
        with pytest.raises(ValueError, match="kubernetes_mode"):
            Settings(kubernetes_mode=mode)

    @pytest.mark.parametrize("field", ["kubernetes_timeout_seconds", "prometheus_timeout_seconds"])
    @pytest.mark.parametrize("value", [0, -1, 121, 3600])
    def test_timeouts_are_bounded(self, field: str, value: int) -> None:
        with pytest.raises(ValueError, match=field):
            Settings(**{field: value})

    @pytest.mark.parametrize("field", ["kubernetes_timeout_seconds", "prometheus_timeout_seconds"])
    @pytest.mark.parametrize("value", [1, 120])
    def test_timeout_boundaries_are_valid(self, field: str, value: int) -> None:
        assert getattr(Settings(**{field: value}), field) == value

    def test_prometheus_url_loses_its_trailing_slash(self) -> None:
        assert Settings(prometheus_url="http://prom:9090/").prometheus_url == "http://prom:9090"

    @pytest.mark.parametrize("url", ["prom:9090", "localhost", "ftp://prom", ""])
    def test_prometheus_url_must_be_http(self, url: str) -> None:
        with pytest.raises(ValueError, match="prometheus_url"):
            Settings(prometheus_url=url)

    def test_webhook_token_is_masked(self) -> None:
        s = Settings(webhook_token="do-not-print-me")  # type: ignore[arg-type]
        assert "do-not-print-me" not in repr(s)
        assert "do-not-print-me" not in str(s.model_dump())
        assert "do-not-print-me" not in s.model_dump_json()


class TestOpenAIBaseUrl:
    """OPENAI_BASE_URL: where the API key is sent."""

    def test_default_is_empty_which_means_openais_own_api(self) -> None:
        assert Settings().openai_base_url == ""

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_BASE_URL", " https://openrouter.ai/api/v1/ ")
        assert Settings().openai_base_url == "https://openrouter.ai/api/v1"

    @pytest.mark.parametrize(
        "url", ["http://openrouter.ai/api/v1", "openrouter.ai/api/v1", "ftp://x", "localhost:11434"]
    )
    def test_anything_but_https_is_rejected(self, url: str) -> None:
        """An API key is never sent over an unencrypted connection."""
        with pytest.raises(ValueError, match="openai_base_url"):
            Settings(openai_base_url=url)

    def test_blank_counts_as_empty(self) -> None:
        assert Settings(openai_base_url="   ").openai_base_url == ""


class TestAnthropicWorkspace:
    def test_optional_and_trimmed(self) -> None:
        assert Settings().anthropic_workspace_id == ""
        assert Settings(anthropic_workspace_id=" default ").anthropic_workspace_id == "default"

    @pytest.mark.parametrize("value", ["bad\nid", "two words", "a/b", "x" * 129, "é"])
    def test_invalid_header_values_are_refused(self, value: str) -> None:
        with pytest.raises(ValueError, match="anthropic_workspace_id"):
            Settings(anthropic_workspace_id=value)


class TestLLMCallLimits:
    """LLM_TIMEOUT_SECONDS and LLM_MAX_OUTPUT_TOKENS (Phase 3)."""

    def test_defaults(self) -> None:
        s = Settings()
        assert (s.llm_timeout_seconds, s.llm_max_output_tokens) == (30, 1200)
        assert s.max_llm_calls_per_incident == 2

    @pytest.mark.parametrize("value", [0, 6, -1])
    def test_call_budget_out_of_range_is_rejected(self, value: int) -> None:
        with pytest.raises(ValueError):
            Settings(max_llm_calls_per_incident=value)

    def test_call_budget_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAX_LLM_CALLS_PER_INCIDENT", "1")
        assert Settings().max_llm_calls_per_incident == 1

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "45")
        monkeypatch.setenv("LLM_MAX_OUTPUT_TOKENS", "2000")
        s = Settings()
        assert (s.llm_timeout_seconds, s.llm_max_output_tokens) == (45, 2000)

    @pytest.mark.parametrize(
        "values",
        [
            {"llm_timeout_seconds": 0},
            {"llm_timeout_seconds": 121},
            {"llm_max_output_tokens": 99},
            {"llm_max_output_tokens": 4001},
        ],
    )
    def test_out_of_range_is_rejected(self, values: dict[str, int]) -> None:
        with pytest.raises(ValueError):
            Settings(**values)


class TestFixBounds:
    """MAX_MEMORY_LIMIT, MIN_REPLICAS, MAX_REPLICAS: what one fix may set (Phase 3)."""

    def test_defaults(self) -> None:
        s = Settings()
        assert (s.max_memory_limit, s.min_replicas, s.max_replicas) == ("1Gi", 1, 5)

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MAX_MEMORY_LIMIT", " 512Mi ")
        monkeypatch.setenv("MIN_REPLICAS", "2")
        monkeypatch.setenv("MAX_REPLICAS", "8")
        s = Settings()
        assert (s.max_memory_limit, s.min_replicas, s.max_replicas) == ("512Mi", 2, 8)

    @pytest.mark.parametrize("value", ["", "lots", "1e9", "-1Gi", "0", "0Mi", "1GiB", "100m"])
    def test_unreadable_memory_limit_is_rejected(self, value: str) -> None:
        with pytest.raises(ValueError, match="max_memory_limit"):
            Settings(max_memory_limit=value)

    @pytest.mark.parametrize(
        "value", ["", "lots", "1e9", "-1Gi", "0", "1GiB", "100m", "1Gi", "512Mi", "1.5Gi", "1000M"]
    )
    def test_accepts_exactly_what_the_guardrails_can_read(self, value: str) -> None:
        """The setting is checked in config.py, which cannot import the parser the
        guardrails use; the two must agree."""
        readable = (parse_memory_quantity(value) or 0) > 0
        try:
            Settings(max_memory_limit=value)
        except ValueError:
            assert not readable
        else:
            assert readable

    @pytest.mark.parametrize(
        "values",
        [{"min_replicas": 0}, {"max_replicas": 0}, {"max_replicas": 51}, {"min_replicas": -1}],
    )
    def test_replicas_out_of_range_are_rejected(self, values: dict[str, int]) -> None:
        with pytest.raises(ValueError):
            Settings(**values)

    def test_min_above_max_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="min_replicas"):
            Settings(min_replicas=6, max_replicas=5)

    def test_min_equal_to_max_is_allowed(self) -> None:
        assert Settings(min_replicas=3, max_replicas=3).max_replicas == 3


class TestVerification:
    """VERIFY_TIMEOUT_SECONDS, VERIFY_STABLE_SECONDS: the watch after a fix (Phase 4)."""

    def test_defaults(self) -> None:
        s = Settings()
        assert (s.verify_timeout_seconds, s.verify_stable_seconds) == (120, 20)

    def test_from_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFY_TIMEOUT_SECONDS", "300")
        monkeypatch.setenv("VERIFY_STABLE_SECONDS", "0")
        s = Settings()
        assert (s.verify_timeout_seconds, s.verify_stable_seconds) == (300, 0)

    @pytest.mark.parametrize(
        "values",
        [
            {"verify_timeout_seconds": 29},
            {"verify_timeout_seconds": 601},
            {"verify_stable_seconds": -1},
            {"verify_stable_seconds": 121},
        ],
    )
    def test_out_of_range_is_rejected(self, values: dict[str, int]) -> None:
        with pytest.raises(ValueError):
            Settings(**values)

    @pytest.mark.parametrize("stable", [60, 61, 120])
    def test_the_window_must_be_shorter_than_the_timeout(self, stable: int) -> None:
        with pytest.raises(ValueError, match="verify_stable_seconds"):
            Settings(verify_timeout_seconds=60, verify_stable_seconds=stable)

    def test_the_cooldown_defaults_to_30_minutes_and_0_turns_it_off(self) -> None:
        assert Settings().fix_cooldown_minutes == 30
        assert Settings(fix_cooldown_minutes=0).fix_cooldown_minutes == 0
        assert Settings(fix_cooldown_minutes=1440).fix_cooldown_minutes == 1440

    @pytest.mark.parametrize("minutes", [-1, 1441])
    def test_the_cooldown_out_of_range_is_rejected(self, minutes: int) -> None:
        with pytest.raises(ValueError, match="fix_cooldown_minutes"):
            Settings(fix_cooldown_minutes=minutes)

    def test_a_window_just_below_the_timeout_is_allowed(self) -> None:
        settings = Settings(verify_timeout_seconds=60, verify_stable_seconds=59)
        assert settings.verify_stable_seconds == 59


class TestCsvParsing:
    def test_watched_namespaces_csv(self) -> None:
        s = Settings(watched_namespaces="default,prod,staging")  # type: ignore[arg-type]
        assert s.watched_namespaces == ["default", "prod", "staging"]

    def test_auto_approve_risk_levels_csv(self) -> None:
        s = Settings(auto_approve_risk_levels=" low , ")  # type: ignore[arg-type]
        assert s.auto_approve_risk_levels == ["low"]

    def test_csv_strips_whitespace(self) -> None:
        s = Settings(watched_namespaces=" default , prod ")  # type: ignore[arg-type]
        assert s.watched_namespaces == ["default", "prod"]

    def test_json_array_string(self) -> None:
        s = Settings(watched_namespaces='["default","prod"]')  # type: ignore[arg-type]
        assert s.watched_namespaces == ["default", "prod"]


class TestValidators:
    def test_confidence_threshold_too_high(self) -> None:
        with pytest.raises(ValueError, match="confidence_threshold"):
            Settings(confidence_threshold=1.5)

    def test_confidence_threshold_too_low(self) -> None:
        with pytest.raises(ValueError, match="confidence_threshold"):
            Settings(confidence_threshold=-0.1)

    def test_confidence_threshold_boundaries_valid(self) -> None:
        assert Settings(confidence_threshold=0.0).confidence_threshold == 0.0
        assert Settings(confidence_threshold=1.0).confidence_threshold == 1.0

    def test_unknown_llm_provider_rejected(self) -> None:
        with pytest.raises(ValueError, match="llm_provider"):
            Settings(llm_provider="anthropic")

    def test_llm_provider_is_normalised(self) -> None:
        assert Settings(llm_provider=" OpenAI ").llm_provider == "openai"

    def test_unknown_risk_level_rejected(self) -> None:
        with pytest.raises(ValueError, match="unknown risk levels"):
            Settings(auto_approve_risk_levels=["low", "extreme"])

    def test_risk_levels_are_normalised(self) -> None:
        s = Settings(auto_approve_risk_levels=["LOW", " Low "])
        assert s.auto_approve_risk_levels == ["low"]


class TestAutoApproveSafetyRule:
    """Steering rule: medium and high risk must always require human approval.

    Configuration that lists either level must fail to load, so the rule can
    never be switched off through an environment variable or a `.env` file.
    """

    REJECTED = [
        ["medium"],
        ["high"],
        ["low", "medium"],
        ["low", "high"],
        ["medium", "high"],
        ["low", "medium", "high"],
        ["MEDIUM"],
        [" High "],
    ]

    REJECTED_ENV_VALUES = [
        "medium",
        "high",
        "low,medium",
        "low,high",
        "medium,high",
        "LOW,MEDIUM",
        " high ",
        '["low", "high"]',
    ]

    @pytest.mark.parametrize("levels", REJECTED)
    def test_keyword_value_rejected(self, levels: list[str]) -> None:
        with pytest.raises(ValidationError, match="always require human approval"):
            Settings(auto_approve_risk_levels=levels)

    @pytest.mark.parametrize("value", REJECTED_ENV_VALUES)
    def test_env_value_rejected(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        monkeypatch.setenv("AUTO_APPROVE_RISK_LEVELS", value)
        with pytest.raises(ValidationError, match="always require human approval"):
            Settings()

    def test_dotenv_value_rejected(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("AUTO_APPROVE_RISK_LEVELS=low,medium\n", encoding="utf-8")
        with pytest.raises(ValidationError, match="always require human approval"):
            Settings(_env_file=env_file)  # type: ignore[call-arg]

    def test_error_names_the_offending_levels(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            Settings(auto_approve_risk_levels=["low", "high", "medium"])
        message = str(exc_info.value)
        assert "high" in message
        assert "medium" in message

    @pytest.mark.parametrize("levels", [[], ["low"], ["LOW"], ["low", "low"]])
    def test_only_low_or_empty_is_accepted(self, levels: list[str]) -> None:
        s = Settings(auto_approve_risk_levels=levels)
        assert set(s.auto_approve_risk_levels) <= {"low"}


_risk_words = st.sampled_from(["low", "medium", "high", "LOW", "Medium", " HIGH ", " low "])


@given(levels=st.lists(_risk_words, max_size=6))
def test_loaded_settings_never_auto_approve_medium_or_high(levels: list[str]) -> None:
    """Property: whatever is configured, settings that load only ever auto-approve 'low'."""
    asks_for_risky = any(level.strip().lower() in {"medium", "high"} for level in levels)
    try:
        s = Settings(auto_approve_risk_levels=levels)
    except ValidationError:
        assert asks_for_risky, f"valid configuration {levels!r} was rejected"
        return
    assert not asks_for_risky, f"risky configuration {levels!r} was accepted"
    assert set(s.auto_approve_risk_levels) <= {"low"}


class TestSecretHandling:
    SECRET = "test-key-not-a-real-key"

    def test_api_key_not_in_repr(self) -> None:
        s = Settings(openai_api_key=self.SECRET)  # type: ignore[arg-type]
        assert self.SECRET not in repr(s)
        assert self.SECRET not in str(s)

    def test_api_key_not_in_serialised_output(self) -> None:
        s = Settings(openai_api_key=self.SECRET)  # type: ignore[arg-type]
        assert self.SECRET not in s.model_dump_json()
        assert self.SECRET not in str(s.model_dump())
