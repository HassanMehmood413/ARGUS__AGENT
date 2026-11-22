"""Shared FastAPI dependencies.

Every route takes its Settings from here, so the instance given to
``create_app(settings)`` is the one used by request handlers and by the agent
runs they start.  Nothing in the request path reads the environment again.
The cluster clients built from those settings at startup travel the same way.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import Depends, Request
from sqlmodel import Session

from app.config import Settings, get_settings
from app.db.session import get_session
from app.integrations.clients import Clients


def get_app_settings(request: Request) -> Settings:
    """Return the Settings the application was created with."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_run_slots(request: Request) -> asyncio.Semaphore | None:
    """Return the application's concurrent-run limiter (created at startup)."""
    slots = getattr(request.app.state, "run_slots", None)
    return slots if isinstance(slots, asyncio.Semaphore) else None


def get_clients(request: Request) -> Clients | None:
    """Return the application's cluster clients (built at startup)."""
    clients = getattr(request.app.state, "clients", None)
    return clients if isinstance(clients, Clients) else None


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
RunSlotsDep = Annotated[asyncio.Semaphore | None, Depends(get_run_slots)]
ClientsDep = Annotated[Clients | None, Depends(get_clients)]
