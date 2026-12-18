"""3-D geological model API: defaults, constraint preview, viewer scene, lithology block, downloads."""

from __future__ import annotations

import json
import math
import uuid

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from pyproj import CRS
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..geology import model3d as m3
from ..geology.drillholes import DesurveyError, desurvey
from ..models import BoreholeCollar, BoreholeInterval, BoreholeSurvey, Dataset, Project
from ..services import geomodel as gm
from ..services.crs_service import transformer
from ..services.storage import abs_from_data
from .deps import get_dataset, get_project

router = APIRouter(tags=["geomodel"])


def _dem(db: Session, project: Project, dem_id: str) -> Dataset:
    try:
        dem = db.get(Dataset, uuid.UUID(dem_id))
    except ValueError as exc:
        raise HTTPException(422, "Invalid DEM id") from exc
    if dem is None or dem.project_id != project.id or dem.kind != "raster":
        raise HTTPException(404, "DEM not found in the project")
    return dem


@router.get("/api/projects/{project_id}/geomodels/defaults")
def defaults(dem_id: str, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    dem = _dem(db, project, dem_id)
    try:
        gm._model_crs(dem)
    except m3.ModelError as exc:
        raise HTTPException(422, str(exc)) from exc
    b = dem.bounds_native
    st = ((dem.metadata_ or {}).get("stats") or [{}])[0]
    zmax = math.ceil((st.get("max") or 0) / 10) * 10 + 10
    zmin = math.floor((st.get("min") or 0) / 10) * 10 - 1000
    return {"extent": [b[0], b[2], b[1], b[3], zmin, zmax], "resolution": [50, 50, 40], "crs": dem.crs_name}


@router.post("/api/projects/{project_id}/geomodels/preview")
def preview(dem_id: str, spec: gm.GeoModelSpec, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Collect the constraints exactly as the job will, and run the engine's pre-checks (no interpolation)."""
    dem = _dem(db, project, dem_id)
    try:
        c, topo = gm.collect(db, project, dem, spec)
    except m3.ModelError as exc:
        return {"ok": False, "error": str(exc), "warnings": [], "constraints": None}
    try:
        w = m3.check_input(c.as_input(spec, topo))
        err = None
    except m3.ModelError as exc:
        w, err = [], str(exc)
    t = c.table()
    return {"ok": err is None, "error": err, "warnings": c.warnings + w, "constraints": c.summary(spec),
            "points": t["points"][:5000], "orientations": t["orientations"][:2000]}


def _need(ds: Dataset):
    if ds.kind != "geomodel":
        raise HTTPException(400, "Not a geological model")
    return ds.metadata_["geomodel"]


def _dir(ds: Dataset):
    return abs_from_data(ds.storage_path).parent


@router.get("/api/datasets/{dataset_id}/geomodel/scene")
def scene(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    g = _need(ds)
    d = _dir(ds)
    npz = np.load(d / "model.npz")
    x, y, z, topo = npz["x"], npz["y"], npz["z"], npz["topo"]
    inputs = json.loads((d / "inputs.json").read_text())
    out = {"name": ds.name, "extent": g["extent"], "resolution": g["resolution"], "cell_size": g["cell_size"], "units": g["unit_ids"],
           "colors": g["colors"], "axes": {"x": x.round(3).tolist(), "y": y.round(3).tolist(), "z": z.round(3).tolist()},
           "surfaces": json.loads((d / "surfaces.json").read_text()), "points": inputs["points"], "orientations": inputs["orientations"],
           "topography": None, "boreholes": [], "crs": ds.crs_name,
           "crs_code": f"EPSG:{ds.crs_epsg}" if ds.crs_epsg else ds.crs_wkt}  # usable as a CRS parameter
    if topo.size:
        out["topography"] = {"x": x.round(3).tolist(), "y": y.round(3).tolist(), "z": [[None if not np.isfinite(v) else round(float(v), 2) for v in row] for row in topo]}
    # drillholes used as sources: desurveyed traces with mapped intervals
    crs = CRS.from_wkt(ds.crs_wkt)
    x0, x1, y0, y1 = g["extent"][:4]
    for src in g["spec"]["sources"]:
        if src.get("type") != "drillholes":
            continue
        bds = db.get(Dataset, uuid.UUID(src["dataset_id"]))
        if bds is None:
            continue
        tr = None if CRS.from_wkt(bds.crs_wkt) == crs else transformer(CRS.from_wkt(bds.crs_wkt), crs)
        for col in db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == bds.id)).all():
            sv = db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id == col.id).order_by(BoreholeSurvey.depth)).all()
            try:
                dv = desurvey((col.x, col.y, col.z), [(s.depth, s.azimuth, s.dip) for s in sv], col.total_depth,
                              default_orientation=(col.azimuth, col.dip) if col.azimuth is not None and col.dip is not None else None)
            except DesurveyError:
                continue
            md, xyz = dv.trace(5.0)
            if tr is not None:
                X, Y = tr.transform(xyz[:, 0], xyz[:, 1])
                xyz = np.column_stack([X, Y, xyz[:, 2]])
            if not ((xyz[:, 0] >= x0) & (xyz[:, 0] <= x1) & (xyz[:, 1] >= y0) & (xyz[:, 1] <= y1)).any():
                continue
            ivs = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id == col.id, BoreholeInterval.table_name == src["table"])
                             .order_by(BoreholeInterval.depth_from)).all()
            segs = []
            for iv in ivs:
                unit = src["mapping"].get(str(iv.properties.get(src["field"])))
                p = dv.positions_at(np.array([iv.depth_from, min(iv.depth_to, col.total_depth)]))
                if tr is not None:
                    X, Y = tr.transform(p[:, 0], p[:, 1])
                    p = np.column_stack([X, Y, p[:, 2]])
                segs.append({"unit": unit, "value": iv.properties.get(src["field"]), "from": iv.depth_from, "to": iv.depth_to,
                             "xyz": np.round(p, 2).tolist()})
            out["boreholes"].append({"hole_id": col.hole_id, "trace": np.round(xyz, 2).tolist(), "intervals": segs})
    return out


