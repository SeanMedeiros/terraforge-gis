"""Drillhole import: collar, survey and interval tables (delimited text) -> borehole dataset.

* Original files are preserved and checksummed (as for every dataset).
* Units and conventions are explicit inputs and are recorded:
  depth units (m / ft -> stored in metres), elevation units, dip convention.
* Desurveying uses minimum curvature (``geology.drillholes``); every assumption
  (vertical holes, extrapolation) is reported per hole.
* Derived vector datasets (collars, traces, interval segments) are produced by a recorded
  ``borehole.desurvey`` run so that the map, attribute table, styling and export work on them.
"""

from __future__ import annotations

import math
import shutil
import uuid
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from shapely.geometry import LineString, Point
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from ..geology.drillholes import DesurveyError, check_intervals, convert_dip, desurvey
from ..models import BoreholeCollar, BoreholeEdit, BoreholeInterval, BoreholeLog, BoreholeSurvey, Dataset, Project
from .crs_service import parse_crs
from .geometry import to_wgs84_2d, wkb_wgs84
from .importers import ImportErrorTF, _dataset_dir, _finish_vector_derived
from .inspect import json_safe, upload_dir
from .provenance import record_completed_run
from .storage import rel_to_data, resolve_inside, sha256_paths

FT = 0.3048
METHOD = "minimum_curvature"
METHOD_VERSION = "1.0"


class CollarMap(BaseModel):
    path: str
    hole_id: str
    x: str
    y: str
    z: str
    total_depth: str | None = None
    azimuth: str | None = None
    dip: str | None = None


class SurveyMap(BaseModel):
    path: str
    hole_id: str
    depth: str
    azimuth: str
    dip: str


class IntervalMap(BaseModel):
    path: str
    table: str = Field(..., pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    hole_id: str
    depth_from: str
    depth_to: str
    full_coverage: bool = False
    units: dict[str, str] = {}


class BoreholeImportIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    crs: str
    depth_units: str = Field("m", pattern="^(m|ft)$")
    elevation_units: str = Field("m", pattern="^(m|ft)$")
    dip_convention: str = Field(..., pattern="^(positive_down|negative_down|inclination_from_vertical)$")
    azimuth_reference: str = Field("true_north", pattern="^(true_north|magnetic_north|grid_north)$")
    collar: CollarMap
    survey: SurveyMap | None = None
    intervals: list[IntervalMap] = []
    trace_step: float = Field(5.0, gt=0, le=100)
    dls_warn: float = Field(5.0, gt=0)


def _read(path: Path, id_col: str) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, sep=None, engine="python", dtype={id_col: str})
    except Exception as exc:
        raise ImportErrorTF(f"Cannot read {path.name}: {exc}") from exc
    df.columns = [str(c) for c in df.columns]
    if id_col not in df.columns:
        raise ImportErrorTF(f"{path.name}: column {id_col!r} not found")
    df[id_col] = df[id_col].astype(str).str.strip()
    return df


def _num(df: pd.DataFrame, col: str | None, fname: str) -> pd.Series | None:
    if col is None:
        return None
    if col not in df.columns:
        raise ImportErrorTF(f"{fname}: column {col!r} not found")
    return pd.to_numeric(df[col], errors="coerce")


def _props(row: dict, skip: set[str]) -> dict:
    return {k: json_safe(v) for k, v in row.items() if k not in skip}


