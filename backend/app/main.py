"""FastAPI application factory for Argus Agent."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.agents.graph import prepare_postgres_checkpointer
from app.api.agent import recover_interrupted_incidents
from app.api.apps import ClusterReads
from app.api.apps import router as apps_router
from app.api.auth import router as auth_router
from app.api.chaos import router as chaos_router
from app.api.deps import DashboardAuthDep
from app.api.health import router as health_router
from app.api.incidents import router as incidents_router
from app.api.status import ComponentChecks
from app.api.status import router as status_router
from app.api.stream import router as stream_router
from app.api.telegram import start_telegram_approvals
from app.api.webhooks import router as webhooks_router
from app.config import (
    Settings,
    get_settings,
    validate_safety_settings,
    validate_telegram_settings,
)
from app.db.session import init_db
from app.demo.chaos import build_chaos
from app.hosted_sync import run_hosted_sync
from app.integrations.clients import build_clients
from app.integrations.llm import validate_llm_settings
from app.watcher import start_watcher
from app.web import serve_dashboard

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
        logger.info("Argus Agent starting up")
        # Live fixes and a public demo need an access code (and the demo a
        # webhook token); without them the application does not start.
        for warning in validate_safety_settings(resolved):
            logger.warning(warning)
        # A Telegram token without a chat, or a chat id that is not a number,
        # stops the application here.
        for warning in validate_telegram_settings(resolved):
            logger.warning(warning)
        # Fails here, before any request is served, if the database file was
        # created by a different schema version.
        init_db(resolved)
        await prepare_postgres_checkpointer(resolved)
        # A missing API key, or a key that does not belong to the configured
        # endpoint, stops the application here, before any request is served
        # and before the key can be sent anywhere.
        validate_llm_settings(resolved)
        # One set of cluster clients for the whole application.  In real mode
        # this loads the cluster credentials and fails here if there are none.
        app.state.clients = build_clients(resolved)
        # The demo's chaos buttons: only with DEMO_MODE on a real cluster, and
        # kept apart from the clients the agent is given.
        app.state.chaos = build_chaos(resolved)
        logger.info(
            "Cluster data: KUBERNETES_MODE=%s, watched namespaces %s, DRY_RUN=%s",
            resolved.kubernetes_mode,
            resolved.watched_namespaces,
            resolved.dry_run,
        )
        # Created inside the running event loop that will use it.
        app.state.run_slots = asyncio.Semaphore(resolved.max_concurrent_runs)
        # Runs belong to the process that started them; close what a previous
        # process left unfinished so nothing looks busy forever.
        recover_interrupted_incidents()
        # Presses of Approve and Reject in Telegram, when it is set up and
        # someone may press them there (long polling: no public address).
        approvals = start_telegram_approvals(
            resolved, app.state.clients, app.state.run_slots
        )
        # Argus looks at the watched namespaces itself, so it needs no
        # Prometheus or Alertmanager (WATCH_INTERVAL_SECONDS; real cluster only).
        watcher = start_watcher(resolved, app.state.clients, app.state.run_slots)
        sync = None
        if resolved.hosted_sync_url:
            sync = asyncio.create_task(
                run_hosted_sync(resolved, app.state.clients, app.state.cluster_reads)
            )
        try:
            yield
        finally:
            logger.info("Argus Agent shutting down")
            if sync is not None:
                sync.cancel()
                with suppress(asyncio.CancelledError):
                    await sync
            if watcher is not None:
                await watcher.stop()
            if approvals is not None:
                await approvals.stop()

    app = FastAPI(
        title="Argus Agent",
        description="AI on-call agent for Kubernetes",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = resolved
    # The graveyard's short cache of cluster reads, shared by every request,
    # and the Summoning Circle's, of its last answer.
    app.state.cluster_reads = ClusterReads()
    app.state.component_checks = ComponentChecks()

    # Only the listed origins may call the API from a browser (CORS_ORIGINS).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Health probe.
    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_router)
    for dashboard_router in (
        health_router, status_router, apps_router, chaos_router, incidents_router, stream_router
    ):
        app.include_router(dashboard_router, dependencies=[DashboardAuthDep])
    app.include_router(webhooks_router)

    # The built dashboard, where there is one (the container image): one address
    # serves the pages and the API.  Last, because the page answers whatever
    # nothing above did.
    if resolved.static_dir:
        serve_dashboard(app, resolved.static_dir)

    return app


# Module-level instance for uvicorn.
app = create_app()