@router.get("/api/datasets/{dataset_id}/geomodel/block.bin")
def block(ds: Dataset = Depends(get_dataset)):
    """Lithology ids as unsigned bytes, index i + nx·(j + ny·k) (x fastest); 0 = air."""
    _need(ds)
    lith = np.load(_dir(ds) / "model.npz")["lith"]
    return Response(np.ascontiguousarray(lith.transpose(2, 1, 0)).astype(np.uint8).tobytes(), media_type="application/octet-stream")


@router.get("/api/datasets/{dataset_id}/geomodel/download/{name}")
def download(name: str, ds: Dataset = Depends(get_dataset)):
    _need(ds)
    files = {"model.vti": "application/xml", "surfaces.obj": "text/plain", "inputs.json": "application/json"}
    if name not in files:
        raise HTTPException(404, "Unknown file")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return FileResponse(_dir(ds) / name, media_type=files[name], filename=f"{safe}_{name}")


@router.get("/api/datasets/{dataset_id}/geomodel/sources")
def model_sources(ds: Dataset = Depends(get_dataset)):
    """Source classes of the model's constraints (for per-source uncertainties) with their counts."""
    from ..processing.geomodel import source_classes

    _need(ds)
    try:
        _mi, ps, os_ = gm.stored_input(ds)
    except (m3.ModelError, OSError, KeyError) as exc:
        raise HTTPException(422, f"Stored constraints cannot be read: {exc}") from exc
    return source_classes(ps, os_)


def _need_unc(ds: Dataset) -> dict:
    if ds.kind != "geomodel_uncertainty":
        raise HTTPException(400, "Not a model-uncertainty dataset")
    return ds.metadata_["uncertainty"]


@router.get("/api/datasets/{dataset_id}/geomodel/uncertainty.bin")
def uncertainty_block(field: str = "entropy", ds: Dataset = Depends(get_dataset)):
    """One uncertainty field as unsigned bytes, index i + nx·(j + ny·k) (x fastest); 0 = air.

    entropy: 1 + 254·H/log2(K); p:<unit id>: 1 + 254·P(unit); most_probable / reference: unit ids."""
    u = _need_unc(ds)
    z = np.load(_dir(ds) / "uncertainty.npz")
    ref = z["reference"]
    air = ref == 0
    if field == "entropy":
        hmax = u["stats"]["max_entropy_bits"] or 1.0
        v = 1 + np.rint(254 * np.clip(np.nan_to_num(z["entropy"], nan=0.0) / hmax, 0, 1))
    elif field in ("most_probable", "reference"):
        v = z[field].astype(float)
    elif field.startswith("p:"):
        try:
            k = int(field[2:])
        except ValueError as exc:
            raise HTTPException(422, "field p:<unit id>") from exc
        if not 1 <= k <= z["counts"].shape[0]:
            raise HTTPException(404, "Unknown unit id")
        v = 1 + np.rint(254 * z["counts"][k - 1] / float(z["n"]))
    else:
        raise HTTPException(422, "field must be entropy, most_probable, reference or p:<unit id>")
    v = np.where(air, 0, v).astype(np.uint8)
    return Response(np.ascontiguousarray(v.transpose(2, 1, 0)).tobytes(), media_type="application/octet-stream")


@router.get("/api/datasets/{dataset_id}/geomodel/uncertainty/download/{name}")
def uncertainty_download(name: str, ds: Dataset = Depends(get_dataset)):
    _need_unc(ds)
    files = {"uncertainty.vti": "application/xml", "uncertainty.npz": "application/octet-stream"}
    if name not in files:
        raise HTTPException(404, "Unknown file")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name)
    return FileResponse(_dir(ds) / name, media_type=files[name], filename=f"{safe}_{name}")


@router.get("/api/datasets/{dataset_id}/boreholes/values")
def interval_values(table: str, field: str, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    """Distinct values (with counts) of an interval-table field, for mapping logged codes to model units."""
    if ds.kind != "boreholes":
        raise HTTPException(400, "Not a drillhole dataset")
    from sqlalchemy import text

    rows = db.execute(text(
        "SELECT i.properties ->> :f AS v, count(*) FROM bh_intervals i JOIN bh_collars c ON c.id = i.collar_id "
        "WHERE c.dataset_id = :d AND i.table_name = :t GROUP BY v ORDER BY count(*) DESC LIMIT 500"),
        {"f": field, "d": str(ds.id), "t": table}).all()
    return [{"value": r[0], "count": int(r[1])} for r in rows if r[0] is not None]