def import_boreholes(db: Session, project: Project, upload_id: str, req: BoreholeImportIn) -> Dataset:
    crs = parse_crs(req.crs)
    if crs.is_geographic:
        raise ImportErrorTF("Drillhole collars must be in a projected CRS with metric units (desurveying works in metres).")
    unit = (crs.axis_info[0].unit_name or "").lower()
    if unit not in ("metre", "meter"):
        raise ImportErrorTF(f"CRS horizontal unit is {unit!r}; a metric projected CRS is required.")
    d = upload_dir(upload_id)
    files = {"collar": resolve_inside(d, req.collar.path)}
    if req.survey:
        files["survey"] = resolve_inside(d, req.survey.path)
    for iv in req.intervals:
        files[f"interval:{iv.table}"] = resolve_inside(d, iv.path)
    for p in files.values():
        if not p.is_file():
            raise ImportErrorTF(f"File not found in upload: {p.name}")
    if len({iv.table for iv in req.intervals}) != len(req.intervals):
        raise ImportErrorTF("Interval table names must be unique")
    dfac = FT if req.depth_units == "ft" else 1.0
    efac = FT if req.elevation_units == "ft" else 1.0

    issues: list[dict] = []
    # ---------------- collars
    c = req.collar
    cdf = _read(files["collar"], c.hole_id)
    xs, ys, zs = _num(cdf, c.x, "collar"), _num(cdf, c.y, "collar"), _num(cdf, c.z, "collar")
    tds = _num(cdf, c.total_depth, "collar")
    caz, cdip = _num(cdf, c.azimuth, "collar"), _num(cdf, c.dip, "collar")
    used = {c.hole_id, c.x, c.y, c.z, c.total_depth, c.azimuth, c.dip}
    collars: dict[str, dict] = {}
    for i, row in enumerate(cdf.to_dict(orient="records")):
        h = row[c.hole_id]
        if not h or h == "nan":
            issues.append({"level": "error", "rule": "collar_id", "table": "collar", "row": i, "message": "Missing hole id"})
            continue
        if h in collars:
            issues.append({"level": "error", "rule": "duplicate_collar", "table": "collar", "hole_id": h, "row": i,
                           "message": f"Duplicate collar {h}; first occurrence kept"})
            continue
        if any(pd.isna(v[i]) for v in (xs, ys, zs)):
            issues.append({"level": "error", "rule": "collar_xyz", "table": "collar", "hole_id": h, "row": i,
                           "message": f"Collar {h} has missing coordinates; hole not imported"})
            continue
        collars[h] = {
            "x": float(xs[i]), "y": float(ys[i]), "z": float(zs[i]) * efac,
            "td": None if tds is None or pd.isna(tds[i]) else float(tds[i]) * dfac,
            "az": None if caz is None or pd.isna(caz[i]) else float(caz[i]),
            "dip": None if cdip is None or pd.isna(cdip[i]) else convert_dip(float(cdip[i]), req.dip_convention),
            "props": _props(row, used), "surveys": [],
        }
    if not collars:
        raise ImportErrorTF("No valid collars")

    # ---------------- surveys
    if req.survey:
        s = req.survey
        sdf = _read(files["survey"], s.hole_id)
        md, az, dp = _num(sdf, s.depth, "survey"), _num(sdf, s.azimuth, "survey"), _num(sdf, s.dip, "survey")
        for i, h in enumerate(sdf[s.hole_id]):
            if h not in collars:
                issues.append({"level": "error", "rule": "orphan", "table": "survey", "hole_id": h, "row": i, "message": f"Survey for unknown hole {h}"})
                continue
            if pd.isna(md[i]) or pd.isna(az[i]) or pd.isna(dp[i]):
                issues.append({"level": "error", "rule": "missing", "table": "survey", "hole_id": h, "row": i, "message": "Survey row with missing values ignored"})
                continue
            collars[h]["surveys"].append((float(md[i]) * dfac, float(az[i]), convert_dip(float(dp[i]), req.dip_convention)))

    # ---------------- intervals (read first: they may define missing total depths)
    tables: dict[str, dict] = {}
    rows_by_table: dict[str, list[tuple[str, float, float, dict]]] = {}
    for iv in req.intervals:
        idf = _read(files[f"interval:{iv.table}"], iv.hole_id)
        fr, to = _num(idf, iv.depth_from, iv.table), _num(idf, iv.depth_to, iv.table)
        skip = {iv.hole_id, iv.depth_from, iv.depth_to}
        recs = idf.to_dict(orient="records")
        rows_by_table[iv.table] = [
            (r[iv.hole_id], (float(fr[k]) * dfac) if not pd.isna(fr[k]) else math.nan, (float(to[k]) * dfac) if not pd.isna(to[k]) else math.nan, _props(r, skip))
            for k, r in enumerate(recs)
        ]
        fields = []
        for col in idf.columns:
            if col in skip:
                continue
            t = "real" if pd.api.types.is_float_dtype(idf[col]) else "integer" if pd.api.types.is_integer_dtype(idf[col]) else "string"
            fields.append({"name": col, "type": t, "unit": iv.units.get(col)})
        tables[iv.table] = {"fields": fields, "full_coverage": iv.full_coverage, "source_file": files[f"interval:{iv.table}"].name, "rows": len(recs)}

    for h, cd in collars.items():
        if cd["td"] is None:
            deepest = [m for m, _, _ in cd["surveys"]] + [t for rows in rows_by_table.values() for hh, _, t, _ in rows if hh == h and math.isfinite(t)]
            if deepest:
                cd["td"] = max(deepest)
                issues.append({"level": "warning", "rule": "td_derived", "table": "collar", "hole_id": h,
                               "message": f"Total depth missing; set to deepest survey/interval ({cd['td']:g} m)"})
            else:
                issues.append({"level": "error", "rule": "td_missing", "table": "collar", "hole_id": h, "message": "Total depth unknown; hole skipped"})
        for m, _, _ in cd["surveys"]:
            if cd["td"] is not None and m > cd["td"] + 1e-6:
                issues.append({"level": "warning", "rule": "survey_beyond_td", "table": "survey", "hole_id": h,
                               "message": f"Survey at {m:g} m below total depth {cd['td']:g} m"})
    collars = {h: v for h, v in collars.items() if v["td"] is not None and v["td"] > 0}

    td_map = {h: v["td"] for h, v in collars.items()}
    for tname, rows in rows_by_table.items():
        for it in check_intervals([(h, f, t) for h, f, t, _ in rows], td_map, full_coverage=tables[tname]["full_coverage"]):
            it["table"] = tname
            issues.append(it)

    # ---------------- desurvey
    traces: dict[str, object] = {}
    for h, cd in collars.items():
        try:
            dv = desurvey((cd["x"], cd["y"], cd["z"]), cd["surveys"], cd["td"],
                          default_orientation=(cd["az"], cd["dip"]) if cd["az"] is not None and cd["dip"] is not None else None,
                          dls_warn=req.dls_warn)
            traces[h] = dv
            for w in dv.warnings:
                issues.append({"level": "warning" if "VERTICAL" in w or "Dogleg" in w else "info", "rule": "desurvey", "table": "survey", "hole_id": h, "message": w})
        except DesurveyError as exc:
            issues.append({"level": "error", "rule": "desurvey", "table": "survey", "hole_id": h, "message": f"Not desurveyed: {exc}"})

    # ---------------- store
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, name=req.name, kind="boreholes", data_status="raw",
                 source_format="csv-tables", crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name,
                 crs_origin="user_assigned", feature_count=len(collars))
    src_dir = _dataset_dir(ds.id) / "source"
    src_dir.mkdir(parents=True, exist_ok=True)
    for p in files.values():
        shutil.copy2(p, src_dir / p.name)
    ds.source_filename = ", ".join(sorted({p.name for p in files.values()}))
    ds.source_sha256 = sha256_paths([src_dir / p.name for p in files.values()])
    ds.source_path = rel_to_data(src_dir / files["collar"].name)
    db.add(ds)
    db.flush()
    import_run = record_completed_run(
        db, project_id=project.id, operation="import.boreholes", operation_version="1.0",
        parameters={"upload_id": upload_id, **req.model_dump()}, inputs=[], outputs=[str(ds.id)],
        warnings=[f"{sum(1 for i in issues if i['level'] == 'error')} error(s), {sum(1 for i in issues if i['level'] == 'warning')} warning(s) in validation"],
        message=f"Imported {len(collars)} holes",
    )
    ds.produced_by_run_id = import_run.id
    collar_ids: dict[str, int] = {}
    for h, cd in collars.items():
        dv = traces.get(h)
        tr = None
        if dv is not None:
            mds, xyz = dv.trace(req.trace_step)
            tr = {"md": np.round(mds, 4).tolist(), "xyz": np.round(xyz, 4).tolist(), "warnings": dv.warnings,
                  "dogleg_severity": [round(v, 4) for v in dv.dogleg_severity]}
        pt = to_wgs84_2d(Point(cd["x"], cd["y"]), crs)
        row = BoreholeCollar(dataset_id=ds.id, hole_id=h, x=cd["x"], y=cd["y"], z=cd["z"], total_depth=cd["td"], azimuth=cd["az"],
                             dip=cd["dip"], properties=cd["props"], desurvey={"method": METHOD, "step": req.trace_step, "trace": tr},
                             geom_wgs84=wkb_wgs84(pt))
        db.add(row)
        db.flush()
        collar_ids[h] = row.id
        if cd["surveys"]:
            db.execute(insert(BoreholeSurvey.__table__), [{"collar_id": row.id, "depth": m, "azimuth": a, "dip": dd, "properties": {}} for m, a, dd in sorted(cd["surveys"])])
    for tname, rows in rows_by_table.items():
        batch = [{"collar_id": collar_ids[h], "table_name": tname, "depth_from": f, "depth_to": t, "properties": p}
                 for h, f, t, p in rows if h in collar_ids and math.isfinite(f) and math.isfinite(t) and t > f]
        for i in range(0, len(batch), 5000):
            db.execute(insert(BoreholeInterval.__table__), batch[i : i + 5000])

    n_err = sum(1 for i in issues if i["level"] == "error")
    ds.metadata_ = {
        "conventions": {"depth_units_source": req.depth_units, "elevation_units_source": req.elevation_units, "stored_units": "m",
                        "dip_convention_source": req.dip_convention, "dip_stored": "degrees below horizontal, positive downward",
                        "azimuth_reference": req.azimuth_reference, "desurvey": METHOD},
        "tables": tables,
        "validation": {"issues": issues[:5000], "counts": _counts(issues), "errors": n_err},
        "holes": len(collars),
    }
    db.flush()
    derived = _derived_layers(db, project, ds, crs, collars, traces, rows_by_table, collar_ids, req)
    ds.metadata_ = {**ds.metadata_, "derived": derived}
    db.commit()
    db.refresh(ds)
    return ds


