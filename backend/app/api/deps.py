"""Shared FastAPI dependencies.

Every route takes its Settings from here, so the instance given to
``create_app(settings)`` is the one used by request handlers and by the agent
runs they start.  Nothing in the request path reads the environment again.
The cluster clients built from those settings at startup travel the same way.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request, Response
from sqlmodel import Session

from app.config import Settings, access_code_required, get_settings
from app.db.session import get_session
from app.integrations.clerk import DashboardIdentity, verify_session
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


# scope="function": the session closes when the route function returns, before the
# response is sent and before any background task starts. With the default scope
# FastAPI closed it only after the background tasks, so a request that started an
# investigation kept its database connection for the whole investigation, and 20
# alerts at once exhausted the pool (5 + 10 connections): the 16th request waited
# 30 s and failed. Every route builds its response inside the function, so nothing
# reads the session after it closes.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]

ACCESS_CODE_HEADER = "X-Access-Code"
ACCESS_CODE_REFUSED = "A valid access code is required for this action."
SESSION_COOKIE = "__session"


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def require_dashboard_origin(request: Request, settings: Settings) -> None:
    """Check the browser Origin on credential and cookie-authenticated writes."""
    origin = request.headers.get("origin")
    if origin is None:
        if request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}:
            raise HTTPException(
                status_code=403, detail="Open your dashboard to complete this action."
            )
        return
    public_url = urlsplit(settings.public_base_url)
    allowed = {
        f"{request.url.scheme}://{request.url.netloc}",
        *settings.cors_origins,
    }
    if public_url.scheme and public_url.netloc:
        allowed.add(f"{public_url.scheme}://{public_url.netloc}")
    if origin not in allowed:
        raise HTTPException(status_code=403, detail="Open your dashboard to complete this action.")


def require_dashboard_session(
    request: Request,
    response: Response,
    settings: SettingsDep,
) -> DashboardIdentity | None:
    """Require an authenticated browser session on the dashboard's private API."""
    if settings.hosted_sync_url:
        raise HTTPException(status_code=404, detail="Open your Argus cloud dashboard.")
    if not settings.dashboard_auth_required:
        return None
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_dashboard_origin(request, settings)
    scheme, _, authorization = request.headers.get("authorization", "").partition(" ")
    token = authorization if scheme.lower() == "bearer" else request.cookies.get(SESSION_COOKIE, "")
    identity = verify_session(
        token,
        settings.clerk_publishable_key,
        settings.clerk_organization_id,
        settings.public_base_url,
    )
    if identity is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in to your Argus dashboard.",
            headers={"Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"
    return identity


DashboardIdentityDep = Annotated[DashboardIdentity | None, Depends(require_dashboard_session)]
DashboardAuthDep = Depends(require_dashboard_session)


def require_access_code(
    settings: SettingsDep,
    x_access_code: Annotated[str | None, Header(alias=ACCESS_CODE_HEADER)] = None,
) -> None:
    """Refuse a request that could change the cluster without the access code.

    Only when the code is required (DRY_RUN=false or DEMO_MODE=true).  Both
    sides are hashed first, so the comparison takes the same time whatever
    the length of the guess; a missing and a wrong code get the same answer.
    """
    if not access_code_required(settings):
        return
    expected = settings.access_code.get_secret_value()
    given = x_access_code or ""
    if not expected or not secrets.compare_digest(_digest(given), _digest(expected)):
        raise HTTPException(status_code=401, detail=ACCESS_CODE_REFUSED)


def require_dashboard_mutation(
    settings: SettingsDep,
    identity: DashboardIdentityDep,
    x_access_code: Annotated[str | None, Header(alias=ACCESS_CODE_HEADER)] = None,
) -> None:
    if identity is None:
        require_access_code(settings, x_access_code)
    elif not identity.is_admin:
        raise HTTPException(
            status_code=403, detail="A cluster administrator must approve this action."
        )


AccessCodeDep = Depends(require_dashboard_mutation)
RunSlotsDep = Annotated[asyncio.Semaphore | None, Depends(get_run_slots)]
ClientsDep = Annotated[Clients | None, Depends(get_clients)]
