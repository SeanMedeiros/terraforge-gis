"""Variography API: experimental directional variograms, variogram maps, model fitting and versioned models."""

from __future__ import annotations

import uuid
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import authorize_project
from ..db import get_db
from ..geology import variography as V
from ..models import Dataset, Project, VariogramModel, utcnow
from ..principal import current_actor
from ..services.grade_stats import StatsError
from ..services.provenance import software_version
from ..services.variography import default_lag, load_points, plane_axes, round_nice
from .deps import get_dataset, get_project, parse_uuid

router = APIRouter(tags=["variography"])


class DataSpec(BaseModel):
    table: str
    field: str
    domain_table: str | None = None
    domain_field: str | None = None
    domain_value: str | None = None
    bdl: Literal["half", "dl", "zero", "missing"] = "half"
    negative_is_bdl: bool = True
    top_cut: float | None = Field(None, gt=0)


class DirectionIn(BaseModel):
    azimuth: float = Field(..., ge=-360, le=360)
    dip: float = Field(..., ge=-90, le=90)
    angle_tol: float = Field(22.5, gt=0, le=90)
    bandwidth: float | None = Field(None, gt=0)
    label: str = Field("", max_length=64)


class ExperimentalIn(DataSpec):
    directions: list[DirectionIn] = Field(..., min_length=1, max_length=12)
    lag: float | None = Field(None, gt=0, le=1e5)
    n_lags: int = Field(15, ge=2, le=100)
    lag_tol: float = Field(0.5, gt=0, le=0.5)
    pairs: Literal["all", "between_holes", "within_holes"] = "all"


class MapIn(DataSpec):
    plane: Literal["horizontal", "vertical_ns", "vertical_ew", "major_semi", "major_minor", "semi_minor"] = "horizontal"
    azimuth: float = 0.0
    dip: float = 0.0
    rake: float = 0.0
    cell: float | None = Field(None, gt=0, le=1e5)
    n_cells: int = Field(10, ge=3, le=40)
    plane_tol: float | None = Field(None, gt=0)
    pairs: Literal["all", "between_holes", "within_holes"] = "all"


class StructureIn(BaseModel):
    type: Literal["spherical", "exponential", "gaussian"]
    sill: float = Field(..., ge=0)
    ranges: list[float] = Field(..., min_length=3, max_length=3)

    @field_validator("ranges")
    @classmethod
    def _pos(cls, v):
        if any(r <= 0 for r in v):
            raise ValueError("ranges must be > 0")
        return v


class ModelIn(BaseModel):
    nugget: float = Field(0.0, ge=0)
    structures: list[StructureIn] = Field(..., min_length=1, max_length=3)
    azimuth: float = 0.0
    dip: float = Field(0.0, ge=-90, le=90)
    rake: float = Field(0.0, ge=-90, le=90)

    def build(self) -> V.Model:
        return V.Model.from_dict(self.model_dump())


class FitIn(BaseModel):
    experimental: list[dict] = Field(..., min_length=1, max_length=12)
    model: ModelIn
    fix_nugget: bool = False
    fix_sills: bool = False
    fix_ranges: bool = False
    weighting: Literal["pairs", "cressie"] = "pairs"
    min_pairs: int = Field(10, ge=1)
    evaluate_only: bool = False
    data_variance: float | None = Field(None, ge=0)


class SaveIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    dataset_id: str
    source: DataSpec
    model: ModelIn
    experimental: dict
    fit: dict | None = None
    notes: str = Field("", max_length=10_000)


def _points(db, ds, spec: DataSpec):
    try:
        return load_points(db, ds, table=spec.table, field=spec.field, domain_table=spec.domain_table or None,
                           domain_field=spec.domain_field or None, domain_value=spec.domain_value, bdl=spec.bdl,
                           negative_is_bdl=spec.negative_is_bdl, top_cut=spec.top_cut)
    except StatsError as exc:
        raise HTTPException(422, str(exc)) from exc


def _require_bh(ds: Dataset):
    if ds.kind != "boreholes":
        raise HTTPException(400, "Not a borehole dataset")


@router.post("/api/datasets/{dataset_id}/boreholes/variogram/experimental")
def experimental(body: ExperimentalIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Directional experimental variograms of interval centres (read-only)."""
    _require_bh(ds)
    pd = _points(db, ds, body)
    lag = body.lag or float(f"{default_lag(pd):.3g}")  # median spacing along holes (e.g. the composite length)
    try:
        exp = V.experimental(pd.xyz, pd.value, [V.Direction(d.azimuth, d.dip, d.angle_tol, d.bandwidth, d.label) for d in body.directions],
                             lag, body.n_lags, body.lag_tol, pd.hole, body.pairs)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"directions": exp, "lag": lag, "lag_default": body.lag is None, "n_lags": body.n_lags, "lag_tol": body.lag_tol,
            "pairs": body.pairs, "data": pd.summary, "counts": pd.counts, "software_version": software_version()}


@router.post("/api/datasets/{dataset_id}/boreholes/variogram/map")
def vmap(body: MapIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Variogram map in a plane (read-only)."""
    _require_bh(ds)
    pd = _points(db, ds, body)
    cell = body.cell or round_nice(max(default_lag(pd) * 2, float(np.ptp(pd.xyz, axis=0).max()) / (2 * body.n_cells)))
    u, v = plane_axes(body.plane, body.azimuth, body.dip, body.rake)
    try:
        m = V.variogram_map(pd.xyz, pd.value, u, v, cell, body.n_cells, body.plane_tol or cell, pd.hole, body.pairs)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**m, "plane": body.plane, "plane_tol": body.plane_tol or cell, "data": pd.summary}


