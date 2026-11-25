"""Electromagnetic survey data access: per-station soundings/decays and multi-channel line profiles."""

from __future__ import annotations

import math

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import Dataset
from .geophysics import GeophysicsError


def _meta(ds: Dataset) -> tuple[dict, dict]:
    g = (ds.metadata_ or {}).get("geophysics") or {}
    if g.get("method") != "electromagnetics":
        raise GeophysicsError("Layer is not registered as an electromagnetic survey")
    return g, g["em"]


def channels(g: dict, ei: dict) -> list[dict]:
    """Every plottable channel with its axis value (frequency or time), units and field."""
    out = []
    if ei["system"] == "fdem":
        for c in ei.get("fdem_channels") or []:
            base = {"frequency_hz": c["frequency_hz"], "coil": c["coil"], "separation_m": c["separation_m"], "label": c.get("label")}
            if c.get("sigma_field"):
                out.append(base | {"field": c["sigma_field"], "component": "sigma_a", "units": "mS/m"})
            for comp in ("inphase", "quadrature"):
                if c.get(f"{comp}_field"):
                    out.append(base | {"field": c[f"{comp}_field"], "component": comp, "units": c["units"]})
    else:
        units = ei.get("tdem_units") or g.get("units")
        for i, gt in enumerate(ei.get("tdem_gates") or []):
            out.append({"field": gt["field"], "time_s": gt["time_s"], "gate": i + 1, "units": units,
                        "component": "rho_a" if g.get("channel_kind") == "apparent_resistivity" else "dbdt"})
    return out


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def sounding(db: Session, ds: Dataset, fid: int) -> dict:
    g, ei = _meta(ds)
    row = db.execute(text("SELECT properties, ST_X(geom_native), ST_Y(geom_native) FROM features WHERE dataset_id = :d AND id = :i"),
                     {"d": str(ds.id), "i": fid}).first()
    if row is None:
        raise GeophysicsError(f"Feature {fid} not found")
    props = row[0] or {}
    chs = channels(g, ei)
    return {"fid": fid, "x": row[1], "y": row[2], "system": ei["system"], "channel_kind": g.get("channel_kind"),
            "station": props.get(ei.get("station_field")) if ei.get("station_field") else None,
            "line": props.get(g.get("line_field")) if g.get("line_field") else None,
            "channels": [c | {"value": _num(props.get(c["field"]))} for c in chs]}


def line_profile(db: Session, ds: Dataset, line: str | None) -> dict:
    g, ei = _meta(ds)
    lf, of = g.get("line_field"), g.get("order_field")
    q = "SELECT id, properties, ST_X(geom_native), ST_Y(geom_native) FROM features WHERE dataset_id = :d AND geom_native IS NOT NULL"
    params = {"d": str(ds.id)}
    if lf:
        if line is None:
            raise GeophysicsError("Give the line")
        q += " AND properties ->> :lf = :ln"
        params |= {"lf": lf, "ln": str(line)}
    rows = db.execute(text(q + " ORDER BY id"), params).all()
    if not rows:
        raise GeophysicsError(f"Line {line!r} not found")
    order = np.array([(_num(r[1].get(of)) if of else None) for r in rows], dtype=float) if of else np.arange(len(rows), dtype=float)
    order = np.where(np.isfinite(order), order, np.arange(len(rows)))
    idx = np.argsort(order, kind="stable")
    rows = [rows[i] for i in idx]
    x = np.array([r[2] for r in rows], float)
    y = np.array([r[3] for r in rows], float)
    dist = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(x), np.diff(y)))])
    chs = channels(g, ei)
    return {"line": line, "system": ei["system"], "channel_kind": g.get("channel_kind"), "ids": [r[0] for r in rows],
            "distance": [round(float(d), 3) for d in dist],
            "station": [r[1].get(ei["station_field"]) for r in rows] if ei.get("station_field") else None,
            "channels": [c | {"values": [_num(r[1].get(c["field"])) for r in rows]} for c in chs]}