def _counts(issues: list[dict]) -> dict:
    out: dict[str, int] = {}
    for i in issues:
        k = f"{i['level']}:{i['rule']}"
        out[k] = out.get(k, 0) + 1
    return out


def _segment_line(dv, f: float, t: float, step: float = 2.0) -> LineString:
    n = max(2, int(math.ceil((t - f) / step)) + 1)
    xyz = dv.positions_at(np.linspace(f, t, n))
    return LineString([tuple(p) for p in xyz])


# ---- per-hole records of the derived map layers (shared by import and editing, so both produce identical layers)
def collar_record(h: str, cd: dict, dv) -> tuple[dict, Point]:
    end = dv.at(cd["td"])[0] if dv is not None else None
    rec = {"hole_id": h, "elevation": cd["z"], "total_depth": cd["td"], "n_surveys": len(cd["surveys"]),
           "desurveyed": dv is not None, **{k: v for k, v in cd["props"].items() if k not in ("hole_id",)},
           "eoh_x": None if end is None else float(end[0]), "eoh_y": None if end is None else float(end[1]),
           "eoh_z": None if end is None else float(end[2])}
    return rec, Point(cd["x"], cd["y"], cd["z"])


def trace_record(h: str, td: float, dv, step: float) -> tuple[dict, LineString]:
    _mds, xyz = dv.trace(step)
    return {"hole_id": h, "total_depth": td, "method": METHOD}, LineString([tuple(p) for p in xyz])


