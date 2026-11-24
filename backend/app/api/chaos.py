"""Summon chaos: the demo's buttons that break an app on purpose.

Endpoints (only when DEMO_MODE=true with a real cluster; every guard is in
``app.demo.chaos``):
    GET  /api/v1/chaos         the buttons, and how long until each may be used again
    POST /api/v1/chaos/{app}   break one demo app (access code); 202 with what was done

Answers: 404 outside the demo; 409 without a real cluster (or when the app is
already broken that way); 403 for an app that is not a demo app or a namespace
that is not watched; 400 for an app without a button; 429 with Retry-After when
rate limited; the access code's 401.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import AccessCodeDep, SettingsDep
from app.api.schemas import ChaosListResponse, ChaosRecipeResponse, ChaosRequest, ChaosResponse
from app.config import Settings
from app.demo.chaos import RECIPES, ChaosClient, ChaosRefused

router = APIRouter(prefix="/api/v1/chaos", tags=["chaos"])


def get_chaos(request: Request) -> ChaosClient | None:
    chaos = getattr(request.app.state, "chaos", None)
    return chaos if isinstance(chaos, ChaosClient) else None


ChaosDep = Annotated[ChaosClient | None, Depends(get_chaos)]


def _available(settings: Settings, chaos: ChaosClient | None) -> ChaosClient:
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Chaos exists only in the demo.")
    if chaos is None:
        raise HTTPException(
            status_code=409,
            detail="Chaos needs a real cluster: the built-in demo apps cannot be broken.",
        )
    return chaos


def _namespace(settings: Settings, requested: str | None) -> str:
    if requested:
        return requested
    return settings.watched_namespaces[0] if settings.watched_namespaces else ""


@router.get("", response_model=ChaosListResponse)
def list_chaos(settings: SettingsDep, chaos: ChaosDep) -> ChaosListResponse:
    """The chaos buttons (spec phase-5-haunted-ui R4)."""
    client = _available(settings, chaos)
    return ChaosListResponse(
        namespace=_namespace(settings, None),
        recipes=[
            ChaosRecipeResponse(
                app=recipe.app,
                name=recipe.name,
                effect=recipe.effect,
                then=recipe.then,
                wait_seconds=math.ceil(client.limits.wait_for(recipe.app)),
            )
            for recipe in RECIPES.values()
        ],
    )


@router.post(
    "/{app}", response_model=ChaosResponse, status_code=202, dependencies=[AccessCodeDep]
)
async def summon_chaos(
    app: str,
    settings: SettingsDep,
    chaos: ChaosDep,
    body: ChaosRequest | None = None,
) -> ChaosResponse:
    """Break one demo app by its recipe, if every guard allows it."""
    client = _available(settings, chaos)
    namespace = _namespace(settings, body.namespace if body else None)
    try:
        done = await client.summon(app, namespace, datetime.now(UTC))
    except ChaosRefused as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        raise HTTPException(status_code=exc.status, detail=exc.message, headers=headers) from exc
    return ChaosResponse(
        app=done.app,
        namespace=done.namespace,
        recipe=done.recipe,
        effect=done.effect,
        then=done.then,
    )
