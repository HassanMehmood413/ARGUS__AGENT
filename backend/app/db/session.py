"""Database session management for Argus Agent.

Provides:
    init_db()      — create all tables (called at app startup).
    get_session()  — FastAPI dependency that yields a SQLModel Session.
    engine         — module-level SQLAlchemy engine (also used by LangGraph
                     checkpointer via the raw connection string).
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.config import Settings, get_settings


def _make_engine(database_url: str) -> Engine:
    """Build a SQLite engine for *database_url*."""
    return create_engine(
        database_url,
        # echo=False keeps logs clean; set to True temporarily for SQL debugging.
        echo=False,
        connect_args={"check_same_thread": False},  # required for SQLite
    )


# Module-level engine — created once and reused for the process lifetime.
# Always access it as `app.db.session.engine` (not `from ... import engine`)
# so that init_db(settings) and test fixtures can swap it.
engine: Engine = _make_engine(get_settings().database_url)


def init_db(settings: Settings | None = None) -> None:
    """Create all SQLModel tables that do not already exist.

    Safe to call multiple times (uses CREATE TABLE IF NOT EXISTS).
    Call this once at application startup before accepting requests.

    Args:
        settings: Optional Settings override.  When given, the module-level
            engine is replaced with one bound to ``settings.database_url``.
    """
    global engine
    if settings is not None:
        engine.dispose()
        engine = _make_engine(settings.database_url)
    # Import models so SQLModel's metadata is populated before create_all.
    import app.db.models  # noqa: F401

    SQLModel.metadata.create_all(engine)


def get_session() -> Generator[Session, None, None]:
    """FastAPI dependency: yield a database session, close it on exit.

    Usage:
        @router.get("/incidents")
        def list_incidents(session: Session = Depends(get_session)):
            ...
    """
    with Session(engine) as session:
        yield session
