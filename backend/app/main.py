"""FastAPI application factory for Argus Agent."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.health import router as health_router
from app.api.incidents import router as incidents_router
from app.api.stream import router as stream_router
from app.api.webhooks import router as webhooks_router
from app.config import Settings, get_settings
from app.db.session import init_db

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application.

    Args:
        settings: Optional Settings override.  When None, settings are loaded
                  from the environment / .env file.  Pass an explicit Settings
                  instance in tests to control database_url and other options
                  without touching the environment.

    The resolved Settings are stored on ``app.state.settings``; routes and the
    agent runs they start read them from there (see ``app.api.deps``), so the
    whole application uses this one instance.
    """
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("Argus Agent starting up - db=%s", resolved.database_url)
        init_db(resolved)
        yield
        logger.info("Argus Agent shutting down")

    app = FastAPI(
        title="Argus Agent",
        description="AI on-call agent for Kubernetes",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = resolved

    # CORS — allow the Vite dev server on :5173.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Health probe.
    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(health_router)
    app.include_router(incidents_router)
    app.include_router(webhooks_router)
    app.include_router(stream_router)

    return app


# Module-level instance for uvicorn.
app = create_app()
