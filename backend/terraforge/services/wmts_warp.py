"""WMTS layers on tile grids other than Web Mercator, reprojected to Web Mercator tiles on the server.

The map canvas is Web Mercator (EPSG:3857), so MapLibre can draw a WMTS layer directly only when its tile matrix set is
the Web Mercator quad. For any other grid — a geographic grid such as CRS84 / EPSG:4326 (NASA GIBS), or a national
projected grid such as EPSG:2056 (swisstopo) or a UTM grid — each Web Mercator tile the map asks for is built here:

1. its extent is transformed to the grid's CRS (pyproj, densified edges);
2. the tile matrix whose pixel size best matches the requested resolution is chosen (the coarsest one at least as fine
   as the output, else the finest available);
3. the source tiles covering the extent are fetched (at most MAX_SOURCE_TILES), mosaicked, and
4. warped to the 256 × 256 Web Mercator tile with rasterio (GDAL), bilinear resampling on premultiplied alpha.

This is a resampling of images: pixel values are interpolated, so a reprojected layer is for display, not for reading
values. Grid geometry follows OGC 07-057r7 (WMTS 1.0) §6.1: pixel size = scale denominator × 0.28 mm ÷ metres per CRS
unit; the top-left corner is in the CRS's axis order; for a CRS in degrees, metres per unit = 2π·a/360 with `a` the
ellipsoid's semi-major axis (6 378 137 m for WGS 84, as in the standard's well-known scale sets).
"""

from __future__ import annotations

import contextvars
import io
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError as ProjCRSError

PIXEL_M = 0.00028  # standardized rendering pixel size (m)
OUT = 256  # output tile size (pixels)
MAX_SOURCE_TILES = 16  # per output tile
WEBMERC_HALF = 20037508.342789244


class WarpError(ValueError):
    pass


@dataclass
class Matrix:
    id: str
    scale: float
    res: float  # CRS units per pixel
    tlx: float  # top-left corner, easting / longitude
    tly: float  # top-left corner, northing / latitude
    tw: int
    th: int
    mw: int
    mh: int
    limits: tuple[int, int, int, int] | None = None  # min row, max row, min col, max col (from the layer)


@dataclass
class Grid:
    id: str
    crs_text: str
    crs: CRS
    matrices: list[Matrix]  # coarse to fine
    mpu: float  # metres per CRS unit
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "crs": self.crs_text, "mpu": self.mpu, "matrices": [m.__dict__ for m in self.matrices]}

    @classmethod
    def from_dict(cls, d: dict) -> Grid:
        crs = crs_from_ogc(d["crs"])
        ms = [Matrix(**{**m, "limits": tuple(m["limits"]) if m.get("limits") else None}) for m in d["matrices"]]
        return cls(d["id"], d["crs"], crs, ms, d["mpu"])


def _ln(tag) -> str:
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _t(el: ET.Element | None, name: str) -> str | None:
    if el is None:
        return None
    for c in el:
        if _ln(c.tag) == name:
            return (c.text or "").strip()
    return None


def crs_from_ogc(text: str) -> CRS:
    """A CRS from the forms used in capabilities: EPSG:n, urn:ogc:def:crs:EPSG:[version]:n, the OGC http URIs, and
    CRS84 (longitude, latitude)."""
    s = text.strip()
    if re.search(r"CRS:?84$", s, re.I):
        return CRS.from_user_input("OGC:CRS84")
    m = re.search(r"EPSG(?:/0/|:[\d.]*:|:|/)(\d+)$", s, re.I)
    try:
        return CRS.from_epsg(int(m.group(1))) if m else CRS.from_user_input(s)
    except ProjCRSError as exc:
        raise WarpError(f"Unknown CRS {s!r}") from exc


def metres_per_unit(crs: CRS) -> float:
    if crs.is_geographic:
        return 2 * math.pi * crs.ellipsoid.semi_major_metre / 360.0
    f = crs.axis_info[0].unit_conversion_factor if crs.axis_info else 1.0
    return float(f or 1.0)


def _northing_first(crs: CRS) -> bool:
    return bool(crs.axis_info) and crs.axis_info[0].direction.lower() in ("north", "south")


