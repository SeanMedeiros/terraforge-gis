"""Seismic horizons API: interpreted two-way-time horizons on 2-D seismic lines."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..auth import authorize_project
from ..db import get_db
from ..models import Dataset, SeismicHorizon
from ..principal import current_actor
from ..services import horizons as hs
from .deps import get_dataset, parse_uuid

router = APIRouter(tags=["seismic"])


def _seismic(ds: Dataset) -> Dataset:
    if ds.kind != "seismic":
        raise HTTPException(400, "Not a seismic dataset")
    return ds


def get_horizon(horizon_id: str, request: Request, db: Session = Depends(get_db)) -> SeismicHorizon:
    h = db.get(SeismicHorizon, parse_uuid(horizon_id, "horizon id"))
    if h is None:
        raise HTTPException(404, "Horizon not found")
    authorize_project(request, db, h.project_id)
    return h


def _run(fn, *a):
    try:
        return fn(*a)
    except hs.HorizonConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/seismic/horizons")
def list_(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return [hs.horizon_out(h) for h in hs.list_horizons(db, _seismic(ds))]


@router.post("/api/datasets/{dataset_id}/seismic/horizons", status_code=201)
def create(body: hs.HorizonIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return hs.horizon_out(_run(hs.create, db, _seismic(ds), body, current_actor()))


@router.get("/api/seismic/horizons/{horizon_id}")
def get_one(h: SeismicHorizon = Depends(get_horizon)):
    return hs.horizon_out(h)


@router.patch("/api/seismic/horizons/{horizon_id}")
def patch(body: hs.HorizonPatch, h: SeismicHorizon = Depends(get_horizon), db: Session = Depends(get_db)):
    return hs.horizon_out(_run(hs.patch, db, h, body))


@router.delete("/api/seismic/horizons/{horizon_id}", status_code=204)
def delete(h: SeismicHorizon = Depends(get_horizon), db: Session = Depends(get_db)):
    db.delete(h)
    db.commit()
    return Response(status_code=204)


@router.post("/api/seismic/horizons/{horizon_id}/track")
def track(body: hs.TrackIn, h: SeismicHorizon = Depends(get_horizon), db: Session = Depends(get_db)):
    """Track from the horizon's seeds and manual picks plus new seeds; existing seeds/manual picks are never moved."""
    ds = db.get(Dataset, h.dataset_id)
    h2, notes = _run(hs.track, db, ds, h, body)
    return hs.horizon_out(h2) | {"notes": notes}


@router.post("/api/seismic/horizons/{horizon_id}/edit")
def edit(body: hs.EditIn, h: SeismicHorizon = Depends(get_horizon), db: Session = Depends(get_db)):
    """Manual picks (snapped to the horizon's event unless ``snap`` is false), erase a trace range, clear auto picks."""
    ds = db.get(Dataset, h.dataset_id)
    h2, notes = _run(hs.edit, db, ds, h, body)
    return hs.horizon_out(h2) | {"notes": notes}


@router.get("/api/seismic/horizons/{horizon_id}/picks.csv")
def picks_csv(h: SeismicHorizon = Depends(get_horizon), db: Session = Depends(get_db)):
    ds = db.get(Dataset, h.dataset_id)
    df = hs.as_table(ds, h)
    head = f"# horizon: {h.name} (version {h.version}, event {h.event}) on {ds.name}; INTERPRETED two-way time (ms); CRS {ds.crs_name}\n"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in h.name)
    return Response(head + df.to_csv(index=False), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{safe}_picks.csv"'})
