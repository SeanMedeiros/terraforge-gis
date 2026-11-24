"""Geophysical survey registration, data access, QC and profiles (vector point datasets)."""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from pyproj import CRS
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..geophysics import survey as sv
from ..models import Dataset, utcnow
from .provenance import record_completed_run

IMPLEMENTED_METHODS = ("magnetics", "gravity")
PLANNED_METHODS = ("resistivity_ip", "electromagnetics", "seismic", "radiometrics")


class SurveyInfo(BaseModel):
    name: str | None = Field(None, max_length=255)
    platform: Literal["ground", "airborne", "marine", "drone", "unknown"] = "unknown"
    instrument: str | None = Field(None, max_length=255)
    acquisition_date: str | None = Field(None, max_length=64, description="Date or date range as recorded")
    sensor_height_m: float | None = Field(None, description="Nominal sensor height above ground (m)")
    line_spacing_m: float | None = Field(None, gt=0)
    line_direction_deg: float | None = Field(None, ge=0, lt=360)
    contractor: str | None = Field(None, max_length=255)
    processing_applied: str | None = Field(None, max_length=2000, description="Corrections already applied by the source (diurnal, levelling...)")
    notes: str | None = Field(None, max_length=4000)


class FieldInfo(BaseModel):
    inclination: float = Field(..., ge=-90, le=90, description="Geomagnetic field inclination, degrees, positive down")
    declination: float = Field(..., ge=-180, le=180, description="Geomagnetic field declination, degrees, east positive")
    intensity_nt: float | None = Field(None, gt=0)
    model: str | None = Field(None, max_length=64, description="Source of the values, e.g. 'IGRF-14 (NOAA calculator)'")
    epoch: str | None = Field(None, max_length=32)


class GravityInfo(BaseModel):
    elevation_field: str = Field(..., description="Station elevation (m)")
    height_type: Literal["ellipsoidal", "orthometric"] = Field(..., description="Elevations above the ellipsoid or above the geoid (sea level)")
    geoid_field: str | None = Field(None, description="Geoid undulation N (m); with orthometric heights h = H + N")
    station_field: str | None = Field(None, description="Station identifier (repeat readings are compared)")
    time_field: str | None = Field(None, description="Reading time (decimal hours or ISO date-time) for drift correction")
    base_field: str | None = Field(None, description="Flag (1/true/yes) marking base-station readings")
    base_gravity_mgal: float | None = Field(None, gt=900000, lt=1000000, description="Absolute gravity at the base station (mGal)")
    calibration_factor: float = Field(1.0, gt=0.5, lt=1.5, description="Meter calibration factor applied to relative readings")
    datum: str | None = Field(None, max_length=128, description="Gravity datum / base tie, e.g. 'IGSN71 via base X'")


MAG_KINDS = ("total_field", "anomaly")
GRAV_KINDS = ("observed_gravity", "relative_reading", "free_air_anomaly", "bouguer_anomaly")


class GeophysicsIn(BaseModel):
    method: str = Field(..., description="Geophysical method: 'magnetics' or 'gravity'")
    channel: str = Field(..., description="Field holding the measured values")
    channel_kind: Literal["total_field", "anomaly", "observed_gravity", "relative_reading", "free_air_anomaly", "bouguer_anomaly"] = Field(
        ..., description="Magnetics: total field / anomaly. Gravity: observed (absolute) gravity, relative meter reading, or an anomaly")
    units: str = Field("nT", max_length=32)
    line_field: str | None = Field(None, description="Field with the line number (None: one line)")
    order_field: str | None = Field(None, description="Fiducial/time field for along-line order (None: storage order)")
    data_status: Literal["raw", "corrected", "processed"] = "raw"
    survey: SurveyInfo = Field(default_factory=SurveyInfo)
    field: FieldInfo | None = None
    gravity: GravityInfo | None = None
    reduction: dict | None = Field(None, description="Set by TerraForge on reduced gravity layers (read-only provenance)")


class QCIn(BaseModel):
    dummies: list[float] = Field(default_factory=lambda: [-99999.0, -9999.0, 1e30, -1e30], max_length=20)
    vmin: float | None = None
    vmax: float | None = None
    spike_k: float = Field(8.0, gt=1, le=100, description="Robust z-score threshold on the 4th difference")
    spike_floor: float = Field(0.0, ge=0, description="Minimum |4th difference| (data units) to flag a spike")
    gap_factor: float = Field(3.0, gt=1, le=100)


class GeophysicsError(ValueError):
    pass


def _fields(ds: Dataset) -> dict[str, str]:
    return {f["name"]: f.get("type", "") for f in (ds.metadata_ or {}).get("fields", [])}


