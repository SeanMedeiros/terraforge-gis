"""Geological cross-section API."""

from __future__ import annotations

import json
import uuid

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from geoalchemy2.shape import from_shape
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import authorize_project
from ..db import get_db
from ..geology import sections as sx
from ..models import Dataset, Project, Section, utcnow
from ..services.crs_service import CRSError, describe, parse_crs, transformer
from ..services.sections import (
    SectionDisplay,
    SectionSettings,
    interpretation_geojson,
    line_to_wgs84,
    section_crs,
    section_data,
    section_out,
    section_ties,
)
from .deps import get_project, parse_uuid

router = APIRouter(tags=["sections"])

MAX_INTERP_FEATURES = 2000
MAX_INTERP_VERTICES = 200_000


class SectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    crs: str = Field(..., description="Projected CRS of the section, metres (e.g. EPSG:32633)")
    line: list[list[float]] = Field(..., min_length=2, max_length=500, description="Vertices A ... A'")
    line_crs: str = Field("EPSG:4326", description="CRS of the given vertices (transformed, never re-labelled)")
    width: float = Field(..., gt=0, le=100_000, description="Projection half-width (m)")
    settings: SectionSettings = Field(default_factory=SectionSettings)
    display: SectionDisplay = Field(default_factory=SectionDisplay)


class SectionPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    width: float | None = Field(None, gt=0, le=100_000)
    settings: SectionSettings | None = None
    display: SectionDisplay | None = None


class InterpretationIn(BaseModel):
    base_version: int = Field(..., description="interpretation_version the client edited (optimistic concurrency)")
    features: list[dict] = Field(default_factory=list, max_length=MAX_INTERP_FEATURES)


def get_section(section_id: str, request: Request, db: Session = Depends(get_db)) -> Section:
    s = db.get(Section, parse_uuid(section_id, "section id"))
    if s is None:
        raise HTTPException(404, "Section not found")
    authorize_project(request, db, s.project_id)
    return s


def _check_refs(db: Session, project_id: uuid.UUID, st: SectionSettings) -> None:
    def chk(i: str, kinds: tuple[str, ...], what: str):
        try:
            d = db.get(Dataset, uuid.UUID(i))
        except ValueError as exc:
            raise HTTPException(422, f"Invalid {what} id {i!r}") from exc
        if d is None or d.project_id != project_id or d.kind not in kinds:
            raise HTTPException(422, f"{what} {i} is not a {'/'.join(kinds)} dataset of this project")

    if st.dem_id:
        chk(st.dem_id, ("raster",), "DEM")
    for i in st.layer_ids:
        chk(i, ("vector",), "Layer")
    for i in st.borehole_dataset_ids:
        chk(i, ("boreholes",), "Drillhole set")
    for i in st.profile_raster_ids:
        chk(i, ("raster",), "Profile grid")


