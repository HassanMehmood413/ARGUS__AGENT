"""Health endpoint.

GET /api/v1/health — "is Argus up, and in which mode is it running?"

The dashboard uses it for the dry-run banner and the list of watched
namespaces.  It reports configuration that is safe to show and nothing else:
no key, token or URL with credentials ever appears here.  (``GET /healthz``
in ``app.main`` stays as the bare liveness probe.)
"""

from __future__ import annotations

from fastapi import APIRouter

from app import __version__
from app.api.deps import SettingsDep
from app.api.schemas import HealthResponse
from app.config import access_code_required
from app.integrations.llm_budget import budget_reached

router = APIRouter(prefix="/api/v1", tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: SettingsDep) -> HealthResponse:
    return HealthResponse(
        version=__version__,
        dry_run=settings.dry_run,
        llm_provider=settings.llm_provider,
        # The model name only: never the endpoint, which could carry credentials.
        llm_model=settings.openai_model if settings.llm_provider == "openai" else None,
        kubernetes_mode=settings.kubernetes_mode,
        watched_namespaces=list(settings.watched_namespaces),
        access_code_required=access_code_required(settings),
        demo_mode=settings.demo_mode,
        confidence_threshold=settings.confidence_threshold,
        llm_budget_reached=settings.llm_provider == "openai" and budget_reached(settings),
    )
