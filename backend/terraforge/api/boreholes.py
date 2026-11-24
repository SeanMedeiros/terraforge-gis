"""Drillhole API."""

from __future__ import annotations

import io
import zipfile

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BoreholeCollar, BoreholeInterval, BoreholeSurvey, Dataset, Project
from ..schemas import dataset_out
from ..services.boreholes import BoreholeImportIn, hole_detail, import_boreholes
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF
from ..services.storage import StorageError
from .deps import get_dataset, get_project

router = APIRouter(tags=["boreholes"])


def _require(ds: Dataset) -> None:
    if ds.kind != "boreholes":
        raise HTTPException(400, "Not a borehole dataset")


@router.post("/api/projects/{project_id}/boreholes/import", status_code=201)
def import_(upload_id: str, body: BoreholeImportIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    try:
        ds = import_boreholes(db, project, upload_id, body)
    except (ImportErrorTF, StorageError, CRSError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    return dataset_out(ds)


@router.get("/api/datasets/{dataset_id}/boreholes/holes")
def holes(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    rows = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id).order_by(BoreholeCollar.hole_id)).all()
    issues = (ds.metadata_ or {}).get("validation", {}).get("issues", [])
    per: dict[str, dict] = {}
    for i in issues:
        h = i.get("hole_id")
        if h:
            per.setdefault(h, {"error": 0, "warning": 0, "info": 0})[i["level"]] += 1
    from geoalchemy2.shape import to_shape

    out = []
    for c in rows:
        p = to_shape(c.geom_wgs84) if c.geom_wgs84 is not None else None
        out.append({"hole_id": c.hole_id, "x": c.x, "y": c.y, "z": c.z, "total_depth": c.total_depth,
                    "lon": p.x if p else None, "lat": p.y if p else None,
                    "desurveyed": bool((c.desurvey or {}).get("trace")), "issues": per.get(c.hole_id, {"error": 0, "warning": 0, "info": 0})})
    return out


@router.get("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}")
def hole(hole_id: str, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    d = hole_detail(db, ds, hole_id)
    if d is None:
        raise HTTPException(404, "Hole not found")
    return d


@router.get("/api/datasets/{dataset_id}/boreholes/validation")
def validation(ds: Dataset = Depends(get_dataset)):
    _require(ds)
    return (ds.metadata_ or {}).get("validation", {})


@router.get("/api/projects/{project_id}/boreholes")
def list_sets(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    rows = db.scalars(select(Dataset).where(Dataset.project_id == project.id, Dataset.kind == "boreholes").order_by(Dataset.created_at)).all()
    return [dataset_out(d) for d in rows]


@router.get("/api/datasets/{dataset_id}/boreholes/export")
def export(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """ZIP of canonical tables (metres, dip positive down) and desurveyed coordinates."""
    _require(ds)
    collars = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id).order_by(BoreholeCollar.hole_id)).all()
    by_id = {c.id: c for c in collars}
    cdf = pd.DataFrame([{"hole_id": c.hole_id, "x": c.x, "y": c.y, "z": c.z, "total_depth_m": c.total_depth, "azimuth": c.azimuth,
                         "dip_pos_down": c.dip, **c.properties} for c in collars])
    sv = db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id.in_(list(by_id))).order_by(BoreholeSurvey.collar_id, BoreholeSurvey.depth)).all()
    sdf = pd.DataFrame([{"hole_id": by_id[s.collar_id].hole_id, "depth_m": s.depth, "azimuth": s.azimuth, "dip_pos_down": s.dip} for s in sv])
    tdf = pd.DataFrame([{"hole_id": c.hole_id, "md_m": m, "x": p[0], "y": p[1], "z": p[2]}
                        for c in collars for m, p in zip(((c.desurvey or {}).get("trace") or {}).get("md", []), ((c.desurvey or {}).get("trace") or {}).get("xyz", []))])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collar.csv", cdf.to_csv(index=False))
        zf.writestr("survey.csv", sdf.to_csv(index=False))
        zf.writestr("trace_desurveyed.csv", tdf.to_csv(index=False))
        for t in (ds.metadata_ or {}).get("tables", {}):
            iv = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id.in_(list(by_id)), BoreholeInterval.table_name == t)
                            .order_by(BoreholeInterval.collar_id, BoreholeInterval.depth_from)).all()
            zf.writestr(f"{t}.csv", pd.DataFrame([{"hole_id": by_id[r.collar_id].hole_id, "from_m": r.depth_from, "to_m": r.depth_to, **r.properties} for r in iv]).to_csv(index=False))
        conv = (ds.metadata_ or {}).get("conventions", {})
        zf.writestr("README.txt", "TerraForge GIS drillhole export\n"
                    f"Dataset: {ds.name}\nCRS: {ds.crs_name} ({'EPSG:' + str(ds.crs_epsg) if ds.crs_epsg else 'WKT in crs.wkt'})\n"
                    "Depths in metres. Dip = degrees below horizontal, positive downward.\n"
                    f"Source conventions: {conv}\nDesurvey: minimum curvature.\n")
        zf.writestr("crs.wkt", ds.crs_wkt or "")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in ds.name)
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{safe}_drillholes.zip"'})


__all__ = ["router", "dataset_out"]
