# Argus Agent: one image, one port. The backend serves the API and the built
# dashboard (STATIC_DIR). Build from the repository root:
#
#   docker build -t argus-agent .
#
# Settings come from the environment at run time (backend/.env.example lists
# them); the image holds none. It runs as a non-root user and keeps its SQLite
# database in /data.

# ── The dashboard: built once, then only its files are kept ──────────────────
FROM node:24-slim AS dashboard
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ── The backend's dependencies, exactly as uv.lock pins them ─────────────────
FROM python:3.11-slim AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ── The image ────────────────────────────────────────────────────────────────
FROM python:3.11-slim
RUN groupadd --system --gid 10001 argus \
 && useradd --system --uid 10001 --gid argus --home-dir /app --no-create-home \
      --shell /usr/sbin/nologin argus \
 && mkdir /data \
 && chown argus:argus /data

WORKDIR /app
COPY --from=dependencies /app/.venv /app/.venv
COPY backend/app ./app
COPY backend/logging.json ./logging.json
COPY LICENSE ./LICENSE
COPY frontend/src/components/magicui/LICENSE.md ./licenses/magicui.txt
COPY --from=dashboard /build/dist ./static
# Compiled now, because the running user cannot write next to the code.
RUN /app/.venv/bin/python -m compileall -q app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STATIC_DIR=/app/static \
    DATABASE_URL=sqlite:////data/argus.db \
    PUBLIC_BASE_URL=http://localhost:8000

USER 10001:10001
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status != 200)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--log-config", "logging.json"]
