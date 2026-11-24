"""Serving the built dashboard from the backend (``STATIC_DIR``).

In development Vite serves the pages and forwards ``/api`` to the backend.  In
the container image the backend serves both from one address, so there is
nothing to configure between them and no CORS:

- ``/assets/*``: the files of the build.  Their names carry a hash of their
  content, so a browser may keep them for a year.
- any other file of the build (the icon, the hero's picture): kept an hour.
- every other path (``/``, ``/dashboard``, ``/incidents/<id>``, ``/setup``):
  the page itself, never cached, because the browser's router draws the route.
  ``/api/*`` is never answered with the page: an unknown API path stays a 404
  in JSON.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.responses import Response
from starlette.types import Scope

YEAR = "public, max-age=31536000, immutable"
HOUR = "public, max-age=3600"

# Types Python may not know: a slim container image has no /etc/mime.types, and
# a picture sent as application/octet-stream with nosniff is not one.
WEB_TYPES = {
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}
for _extension, _type in WEB_TYPES.items():
    mimetypes.add_type(_type, _extension)

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # React and the motion library set styles on elements; the fonts come
        # from Google Fonts (the page falls back to system fonts without them).
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}
"""On the page: scripts only from Argus itself, and no other site may frame it
(the page can approve changes to a cluster)."""

NOT_PAGES = ("api", "healthz", "docs", "redoc", "openapi.json", "assets")


class DashboardMissingError(RuntimeError):
    """STATIC_DIR is set, but the built dashboard is not there."""


class HashedFiles(StaticFiles):
    """The build's hashed files: unchanged for as long as their name is."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = YEAR
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response


def serve_dashboard(app: FastAPI, static_dir: str) -> None:
    """Serve the dashboard built in *static_dir*.  Call after every API route
    is registered: the page answers whatever nothing else did.

    Raises ``DashboardMissingError`` when there is no build in the folder.
    """
    root = Path(static_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        raise DashboardMissingError(
            f"STATIC_DIR is set to '{static_dir}', but there is no index.html in it. "
            "Build the dashboard (`npm run build` in frontend/) and point STATIC_DIR at "
            "its dist folder, or leave STATIC_DIR empty to serve only the API."
        )
    if (root / "assets").is_dir():
        app.mount("/assets", HashedFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str) -> FileResponse:
        if path.split("/", 1)[0] in NOT_PAGES:
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root) and candidate != index:
            return FileResponse(
                candidate, headers={"Cache-Control": HOUR, "X-Content-Type-Options": "nosniff"}
            )
        return FileResponse(index, headers=PAGE_HEADERS)