def interval_record(h: str, f: float, t: float, p: dict, dv, td: float) -> tuple[dict, LineString] | None:
    if not (math.isfinite(f) and math.isfinite(t)) or t <= f:
        return None
    t_eff = min(t, td)
    if t_eff <= f:
        return None
    mid = dv.at((f + t_eff) / 2)[0]
    rec = {"hole_id": h, "depth_from": f, "depth_to": t, **p, "mid_x": float(mid[0]), "mid_y": float(mid[1]), "mid_z": float(mid[2])}
    return rec, _segment_line(dv, f, t_eff)


def _derived_layers(db, project, ds, crs, collars, traces, rows_by_table, collar_ids, req) -> dict:
    run = record_completed_run(
        db, project_id=project.id, operation="borehole.desurvey", operation_version=METHOD_VERSION,
        parameters={"method": METHOD, "trace_step_m": req.trace_step, "dls_warn_deg_per_30m": req.dls_warn,
                    "dip_convention_source": req.dip_convention, "depth_units_source": req.depth_units},
        inputs=[str(ds.id)], outputs=[], message="Minimum-curvature desurvey and derived map layers",
    )
    out: dict = {}
    recs, geoms = [], []
    for h, cd in collars.items():
        r, g = collar_record(h, cd, traces.get(h))
        recs.append(r)
        geoms.append(g)
    gdf = gpd.GeoDataFrame(recs, geometry=geoms, crs=crs)
    col = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw", name=f"{ds.name} — collars", source_format="derived")
    col = _finish_vector_derived(db, project, col, gdf, crs, "inherited", run.id, {"borehole_dataset": str(ds.id), "role": "collars"})
    out["collars"] = str(col.id)
    tr_recs, tr_geoms = [], []
    for h, dv in traces.items():
        r, g = trace_record(h, collars[h]["td"], dv, req.trace_step)
        tr_recs.append(r)
        tr_geoms.append(g)
    if tr_geoms:
        tg = gpd.GeoDataFrame(tr_recs, geometry=tr_geoms, crs=crs)
        trd = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="processed", name=f"{ds.name} — traces", source_format="derived")
        trd = _finish_vector_derived(db, project, trd, tg, crs, "inherited", run.id, {"borehole_dataset": str(ds.id), "role": "traces"})
        out["traces"] = str(trd.id)
    out["intervals"] = {}
    for tname, rows in rows_by_table.items():
        recs, geoms = [], []
        for h, f, t, p in rows:
            dv = traces.get(h)
            if dv is None:
                continue
            rec = interval_record(h, f, t, p, dv, collars[h]["td"])
            if rec is not None:
                recs.append(rec[0])
                geoms.append(rec[1])
        if not geoms:
            continue
        ig = gpd.GeoDataFrame(recs, geometry=geoms, crs=crs)
        idd = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="processed", name=f"{ds.name} — {tname}", source_format="derived")
        idd = _finish_vector_derived(db, project, idd, ig, crs, "inherited", run.id, {"borehole_dataset": str(ds.id), "role": "intervals", "table": tname})
        out["intervals"][tname] = str(idd.id)
    run.output_dataset_ids = [out["collars"], *([out["traces"]] if "traces" in out else []), *out["intervals"].values()]
    db.flush()
    return out


