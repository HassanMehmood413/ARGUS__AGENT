"""Shared pytest fixtures.

Working-directory isolation rule
--------------------------------
`_isolated_cwd` runs automatically for every test and changes into an empty
temporary directory, so a relative path such as the default `argus.db` can
never resolve to a real file in `backend/`.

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

import asyncio
import dataclasses
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, create_engine

from app.actions.registry import ACTIONS
from app.agents.state import AgentState, ProposedAction
from app.api.stream import AgentEvent, broadcaster
from app.config import Settings
from app.integrations.llm import LLMProvider

# ── Working-directory isolation ───────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every test from an empty temporary directory.

    The default DATABASE_URL (`sqlite:///argus.db`) is relative to the working
    directory.  Running from a temp directory makes it impossible for any
    code path that slips past `tmp_settings` to create or modify the real
    `backend/argus.db`.
    """
    monkeypatch.chdir(tmp_path)


# ── No network ────────────────────────────────────────────────────────────────

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", ""})


def _is_loopback(host: object) -> bool:
    text = host.decode() if isinstance(host, bytes) else str(host)
    return text in _LOOPBACK_HOSTS or text.startswith("127.")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> Generator[list[str], None, None]:
    """Fail every test that tries to reach another machine.

    Connections and name lookups for anything but loopback are refused (asyncio
    on Windows connects a local socket pair to itself, so loopback must work).
    Code under test may catch the refusal (the Prometheus client turns any error
    into a warning), so every attempt is also recorded and the test fails at
    teardown.  A forgotten mock can therefore never reach the internet, and the
    suite passes with no API key and no cluster.

    Yields the list of attempts; a test that tries on purpose clears it.
    """
    import socket

    attempts: list[str] = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def _refuse(what: str) -> None:
        attempts.append(what)
        raise OSError(f"tests may not use the network: {what}")

    def connect(self: socket.socket, address: Any) -> None:
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            _refuse(f"connect to {address[0]}")
        return real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            _refuse(f"connect to {address[0]}")
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is not None and not _is_loopback(host):
            _refuse(f"look up {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield attempts
    if attempts:
        pytest.fail(f"the test tried to use the network: {sorted(set(attempts))}")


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
    import app.db.session as db_session_module

    engine = create_engine(
        tmp_settings.database_url,
        connect_args={"check_same_thread": False},
        echo=False,
    )
    # Same routine the app uses, so the file carries the current schema version.
    db_session_module.create_schema(engine)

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


# ── API client ────────────────────────────────────────────────────────────────


@pytest.fixture()
def client(db_engine: Engine, tmp_settings: Settings) -> Generator[TestClient, None, None]:
    """TestClient for an app created with `tmp_settings`.

    Requests, the agent runs they start and the LangGraph checkpointer all use
    the per-test temporary database.  Background tasks finish before a request
    returns, so a test can assert on the incident right after the call.
    """
    import app.db.session as db_session_module
    from app.main import create_app

    with TestClient(create_app(tmp_settings)) as test_client:
        yield test_client
    # The app's lifespan replaced the module engine via init_db(); release it.
    if db_session_module.engine is not db_engine:
        db_session_module.engine.dispose()


# ── Agent helpers ─────────────────────────────────────────────────────────────


@pytest.fixture()
def medium_risk_proposal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make `propose_fix` propose a medium-risk rollback.

    The stub node in this phase always proposes a low-risk restart, which is
    auto-approved.  Tests of the human-approval path use this fixture so the
    graph really pauses before `await_approval`.
    """

    async def _propose_rollback(state: AgentState, settings: Settings | None = None) -> AgentState:
        return AgentState(
            proposed_actions=[
                ProposedAction(
                    name="rollback_deployment",
                    risk=ACTIONS["rollback_deployment"].risk,
                    params={
                        "deployment_name": state.get("deployment_name", "ghost-app"),
                        "namespace": state.get("namespace", "default"),
                    },
                )
            ]
        )

    # build_graph() looks the node up in its own module at call time.
    monkeypatch.setattr("app.agents.graph.propose_fix", _propose_rollback)


@pytest.fixture()
def use_llm(client: TestClient) -> Callable[[LLMProvider], None]:
    """Make the running application diagnose with the given provider.

    The application builds its clients once at startup; this swaps the LLM in
    them, exactly where a real provider would sit.
    """

    def _use(provider: LLMProvider) -> None:
        state = client.app.state  # type: ignore[attr-defined]
        state.clients = dataclasses.replace(state.clients, llm=provider)

    return _use


@pytest.fixture()
def published_events() -> Generator[Callable[[], list[AgentEvent]], None, None]:
    """Subscribe to the SSE broadcaster; call the result to drain new events."""
    queue = broadcaster.subscribe()

    def _drain() -> list[AgentEvent]:
        events: list[AgentEvent] = []
        while True:
            try:
                events.append(queue.get_nowait())
            except asyncio.QueueEmpty:
                return events

    try:
        yield _drain
    finally:
        broadcaster.unsubscribe(queue)
