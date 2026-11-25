"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import APP_NAME, __version__
from .api import boreholes, cartography, crs, datasets, ert, features, geology, em, geomodel, geophysics, pointcloud, processing, projects, sections, seismic, tiles
from .config import get_settings
from .db import get_engine
from .processing.jobs import get_runner, shutdown_runner
from .services.provenance import library_versions

log = logging.getLogger("terraforge")


@asynccontextmanager
async def lifespan(app: FastAPI):
    n = get_runner().mark_interrupted()
    if n:
        log.warning("Marked %d unfinished processing runs as interrupted", n)
    yield
    shutdown_runner()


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
    for r in (projects.router, datasets.router, features.router, tiles.router, crs.router, processing.router, geology.router, cartography.router, boreholes.router, sections.router, geophysics.router, ert.router, seismic.router, em.router, geomodel.router, pointcloud.router):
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
            f = (dist / path).resolve()
            if path and dist in f.parents and f.is_file():
                return FileResponse(f)
            return FileResponse(dist / "index.html")

    return app


app = create_app()
