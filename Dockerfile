# TerraForge GIS — single application image (API + built web client).
#
# Builds behind a TLS-intercepting (corporate) proxy: pass the proxy's CA bundle as a BuildKit secret, e.g.
#   docker build --secret id=ca_bundle,src=/path/ca-bundle.crt .
# or set TERRAFORGE_BUILD_CA_BUNDLE for docker compose. The bundle is used only by npm/pip during the
# build and is never written into an image layer. Without it, the build uses the default trust stores.
#
# Stage 1: build the web client
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -s /run/secrets/ca_bundle ]; then export npm_config_cafile=/run/secrets/ca_bundle NODE_EXTRA_CA_CERTS=/run/secrets/ca_bundle; fi \
    && npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python API (GDAL/PROJ/GEOS come bundled in the rasterio/pyogrio/pyproj/shapely wheels)
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    TERRAFORGE_DATA_DIR=/data \
    TERRAFORGE_FRONTEND_DIST=/app/web \
    TERRAFORGE_SAMPLE_DATA=/app/sample-data
# Native runtime libraries not bundled in the manylinux wheels (rasterio/GDAL needs libexpat).
# Behind a TLS-intercepting proxy (ca_bundle secret given) apt is switched to the HTTPS mirrors and told to
# trust that CA; otherwise the stock Debian configuration is used unchanged.
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -s /run/secrets/ca_bundle ]; then \
        sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
        && install -m 0644 /run/secrets/ca_bundle /tmp/tf-build-ca.crt \
        && echo 'Acquire::https::CAInfo "/tmp/tf-build-ca.crt";' > /etc/apt/apt.conf.d/99tf-ca; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -f /etc/apt/apt.conf.d/99tf-ca /tmp/tf-build-ca.crt \
    && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 terraforge && mkdir -p /data && chown terraforge /data
WORKDIR /app
COPY backend/pyproject.toml ./backend/
COPY backend/terraforge ./backend/terraforge
RUN --mount=type=secret,id=ca_bundle,required=false \
    if [ -s /run/secrets/ca_bundle ]; then export PIP_CERT=/run/secrets/ca_bundle; fi \
    && pip install --no-cache-dir ./backend
COPY backend/alembic.ini ./backend/
COPY backend/alembic ./backend/alembic
COPY scripts ./scripts
COPY sample-data ./sample-data
COPY --from=web /web/dist /app/web
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
USER terraforge
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/system/health', timeout=4).status == 200 else 1)"
VOLUME ["/data"]
ENTRYPOINT ["/entrypoint.sh"]
