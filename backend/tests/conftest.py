"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from app.config import Settings


@pytest.fixture()
def default_settings() -> Settings:
    """Settings with all defaults (DRY_RUN=true, FakeLLM)."""
    return Settings()


@pytest.fixture()
def dry_run_off_settings() -> Settings:
    """Settings with DRY_RUN disabled."""
    return Settings(dry_run=False)