def register(db: Session, ds: Dataset, body: GeophysicsIn) -> dict:
    if body.method not in IMPLEMENTED_METHODS:
        if body.method in PLANNED_METHODS:
            raise GeophysicsError(f"Method '{body.method}' is planned but not implemented yet; magnetics and gravity are available")
        raise GeophysicsError(f"Unknown method '{body.method}'")
    if ds.kind != "vector" or not (ds.geometry_type or "").endswith("Point"):
        raise GeophysicsError("A survey must be a point layer (stations or line samples)")
    crs = CRS.from_wkt(ds.crs_wkt) if ds.crs_wkt else None
    if crs is None or not crs.is_projected:
        raise GeophysicsError("Survey coordinates must be in a projected CRS (metres). Reproject the layer first (Processing ▸ Reproject vector layer).")
    f = _fields(ds)
    checks = [(body.channel, True), (body.line_field, False), (body.order_field, True)]
    if body.method == "magnetics":
        if body.channel_kind not in MAG_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not a magnetic quantity")
        body.gravity = None
    else:
        if body.channel_kind not in GRAV_KINDS:
            raise GeophysicsError(f"Channel kind '{body.channel_kind}' is not a gravity quantity")
        gi = body.gravity
        if gi is None:
            raise GeophysicsError("Gravity surveys need the gravity section (elevation field and height type)")
        body.field = None
        checks += [(gi.elevation_field, True), (gi.geoid_field, True), (gi.station_field, False), (gi.time_field, False), (gi.base_field, False)]
        if body.channel_kind == "relative_reading" and not (gi.time_field and gi.base_field and gi.base_gravity_mgal):
            raise GeophysicsError("Relative readings need a time field, a base-station flag field and the base-station gravity for the drift correction")
    for name, need_num in checks:
        if name is None:
            continue
        if name not in f:
            raise GeophysicsError(f"Field '{name}' does not exist")
        if need_num and f[name] not in ("real", "integer", "float", "int"):
            raise GeophysicsError(f"Field '{name}' is not numeric ({f[name]})")
    meta = dict(ds.metadata_ or {})
    prev = meta.get("geophysics") or {}
    g = body.model_dump()
    g["registered_at"] = utcnow().isoformat()
    if prev.get("qc") and prev.get("channel") == body.channel:
        g["qc"] = prev["qc"]
    meta["geophysics"] = g
    ds.metadata_ = meta
    ds.data_status = body.data_status
    warnings = []
    if body.method == "gravity":
        gi = body.gravity
        if gi.height_type == "orthometric" and not gi.geoid_field:
            warnings.append("Orthometric heights without geoid undulation: the free-air anomaly will be the classical (geoidal) one; the indirect effect is not applied.")
        if body.channel_kind == "relative_reading":
            warnings.append("Earth tides are not modelled: readings are assumed tide-corrected by the meter (or the tide is absorbed by the linear drift).")
    elif body.field is None:
        warnings.append("No geomagnetic field direction given: reduction to the pole/equator will require it as a parameter.")
    elif abs(body.field.inclination) < 20:
        warnings.append(f"Low magnetic latitude (I = {body.field.inclination:g}°): reduction to the pole is unstable; consider RTE or the analytic signal.")
    if body.method == "magnetics" and body.channel_kind == "total_field" and body.data_status == "raw":
        warnings.append("Raw total field: diurnal correction, levelling and IGRF removal are not performed by TerraForge (state them in 'processing_applied').")
    return {"geophysics": g, "warnings": warnings}


def survey_arrays(db: Session, ds: Dataset, channel: str | None = None) -> dict:
    g = (ds.metadata_ or {}).get("geophysics")
    if not g:
        raise GeophysicsError("Layer is not registered as a geophysical survey")
    ch = channel or g["channel"]
    rows = db.execute(text(
        "SELECT id, properties -> :c, properties ->> :l, properties -> :o, ST_X(geom_native), ST_Y(geom_native) FROM features "
        "WHERE dataset_id = :d AND geom_native IS NOT NULL ORDER BY id"),
        {"d": str(ds.id), "c": ch, "l": g.get("line_field") or "", "o": g.get("order_field") or ""}).all()

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan

    ids = np.array([r[0] for r in rows], dtype=np.int64)
    out = {
        "ids": ids,
        "v": np.array([num(r[1]) for r in rows]),
        "line": np.array([r[2] if (g.get("line_field") and r[2] is not None) else "1" for r in rows], dtype=object).astype(str),
        "order": np.array([num(r[3]) if g.get("order_field") else float(i) for i, r in enumerate(rows)]),
        "x": np.array([r[4] if r[4] is not None else math.nan for r in rows], dtype=float),
        "y": np.array([r[5] if r[5] is not None else math.nan for r in rows], dtype=float),
        "channel": ch, "meta": g,
    }
    if g.get("order_field"):
        bad = ~np.isfinite(out["order"])
        out["order"][bad] = np.arange(len(rows))[bad]  # missing fiducials keep storage order
    return out


