"""Drillhole API."""

from __future__ import annotations

import io
import zipfile

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import BoreholeCollar, BoreholeInterval, BoreholeLog, BoreholeSurvey, Dataset, Project
from ..schemas import dataset_out
from ..services.boreholes import BoreholeImportIn, hole_detail, import_boreholes
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF
from ..services.storage import StorageError
from ..services import bhbulk, bhedit
from ..services import welllogs as wl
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


@router.patch("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}")
def edit_hole(hole_id: str, body: bhedit.HoleEditIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Correct a hole (canonical units: m, dip positive down). Re-desurveys, revalidates and updates the map layers."""
    _require(ds)
    try:
        return bhedit.edit_hole(db, ds.project, ds, hole_id, body)
    except KeyError as exc:
        db.rollback()
        raise HTTPException(404, "Hole not found") from exc
    except bhedit.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except bhedit.EditError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/boreholes/holes", status_code=201)
def create_hole(body: bhedit.HoleCreateIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    try:
        return bhedit.create_hole(db, ds.project, ds, body)
    except bhedit.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except bhedit.EditError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.delete("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}")
def delete_hole(hole_id: str, reason: str = Query(..., min_length=3, max_length=2000), base_revision: int = Query(..., ge=0),
                ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    try:
        return bhedit.delete_hole(db, ds.project, ds, hole_id, reason, base_revision)
    except KeyError as exc:
        db.rollback()
        raise HTTPException(404, "Hole not found") from exc
    except bhedit.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/boreholes/bulk-edit/preview")
def bulk_preview(body: bhbulk.BulkIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """What a bulk edit would change (nothing is written): counts, per-hole rows and revisions, examples."""
    _require(ds)
    try:
        return bhbulk.preview(db, ds, body)
    except bhedit.EditError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/boreholes/bulk-edit")
def bulk_apply(body: bhbulk.BulkIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Apply a bulk edit previewed before (``base_revisions`` from the preview; 409 if any hole changed since)."""
    _require(ds)
    try:
        return bhbulk.apply(db, ds.project, ds, body)
    except bhedit.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except bhedit.EditError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}/revisions/{revision}")
def hole_revision(hole_id: str, revision: int, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """The state of a hole at a revision (0 = as imported), rebuilt from the edit history; ``state`` null = no hole."""
    _require(ds)
    try:
        state, cur, lost = bhbulk.state_at(db, ds, hole_id, revision)
    except bhedit.EditError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"hole_id": hole_id, "revision": revision, "current_revision": cur, "state": state, "logs_not_restorable": lost}


class RevertIn(BaseModel):
    revision: int = Field(..., ge=0)
    reason: str = Field(..., min_length=3, max_length=2000)
    base_revision: int = Field(..., ge=0)


