"""Database session management for Argus Agent.

Provides:
    init_db()      — create all tables (called at app startup).
    get_session()  — FastAPI dependency that yields a SQLModel Session.
    engine         — module-level SQLAlchemy engine (also used by LangGraph
                     checkpointer via the raw connection string).
"""

from __future__ import annotations

from collections.abc import Generator

from sqlmodel import Session, SQLModel, create_engine

from app.config import Settings, get_settings

# Module-level engine — created once and reused for the process lifetime.
# Tests may override this by patching `app.db.session.engine`.
_settings: Settings = get_settings()
engine = create_engine(
    _settings.database_url,
    # echo=False keeps logs clean; set to True temporarily for SQL debugging.
    echo=False,
    connect_args={"check_same_thread": False},  # required for SQLite
)


def init_db(settings: Settings | None = None) -> None:
    """Create all SQLModel tables that do not already exist.

    Safe to call multiple times (uses CREATE TABLE IF NOT EXISTS).
    Call this once at application startup before accepting requests.

    Args:
        settings: Optional Settings override (uses module default if None).
    """
    global engine
    if settings is not None:
        engine = create_engine(
            settings.database_url,
            echo=False,
            connect_args={"check_same_thread": False},
        )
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
