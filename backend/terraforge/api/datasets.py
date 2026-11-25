"""Datasets: upload/inspect/import, metadata, statistics, export, lineage."""

from __future__ import annotations

import shutil
import uuid

import numpy as np
import rasterio
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..auth import principal_of, project_role
from ..config import get_settings
from ..db import get_db
from ..models import Dataset, Project
from ..schemas import DatasetUpdate, ImportRequest, dataset_out
from ..services import export as export_svc
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF, import_from_upload
from ..services.inspect import InspectionError, inspect_path, inspect_upload, new_upload_dir, upload_dir
from ..services.provenance import lineage
from ..services.storage import StorageError, abs_from_data, resolve_inside, safe_filename
from .deps import get_dataset, get_project

router = APIRouter(tags=["datasets"])


def _reader(request: Request, db: Session):
    principal = principal_of(request)
    cache: dict = {}

    def can_see(pid) -> bool:
        if pid not in cache:
            cache[pid] = project_role(db, principal, pid) is not None
        return cache[pid]

    return can_see


@router.post("/api/uploads", status_code=201)
async def upload(files: list[UploadFile] = File(...)):
    settings = get_settings()
    uid, d = new_upload_dir()
    total = 0
    try:
        for f in files:
            name = safe_filename(f.filename or "upload.bin")
            dest = resolve_inside(d / "files", name)
            with open(dest, "wb") as out:
                while chunk := await f.read(1 << 20):
                    total += len(chunk)
                    if total > settings.max_upload_bytes:
                        raise HTTPException(413, "Upload exceeds the configured size limit")
                    out.write(chunk)
        return inspect_upload(uid)
    except (StorageError, InspectionError) as exc:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(422, str(exc)) from exc
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise


