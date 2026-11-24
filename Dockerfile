# TerraForge GIS — single application image (API + built web client).
# Stage 1: build the web client
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python API (GDAL/PROJ/GEOS come bundled in the rasterio/pyogrio/pyproj/shapely wheels)
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    TERRAFORGE_DATA_DIR=/data \
    TERRAFORGE_FRONTEND_DIST=/app/web
RUN useradd --create-home --uid 10001 terraforge && mkdir -p /data && chown terraforge /data
WORKDIR /app
COPY backend/pyproject.toml ./backend/
COPY backend/terraforge ./backend/terraforge
RUN pip install --no-cache-dir ./backend
COPY backend/alembic.ini ./backend/
COPY backend/alembic ./backend/alembic
COPY scripts ./scripts
COPY sample-data ./sample-data
COPY --from=web /web/dist /app/web
COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
USER terraforge
EXPOSE 8000
VOLUME ["/data"]
ENTRYPOINT ["/entrypoint.sh"]
