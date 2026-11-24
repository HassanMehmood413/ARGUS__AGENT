"""Database session management for Argus Agent.

Provides:
    init_db()      — create or verify the schema (called at app startup).
    get_session()  — FastAPI dependency that yields a SQLModel Session.
    reset_db()     — delete the SQLite file (``make db-reset``).
    engine         — module-level SQLAlchemy engine (also used by LangGraph
                     checkpointer via the raw connection string).

Schema version
--------------
There are no migrations in this project.  Instead the database file records
the schema version it was created with (SQLite ``PRAGMA user_version``), and
Argus refuses to start on a file created by a different version.  A clear
"run make db-reset" is better than a crash on a missing column in the middle
of an incident.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy import inspect as sa_inspect
from sqlmodel import Session, SQLModel, create_engine

from app.config import Settings, get_settings

SCHEMA_VERSION = 4
"""Bump whenever a table or column changes.

History:
    1  incident, incident_event (T03)
    2  incident: deployment_name, source, fingerprint, evidence, diagnosis (T15)
    3  action_intent; incident: decided_by, decided_at, actions, verification
       (Phase 4, P4-T05)
    4  incident: held_back (P4-T04)
"""


class SchemaVersionError(RuntimeError):
    """The database file was created by a different version of Argus."""

    def __init__(self, found: int, database_url: str) -> None:
        self.found = found
        super().__init__(
            f"The database at {database_url} has schema version {found}, but this "
            f"version of Argus needs version {SCHEMA_VERSION}. Stop the server and run "
            "`make db-reset` to delete it; a new one is created on the next start. "
            "(Incident history in the old file is lost.)"
        )


BUSY_TIMEOUT_MS = 5000
"""How long a connection waits for another writer before "database is locked"."""


def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    """Set on every new connection.

    Write-ahead logging lets the dashboard read while an agent run writes
    (it is a property of the file, so the LangGraph checkpointer's own
    connection gets it too); the busy timeout makes a second writer wait
    instead of failing; NORMAL sync is safe with WAL and much faster.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        cursor.execute("PRAGMA synchronous=NORMAL")
    finally:
        cursor.close()


def _make_engine(database_url: str) -> Engine:
    """Build a SQLite engine for *database_url*."""
    engine = create_engine(
        database_url,
        # echo=False keeps logs clean; set to True temporarily for SQL debugging.
        echo=False,
        connect_args={"check_same_thread": False},  # required for SQLite
    )
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _sqlite_pragmas)
    return engine


# Module-level engine — created once and reused for the process lifetime.
# Always access it as `app.db.session.engine` (not `from ... import engine`)
# so that init_db(settings) and test fixtures can swap it.
engine: Engine = _make_engine(get_settings().database_url)


def create_schema(target: Engine) -> None:
    """Create the tables in a fresh database, or verify an existing one.

    - No ``incident`` table yet: create everything and stamp SCHEMA_VERSION.
      (The LangGraph checkpoint tables may already be in the file; they are
      not ours and are left alone.)
    - Tables exist with the current version: nothing to do.
    - Tables exist with another version: raise SchemaVersionError.
    """
    # Import models so SQLModel's metadata is populated before create_all.
    import app.db.models  # noqa: F401

    with target.connect() as connection:
        has_tables = "incident" in sa_inspect(connection).get_table_names()
        found = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())

    if has_tables and found != SCHEMA_VERSION:
        raise SchemaVersionError(found, target.url.render_as_string(hide_password=True))

    SQLModel.metadata.create_all(target)

    if not has_tables:
        with target.begin() as connection:
            connection.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")


def init_db(settings: Settings | None = None) -> None:
    """Create or verify the database schema.

    Safe to call multiple times.  Call this once at application startup before
    accepting requests.

    Args:
        settings: Optional Settings override.  When given, the module-level
            engine is replaced with one bound to ``settings.database_url``.

    Raises:
        SchemaVersionError: the file was created by a different schema version.
    """
    global engine
    if settings is not None:
        engine.dispose()
        engine = _make_engine(settings.database_url)
    create_schema(engine)


def database_file(database_url: str) -> Path | None:
    """Return the file behind a SQLite URL, or None for an in-memory database."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return None
    path = database_url.removeprefix(prefix)
    if not path or path == ":memory:":
        return None
    return Path(path)


def reset_db(settings: Settings | None = None) -> list[Path]:
    """Delete the SQLite database file and its WAL/SHM companions.

    Removes incidents, events and LangGraph checkpoints.  Returns the files
    that were deleted.  The server must not be running.
    """
    resolved = settings or get_settings()
    engine.dispose()

    base = database_file(resolved.database_url)
    if base is None:
        return []

    deleted: list[Path] = []
    for candidate in (base, base.with_name(base.name + "-wal"), base.with_name(base.name + "-shm")):
        if candidate.exists():
            candidate.unlink()
            deleted.append(candidate)
    return deleted


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency: yield a database session, close it on exit.

    Usage:
        @router.get("/incidents")
        def list_incidents(session: SessionDep):
            ...
    """
    with Session(engine) as session:
        yield session