def hole_detail(db: Session, ds: Dataset, hole_id: str) -> dict | None:
    c = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == hole_id)).first()
    if c is None:
        return None
    sv = db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id == c.id).order_by(BoreholeSurvey.depth)).all()
    iv = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id == c.id).order_by(BoreholeInterval.table_name, BoreholeInterval.depth_from)).all()
    intervals: dict[str, list] = {}
    for r in iv:
        intervals.setdefault(r.table_name, []).append({"from": r.depth_from, "to": r.depth_to, "properties": r.properties})
    issues = [i for i in (ds.metadata_ or {}).get("validation", {}).get("issues", []) if i.get("hole_id") == hole_id]
    logs = db.execute(select(BoreholeLog.log_set, BoreholeLog.mnemonic, BoreholeLog.unit, BoreholeLog.description)
                      .where(BoreholeLog.collar_id == c.id).order_by(BoreholeLog.log_set, BoreholeLog.mnemonic)).all()
    return {
        "hole_id": c.hole_id, "collar": {"x": c.x, "y": c.y, "z": c.z, "total_depth": c.total_depth, "azimuth": c.azimuth, "dip": c.dip, "properties": c.properties},
        "surveys": [{"depth": s.depth, "azimuth": s.azimuth, "dip": s.dip} for s in sv],
        "trace": (c.desurvey or {}).get("trace"), "method": (c.desurvey or {}).get("method"),
        "intervals": intervals, "tables": (ds.metadata_ or {}).get("tables", {}), "issues": issues,
        "conventions": (ds.metadata_ or {}).get("conventions"),
        "logs": [{"log_set": r.log_set, "mnemonic": r.mnemonic, "unit": r.unit, "description": r.description} for r in logs],
        "revision": db.scalar(select(func.coalesce(func.max(BoreholeEdit.revision), 0)).where(
            BoreholeEdit.dataset_id == ds.id, BoreholeEdit.hole_id == hole_id)) or 0,
    }


__all__ = ["BoreholeImportIn", "import_boreholes", "hole_detail"]
