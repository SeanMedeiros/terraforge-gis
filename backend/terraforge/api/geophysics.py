"""Geophysical survey API (registration, QC, lines and profiles). Processing operators live in the processing registry."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..geophysics import igrf
from ..models import Dataset
from ..schemas import dataset_out
from ..services import geophysics as gs
from .deps import get_dataset

router = APIRouter(tags=["geophysics"])


@router.get("/api/geophysics/methods")
def methods():
    return {"implemented": list(gs.IMPLEMENTED_METHODS), "planned": list(gs.PLANNED_METHODS)}


class IgrfIn(BaseModel):
    latitude: float = Field(..., ge=-90, le=90, description="Geodetic latitude (WGS84), degrees")
    longitude: float = Field(..., ge=-180, le=360, description="Longitude, degrees east")
    height_m: float = Field(..., ge=-500, le=1_000_000, description="Height above the WGS84 ellipsoid (m)")
    date: str = Field(..., max_length=40, description="Decimal year (2024.62) or ISO date (2024-08-14)")


@router.post("/api/geomag/igrf")
def igrf_point(body: IgrfIn):
    """IGRF-14 main field and secular variation at one point (geodetic coordinates)."""
    try:
        t = igrf.parse_date(body.date)
        r = igrf.field(body.latitude, body.longitude, body.height_m / 1000.0, t)
        sv = igrf.secular_variation(body.latitude, body.longitude, body.height_m / 1000.0, t)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"model": igrf.MODEL_NAME, "date": t, "definitive": igrf.is_definitive(t), "warnings": r.warnings,
            "input": body.model_dump(), "field": r.as_dict(),
            "secular_variation": {k: float(v[0]) for k, v in sv.items()},
            "units": {"x": "nT", "y": "nT", "z": "nT", "f": "nT", "h": "nT", "d": "degrees (east +)",
                      "i": "degrees (down +)", "sv": "nT/yr; d and i in arc-minutes/yr"}}


@router.put("/api/datasets/{dataset_id}/geophysics")
def register(body: gs.GeophysicsIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    try:
        r = gs.register(db, ds, body)
    except gs.GeophysicsError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    db.refresh(ds)
    return dataset_out(ds) | {"warnings": r["warnings"]}


@router.get("/api/datasets/{dataset_id}/geophysics")
def get_meta(ds: Dataset = Depends(get_dataset)):
    g = (ds.metadata_ or {}).get("geophysics")
    if not g:
        raise HTTPException(404, "Not registered as a geophysical survey")
    return g


@router.delete("/api/datasets/{dataset_id}/geophysics")
def unregister(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    meta = dict(ds.metadata_ or {})
    meta.pop("geophysics", None)
    ds.metadata_ = meta
    db.commit()
    return dataset_out(ds)


def _wrap(fn):
    try:
        return fn()
    except gs.GeophysicsError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/geophysics/qc")
def qc(body: gs.QCIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return _wrap(lambda: gs.run_qc(db, ds, body))


@router.get("/api/datasets/{dataset_id}/geophysics/lines")
def lines(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return _wrap(lambda: gs.lines_summary(db, ds))


@router.get("/api/datasets/{dataset_id}/geophysics/profile")
def profile(line: str, channel: str | None = None, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return _wrap(lambda: gs.profile(db, ds, line, channel))


class VariogramIn(BaseModel):
    cell_size: float = Field(..., gt=0, description="Grid cell size (m): samples are averaged per grid square first, as for kriging")
    channel: str | None = None
    exclude_flagged: bool = True
    transform: str = Field("none", pattern="^(none|log10)$")
    lag: float | None = Field(None, gt=0)
    n_lags: int = Field(20, ge=5, le=60)
    variogram_type: str | None = Field(None, pattern="^(spherical|exponential|gaussian)$")
    fit_nugget: bool = True


@router.post("/api/datasets/{dataset_id}/geophysics/variogram")
def survey_variogram(body: VariogramIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Omnidirectional experimental variogram of a survey channel (block means per grid square) and fitted models, for
    choosing the kriging variogram. Nothing is stored."""
    import numpy as np

    from ..geophysics import krige2d as k2
    from ..geophysics import mincurv as mcv
    from ..geophysics import survey as sv
    from ..processing.base import OperationValidationError
    from ..processing.geophysics import default_lag, survey_samples

    notes: list[str] = []
    try:
        smp = survey_samples(db, ds, body.channel, body.exclude_flagged, body.transform, notes)
        spec = sv.grid_spec(smp["x"], smp["y"], body.cell_size)
        col, row, vm, m = mcv.block_mean(smp["x"], smp["y"], smp["v"], spec)
        bx, by = spec.x0 + (col + 0.5) * spec.dx, spec.y1 - (row + 0.5) * spec.dx
        lag = body.lag or default_lag(bx, by, body.cell_size, body.n_lags)
        r = k2.fit_survey_variogram(bx, by, vm, lag, body.n_lags,
                                    (body.variogram_type,) if body.variogram_type else k2.TYPES, fit_nugget=body.fit_nugget)
    except (OperationValidationError, sv.SurveyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    hmax = lag * (body.n_lags + 0.5)
    hh = np.linspace(0.0, hmax, 81)
    curves = []
    for f in r["fits"]:
        if "error" in f:
            continue
        model = k2.model_2d(f["nugget"], [(f["type"], f["sill"], f["range"], f["range"])])
        g = model.gamma_along(0.0, 0.0, hh)
        curves.append({"type": f["type"], "h": hh.tolist(), "gamma": g.tolist()})
    return {"channel": smp["channel"], "transform": body.transform, "samples": int(len(smp["v"])), "block_means": int(m),
            "excluded_flagged": smp["n_flagged"], "notes": notes, "curves": curves,
            **{k: r[k] for k in ("experimental", "lag", "n_lags", "data_variance", "subset", "fits", "chosen")}}
