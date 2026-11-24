"""Geophysical survey API (registration, QC, lines and profiles). Processing operators live in the processing registry."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset
from ..schemas import dataset_out
from ..services import geophysics as gs
from .deps import get_dataset

router = APIRouter(tags=["geophysics"])


@router.get("/api/geophysics/methods")
def methods():
    return {"implemented": list(gs.IMPLEMENTED_METHODS), "planned": list(gs.PLANNED_METHODS)}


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