@router.get("/api/uploads/{upload_id}/inspect")
def inspect_file(upload_id: str, path: str, layer: str | None = None):
    try:
        d = upload_dir(upload_id)
        p = resolve_inside(d, path)
        if not p.is_file():
            raise HTTPException(404, "File not found")
        r = inspect_path(p, layer)
        r["path"] = path
        return r
    except (StorageError, InspectionError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/projects/{project_id}/datasets/import", status_code=201)
def import_dataset(
    upload_id: str, body: ImportRequest, project: Project = Depends(get_project), db: Session = Depends(get_db)
):
    try:
        ds = import_from_upload(db, project, upload_id, body)
    except (ImportErrorTF, StorageError, CRSError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return dataset_out(ds)


@router.get("/api/projects/{project_id}/datasets")
def list_datasets(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    rows = db.scalars(select(Dataset).where(Dataset.project_id == project.id).order_by(Dataset.created_at)).all()
    return [dataset_out(d) for d in rows]


@router.get("/api/datasets/{dataset_id}")
def get_one(ds: Dataset = Depends(get_dataset)):
    return dataset_out(ds)


@router.patch("/api/datasets/{dataset_id}")
def update_dataset(body: DatasetUpdate, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    if body.name is not None:
        ds.name = body.name
    if body.data_status is not None:
        ds.data_status = body.data_status
    db.commit()
    db.refresh(ds)
    return dataset_out(ds)


@router.delete("/api/datasets/{dataset_id}", status_code=204)
def delete_dataset(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    did = ds.id
    db.delete(ds)
    db.commit()
    shutil.rmtree(resolve_inside(get_settings().datasets_dir, str(did)), ignore_errors=True)


@router.get("/api/datasets/{dataset_id}/lineage")
def get_lineage(request: Request, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    return lineage(db, ds.id, can_see=_reader(request, db))


@router.get("/api/datasets/{dataset_id}/stats")
def stats(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    if ds.kind == "raster":
        return {"kind": "raster", "bands": (ds.metadata_ or {}).get("stats", [])}
    fields = (ds.metadata_ or {}).get("fields", [])
    out = []
    for f in fields:
        if f["type"] in ("integer", "real"):
            r = db.execute(
                text(
                    "SELECT count(*) FILTER (WHERE jsonb_typeof(properties->:f)='number'), "
                    "min((properties->>:f)::float8) FILTER (WHERE jsonb_typeof(properties->:f)='number'), "
                    "max((properties->>:f)::float8) FILTER (WHERE jsonb_typeof(properties->:f)='number'), "
                    "avg((properties->>:f)::float8) FILTER (WHERE jsonb_typeof(properties->:f)='number'), "
                    "stddev_samp((properties->>:f)::float8) FILTER (WHERE jsonb_typeof(properties->:f)='number'), "
                    "count(*) FILTER (WHERE properties->:f IS NULL OR jsonb_typeof(properties->:f)='null') "
                    "FROM features WHERE dataset_id=:d"
                ),
                {"f": f["name"], "d": str(ds.id)},
            ).one()
            out.append({"field": f["name"], "type": f["type"], "count": r[0], "min": r[1], "max": r[2],
                        "mean": r[3], "std": r[4], "null_count": r[5]})
        else:
            r = db.execute(
                text(
                    "SELECT count(DISTINCT properties->>:f), "
                    "count(*) FILTER (WHERE properties->:f IS NULL OR jsonb_typeof(properties->:f)='null') "
                    "FROM features WHERE dataset_id=:d"
                ),
                {"f": f["name"], "d": str(ds.id)},
            ).one()
            out.append({"field": f["name"], "type": f["type"], "distinct": r[0], "null_count": r[1]})
    geo = db.execute(
        text(
            "SELECT count(*), count(*) FILTER (WHERE geom_native IS NULL), "
            "count(*) FILTER (WHERE geom_native IS NOT NULL AND NOT ST_IsValid(geom_native)) "
            "FROM features WHERE dataset_id=:d"
        ),
        {"d": str(ds.id)},
    ).one()
    return {"kind": "vector", "feature_count": geo[0], "null_geometries": geo[1], "invalid_geometries": geo[2], "fields": out}


@router.get("/api/datasets/{dataset_id}/unique-values")
def unique_values(field: str, limit: int = 200, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    rows = db.execute(
        text(
            "SELECT properties->:f AS v, count(*) FROM features WHERE dataset_id=:d "
            "GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT :n"
        ),
        {"f": field, "d": str(ds.id), "n": min(limit, 5000)},
    ).all()
    return [{"value": r[0], "count": r[1]} for r in rows]


@router.get("/api/datasets/{dataset_id}/histogram")
def histogram(band: int = 1, bins: int = 64, ds: Dataset = Depends(get_dataset)):
    if ds.kind != "raster":
        raise HTTPException(400, "Histogram is available for rasters")
    bins = max(4, min(bins, 512))
    with rasterio.open(abs_from_data(ds.storage_path)) as src:
        if band < 1 or band > src.count:
            raise HTTPException(422, "Invalid band")
        scale = max(1.0, np.sqrt(src.width * src.height / 4_000_000))
        a = src.read(band, out_shape=(max(1, int(src.height / scale)), max(1, int(src.width / scale))), masked=True)
        v = a.compressed().astype("float64")
        v = v[np.isfinite(v)]
    if v.size == 0:
        return {"band": band, "counts": [], "edges": [], "approximate": scale > 1}
    counts, edges = np.histogram(v, bins=bins)
    return {"band": band, "counts": counts.tolist(), "edges": edges.tolist(), "approximate": scale > 1}


@router.get("/api/datasets/{dataset_id}/export")
def export(
    background: BackgroundTasks,
    format: str = "gpkg",
    crs: str | None = None,
    ds: Dataset = Depends(get_dataset),
    db: Session = Depends(get_db),
):
    if ds.kind == "raster":
        if format not in ("tif", "geotiff", "cog"):
            raise HTTPException(422, "Rasters export as GeoTIFF (COG)")
        p = abs_from_data(ds.storage_path)
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
        return FileResponse(p, media_type="image/tiff", filename=f"{safe}.tif")
    out_dir = export_svc.export_dir()
    try:
        path, mime = export_svc.export_vector(db, ds, format, crs, out_dir)
    except (ValueError, CRSError) as exc:
        shutil.rmtree(out_dir, ignore_errors=True)
        raise HTTPException(422, str(exc)) from exc
    background.add_task(shutil.rmtree, out_dir, True)
    return FileResponse(path, media_type=mime, filename=path.name)


@router.get("/api/datasets/{dataset_id}/source")
def download_source(ds: Dataset = Depends(get_dataset)):
    if not ds.source_path:
        raise HTTPException(404, "This dataset was derived by processing and has no original file; see lineage")
    p = abs_from_data(ds.source_path)
    if not p.exists():
        raise HTTPException(404, "Original file missing")
    return FileResponse(p, filename=p.name)


@router.get("/api/datasets/{dataset_id}/provenance.json")
def provenance_json(request: Request, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    from fastapi.responses import JSONResponse

    doc = {"dataset": dataset_out(ds), "lineage": lineage(db, ds.id, can_see=_reader(request, db))}
    doc["dataset"]["crs"].pop("wkt", None)
    return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="provenance_{ds.id}.json"'})


def _uuid(s: str) -> uuid.UUID:
    return uuid.UUID(s)