@router.post("/api/projects/{project_id}/variograms/fit")
def fit(body: FitIn, project: Project = Depends(get_project)):
    """Weighted least-squares fit of a model to experimental variograms, or evaluation only (read-only)."""
    try:
        model = body.model.build()
        if body.evaluate_only:
            result = {"model": model.to_dict()}
        else:
            result = V.fit(model, body.experimental, V.FitSpec(body.fix_nugget, body.fix_sills, body.fix_ranges, body.weighting, body.min_pairs),
                           data_variance=body.data_variance)
            model = V.Model.from_dict(result["model"])
        result["curves"] = V.model_curves(model, body.experimental)
        result["settings"] = {"fix_nugget": body.fix_nugget, "fix_sills": body.fix_sills, "fix_ranges": body.fix_ranges,
                              "weighting": body.weighting, "min_pairs": body.min_pairs}
        return result
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc


def _out(v: VariogramModel, versions: int | None = None) -> dict:
    d = {"id": str(v.id), "project_id": str(v.project_id), "name": v.name, "version": v.version,
         "dataset_id": str(v.dataset_id) if v.dataset_id else None, "source": v.source, "model": v.model,
         "experimental": v.experimental, "fit": v.fit, "notes": v.notes, "created_by": v.created_by,
         "software_version": v.software_version, "created_at": v.created_at.isoformat()}
    if versions is not None:
        d["versions"] = versions
    return d


@router.get("/api/projects/{project_id}/variograms")
def list_models(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Latest version of every named model, with the number of versions."""
    rows = db.scalars(select(VariogramModel).where(VariogramModel.project_id == project.id)
                      .order_by(VariogramModel.name, VariogramModel.version.desc())).all()
    out, seen = [], {}
    for r in rows:
        seen[r.name] = seen.get(r.name, 0) + 1
    done = set()
    for r in rows:
        if r.name not in done:
            out.append(_out(r, seen[r.name]))
            done.add(r.name)
    return out


@router.post("/api/projects/{project_id}/variograms", status_code=201)
def save_model(body: SaveIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Save a model; an existing name gets a new version (earlier versions are kept unchanged)."""
    ds = db.get(Dataset, parse_uuid(body.dataset_id, "dataset id"))
    if ds is None or ds.project_id != project.id:
        raise HTTPException(422, "The dataset does not belong to this project")
    try:
        m = body.model.build()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    last = db.scalar(select(func.max(VariogramModel.version)).where(VariogramModel.project_id == project.id,
                                                                    VariogramModel.name == body.name)) or 0
    v = VariogramModel(id=uuid.uuid4(), project_id=project.id, name=body.name.strip(), version=last + 1, dataset_id=ds.id,
                       source={**body.source.model_dump(), "dataset_name": ds.name}, model=m.to_dict(),
                       experimental=body.experimental, fit=body.fit, notes=body.notes, created_by=current_actor(),
                       software_version=software_version(), created_at=utcnow())
    db.add(v)
    db.commit()
    return _out(v)


def get_variogram(variogram_id: str, request: Request, db: Session = Depends(get_db)) -> VariogramModel:
    v = db.get(VariogramModel, parse_uuid(variogram_id, "variogram id"))
    if v is None:
        raise HTTPException(404, "Variogram model not found")
    authorize_project(request, db, v.project_id)
    return v


@router.get("/api/variograms/{variogram_id}")
def get_model(v: VariogramModel = Depends(get_variogram)):
    return _out(v)


@router.get("/api/variograms/{variogram_id}/versions")
def versions(v: VariogramModel = Depends(get_variogram), db: Session = Depends(get_db)):
    rows = db.scalars(select(VariogramModel).where(VariogramModel.project_id == v.project_id, VariogramModel.name == v.name)
                      .order_by(VariogramModel.version.desc())).all()
    return [_out(r) for r in rows]


@router.delete("/api/variograms/{variogram_id}", status_code=204)
def delete_model(v: VariogramModel = Depends(get_variogram), db: Session = Depends(get_db)):
    """Delete one version (the others are kept)."""
    db.delete(v)
    db.commit()