def parse_grid(tms: ET.Element) -> Grid:
    """A WMTS TileMatrixSet element as a Grid (top-left corners converted to easting, northing order)."""
    ident = _t(tms, "Identifier") or ""
    crs_text = _t(tms, "SupportedCRS") or ""
    crs = crs_from_ogc(crs_text)
    mpu = metres_per_unit(crs)
    swap = _northing_first(crs)
    warnings: list[str] = []
    matrices = []
    for tm in tms:
        if _ln(tm.tag) != "TileMatrix":
            continue
        try:
            a, b = (float(v) for v in (_t(tm, "TopLeftCorner") or "").split()[:2])
            scale = float(_t(tm, "ScaleDenominator") or "nan")
            tw, th = int(_t(tm, "TileWidth") or 256), int(_t(tm, "TileHeight") or 256)
            mw, mh = int(_t(tm, "MatrixWidth") or 0), int(_t(tm, "MatrixHeight") or 0)
        except ValueError as exc:
            raise WarpError(f"Tile matrix set {ident}: unreadable tile matrix ({exc})") from exc
        tlx, tly = (b, a) if swap else (a, b)
        if crs.is_geographic and swap and abs(tly) > 90.0001 and abs(a) <= 180 and abs(b) <= 90:
            # A server that wrote longitude first although the CRS lists latitude first (seen with EPSG:4326).
            tlx, tly = a, b
            if not warnings:
                warnings.append(f"Tile matrix set {ident}: the top-left corner is longitude first although {crs_text} "
                                "lists latitude first; read as longitude, latitude.")
        if not (scale > 0 and mw > 0 and mh > 0 and tw > 0 and th > 0):
            raise WarpError(f"Tile matrix set {ident}: tile matrix {_t(tm, 'Identifier')} has invalid sizes")
        matrices.append(Matrix(_t(tm, "Identifier") or "", scale, scale * PIXEL_M / mpu, tlx, tly, tw, th, mw, mh))
    if not matrices:
        raise WarpError(f"Tile matrix set {ident} has no tile matrices")
    matrices.sort(key=lambda m: -m.res)
    return Grid(ident, crs_text, crs, matrices, mpu, warnings)


def apply_limits(grid: Grid, link: ET.Element | None) -> Grid:
    """Restrict the matrices to the layer's TileMatrixSetLimits (and drop matrices the layer does not have)."""
    if link is None:
        return grid
    lims = {}
    for el in link.iter():
        if _ln(el.tag) == "TileMatrixLimits":
            try:
                lims[_t(el, "TileMatrix")] = (int(_t(el, "MinTileRow")), int(_t(el, "MaxTileRow")),
                                              int(_t(el, "MinTileCol")), int(_t(el, "MaxTileCol")))
            except (TypeError, ValueError):
                continue
    if not lims:
        return grid
    ms = []
    for m in grid.matrices:
        if m.id in lims:
            ms.append(Matrix(**{**m.__dict__, "limits": lims[m.id]}))
    return Grid(grid.id, grid.crs_text, grid.crs, ms or grid.matrices, grid.mpu, grid.warnings)


def zoom_range(grid: Grid, lat: float = 0.0) -> tuple[int, int]:
    """Web Mercator zoom levels worth requesting: from one level coarser than the coarsest matrix down to one finer
    than the finest (MapLibre overzooms beyond, without requests)."""
    c = max(math.cos(math.radians(max(-85.0, min(85.0, lat)))), 1e-6)
    z0 = 2 * WEBMERC_HALF / OUT * c  # ground metres per pixel at zoom 0 and this latitude

    def zoom(res_m: float) -> float:
        return math.log2(z0 / res_m)
    coarse = grid.matrices[0].res * grid.mpu
    fine = grid.matrices[-1].res * grid.mpu
    return max(0, math.floor(zoom(coarse)) - 1), min(22, max(0, math.ceil(zoom(fine)) + 1))


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    size = 2 * WEBMERC_HALF / 2 ** z
    return (-WEBMERC_HALF + x * size, WEBMERC_HALF - (y + 1) * size, -WEBMERC_HALF + (x + 1) * size, WEBMERC_HALF - y * size)


@dataclass
class Plan:
    matrix: Matrix
    cols: tuple[int, int]
    rows: tuple[int, int]
    src_bounds: tuple[float, float, float, float]


