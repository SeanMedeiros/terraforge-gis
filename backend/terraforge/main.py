"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import APP_NAME, __version__
from .api import auth as auth_api
from .api import ogc as ogc_api
from .api import (
    boreholes,
    cartography,
    crs,
    datasets,
    demo,
    em,
    gamma,
    horizons,
    ert,
    features,
    geology,
    geomodel,
    geophysics,
    pointcloud,
    processing,
    projects,
    sections,
    seismic,
    tiles,
    variography,
    coregionalisation,
    blockmodel,
)
from .auth import auth_middleware, bootstrap_admin
from .desktop_guard import desktop_guard
from .config import get_settings
from .db import get_engine
from .processing.jobs import get_runner, shutdown_runner
from .services.provenance import library_versions

log = logging.getLogger("terraforge")


@asynccontextmanager
async def lifespan(app: FastAPI):
    bootstrap_admin()
    n = get_runner().mark_interrupted()
    if n:
        log.warning("Marked %d unfinished processing runs as interrupted", n)
    yield
    shutdown_runner()


# Content-Security-Policy for the web client. Scripts only from this server; map tiles/images and service
# requests (WMS/WMTS/XYZ/OGC API) may come from any server the user adds as a layer, so img/connect allow http(s).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https: http:; "
       "connect-src 'self' https: http:; worker-src 'self' blob:; font-src 'self' data:; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
_NO_CSP = ("/api/docs", "/api/redoc")  # FastAPI's interactive docs load their assets from a CDN


async def security_headers(request, call_next):
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "same-origin")
    h.setdefault("X-Frame-Options", "DENY")
    path = request.url.path
    if not path.startswith(_NO_CSP):
        h.setdefault("Content-Security-Policy", CSP)
    if path.startswith(("/api/auth/", "/api/admin/")):
        h["Cache-Control"] = "no-store"
    return response


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=f"{APP_NAME} API", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Authentication/authorisation context and audit trail for every /api request (see terraforge.auth).
    app.middleware("http")(auth_middleware)
    app.middleware("http")(security_headers)
    app.middleware("http")(desktop_guard)  # added last = outermost: checked before anything else
    for r in (auth_api.router, projects.router, datasets.router, features.router, tiles.router, crs.router, processing.router, geology.router, cartography.router, boreholes.router, sections.router, geophysics.router, ert.router, seismic.router, em.router, gamma.router, horizons.router, geomodel.router, pointcloud.router, variography.router, coregionalisation.router, blockmodel.router, ogc_api.router, demo.router):
        app.include_router(r)

    @app.get("/api/system/health")
    def health():
        with get_engine().connect() as c:
            pg = c.execute(text("SELECT postgis_lib_version()")).scalar()
        return {"status": "ok", "app": APP_NAME, "version": __version__, "postgis": pg, "libraries": library_versions()}

    if settings.frontend_dist and settings.frontend_dist.exists():
        dist = settings.frontend_dist
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path == "api" or path.startswith("api/"):
                # Unknown API routes must not fall through to the web client (which would answer 200 + HTML).
                raise HTTPException(status_code=404, detail="Not Found")
            f = (dist / path).resolve()
            if path and dist in f.parents and f.is_file():
                return FileResponse(f)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
