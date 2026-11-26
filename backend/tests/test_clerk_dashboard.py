from __future__ import annotations

import base64
import time
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.integrations import clerk
from app.main import create_app


def test_installation_requires_its_own_clerk_organization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = "argus-test.clerk.accounts.dev"
    public_key = "pk_test_" + base64.urlsafe_b64encode(f"{host}$".encode()).decode().rstrip("=")
    org, origin = "org_ArgusTest", "http://localhost:8020"
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr(
        clerk,
        "_jwks",
        lambda issuer: SimpleNamespace(get_signing_key_from_jwt=lambda _: private_key.public_key()),
    )
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'clerk.db').as_posix()}",
        dashboard_auth_required=True,
        clerk_publishable_key=public_key,
        clerk_organization_id=org,
        webhook_token=SecretStr("protected-alertmanager-fixture"),
        public_base_url="",
    )

    def token(organization: str, party: str = origin, role: str = "member", **extra: object) -> str:
        now = int(time.time())
        claims = {
            "iss": f"https://{host}",
            "azp": party,
            "iat": now,
            "nbf": now - 1,
            "exp": now + 60,
            "sid": "sess_fixture",
            "sub": "user_fixture",
            "o": {"id": organization, "rol": role},
            **extra,
        }
        return jwt.encode(claims, private_key, algorithm="RS256")

    with TestClient(create_app(settings), base_url=origin) as client:
        assert client.get("/healthz").status_code == 200
        auth = client.get("/api/v1/auth/status").json()
        assert auth == {"required": True, "publishableKey": public_key, "organizationId": org}
        for route in ("apps", "incidents", "health", "health/components", "stream"):
            assert client.get(f"/api/v1/{route}").status_code == 401
        for wrong in (
            token("org_Different"),
            token(org, "https://elsewhere.example"),
            token(org, exp=1),
        ):
            assert (
                client.get("/api/v1/apps", headers={"Authorization": f"Bearer {wrong}"}).status_code
                == 401
            )
        member = {"Authorization": f"Bearer {token(org)}"}
        assert client.get("/api/v1/apps", headers=member).status_code == 200
        refused = client.post(
            "/api/v1/incidents/missing/decision",
            headers=member,
            json={"approved": True},
        )
        assert refused.status_code == 403
        admin = {"Authorization": f"Bearer {token(org, role='admin')}"}
        assert (
            client.post(
                "/api/v1/incidents/missing/decision", headers=admin, json={"approved": True}
            ).status_code
            == 404
        )
