"""Tests for serving the built dashboard from the backend (app.web, STATIC_DIR).

Covers:
- Every page of the single-page app gets index.html, never cached, with the
  headers that keep other sites from framing or scripting it.
- The build's hashed files are kept for a year; its other files for an hour;
  a missing hashed file is a 404, never the page.
- The API keeps answering, and an unknown API path stays a 404 in JSON.
- A path can never leave the dashboard's folder.
- STATIC_DIR without a build stops the application with what to do.
- Without STATIC_DIR the backend serves only the API.
- The Alertmanager configuration uses ALERTMANAGER_BASE_URL when it is set.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.api.status import alertmanager_snippet
from app.config import Settings
from app.main import create_app
from app.web import DashboardMissingError

INDEX = "<!doctype html><html><body><div id='root'></div></body></html>"


@pytest.fixture()
def build(tmp_path: Path) -> Path:
    """A folder shaped like `npm run build` leaves it, and a file next to it."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "index-abc123.js").write_text("console.log('argus')", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    (dist / "hero-cluster.webp").write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    (dist / "assets" / "geist-abc123.woff2").write_bytes(b"wOF2")
    (tmp_path / "outside.txt").write_text("not part of the dashboard", encoding="utf-8")
    return dist


@pytest.fixture()
def site(
    db_engine: Engine, tmp_settings: Settings, build: Path
) -> Generator[TestClient, None, None]:
    import app.db.session as db_session_module

    settings = tmp_settings.model_copy(update={"static_dir": str(build)})
    with TestClient(create_app(settings)) as test_client:
        yield test_client
    if db_session_module.engine is not db_engine:
        db_session_module.engine.dispose()


class TestPages:
    @pytest.mark.parametrize(
        "path", ["/", "/dashboard", "/incidents", "/incidents/8c41db2b", "/setup", "/no/such/page"]
    )
    def test_every_page_is_the_app(self, site: TestClient, path: str) -> None:
        response = site.get(path)
        assert response.status_code == 200
        assert response.text == INDEX
        assert response.headers["content-type"].startswith("text/html")
        assert response.headers["cache-control"] == "no-cache"

    def test_the_page_may_not_be_framed_or_scripted_by_others(self, site: TestClient) -> None:
        headers = site.get("/dashboard").headers
        policy = headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "script-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy
        assert "object-src 'none'" in policy
        assert "unsafe-eval" not in policy
        assert headers["x-frame-options"] == "DENY"
        assert headers["x-content-type-options"] == "nosniff"


class TestFiles:
    def test_hashed_files_are_kept_for_a_year(self, site: TestClient) -> None:
        response = site.get("/assets/index-abc123.js")
        assert response.status_code == 200
        assert response.text == "console.log('argus')"
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"

    def test_a_missing_hashed_file_is_a_404_and_not_the_page(self, site: TestClient) -> None:
        response = site.get("/assets/index-old999.js")
        assert response.status_code == 404
        assert INDEX not in response.text

    def test_other_files_of_the_build_are_kept_for_an_hour(self, site: TestClient) -> None:
        response = site.get("/favicon.svg")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/svg+xml")
        assert response.headers["cache-control"] == "public, max-age=3600"

    @pytest.mark.parametrize(
        ("path", "media_type"),
        [("/hero-cluster.webp", "image/webp"), ("/assets/geist-abc123.woff2", "font/woff2")],
    )
    def test_pictures_and_fonts_are_sent_with_their_types(
        self, site: TestClient, path: str, media_type: str
    ) -> None:
        # The container image's Python has no /etc/mime.types to learn them from;
        # sent as application/octet-stream with nosniff, they would not be used.
        assert site.get(path).headers["content-type"] == media_type

    @pytest.mark.parametrize(
        "path",
        ["/%2e%2e/outside.txt", "/..%2foutside.txt", "/assets/%2e%2e/%2e%2e/outside.txt"],
    )
    def test_a_path_never_leaves_the_dashboards_folder(self, site: TestClient, path: str) -> None:
        response = site.get(path)
        assert "not part of the dashboard" not in response.text


class TestApi:
    def test_the_api_still_answers(self, site: TestClient) -> None:
        assert site.get("/healthz").json() == {"status": "ok"}
        assert site.get("/api/v1/health").json()["status"] == "ok"
        assert site.get("/api/v1/incidents").json() == []

    @pytest.mark.parametrize("path", ["/api/v1/no-such-thing", "/api", "/api/"])
    def test_an_unknown_api_path_is_a_404_in_json(self, site: TestClient, path: str) -> None:
        response = site.get(path)
        assert response.status_code == 404
        assert response.json() == {"detail": "Not Found"}


class TestSetting:
    def test_without_static_dir_only_the_api_is_served(self, client: TestClient) -> None:
        assert client.get("/").status_code == 404
        assert client.get("/dashboard").status_code == 404
        assert client.get("/healthz").status_code == 200

    def test_a_folder_without_a_build_stops_the_application(
        self, tmp_settings: Settings, tmp_path: Path
    ) -> None:
        empty = tmp_path / "empty"
        empty.mkdir()
        settings = tmp_settings.model_copy(update={"static_dir": str(empty)})
        with pytest.raises(DashboardMissingError, match="no index.html") as error:
            create_app(settings)
        assert "npm run build" in str(error.value)


class TestAlertmanagerAddress:
    def test_the_snippet_uses_the_address_alertmanager_reaches(self) -> None:
        inside = Settings(
            public_base_url="https://argus.example.com",
            alertmanager_base_url="http://argus.argus.svc.cluster.local:8000/",
        )
        assert (
            "url: http://argus.argus.svc.cluster.local:8000/api/v1/webhooks/alertmanager"
            in alertmanager_snippet(inside)
        )
        outside = Settings(public_base_url="https://argus.example.com")
        assert (
            "url: https://argus.example.com/api/v1/webhooks/alertmanager"
            in alertmanager_snippet(outside)
        )

    @pytest.mark.parametrize(
        "value", ["argus:8000", "ftp://argus", "http://user:pass@argus", "http://argus/?a=1"]
    )
    def test_it_must_be_a_plain_address(self, value: str) -> None:
        with pytest.raises(ValueError, match="alertmanager_base_url"):
            Settings(alertmanager_base_url=value)
