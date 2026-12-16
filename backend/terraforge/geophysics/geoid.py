"""Geoid undulation N (height of the geoid above the ellipsoid) from a grid.

* Built-in: EGM96, 15-minute worldwide grid (NGA, public domain; ``data/us_nga_egm96_15.tif``, see data/README.md).
* Any other grid the user imports as a raster (EGM2008, a national model such as MAPGEO2015 …): its values must be
  N in metres; station coordinates are transformed to the raster's CRS.

Values are interpolated bilinearly between grid nodes (the pixel centres). On a global geographic grid the longitude
wraps around 180°. Points outside the grid, or next to a NoData node, get NaN.

With N, an orthometric height H (above the geoid) becomes the ellipsoidal height h = H + N, which the modern gravity
reduction uses for normal gravity and corrections (Li & Götze 2001; Hinze et al. 2005).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np
import rasterio
from pyproj import CRS

EGM96_FILE = Path(__file__).resolve().parent / "data" / "us_nga_egm96_15.tif"
EGM96_LABEL = "EGM96 (NGA 15′ grid, WGS 84 ellipsoid, tide-free)"


class GeoidError(ValueError):
    pass


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[np.ndarray, tuple, str, bool]:
    with rasterio.open(path) as src:
        a = src.read(1, masked=True).astype("float64").filled(np.nan)
        t = src.transform
        if t.b or t.d:
            raise GeoidError("The geoid grid must be north-up (no rotation)")
        crs = src.crs.to_wkt() if src.crs else CRS.from_epsg(4326).to_wkt()
    c = CRS.from_wkt(crs)
    wraps = bool(c.is_geographic and abs(a.shape[1] * t.a - 360.0) < 1e-6)
    a.setflags(write=False)
    return a, (t.a, t.c, t.e, t.f), crs, wraps


def bilinear_nodes(a: np.ndarray, tr: tuple, x, y, wraps: bool = False) -> np.ndarray:
    """Bilinear interpolation between pixel centres of grid ``a`` (transform (a, c, e, f)) at x, y (grid CRS)."""
    ra, rc, re, rf = tr
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    col = (x - rc) / ra - 0.5
    row = (y - rf) / re - 0.5
    H, W = a.shape
    if wraps:
        col = np.mod(col, W)
    c0 = np.floor(col).astype(int)
    r0 = np.floor(row).astype(int)
    fc, fr = col - c0, row - r0
    c1 = (c0 + 1) % W if wraps else c0 + 1
    # a point exactly on the last row/column is on a node
    c1 = np.where(~wraps & (c0 == W - 1) & (fc < 1e-9), c0, c1)
    r1 = np.where((r0 == H - 1) & (fr < 1e-9), r0, r0 + 1)
    inside = (r0 >= 0) & (r1 <= H - 1) & (c0 >= 0) & (np.asarray(c1) <= W - 1) & np.isfinite(col) & np.isfinite(row)
    out = np.full(np.shape(x), np.nan)
    if inside.any():
        i0, i1, j0, j1 = r0[inside], r1[inside], c0[inside], np.asarray(c1)[inside]
        u, v = fc[inside], fr[inside]
        out[inside] = (a[i0, j0] * (1 - u) * (1 - v) + a[i0, j1] * u * (1 - v) + a[i1, j0] * (1 - u) * v + a[i1, j1] * u * v)
    return out


def undulation(lon, lat, path: str | Path | None = None) -> np.ndarray:
    """Geoid undulation N (m) at WGS 84 longitudes/latitudes from the grid at ``path`` (default: built-in EGM96)."""
    p = str(path or EGM96_FILE)
    if not Path(p).exists():
        raise GeoidError(f"Geoid grid not found: {p}")
    a, tr, crs_wkt, wraps = _load(p)
    crs = CRS.from_wkt(crs_wkt)
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    if crs.is_geographic:
        x, y = lon, lat  # a geographic grid is addressed in degrees (datum shifts are far below the grid accuracy)
        if not wraps:
            x = np.where(x < tr[1], x + 360.0, x) if tr[1] + a.shape[1] * tr[0] > 180.0 else x
    else:
        from pyproj import Transformer

        x, y = Transformer.from_crs(CRS.from_epsg(4326), crs, always_xy=True).transform(lon, lat)
    return bilinear_nodes(a, tr, x, y, wraps)


__all__ = ["EGM96_FILE", "EGM96_LABEL", "GeoidError", "bilinear_nodes", "undulation"]
