"""Shared FastAPI dependencies.

Every route takes its Settings from here, so the instance given to
``create_app(settings)`` is the one used by request handlers and by the agent
runs they start.  Nothing in the request path reads the environment again.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from sqlmodel import Session

from app.config import Settings, get_settings
from app.db.session import get_session


def get_app_settings(request: Request) -> Settings:
    """Return the Settings the application was created with."""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
