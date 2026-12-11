# syntax=docker/dockerfile:1
# Studio Bookings: one image with the API and the built dashboard.

# ---- 1. Build the React dashboard ----
FROM node:24-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend/ ./
RUN npm run build

# ---- 2. Install the Python dependencies from the lock file ----
FROM python:3.13-slim AS backend
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# ---- 3. Runtime: no build tools, no pip, no root ----
FROM python:3.13-slim
# Take the Debian security fixes published since the base image was built, and remove pip:
# nothing installs packages at runtime, and pip's bundled libraries are attack surface.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && rm -rf /usr/local/bin/pip* /root/.cache
RUN groupadd --system app && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app \
 && mkdir -p /data && chown app:app /data
WORKDIR /app
COPY --from=backend /app/.venv /app/.venv
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./
COPY --from=frontend /src/dist ./static

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_URL=sqlite:////data/studio.db \
    FORWARDED_ALLOW_IPS=127.0.0.1

USER app
EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/api/health', timeout=2)"]
# --proxy-headers trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (the reverse proxy).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010", "--proxy-headers", "--no-access-log"]