def plan_tile(grid: Grid, z: int, x: int, y: int) -> Plan | None:
    """Which matrix and source tiles cover Web Mercator tile z/x/y (None when the tile lies outside the grid)."""
    dst = tile_bounds(z, x, y)
    t = Transformer.from_crs(3857, grid.crs, always_xy=True)
    try:
        sb = t.transform_bounds(*dst, densify_pts=21)
    except Exception:  # noqa: BLE001  (pyproj raises several types for points outside the projection's domain)
        return None
    if not all(math.isfinite(v) for v in sb) or sb[2] <= sb[0] or sb[3] <= sb[1]:
        return None
    need = min((sb[2] - sb[0]) / OUT, (sb[3] - sb[1]) / OUT)  # source units per output pixel
    order = [i for i, m in enumerate(grid.matrices) if m.res <= need * 1.25] or [len(grid.matrices) - 1]
    start = order[0]
    # From the best-matching matrix towards coarser ones until the source tiles are few enough.
    for m in reversed(grid.matrices[:start + 1]):
        span_x, span_y = m.tw * m.res, m.th * m.res
        c0 = math.floor((sb[0] - m.tlx) / span_x)
        c1 = math.floor((sb[2] - m.tlx) / span_x - 1e-9)
        r0 = math.floor((m.tly - sb[3]) / span_y)
        r1 = math.floor((m.tly - sb[1]) / span_y - 1e-9)
        lo_r, hi_r, lo_c, hi_c = m.limits or (0, m.mh - 1, 0, m.mw - 1)
        c0, c1, r0, r1 = max(c0, lo_c), min(c1, hi_c), max(r0, lo_r), min(r1, hi_r)
        if c1 < c0 or r1 < r0:
            return None
        if (c1 - c0 + 1) * (r1 - r0 + 1) <= MAX_SOURCE_TILES:
            return Plan(m, (c0, c1), (r0, r1), sb)
    return None  # even the coarsest matrix would need too many tiles: draw nothing at this zoom


def render(grid: Grid, plan: Plan, z: int, x: int, y: int, get_tile) -> tuple[bytes | None, dict]:
    """The PNG of Web Mercator tile z/x/y, or None when it would be fully transparent. `get_tile(matrix_id, row, col)`
    returns the source tile's bytes, or None when the server has none there."""
    from PIL import Image
    from rasterio.crs import CRS as RioCRS
    from rasterio.transform import Affine, from_bounds
    from rasterio.warp import Resampling, reproject

    m = plan.matrix
    (c0, c1), (r0, r1) = plan.cols, plan.rows
    w, h = (c1 - c0 + 1) * m.tw, (r1 - r0 + 1) * m.th
    mosaic = np.zeros((4, h, w), dtype=np.uint8)
    jobs = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
    ctx = contextvars.copy_context()  # the active credential travels to the worker threads

    def one(rc):
        return rc, ctx.copy().run(get_tile, m.id, rc[0], rc[1])
    missing = 0
    with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
        for (r, c), data in pool.map(one, jobs):
            if not data:
                missing += 1
                continue
            try:
                img = Image.open(io.BytesIO(data)).convert("RGBA")
            except Exception as exc:  # noqa: BLE001
                raise WarpError(f"Source tile {m.id}/{r}/{c} is not an image: {exc}") from exc
            if img.size != (m.tw, m.th):
                img = img.resize((m.tw, m.th))
            a = np.asarray(img).transpose(2, 0, 1)
            oy, ox = (r - r0) * m.th, (c - c0) * m.tw
            mosaic[:, oy:oy + m.th, ox:ox + m.tw] = a
    info = {"matrix": m.id, "source_tiles": len(jobs), "missing": missing}
    if missing == len(jobs):
        return None, info
    # Premultiplied alpha, so transparent pixels do not darken the interpolated edges.
    alpha = mosaic[3].astype(np.float32) / 255.0
    src = mosaic.astype(np.float32)
    src[:3] *= alpha
    src_transform = Affine(m.res, 0, m.tlx + c0 * m.tw * m.res, 0, -m.res, m.tly - r0 * m.th * m.res)
    dst = np.zeros((4, OUT, OUT), dtype=np.float32)
    reproject(src, dst, src_transform=src_transform, src_crs=RioCRS.from_wkt(grid.crs.to_wkt()),
              dst_transform=from_bounds(*tile_bounds(z, x, y), OUT, OUT), dst_crs=RioCRS.from_epsg(3857),
              resampling=Resampling.bilinear, src_nodata=None, dst_nodata=None)
    a = dst[3]
    if not np.any(a > 0.5):
        return None, info
    rgb = np.where(a > 0, dst[:3] / np.maximum(a / 255.0, 1e-6), 0)
    out = np.concatenate([np.clip(rgb, 0, 255), np.clip(a, 0, 255)[None]], 0).round().astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(out.transpose(1, 2, 0), "RGBA").save(buf, "PNG")
    return buf.getvalue(), info
