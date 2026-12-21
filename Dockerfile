# syntax=docker/dockerfile:1
#
# Stonks image: REST API + trader console + scheduler worker, one image.
#
#   console  (Node)   npm ci + ng build          -> /web/dist
#   build    (uv)     uv sync --locked --no-dev   -> /app/.venv
#   runtime  (slim)   venv + config + console, non-root, healthcheck
#
# Build:  docker build -t stonks .
# Run:    docker run -p 8000:8000 -v stonks-data:/data -e STONKS_API_TOKEN=... stonks

# Every base image is pinned by tag and digest, so a retagged image cannot
# change a release unseen (REQ-QUAL-SEC-16). Dependabot moves both together.

# ---- 1. Angular console ----------------------------------------------------
# The bundle is platform-neutral, so build it on the native builder platform
# (fast) even when the final image is multi-arch.
# Node stays on the LTS major that CI builds and tests the console with.
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS console
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 2. Python package with uv ---------------------------------------------
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS build
COPY --from=uv /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
# Dependencies first (cached layer), then the project itself.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable
# REQ-OPS-CI-21: the licence gate over every package in the venv (no GPL,
# AGPL, SSPL or Commons Clause), and their licence texts for the image.
RUN --mount=type=bind,source=tools/licence_check.py,target=/tmp/licence_check.py \
    /app/.venv/bin/python /tmp/licence_check.py --installed --notices /app/THIRD_PARTY_LICENSES.txt

# ---- 3. Runtime --------------------------------------------------------------
FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS runtime

LABEL org.opencontainers.image.title="stonks" \
      org.opencontainers.image.description="Stonks research and trading system: API, console and scheduler" \
      org.opencontainers.image.licenses="LicenseRef-All-Rights-Reserved"

RUN groupadd --system --gid 10001 stonks \
 && useradd --system --uid 10001 --gid stonks --home-dir /app --shell /usr/sbin/nologin stonks \
 && mkdir -p /data \
 && chown stonks:stonks /data

WORKDIR /app
COPY --from=build /app/.venv /app/.venv
# load_settings() reads config/default.toml relative to the working directory,
# and [api].ui_dist = "web/dist" resolves to /app/web/dist.
COPY config ./config
COPY --from=console /web/dist ./web/dist
# Notices: what ships, the Python packages' licence texts and our ported code
# (THIRD_PARTY_NOTICES.md). The console's are in web/dist/3rdpartylicenses.txt.
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY --from=build /app/THIRD_PARTY_LICENSES.txt ./
COPY third_party ./third_party

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STONKS_DATA_DIR=/data

# The commit this image was built from. The image has no .git, so lab
# manifests read it from here (release.yml passes it as a build arg).
ARG STONKS_GIT_SHA=""
ENV STONKS_GIT_SHA=${STONKS_GIT_SHA}

USER stonks
EXPOSE 8000

# /api/health/live is the public liveness probe (no token needed).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/live', timeout=4)"]

# Bind all interfaces inside the container; only Caddy reaches it (compose
# does not publish port 8000).
CMD ["stonks", "serve", "--host", "0.0.0.0", "--port", "8000"]
