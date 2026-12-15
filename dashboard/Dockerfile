# syntax=docker/dockerfile:1.7
# Build context is the repository root:  docker build -f dashboard/Dockerfile .

# Static assets are the same on every architecture, so build them natively once.
# Node 24, the same major as CI (NODE_VERSION in .github/workflows/ci.yml), so a
# build that passes there builds the same way here. Bump both together.
FROM --platform=$BUILDPLATFORM node:24.24.0-alpine3.25 AS build
WORKDIR /build/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
# The bot editor's live preview mounts the real chat widget, so its source sits beside the dashboard.
COPY widget/src/widget/ ../widget/src/widget/
RUN npm run build

# nginx stable line; the version is pinned so a rebuild never changes it silently.
FROM nginxinc/nginx-unprivileged:1.31.7-alpine3.24 AS runtime
# Pull Alpine security fixes newer than the pinned base image (openssl, musl,
# busybox, libxml2, zlib and the like), so the release scan does not fail on
# fixable HIGH/CRITICAL findings between base image bumps. The base image runs
# as the unprivileged nginx user (uid 101); switch back after the upgrade.
USER root
RUN apk upgrade --no-cache
USER 101
COPY dashboard/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dashboard/dist /usr/share/nginx/html
# 8080 is the local listener; 8088 is reached only by the console tunnel.
EXPOSE 8080 8088
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "--spider", "http://127.0.0.1:8080/healthz"]