def run_qc(db: Session, ds: Dataset, body: QCIn) -> dict:
    a = survey_arrays(db, ds)
    g = a["meta"]
    vmin, vmax = body.vmin, body.vmax
    defaults = []
    if g["channel_kind"] == "total_field" and vmin is None and vmax is None:
        vmin, vmax = 20000.0, 70000.0
        defaults.append("Range 20 000-70 000 nT applied (Earth's total field); set vmin/vmax to override.")
    res = sv.qc_lines(a["ids"], a["x"], a["y"], a["v"], a["line"], a["order"], dummies=tuple(body.dummies), vmin=vmin, vmax=vmax,
                      spike_k=body.spike_k, spike_floor=body.spike_floor, gap_factor=body.gap_factor)
    params = body.model_dump() | {"vmin": vmin, "vmax": vmax, "channel": a["channel"]}
    run = record_completed_run(db, project_id=ds.project_id, operation="geophysics.qc", operation_version="1.0", parameters=params,
                               inputs=[str(ds.id)], outputs=[], warnings=defaults,
                               message=f"QC: {res['counts']['flagged']} flagged of {res['n_records']} records")
    summary = {"run_id": str(run.id), "at": utcnow().isoformat(), "parameters": params, "counts": res["counts"],
               "flagged_ids": res["flagged_ids"][:200000], "n_records": res["n_records"], "n_lines": res["n_lines"],
               "lines": [{k: v for k, v in lq.items() if k not in ("missing", "out_of_range")} | {"n_missing": len(lq["missing"]), "n_out_of_range": len(lq["out_of_range"])}
                         for lq in res["lines"]], "notes": defaults}
    meta = dict(ds.metadata_ or {})
    meta["geophysics"] = {**meta["geophysics"], "qc": summary}
    ds.metadata_ = meta
    db.commit()
    return summary | {"bad_coordinate_ids": res["bad_coordinate_ids"], "repeated_position_ids": res["repeated_position_ids"]}


def profile(db: Session, ds: Dataset, line: str, channel: str | None = None) -> dict:
    a = survey_arrays(db, ds, channel)
    sel = np.where(a["line"] == line)[0]
    if not len(sel):
        raise GeophysicsError(f"Line {line!r} not found")
    sel = sel[np.argsort(a["order"][sel], kind="stable")]
    x, y, v = a["x"][sel], a["y"][sel], a["v"][sel]
    step = np.hypot(np.diff(x), np.diff(y))
    step = np.where(np.isfinite(step), step, 0.0)
    dist = np.concatenate([[0.0], np.cumsum(step)])
    qc = (a["meta"].get("qc") or {})
    flagged = set(qc.get("flagged_ids", []))
    spikes = set(i for lq in qc.get("lines", []) if lq["line"] == line for i in lq.get("spikes", []))
    d4 = sv.fourth_difference(np.where(np.isfinite(v), v, np.nan))
    clean = lambda arr: [None if not np.isfinite(t) else round(float(t), 6) for t in arr]  # noqa: E731
    return {"line": line, "channel": a["channel"], "units": a["meta"].get("units"), "ids": a["ids"][sel].tolist(),
            "distance": clean(dist), "value": clean(v), "fourth_difference": clean(d4), "x": clean(x), "y": clean(y),
            "flagged": [int(i) for i in a["ids"][sel] if int(i) in flagged], "spikes": sorted(int(i) for i in spikes),
            "qc_run": qc.get("run_id")}


def lines_summary(db: Session, ds: Dataset) -> list[dict]:
    a = survey_arrays(db, ds)
    qc = {lq["line"]: lq for lq in ((a["meta"].get("qc") or {}).get("lines") or [])}
    out = []
    for ln in sorted(set(a["line"].tolist()), key=lambda s: (len(s), s)):
        m = a["line"] == ln
        v = a["v"][m]
        q = qc.get(ln, {})
        out.append({"line": ln, "n": int(m.sum()), "min": float(np.nanmin(v)) if np.isfinite(v).any() else None,
                    "max": float(np.nanmax(v)) if np.isfinite(v).any() else None,
                    "spikes": len(q.get("spikes", [])), "gaps": len(q.get("gaps", [])), "n_missing": q.get("n_missing"),
                    "median_spacing_m": q.get("median_spacing_m"), "noise_d4_mad": q.get("noise_d4_mad")})
    return out
