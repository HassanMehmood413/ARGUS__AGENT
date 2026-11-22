"""Shared pytest fixtures.

Environment isolation rule
--------------------------
`_isolated_settings_env` runs automatically for every test.  It removes any
Argus setting from the process environment and disables `.env` loading, so
`Settings()` always yields the coded defaults no matter what the developer
has exported or written to `backend/.env`.

Database isolation rule
-----------------------
Every fixture and test that touches the database MUST use `tmp_settings` (or
derive from it).  `tmp_settings` points DATABASE_URL at a pytest-managed
temporary file that is deleted after each test.  The module-level
`app.db.session.engine` is patched for the duration of each test that uses
`db_engine` and restored afterwards, so no test ever reads or writes the real
`argus.db` file.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.config import Settings

# ── Async backend ─────────────────────────────────────────────────────────────


@pytest.fixture()
def anyio_backend() -> str:
    """Run `@pytest.mark.anyio` tests on asyncio only.

    The agent stack (LangGraph, the SQLite checkpointer, SSE queues) is
    asyncio-based, so there is nothing to gain from a second backend.
    """
    return "asyncio"


# ── Settings fixtures ─────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _isolated_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the developer's environment and `.env` file out of every test."""
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
        monkeypatch.delenv(field_name, raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture()
def tmp_settings(tmp_path: Path) -> Settings:
    """Settings with DATABASE_URL pointing at a per-test temporary SQLite file.

    Use this (or a fixture derived from it) whenever code under test may
    call init_db(), get_session(), or construct an engine from settings.
    """
    db_file = tmp_path / "argus_test.db"
    return Settings(database_url=f"sqlite:///{db_file.as_posix()}")


@pytest.fixture()
def default_settings() -> Settings:
    """Settings with all defaults (DRY_RUN=true, FakeLLM).

    Does NOT override DATABASE_URL.  Use only for tests that never touch
    the database (config, LLM, actions, routing logic).
    """
    return Settings()


@pytest.fixture()
def dry_run_off_settings() -> Settings:
    """Settings with DRY_RUN disabled.

    Does NOT override DATABASE_URL.  Use only for tests that never touch
    the database.
    """
    return Settings(dry_run=False)


# ── Database fixtures ─────────────────────────────────────────────────────────


@pytest.fixture()
def db_engine(tmp_settings: Settings) -> Generator[Engine, None, None]:
    """SQLAlchemy engine backed by a per-test temporary SQLite file.

    Tables are created via SQLModel.metadata.create_all so the engine is
    self-contained and never shares state with the module-level engine in
    app.db.session.

    Also patches app.db.session.engine for the duration of the test so that
    code which calls get_session() via the module reference also hits the
    temp database.
    """
    import app.db.models  # noqa: F401 — populate SQLModel metadata
    import app.db.session as db_session_module

    engine = create_engine(
        tmp_settings.database_url,
        connect_args={"check_same_thread": False},
        echo=False,
    )
    SQLModel.metadata.create_all(engine)

    # Patch the module-level engine so get_session() uses the temp DB.
    original_engine = db_session_module.engine
    db_session_module.engine = engine
    try:
        yield engine
    finally:
        db_session_module.engine = original_engine
        engine.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Open SQLModel Session against the per-test temp database.

    Named `db_session` (not `session`) to avoid shadowing pytest's own
    built-in session fixture.
    """
    with Session(db_engine) as s:
        yield s
