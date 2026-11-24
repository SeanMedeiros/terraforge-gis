"""Cartographic support for map layouts: coordinate grids and projection properties.

Grid lines are computed in the grid CRS (constant easting/northing or longitude/latitude),
densified and transformed to WGS 84 with PROJ, so that the client can draw them on any map
projection (they are generally curved on the Web Mercator display).
"""

from __future__ import annotations

import math

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS, Proj
from pyproj.exceptions import ProjError

from ..services.crs_service import WGS84, CRSError, describe, parse_crs, transformer

router = APIRouter(prefix="/api/cartography", tags=["cartography"])


def nice_interval(span: float, target_lines: int = 5) -> float:
    """1-2-5 series interval giving roughly ``target_lines`` lines across ``span``."""
    if span <= 0 or not math.isfinite(span):
        raise ValueError("span must be positive")
    raw = span / target_lines
    base = 10 ** math.floor(math.log10(raw))
    # nearest value of the 1-2-2.5-5 series on a logarithmic scale
    return min((m * base for m in (1, 2, 2.5, 5, 10)), key=lambda v: abs(math.log(v / raw)))


class GridIn(BaseModel):
    crs: str
    bounds_wgs84: tuple[float, float, float, float] = Field(..., description="west, south, east, north of the map frame")
    interval: float | None = Field(None, gt=0, description="Grid interval in CRS units (auto when omitted)")
    samples: int = Field(64, ge=8, le=512)

    @model_validator(mode="after")
    def _b(self):
        w, s, e, n = self.bounds_wgs84
        if not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
            raise ValueError("invalid bounds")
        return self


def projection_properties(crs: CRS, lon: float, lat: float) -> dict:
    """Meridian (grid) convergence and point scale factor at a location (PROJ factors)."""
    if crs.is_geographic:
        return {"meridian_convergence_deg": 0.0, "point_scale_factor": None, "note": "geographic CRS"}
    try:
        f = Proj(crs).get_factors(lon, lat)
        return {"meridian_convergence_deg": float(f.meridian_convergence), "point_scale_factor": float(f.meridional_scale),
                "areal_scale": float(f.areal_scale)}
    except (ProjError, RuntimeError) as exc:
        return {"meridian_convergence_deg": None, "point_scale_factor": None, "note": f"factors unavailable: {exc}"}


@router.post("/grid")
def grid(body: GridIn):
    try:
        crs = parse_crs(body.crs)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    w, s, e, n = body.bounds_wgs84
    fwd = transformer(WGS84, crs)
    inv = transformer(crs, WGS84)
    # Frame outline densified -> extent in the grid CRS
    k = 50
    xs = np.concatenate([np.linspace(w, e, k), np.full(k, e), np.linspace(e, w, k), np.full(k, w)])
    ys = np.concatenate([np.full(k, s), np.linspace(s, n, k), np.full(k, n), np.linspace(n, s, k)])
    try:
        gx, gy = fwd.transform(xs, ys, errcheck=True)
    except ProjError as exc:
        raise HTTPException(422, f"Frame is outside the domain of {crs.name}: {exc}") from exc
    gx, gy = np.asarray(gx), np.asarray(gy)
    xmin, xmax, ymin, ymax = gx.min(), gx.max(), gy.min(), gy.max()
    interval = body.interval or nice_interval(max(xmax - xmin, ymax - ymin))
    nx = math.floor(xmin / interval)
    if (xmax - xmin) / interval > 200 or (ymax - ymin) / interval > 200:
        raise HTTPException(422, "Interval too small for the frame (more than 200 lines)")
    lines = []
    t = np.linspace(0, 1, body.samples)
    for i in range(nx, math.ceil(xmax / interval) + 1):
        x = i * interval
        if not (xmin <= x <= xmax):
            continue
        yy = ymin + (ymax - ymin) * t
        lo, la = inv.transform(np.full_like(yy, x), yy)
        lines.append({"axis": "x", "value": x, "coords": np.column_stack([lo, la]).round(9).tolist()})
    for j in range(math.floor(ymin / interval), math.ceil(ymax / interval) + 1):
        y = j * interval
        if not (ymin <= y <= ymax):
            continue
        xx = xmin + (xmax - xmin) * t
        lo, la = inv.transform(xx, np.full_like(xx, y))
        lines.append({"axis": "y", "value": y, "coords": np.column_stack([lo, la]).round(9).tolist()})
    info = describe(crs)
    clon, clat = (w + e) / 2, (s + n) / 2
    return {
        "crs": {"name": info.name, "code": info.auth, "units": info.units, "is_geographic": info.is_geographic},
        "interval": interval,
        "lines": lines,
        "centre": {"lon": clon, "lat": clat, **projection_properties(crs, clon, clat)},
    }


class PropsIn(BaseModel):
    crs: str
    lon: float = Field(..., ge=-180, le=180)
    lat: float = Field(..., ge=-90, le=90)


@router.post("/projection-properties")
def props(body: PropsIn):
    try:
        crs = parse_crs(body.crs)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    return projection_properties(crs, body.lon, body.lat)