@router.post("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}/revert")
def revert_hole(hole_id: str, body: RevertIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Bring a hole back to an earlier revision, recorded as a new edit (the history is kept)."""
    _require(ds)
    try:
        return bhbulk.revert(db, ds.project, ds, hole_id, body.revision, body.reason, body.base_revision)
    except bhedit.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except bhedit.EditError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/boreholes/edits")
def edit_history(hole_id: str | None = None, limit: int = 200, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    return bhedit.history(db, ds, hole_id, limit)


@router.get("/api/datasets/{dataset_id}/boreholes/logs/inspect")
def logs_inspect(upload_id: str, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Read the LAS files of an upload: header, curves, units, depth-reference hints and suggested holes."""
    _require(ds)
    try:
        return wl.inspect_upload(db, ds, upload_id)
    except (ImportErrorTF, StorageError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/datasets/{dataset_id}/boreholes/logs/import", status_code=201)
def logs_import(upload_id: str, body: wl.LasImportIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    try:
        return wl.import_logs(db, ds.project, ds, upload_id, body)
    except (ImportErrorTF, StorageError) as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/datasets/{dataset_id}/boreholes/logs")
def logs_catalog(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    return {"log_sets": (ds.metadata_ or {}).get("logs", {}), "curves": wl.curve_catalog(db, ds)}


@router.delete("/api/datasets/{dataset_id}/boreholes/logs/{log_set}", status_code=204)
def logs_delete(log_set: str, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require(ds)
    try:
        wl.delete_log_set(db, ds.project, ds, log_set)
    except KeyError as exc:
        raise HTTPException(404, "Log set not found") from exc
    return Response(status_code=204)


@router.get("/api/datasets/{dataset_id}/boreholes/holes/{hole_id}/logs")
def hole_logs(hole_id: str, mnemonics: str | None = None, step: float | None = Query(None, gt=0, le=50),
              ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Curves of one hole (MD from collar in metres). ``step`` block-averages them onto a regular grid."""
    _require(ds)
    out = wl.hole_curves(db, ds, hole_id, [m for m in (mnemonics or "").split(",") if m] or None, step)
    if out is None:
        raise HTTPException(404, "Hole not found")
    return out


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
        _export_logs(zf, db, ds, by_id)
        hist = bhedit.history(db, ds, None, 2000)
        if hist:
            import json as _json

            zf.writestr("edits.json", _json.dumps(hist, indent=1, default=str))
        conv = (ds.metadata_ or {}).get("conventions", {})
        zf.writestr("README.txt", "TerraForge GIS drillhole export\n"
                    f"Dataset: {ds.name}\nCRS: {ds.crs_name} ({'EPSG:' + str(ds.crs_epsg) if ds.crs_epsg else 'WKT in crs.wkt'})\n"
                    "Depths in metres. Dip = degrees below horizontal, positive downward.\n"
                    "edits.json: history of corrections made after import (before/after, reason, account); "
                    "the original files are in the dataset's source folder, unchanged.\n"
                    "logs/<set>/<hole>.csv and .las: downhole curves, depth = measured depth from the collar in metres "
                    "(depth unit and offset already applied); logs/<set>/original/: the LAS files as imported.\n"
                    f"Source conventions: {conv}\nDesurvey: minimum curvature.\n")
        zf.writestr("crs.wkt", ds.crs_wkt or "")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in ds.name)
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{safe}_drillholes.zip"'})


def _export_logs(zf: zipfile.ZipFile, db: Session, ds: Dataset, by_id: dict) -> None:
    import lasio
    import numpy as np

    from ..services.importers import _dataset_dir
    from ..services.storage import resolve_inside

    rows = db.scalars(select(BoreholeLog).where(BoreholeLog.dataset_id == ds.id).order_by(BoreholeLog.log_set, BoreholeLog.collar_id, BoreholeLog.mnemonic)).all()
    groups: dict[tuple[str, int], list[BoreholeLog]] = {}
    for r in rows:
        groups.setdefault((r.log_set, r.collar_id), []).append(r)
    for (log_set, cid), curves in groups.items():
        hole = by_id[cid].hole_id
        md = np.asarray(curves[0].depth, float)
        same = all(len(c.depth) == md.size and np.allclose(c.depth, md) for c in curves)
        if not same:  # curves of different files in one set: write one CSV per curve
            for c in curves:
                zf.writestr(f"logs/{log_set}/{hole}_{c.mnemonic}.csv", pd.DataFrame({"md_m": c.depth, c.mnemonic: c.value}).to_csv(index=False))
            continue
        df = pd.DataFrame({"md_m": md, **{c.mnemonic: c.value for c in curves}})
        zf.writestr(f"logs/{log_set}/{hole}.csv", df.to_csv(index=False))
        las = lasio.LASFile()
        las.well["WELL"].value = hole
        las.well["NULL"].value = -999.25
        las.other = (f"Exported by TerraForge GIS from log set {log_set}. DEPT = measured depth from the collar (m); "
                     f"source file {curves[0].source_file}, depth offset {curves[0].properties.get('depth_offset_m')} m applied.")
        las.append_curve("DEPT", md, unit="M", descr="Measured depth from collar")
        for c in curves:
            las.append_curve(c.mnemonic, np.nan_to_num(np.asarray(c.value, float), nan=-999.25), unit=c.unit, descr=c.description)
        buf = io.StringIO()
        las.write(buf, version=2.0, wrap=False)
        zf.writestr(f"logs/{log_set}/{hole}.las", buf.getvalue())
    base = resolve_inside(_dataset_dir(ds.id), "logs")
    if base.exists():
        for p in base.rglob("*.las"):
            zf.write(p, f"logs/{p.parent.name}/original/{p.name}")


__all__ = ["router", "dataset_out"]


@router.get("/api/datasets/{dataset_id}/boreholes/stats")
def grade_stats(table: str, field: str, domain_table: str | None = None, domain_field: str | None = None,
                weighting: str = Query("length", pattern="^(length|count)$"), bdl: str = Query("half", pattern="^(half|dl|zero|missing)$"),
                negative_is_bdl: bool = True, lag: float | None = Query(None, gt=0, le=1000), n_lags: int = Query(20, ge=2, le=100),
                bins: int = Query(30, ge=5, le=200), log_histogram: bool = True,
                decluster: bool = False, decluster_cell: float | None = Query(None, gt=0, le=1e6),
                decluster_criterion: str = Query("min", pattern="^(min|max)$"),
                decluster_ay: float = Query(1.0, gt=0, le=100), decluster_az: float = Query(1.0, gt=0, le=100),
                ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Exploratory statistics of one interval field, by domain: weighted moments and quantiles, histogram,
    log-probability plot, Parrish decile analysis with a top-cut proposal, downhole experimental variogram."""
    from ..services.grade_stats import StatsError, grade_statistics

    _require(ds)
    try:
        return grade_statistics(db, ds, table=table, field=field, domain_table=domain_table or None,
                                domain_field=domain_field or None, weighting=weighting, bdl=bdl, negative_is_bdl=negative_is_bdl,
                                lag=lag, n_lags=n_lags, bins=bins, log_histogram=log_histogram, decluster=decluster,
                                decluster_cell=decluster_cell, decluster_criterion=decluster_criterion,
                                decluster_ay=decluster_ay, decluster_az=decluster_az)
    except (StatsError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
