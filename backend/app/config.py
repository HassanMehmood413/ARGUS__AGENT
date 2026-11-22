"""Application settings loaded from environment variables.

All settings have safe defaults so the app runs with no environment
configuration (DRY_RUN=true, FakeLLM, SQLite in the working directory).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for Argus Agent.

    Every value can be overridden via environment variable (case-insensitive).
    Lists are accepted as comma-separated strings: e.g. WATCHED_NAMESPACES=default,prod
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        # Allow extras so future env vars don't break startup
        extra="ignore",
    )

    # ── Safety ────────────────────────────────────────────────────────────────

    dry_run: bool = True
    """When True no Kubernetes write API is ever called."""

    watched_namespaces: list[str] = ["default"]
    """Argus only reads and acts on pods in these namespaces."""

    # ── LLM ───────────────────────────────────────────────────────────────────

    llm_provider: str = "fake"
    """Which LLM backend to use: 'fake' or 'openai'."""

    openai_api_key: str = ""
    """OpenAI API key. Required only when llm_provider='openai'. Never logged."""

    openai_model: str = "gpt-4o-mini"
    """OpenAI model name, used only when llm_provider='openai'."""

    # ── Agent routing ─────────────────────────────────────────────────────────

    confidence_threshold: float = 0.8
    """Minimum LLM confidence score to allow auto-approval."""

    auto_approve_risk_levels: list[str] = ["low"]
    """Risk levels that may be auto-approved when confidence is sufficient."""

    # ── Integrations ──────────────────────────────────────────────────────────

    prometheus_url: str = "http://localhost:9090"
    """Base URL of the Prometheus / kube-prometheus-stack instance."""

    # ── Persistence ───────────────────────────────────────────────────────────

    database_url: str = "sqlite:///argus.db"
    """SQLModel / SQLite connection string."""

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("watched_namespaces", "auto_approve_risk_levels", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        """Accept comma-separated strings from env vars."""
        if isinstance(v, str):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @field_validator("confidence_threshold")
    @classmethod
    def _confidence_range(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confidence_threshold must be between 0.0 and 1.0")
        return v

    @field_validator("llm_provider")
    @classmethod
    def _llm_provider_valid(cls, v: str) -> str:
        allowed = {"fake", "openai"}
        if v not in allowed:
            raise ValueError(f"llm_provider must be one of {allowed}, got '{v}'")
        return v


def get_settings() -> Settings:
    """Return a Settings instance (reads env / .env on each call)."""
    return Settings()
