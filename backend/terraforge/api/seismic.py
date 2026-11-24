"""Post-stack 2-D seismic API (SEG-Y import, rendering, spectrum)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..geophysics.seismic import SeismicError
from ..models import Dataset, Project
from ..schemas import dataset_out
from ..services import seismic as ss
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF
from ..services.storage import StorageError
from .deps import get_dataset, get_project

router = APIRouter(tags=["seismic"])


def _need(ds: Dataset):
    if ds.kind != "seismic":
        raise HTTPException(400, "Not a seismic dataset")


@router.post("/api/projects/{project_id}/seismic/import", status_code=201)
def import_(upload_id: str, body: ss.SeismicImportIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        return dataset_out(ss.import_segy(db, project, upload_id, body))
    except (ImportErrorTF, StorageError, CRSError, ValueError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


def _disp(low: float | None = None, high: float | None = None, agc_ms: float | None = None, clip_pct: float = 99.0, cmap: str = "gray",
          max_width: int = 1600, max_height: int = 1000) -> ss.DisplayIn:
    try:
        return ss.DisplayIn(low=low, high=high, agc_ms=agc_ms, clip_pct=clip_pct, cmap=cmap, max_width=max_width, max_height=max_height)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/seismic/image.png")
def image(p: ss.DisplayIn = Depends(_disp), ds: Dataset = Depends(get_dataset)):
    _need(ds)
    try:
        png, info = ss.render_png(ds, p)
    except SeismicError as exc:
        raise HTTPException(422, str(exc)) from exc
    return Response(png, media_type="image/png", headers={"X-Render-Info": str(info).replace("'", '"'), "Cache-Control": "no-store"})


@router.get("/api/datasets/{dataset_id}/seismic/axes")
def axes(ds: Dataset = Depends(get_dataset)):
    _need(ds)
    return ss.axes(ds)


@router.get("/api/datasets/{dataset_id}/seismic/spectrum")
def spectrum(p: ss.DisplayIn = Depends(_disp), ds: Dataset = Depends(get_dataset)):
    _need(ds)
    try:
        return ss.spectrum(ds, p)
    except SeismicError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/seismic/download.sgy")
def download(ds: Dataset = Depends(get_dataset)):
    _need(ds)
    from ..services.storage import abs_from_data

    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return FileResponse(abs_from_data(ds.storage_path), media_type="application/octet-stream", filename=f"{safe}.sgy")
