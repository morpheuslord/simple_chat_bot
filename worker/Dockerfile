# syntax=docker/dockerfile:1.7
# Worker image. Build from the repository root:
#   docker buildx build --platform linux/amd64,linux/arm64 -f worker/Dockerfile .
# Models are baked in at build time, so the container runs offline.

# Python and the Debian release (trixie) are pinned so neither changes with an
# unrelated rebuild; bump them on purpose together with the apt packages below.
FROM python:3.12.16-slim-trixie AS builder

# Same uv as CI (UV_VERSION in .github/workflows/ci.yml).
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /src

# Dependencies first, so code changes do not reinstall torch and Docling.
COPY pyproject.toml uv.lock ./
COPY core/pyproject.toml core/pyproject.toml
COPY api/pyproject.toml api/pyproject.toml
COPY worker/pyproject.toml worker/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-workspace --package scb-worker

COPY core/src core/src
COPY worker/src worker/src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package scb-worker

# Download Docling, OCR and embedding models into the image. The download runs as
# root and some cache files come out owner-only; the worker runs as uid 10001, so
# make everything readable.
ENV PATH="/opt/venv/bin:$PATH"
RUN scb-worker download-models --target /opt/models \
    && find /opt/models -name '*.lock' -delete \
    && find /opt/models -name '*.pth' -delete \
    && chmod -R a+rX /opt/models

FROM python:3.12.16-slim-trixie AS runtime

# Same app user and uid/gid (10001) as the api image, so both can write the shared
# media directory that api-admin hands to 10001:10001 at start-up.
# `upgrade` pulls Debian security fixes newer than the pinned base image
# (glibc, openssl, zstd and the like), so the release scan does not fail on
# fixable HIGH/CRITICAL findings between base image bumps.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/media \
    && chown 10001:10001 /data/media

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/models /opt/models

# Everything written at run time goes to /tmp or /data/media; models are read-only.
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache \
    MPLCONFIGDIR=/tmp/.mpl \
    DOCLING_ARTIFACTS_PATH=/opt/models/docling \
    HF_HOME=/opt/models/huggingface \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    OMP_NUM_THREADS=4

USER 10001:10001
VOLUME ["/data/media"]

HEALTHCHECK --interval=30s --timeout=15s --start-period=60s --retries=3 \
    CMD ["scb-worker", "healthcheck"]

ENTRYPOINT ["scb-worker"]
CMD ["run"]
