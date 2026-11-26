"""Verify Clerk session tokens for one Argus installation's organization."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import jwt

_KEY = re.compile(r"pk_(?:test|live)_([A-Za-z0-9_-]{8,512})")
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
ORGANIZATION_ID = re.compile(r"org_[A-Za-z0-9]{3,80}")
_USER_ID = re.compile(r"user_[A-Za-z0-9]{3,70}")


@dataclass(frozen=True)
class DashboardIdentity:
    user_id: str
    is_admin: bool
    expires_at: int


def clerk_issuer(publishable_key: str) -> str:
    match = _KEY.fullmatch(publishable_key)
    if match is None:
        raise ValueError("Set CLERK_PUBLISHABLE_KEY to a Clerk publishable key.")
    encoded = match[1]
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("ascii")
    except (UnicodeError, binascii.Error) as exc:
        raise ValueError("The Clerk publishable key is invalid.") from exc
    if not decoded.endswith("$") or not _HOST.fullmatch(host := decoded[:-1]):
        raise ValueError("The Clerk publishable key is invalid.")
    return f"https://{host}"


def allowed_origin(origin: str, dashboard_url: str) -> bool:
    """A standalone HTTPS dashboard uses its configured origin; port-forwards use loopback."""
    if dashboard_url:
        configured = urlsplit(dashboard_url)
        return origin == f"{configured.scheme}://{configured.netloc}"
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        and parsed.username is None
        and not parsed.path
        and not parsed.query
        and not parsed.fragment
    )


@lru_cache(maxsize=8)
def _jwks(issuer: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", timeout=5, lifespan=300)


def verify_session(
    token: str, publishable_key: str, organization_id: str, dashboard_url: str
) -> DashboardIdentity | None:
    if not token or len(token) > 8192:
        return None
    issuer = clerk_issuer(publishable_key)
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256":
            return None
        key = _jwks(issuer).get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            issuer=issuer,
            options={
                "require": ["iss", "azp", "exp", "iat", "nbf", "sid", "sub"],
                "verify_aud": False,
            },
        )
    except (jwt.PyJWTError, ValueError, TypeError):
        return None

    subject, session, origin = payload["sub"], payload["sid"], payload["azp"]
    if (
        not isinstance(subject, str)
        or not _USER_ID.fullmatch(subject)
        or not isinstance(session, str)
        or not session.startswith("sess_")
        or not isinstance(origin, str)
        or not allowed_origin(origin, dashboard_url)
        or payload.get("sts") not in (None, "active")
        or "act" in payload
    ):
        return None
    organization = payload.get("o")
    if not isinstance(organization, dict) or organization.get("id") != organization_id:
        return None
    return DashboardIdentity(subject, organization.get("rol") == "admin", int(payload["exp"]))
