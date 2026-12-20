"""Coregionalisation API: direct and cross experimental variograms of two drillhole variables, Goulard–Voltz fit of
a linear model of coregionalisation, and versioned saved models (kept with the variogram models, ``model.kind`` =
"lmc", ``source.secondary_field`` set)."""

from __future__ import annotations

import uuid
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..geology import coreg as CR
from ..geology import variography as V
from ..models import Dataset, Project, VariogramModel, utcnow
from ..principal import current_actor
from ..services.grade_stats import StatsError
from ..services.provenance import software_version
from ..services.variography import default_lag, load_pair
from .deps import get_dataset, get_project, parse_uuid
from .variography import DirectionIn, _out, _require_bh

router = APIRouter(tags=["variography"])


class CoDataSpec(BaseModel):
    table: str
    field: str = Field(..., description="Primary variable (the one estimated)")
    secondary_field: str
    domain_table: str | None = None
    domain_field: str | None = None
    domain_value: str | None = None
    bdl: Literal["half", "zero", "limit", "exclude"] = "half"
    negative_is_bdl: bool = True
    top_cut: float | None = Field(None, gt=0)
    secondary_top_cut: float | None = Field(None, gt=0)


class CoExperimentalIn(CoDataSpec):
    directions: list[DirectionIn] = Field(..., min_length=1, max_length=12)
    lag: float | None = Field(None, gt=0, le=1e5)
    n_lags: int = Field(15, ge=2, le=100)
    lag_tol: float = Field(0.5, gt=0, le=0.5)
    pairs: Literal["all", "between_holes", "within_holes"] = "all"


def pair(db, ds, spec: CoDataSpec):
    try:
        return load_pair(db, ds, table=spec.table, field=spec.field, secondary_field=spec.secondary_field,
                         domain_table=spec.domain_table or None, domain_field=spec.domain_field or None,
                         domain_value=spec.domain_value, bdl=spec.bdl, negative_is_bdl=spec.negative_is_bdl,
                         top_cut=spec.top_cut, secondary_top_cut=spec.secondary_top_cut)
    except StatsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/boreholes/coregionalisation/experimental")
def experimental(body: CoExperimentalIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Direct variograms of both variables (each from all its samples) and their cross variogram (from the
    intervals that have both values). Read-only."""
    _require_bh(ds)
    pd = pair(db, ds, body)
    if len(pd.iso1) < 3:
        raise HTTPException(422, "Fewer than 3 intervals have both variables: no cross variogram")
    lag = body.lag or float(f"{default_lag(pd.primary):.3g}")
    dirs = [V.Direction(d.azimuth, d.dip, d.angle_tol, d.bandwidth, d.label) for d in body.directions]
    p1, p2 = pd.primary, pd.secondary
    try:
        g11 = V.experimental(p1.xyz, p1.value, dirs, lag, body.n_lags, body.lag_tol, p1.hole, body.pairs)
        g22 = V.experimental(p2.xyz, p2.value, dirs, lag, body.n_lags, body.lag_tol, p2.hole, body.pairs)
        g12 = V.experimental(p1.xyz[pd.iso1], p1.value[pd.iso1], dirs, lag, body.n_lags, body.lag_tol, p1.hole[pd.iso1],
                             body.pairs, z2=p2.value[pd.iso2])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    a, b = p1.value[pd.iso1], p2.value[pd.iso2]
    data = {"primary": p1.summary, "secondary": p2.summary, "isotopic": int(len(pd.iso1)), "correlation": pd.correlation,
            "covariance": float(np.mean((a - a.mean()) * (b - b.mean())))}
    return {"variograms": {"0,0": g11, "1,1": g22, "0,1": g12}, "variables": [body.field, body.secondary_field],
            "lag": lag, "lag_default": body.lag is None, "n_lags": body.n_lags, "lag_tol": body.lag_tol, "pairs": body.pairs,
            "data": data, "software_version": software_version()}


class StructIn(BaseModel):
    type: Literal["spherical", "exponential", "gaussian"]
    ranges: list[float] = Field(..., min_length=3, max_length=3)


class CoFitIn(BaseModel):
    variables: list[str] = Field(..., min_length=2, max_length=2)
    experimental: dict[str, list[dict]] = Field(..., description='{"0,0": dirs, "1,1": dirs, "0,1": dirs}')
    structures: list[StructIn] = Field(..., min_length=1, max_length=3)
    azimuth: float = 0.0
    dip: float = Field(0.0, ge=-90, le=90)
    rake: float = Field(0.0, ge=-90, le=90)
    nugget: bool = True
    weights: Literal["pairs", "pairs_h2", "equal"] = "pairs"


def _exp(d: dict[str, list[dict]]) -> dict[tuple[int, int], list[dict]]:
    out = {}
    for k, v in d.items():
        try:
            i, j = (int(x) for x in k.split(","))
        except ValueError as exc:
            raise HTTPException(422, f"Bad key {k!r}: expected 'i,j'") from exc
        out[(min(i, j), max(i, j))] = v
    return out


@router.post("/api/projects/{project_id}/coregionalisation/fit")
def fit(body: CoFitIn, project: Project = Depends(get_project)):
    """Goulard–Voltz fit of the sill matrices (structure types, ranges and rotation fixed)."""
    if any(min(s.ranges) <= 0 for s in body.structures):
        raise HTTPException(422, "Ranges must be > 0")
    exp = _exp(body.experimental)
    try:
        lmc, stats = CR.fit_lmc(body.variables, [s.type for s in body.structures], [s.ranges for s in body.structures],
                                exp, body.azimuth, body.dip, body.rake, body.nugget, body.weights)
    except (CR.CoregError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"model": lmc.to_dict(), "stats": stats, "correlation": lmc.correlation(), "curves": CR.lmc_curves(lmc, exp)}


class CoSaveIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    dataset_id: str
    source: CoDataSpec
    model: dict
    experimental: dict
    fit: dict | None = None
    notes: str = Field("", max_length=10_000)


@router.post("/api/projects/{project_id}/coregionalisations", status_code=201)
def save(body: CoSaveIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Save a coregionalisation (a new version when the name exists). The model must be a valid LMC whose variables
    are the source's primary and secondary fields."""
    ds = db.get(Dataset, parse_uuid(body.dataset_id, "dataset id"))
    if ds is None or ds.project_id != project.id:
        raise HTTPException(422, "The dataset does not belong to this project")
    try:
        lmc = CR.LMC.from_dict(body.model)
    except (CR.CoregError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(422, f"Not a coregionalisation model: {exc}") from exc
    errs = lmc.validate()
    if errs:
        raise HTTPException(422, "; ".join(errs))
    if lmc.variables != [body.source.field, body.source.secondary_field]:
        raise HTTPException(422, "The model's variables must be the primary and the secondary field, in that order")
    last = db.scalar(select(func.max(VariogramModel.version)).where(VariogramModel.project_id == project.id,
                                                                    VariogramModel.name == body.name)) or 0
    v = VariogramModel(id=uuid.uuid4(), project_id=project.id, name=body.name.strip(), version=last + 1, dataset_id=ds.id,
                       source={**body.source.model_dump(), "kind": "coregionalisation", "dataset_name": ds.name},
                       model=lmc.to_dict(), experimental=body.experimental, fit=body.fit, notes=body.notes,
                       created_by=current_actor(), software_version=software_version(), created_at=utcnow())
    db.add(v)
    db.commit()
    return _out(v)
