# syntax=docker/dockerfile:1.7
# Build context is the repository root:  docker build -f api/Dockerfile .

# ---- 1. widget + loader bundle ----
# Static assets are the same on every architecture, so build them natively once.
FROM --platform=$BUILDPLATFORM node:24.24.0-alpine3.25 AS widget
WORKDIR /build/widget
COPY widget/package.json widget/package-lock.json ./
RUN npm ci
COPY widget/ ./
RUN npm run build

# ---- 2. Python environment (workspace package, non-editable, locked) ----
FROM python:3.12.16-slim-trixie AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY core/ core/
COPY api/ api/
COPY worker/pyproject.toml worker/pyproject.toml
# The CPU-only torch index is configured in the workspace pyproject.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --package scb-api --no-dev --no-editable

# Widget bundle (widget.js, widget.css and the lazily loaded diagram chunks),
# placed where the next stage copies it into the package.
COPY --from=widget /build/widget/dist/widget/ /opt/static/widget/
COPY --from=widget /build/widget/dist/loader.js /opt/static/loader.js

# Embedding model baked in so the runtime stays offline. The download runs as root
# and some cache files come out owner-only, so open the folder up for reading: the
# app runs as uid 10001 and otherwise logs "Permission denied" on the tree cache.
ENV HF_HOME=/opt/hf
RUN /opt/venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-en-v1.5')" \
    && chmod -R a+rX /opt/hf

# ---- 3. cloudflared, for the console-tunnel service ----
# The official release binary for the target architecture, checked against a
# pinned sha256 (verified 2026-12-12 against the release downloads). To upgrade, change
# the version and both checksums together.
FROM python:3.12.16-slim-trixie AS cloudflared
ARG TARGETARCH
ARG CLOUDFLARED_VERSION=2026.12.0
ARG CLOUDFLARED_SHA256_AMD64=55a73f40dfac9bee4a3bde83d8e8ff9364ba35816c4921adca949dc4fb9ba3ef
ARG CLOUDFLARED_SHA256_ARM64=113022beb797eb4bb1fa4a32f451aac7ea013dbfad1a55ee22b59c424bf2d373
RUN set -eu; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=amd64; sum="$CLOUDFLARED_SHA256_AMD64" ;; \
      arm64) arch=arm64; sum="$CLOUDFLARED_SHA256_ARM64" ;; \
      *) echo "no cloudflared checksum for architecture ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    python -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
      "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-${arch}" \
      /cloudflared; \
    echo "${sum}  /cloudflared" | sha256sum -c -; \
    chmod 0755 /cloudflared

# ---- 4. runtime ----
FROM python:3.12.16-slim-trixie AS runtime
# Fixed uid/gid 10001, shared with the worker image. `scb-api serve` started as
# root (api-admin in compose) chowns MEDIA_DIR to this user, then switches to it.
# `upgrade` pulls Debian security fixes newer than the pinned base image
# (glibc, openssl, zstd and the like) so the release scan stays clean between
# base image bumps.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /home/app --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/media \
    && chown app:app /data/media
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/hf /opt/hf
COPY --from=builder /opt/static /opt/static
COPY --from=cloudflared /cloudflared /usr/local/bin/cloudflared
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/opt/hf \
    HF_HUB_OFFLINE=1 \
    MEDIA_DIR=/data/media

# Copy the widget bundle into the installed package's static folder.
RUN SITE="$(python -c 'import pathlib, scb_api; print(pathlib.Path(scb_api.__file__).parent)')" \
    && mkdir -p "$SITE/static" \
    && cp -r /opt/static/. "$SITE/static/" \
    && rm -rf /opt/static

USER app
WORKDIR /home/app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["scb-api", "healthcheck", "--port", "8080"]
ENTRYPOINT ["scb-api"]
CMD ["serve", "public", "--host", "0.0.0.0", "--port", "8080"]
