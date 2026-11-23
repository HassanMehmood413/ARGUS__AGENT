"""Tests for the access code and the startup safety checks (Phase 4, P4-T10).

Covers:
- validate_safety_settings: live fixes need the real cluster and an access code
  of 12 or more characters; a public demo needs the access code and a webhook
  token; live fixes without a webhook token start, with a warning.  No message
  contains a value.
- The application refuses to start with unsafe settings.
- With the code required: the manual trigger and the decision endpoint answer
  401 without the right code, with the same body for a missing and a wrong
  one, and change nothing; with the code they work.  Reading needs no code.
- Health says whether the code is required, never the code.
- Property 7: for any header value, only the exact code is accepted.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.api.deps import ACCESS_CODE_HEADER, ACCESS_CODE_REFUSED, require_access_code
from app.config import Settings, access_code_required, validate_safety_settings
from app.db.models import Incident, IncidentStatus
from app.main import create_app

CODE = "correct-horse-battery-staple"
TOKEN = "webhook-token-for-tests"


def _settings(**values: Any) -> Settings:
    return Settings(**values)


# ── Startup checks ────────────────────────────────────────────────────────────


class TestStartupChecks:
    def test_the_defaults_are_safe_and_quiet(self) -> None:
        assert validate_safety_settings(Settings()) == []
        assert access_code_required(Settings()) is False

    def test_live_fixes_need_the_real_cluster(self) -> None:
        with pytest.raises(ValueError, match="DRY_RUN=false needs KUBERNETES_MODE=real"):
            validate_safety_settings(_settings(dry_run=False, access_code=SecretStr(CODE)))

    @pytest.mark.parametrize("code", ["", "short", "eleven-char"])
    def test_live_fixes_need_an_access_code_of_12_characters(self, code: str) -> None:
        settings = _settings(dry_run=False, kubernetes_mode="real", access_code=SecretStr(code))
        with pytest.raises(ValueError, match="DRY_RUN=false needs ACCESS_CODE") as raised:
            validate_safety_settings(settings)
        if code:
            assert code not in str(raised.value)

    def test_live_fixes_with_a_code_start_and_warn_without_a_webhook_token(self) -> None:
        settings = _settings(dry_run=False, kubernetes_mode="real", access_code=SecretStr(CODE))
        (warning,) = validate_safety_settings(settings)
        assert "without WEBHOOK_TOKEN" in warning
        settings = settings.model_copy(update={"webhook_token": SecretStr(TOKEN)})
        assert validate_safety_settings(settings) == []

    def test_a_demo_needs_the_access_code(self) -> None:
        with pytest.raises(ValueError, match="DEMO_MODE=true needs ACCESS_CODE"):
            validate_safety_settings(_settings(demo_mode=True, webhook_token=SecretStr(TOKEN)))

    def test_a_demo_needs_a_webhook_token(self) -> None:
        with pytest.raises(ValueError, match="DEMO_MODE=true needs WEBHOOK_TOKEN"):
            validate_safety_settings(_settings(demo_mode=True, access_code=SecretStr(CODE)))

    def test_a_demo_with_both_starts(self) -> None:
        settings = _settings(
            demo_mode=True, access_code=SecretStr(CODE), webhook_token=SecretStr(TOKEN)
        )
        assert validate_safety_settings(settings) == []
        assert access_code_required(settings) is True

    def test_the_code_is_a_secret(self) -> None:
        settings = _settings(access_code=SecretStr(CODE))
        assert CODE not in repr(settings)
        assert CODE not in settings.model_dump_json()

    def test_unsafe_settings_stop_the_application(
        self, db_engine: Engine, tmp_settings: Settings
    ) -> None:
        unsafe = tmp_settings.model_copy(update={"demo_mode": True})
        with (
            pytest.raises(ValueError, match="DEMO_MODE=true needs ACCESS_CODE"),
            TestClient(create_app(unsafe)),
        ):
            pass  # pragma: no cover - startup must fail before this line


# ── Through the HTTP layer ────────────────────────────────────────────────────


@pytest.fixture()
def demo(db_engine: Engine, tmp_settings: Settings) -> Generator[TestClient, None, None]:
    """A public demo: the code is required (dry run, built-in data)."""
    settings = tmp_settings.model_copy(
        update={
            "demo_mode": True,
            "access_code": SecretStr(CODE),
            "webhook_token": SecretStr(TOKEN),
        }
    )
    with TestClient(create_app(settings)) as client:
        yield client


def _summon(client: TestClient, code: str | None) -> Any:
    headers = {ACCESS_CODE_HEADER: code} if code is not None else {}
    return client.post("/api/v1/incidents", json={"scenario": "oom"}, headers=headers)


class TestEndpoints:
    def test_health_says_the_code_is_required_and_never_says_it(self, demo: TestClient) -> None:
        response = demo.get("/api/v1/health")
        body = response.json()
        assert (body["accessCodeRequired"], body["demoMode"]) == (True, True)
        assert CODE not in response.text

    @pytest.mark.parametrize(
        "code", [None, "", "wrong-code-of-good-length", CODE.upper(), CODE + " "]
    )
    def test_no_investigation_without_the_code(
        self, demo: TestClient, db_session: Session, code: str | None
    ) -> None:
        response = _summon(demo, code)
        assert response.status_code == 401
        assert response.json() == {"detail": ACCESS_CODE_REFUSED}
        assert db_session.exec(select(Incident)).all() == []

    def test_an_investigation_with_the_code(self, demo: TestClient) -> None:
        response = _summon(demo, CODE)
        assert response.status_code == 201
        assert response.json()["status"] in {"pending", "awaiting_approval"}

    def test_no_decision_without_the_code(self, demo: TestClient, db_session: Session) -> None:
        incident_id = _summon(demo, CODE).json()["id"]
        url = f"/api/v1/incidents/{incident_id}/decision"

        for headers in ({}, {ACCESS_CODE_HEADER: "nope-nope-nope"}):
            response = demo.post(url, json={"approved": True, "approver": "Ada"}, headers=headers)
            assert response.status_code == 401
            assert response.json() == {"detail": ACCESS_CODE_REFUSED}
        incident = db_session.get(Incident, incident_id)
        assert incident is not None and incident.status is IncidentStatus.awaiting_approval
        assert incident.decision is None

        accepted = demo.post(
            url, json={"approved": False, "approver": "Ada"}, headers={ACCESS_CODE_HEADER: CODE}
        )
        assert accepted.status_code == 200

    def test_reading_needs_no_code(self, demo: TestClient) -> None:
        incident_id = _summon(demo, CODE).json()["id"]
        assert demo.get("/api/v1/incidents").status_code == 200
        assert demo.get(f"/api/v1/incidents/{incident_id}").status_code == 200
        assert demo.get(f"/api/v1/incidents/{incident_id}/events").status_code == 200

    def test_alerts_use_the_webhook_token_not_the_access_code(self, demo: TestClient) -> None:
        alert = {
            "status": "firing",
            "alerts": [{"status": "firing", "labels": {"namespace": "default", "pod": "x"}}],
        }
        url = "/api/v1/webhooks/alertmanager"
        assert demo.post(url, json=alert, headers={ACCESS_CODE_HEADER: CODE}).status_code == 401
        authorized = demo.post(url, json=alert, headers={"Authorization": f"Bearer {TOKEN}"})
        assert authorized.status_code == 200

    def test_without_the_requirement_no_code_is_asked(self, client: TestClient) -> None:
        """The default (dry run, no demo) works exactly as before."""
        assert _summon(client, None).status_code == 201
        assert client.get("/api/v1/health").json()["accessCodeRequired"] is False


# ── Property 7: no change without the code ────────────────────────────────────

_REQUIRED = _settings(demo_mode=True, access_code=SecretStr(CODE), webhook_token=SecretStr(TOKEN))


@given(header=st.one_of(st.none(), st.text(max_size=40), st.just(CODE), st.just(CODE[:-1])))
def test_property_7_only_the_exact_code_is_accepted(header: str | None) -> None:
    try:
        require_access_code(_REQUIRED, header)
    except HTTPException as refused:
        assert refused.status_code == 401
        assert refused.detail == ACCESS_CODE_REFUSED
        assert header != CODE
    else:
        assert header == CODE