@router.get("/api/projects/{project_id}/sections")
def list_sections(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    rows = db.scalars(select(Section).where(Section.project_id == project.id).order_by(Section.created_at)).all()
    return [section_out(s) for s in rows]


MAX_TIE_SECTIONS = 6


@router.get("/api/projects/{project_id}/sections/ties")
def ties(ids: str, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Where the given sections cross each other, and the mis-ties of their interpretations there."""
    wanted = [parse_uuid(i.strip(), "section") for i in ids.split(",") if i.strip()]
    if len(set(wanted)) != len(wanted):
        raise HTTPException(422, "A section is listed twice")
    if not 2 <= len(wanted) <= MAX_TIE_SECTIONS:
        raise HTTPException(422, f"Give between 2 and {MAX_TIE_SECTIONS} sections")
    found = {s.id: s for s in db.scalars(select(Section).where(Section.project_id == project.id, Section.id.in_(wanted)))}
    missing = [str(i) for i in wanted if i not in found]
    if missing:
        raise HTTPException(404, f"Section(s) not found in this project: {', '.join(missing)}")
    try:
        return section_ties([found[i] for i in wanted])
    except (sx.SectionError, CRSError) as e:
        raise HTTPException(422, str(e)) from e


MAX_FENCE_SECTIONS = 12


@router.get("/api/projects/{project_id}/fence")
def fence(ids: str, crs: str | None = None, dem_id: str | None = None, project: Project = Depends(get_project),
          db: Session = Depends(get_db)):
    """Several sections placed in 3-D (fence diagram): panels, interpretation, topography, drillholes, ties and an
    optional DEM surface, in one projected CRS (default: the first section's)."""
    from ..services.fence import FenceError, build_fence

    wanted = [parse_uuid(i.strip(), "section") for i in ids.split(",") if i.strip()]
    if len(set(wanted)) != len(wanted):
        raise HTTPException(422, "A section is listed twice")
    if not 1 <= len(wanted) <= MAX_FENCE_SECTIONS:
        raise HTTPException(422, f"Give between 1 and {MAX_FENCE_SECTIONS} sections")
    found = {s.id: s for s in db.scalars(select(Section).where(Section.project_id == project.id, Section.id.in_(wanted)))}
    missing = [str(i) for i in wanted if i not in found]
    if missing:
        raise HTTPException(404, f"Section(s) not found in this project: {', '.join(missing)}")
    dem = None
    if dem_id:
        dem = db.get(Dataset, parse_uuid(dem_id, "dataset"))
        if dem is None or dem.project_id != project.id or dem.kind != "raster":
            raise HTTPException(404, "DEM not found in this project")
    try:
        target = parse_crs(crs) if crs else None
        return build_fence(db, [found[i] for i in wanted], target, dem)
    except (FenceError, sx.SectionError, CRSError) as e:
        raise HTTPException(422, str(e)) from e


@router.post("/api/projects/{project_id}/sections", status_code=201)
def create_section(body: SectionCreate, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        crs = section_crs(body.crs)
        src = parse_crs(body.line_crs)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    pts = np.asarray(body.line, dtype=float)
    if pts.ndim != 2 or pts.shape[1] != 2:
        raise HTTPException(422, "line must be a list of [x, y]")
    if src != crs:
        try:
            X, Y = transformer(src, crs).transform(pts[:, 0], pts[:, 1], errcheck=True)
        except Exception as exc:
            raise HTTPException(422, f"Cannot transform the section line to {crs.name}: {exc}") from exc
        pts = np.column_stack([X, Y])
    try:
        line = sx.SectionLine(pts)
    except sx.SectionError as exc:
        raise HTTPException(422, str(exc)) from exc
    if line.length < 1.0:
        raise HTTPException(422, "Section line is shorter than 1 m")
    _check_refs(db, project.id, body.settings)
    info = describe(crs)
    sec = Section(project_id=project.id, name=body.name, crs_wkt=info.wkt, crs_epsg=info.epsg, crs_name=info.name,
                  line=[[float(x), float(y)] for x, y in line.xy], width=body.width, settings=body.settings.model_dump(),
                  display=body.display.model_dump(), interpretation={"features": []}, interpretation_version=0,
                  line_wgs84=from_shape(line_to_wgs84(line, crs), srid=4326))
    db.add(sec)
    db.commit()
    db.refresh(sec)
    return section_out(sec)


@router.get("/api/sections/{section_id}")
def get_one(sec: Section = Depends(get_section)):
    return section_out(sec)


@router.patch("/api/sections/{section_id}")
def patch_section(body: SectionPatch, sec: Section = Depends(get_section), db: Session = Depends(get_db)):
    if body.name is not None:
        sec.name = body.name
    if body.width is not None:
        sec.width = body.width
    if body.settings is not None:
        _check_refs(db, sec.project_id, body.settings)
        sec.settings = body.settings.model_dump()
    if body.display is not None:
        sec.display = body.display.model_dump()
    sec.updated_at = utcnow()
    db.commit()
    db.refresh(sec)
    return section_out(sec)


@router.delete("/api/sections/{section_id}", status_code=204)
def delete_section(sec: Section = Depends(get_section), db: Session = Depends(get_db)):
    db.delete(sec)
    db.commit()


@router.get("/api/sections/{section_id}/data")
def data(sec: Section = Depends(get_section), db: Session = Depends(get_db)):
    try:
        return section_data(db, sec)
    except (CRSError, sx.SectionError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/api/sections/{section_id}/interpretation")
def save_interpretation(body: InterpretationIn, sec: Section = Depends(get_section), db: Session = Depends(get_db)):
    if body.base_version != sec.interpretation_version:
        raise HTTPException(409, f"Interpretation was changed elsewhere (version {sec.interpretation_version}); reload before saving")
    if sum(len(f.get("coords") or []) for f in body.features) > MAX_INTERP_VERTICES:
        raise HTTPException(413, "Too many vertices")
    try:
        warnings = sx.validate_interpretation(body.features, float(sx.SectionLine(np.asarray(sec.line)).length))
    except sx.SectionError as exc:
        raise HTTPException(422, str(exc)) from exc
    clean = [{"id": f["id"], "kind": f["kind"], "role": f["role"], "coords": [[float(a), float(b)] for a, b in f["coords"]],
              "properties": f.get("properties") or {}} for f in body.features]
    sec.interpretation = {"features": clean, "data_status": "interpreted", "units": "section metres (d, z), no exaggeration"}
    sec.interpretation_version += 1
    sec.updated_at = utcnow()
    db.commit()
    db.refresh(sec)
    return {"interpretation_version": sec.interpretation_version, "warnings": warnings, "n_features": len(clean)}


@router.get("/api/sections/{section_id}/interpretation.geojson")
def interpretation_export(sec: Section = Depends(get_section)):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in sec.name)
    return Response(json.dumps(interpretation_geojson(sec), indent=1), media_type="application/geo+json",
                    headers={"Content-Disposition": f'attachment; filename="{safe}_interpretation.geojson"'})
