"""Tests for app.config.Settings.

Covers:
- All defaults are correct.
- Each key setting can be overridden via keyword argument (simulating env override).
- CSV parsing for list fields.
- Validator rejects out-of-range confidence_threshold.
- Validator rejects unknown llm_provider.
"""

from __future__ import annotations

import pytest

from app.config import Settings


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


class TestEnvOverrides:
    def test_dry_run_can_be_disabled(self) -> None:
        s = Settings(dry_run=False)
        assert s.dry_run is False

    def test_llm_provider_openai(self) -> None:
        s = Settings(llm_provider="openai")
        assert s.llm_provider == "openai"

    def test_confidence_threshold_override(self) -> None:
        s = Settings(confidence_threshold=0.5)
        assert s.confidence_threshold == 0.5

    def test_auto_approve_risk_levels_override(self) -> None:
        s = Settings(auto_approve_risk_levels=["low", "medium"])
        assert s.auto_approve_risk_levels == ["low", "medium"]

    def test_watched_namespaces_override(self) -> None:
        s = Settings(watched_namespaces=["default", "prod"])
        assert s.watched_namespaces == ["default", "prod"]

    def test_prometheus_url_override(self) -> None:
        s = Settings(prometheus_url="http://prometheus.monitoring.svc:9090")
        assert s.prometheus_url == "http://prometheus.monitoring.svc:9090"


class TestCsvParsing:
    def test_watched_namespaces_csv(self) -> None:
        s = Settings(watched_namespaces="default,prod,staging")  # type: ignore[arg-type]
        assert s.watched_namespaces == ["default", "prod", "staging"]

    def test_auto_approve_risk_levels_csv(self) -> None:
        s = Settings(auto_approve_risk_levels="low,medium")  # type: ignore[arg-type]
        assert s.auto_approve_risk_levels == ["low", "medium"]

    def test_csv_strips_whitespace(self) -> None:
        s = Settings(watched_namespaces=" default , prod ")  # type: ignore[arg-type]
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
