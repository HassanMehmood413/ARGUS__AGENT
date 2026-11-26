"""Expose only the public configuration required to load Clerk."""

from fastapi import APIRouter, Response
from pydantic import BaseModel

from app.api.deps import SettingsDep

router = APIRouter(prefix="/api/v1/auth", tags=["authentication"])


class DashboardAuthConfig(BaseModel):
    required: bool
    publishableKey: str
    organizationId: str


@router.get("/status")
def configuration(settings: SettingsDep, response: Response) -> DashboardAuthConfig:
    response.headers["Cache-Control"] = "no-store"
    return DashboardAuthConfig(
        required=settings.dashboard_auth_required,
        publishableKey=settings.clerk_publishable_key,
        organizationId=settings.clerk_organization_id,
    )
