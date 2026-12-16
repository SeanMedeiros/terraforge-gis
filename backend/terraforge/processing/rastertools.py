"""Raster tools: focal (neighbourhood) statistics, polygonise and mosaic.

* Focal statistics: each output cell is a statistic of the input cells in a window (square or circle of radius r
  cells) centred on it. NoData cells inside the window are ignored; cells outside the raster count as NoData, so
  windows at the edges are partial. Sum, mean, count and standard deviation are computed by correlation with the
  window (scipy.ndimage.correlate); minimum and maximum by scipy.ndimage minimum/maximum filters; median and majority
  from the stack of the window's cells. The raster is processed in row blocks with a halo of r rows, which gives
  exactly the same result as processing it whole.
* Polygonise: connected cells with the same value become one polygon (rasterio.features.shapes, GDAL's
  polygonise algorithm), with 4- or 8-connectivity. NoData cells give no polygon. Only integer values (classes)
  are accepted: a continuous raster must be classified first (e.g. raster calculator, ``floor(A / 100)``).
* Mosaic: rasters are combined on the grid of the first one (A). The output extent is the union of the inputs,
  extended to whole cells of A's grid, so A's cells are copied without resampling. Inputs on another grid or CRS
  are warped onto it (stated in the warnings). Overlaps are resolved by the chosen rule: first, last, minimum,
  maximum or mean.
"""

from __future__ import annotations

import math
import uuid
import warnings
from typing import Literal

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.enums import Resampling
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from scipy import ndimage

from ..models import Dataset
from ..services.importers import _dataset_dir, write_cog
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .rasterops import MAX_CELLS_IN_MEMORY, _meta, _new_raster, _same_grid, _write_float

# ------------------------------------------------------------------ focal statistics

FocalStat = Literal["mean", "median", "min", "max", "range", "std", "sum", "count", "majority"]
LINEAR_STATS = {"mean", "sum", "std", "count", "min", "max", "range"}
MAX_RADIUS = 25
MAX_RADIUS_STACK = 10  # median / majority keep the window's cells in memory
STACK_BUDGET = 16_000_000  # cells x window size per block for median / majority


def footprint(shape: str, radius: int) -> np.ndarray:
    """Window of (2r+1) x (2r+1) cells; a circle keeps the cells whose centre is within r cell widths of the centre."""
    if radius < 1:
        raise ValueError("radius must be at least 1 cell")
    i, j = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    if shape == "square":
        return np.ones_like(i, dtype=bool)
    if shape == "circle":
        return (i * i + j * j) <= radius * radius + 1e-9
    raise ValueError(f"Unknown window shape {shape}")


def _stack(x: np.ndarray, fp: np.ndarray) -> np.ndarray:
    """(k, H, W) stack of the window's cells around each cell; NaN outside the array."""
    r = fp.shape[0] // 2
    H, W = x.shape
    p = np.full((H + 2 * r, W + 2 * r), np.nan)
    p[r:r + H, r:r + W] = x
    return np.stack([p[r + di:r + di + H, r + dj:r + dj + W] for di, dj in np.argwhere(fp) - r])


def _majority(s: np.ndarray) -> np.ndarray:
    """Most frequent value along axis 0, ignoring NaN; ties go to the smallest value."""
    s = np.sort(s, axis=0)  # NaN last
    best = np.zeros(s.shape[1:])
    val = np.full(s.shape[1:], np.nan)
    run = np.zeros(s.shape[1:])
    prev = np.full(s.shape[1:], np.nan)
    for k in range(s.shape[0]):
        cur = s[k]
        ok = ~np.isnan(cur)
        run = np.where(ok & (cur == prev), run + 1, np.where(ok, 1, 0))
        better = run > best  # strictly: an equal run of a larger value does not replace a smaller one
        best = np.where(better, run, best)
        val = np.where(better, cur, val)
        prev = cur
    return val


def focal(arr: np.ndarray, stat: str, fp: np.ndarray, min_count: int = 1, keep_nodata: bool = True) -> np.ndarray:
    """Focal statistic of ``arr`` (float, NaN = NoData) over the window ``fp``. Population std (ddof = 0)."""
    valid = np.isfinite(arr)
    k = fp.astype("float64")
    cnt = np.rint(ndimage.correlate(valid.astype("float64"), k, mode="constant", cval=0.0))
    with np.errstate(invalid="ignore", divide="ignore"):
        if stat in ("sum", "mean", "count"):
            s = ndimage.correlate(np.where(valid, arr, 0.0), k, mode="constant", cval=0.0)
            out = {"sum": s, "mean": s / cnt, "count": cnt}[stat]
        elif stat == "std":
            c = float(np.nanmean(arr)) if valid.any() else 0.0  # shift for numerical stability
            y = np.where(valid, arr - c, 0.0)
            s1 = ndimage.correlate(y, k, mode="constant", cval=0.0)
            s2 = ndimage.correlate(y * y, k, mode="constant", cval=0.0)
            out = np.sqrt(np.maximum(s2 / cnt - (s1 / cnt) ** 2, 0.0))
        elif stat in ("min", "max", "range"):
            mn = ndimage.minimum_filter(np.where(valid, arr, np.inf), footprint=fp, mode="constant", cval=np.inf)
            mx = ndimage.maximum_filter(np.where(valid, arr, -np.inf), footprint=fp, mode="constant", cval=-np.inf)
            out = {"min": mn, "max": mx, "range": mx - mn}[stat]
        elif stat == "median":
            out = np.nanmedian(_stack(arr, fp), axis=0) if valid.any() else np.full(arr.shape, np.nan)
        elif stat == "majority":
            out = _majority(_stack(arr, fp))
        else:
            raise ValueError(f"Unknown statistic {stat}")
    out = np.where(cnt >= max(1, min_count), out, np.nan)
    if keep_nodata:
        out = np.where(valid, out, np.nan)
    return out


class FocalParams(BaseModel):
    band: int = Field(1, ge=1)
    statistic: FocalStat = Field("mean", description="majority is for classes (integer values); std is the population standard deviation")
    shape: Literal["square", "circle"] = Field("square", description="circle: cells whose centre is within the radius")
    radius: int = Field(1, ge=1, le=MAX_RADIUS, description="In cells: 1 = 3 x 3 window, 2 = 5 x 5, …")
    min_valid: float = Field(0.0, ge=0, le=1, description="Minimum fraction of valid (not NoData) cells in the window; 0 = at least one")
    keep_nodata: bool = Field(True, description="NoData cells stay NoData (otherwise they are filled from their neighbours)")
    output_name: str | None = None


class FocalStatsOp(Operation):
    id = "raster.focal_stats"
    title = "Focal (neighbourhood) statistics"
    category = "Raster / Analysis"
    description = ("Each cell gets a statistic (mean, median, min, max, range, std, sum, count, majority) of the cells in a square or "
                   "circular window around it. NoData cells in the window are ignored; at the raster edges the window is partial.")
    inputs = [InputSpec("raster", "raster", "Raster")]
    Params = FocalParams
    output_kind = "raster"
    references = ["Tomlin, C.D. (1990). Geographic Information Systems and Cartographic Modeling. Prentice Hall (focal operations).",
                  "SciPy ndimage: correlate, minimum_filter, maximum_filter."]
    limitations = ["Output is float32 with NaN NoData.",
                   f"Radius up to {MAX_RADIUS} cells; up to {MAX_RADIUS_STACK} cells for median and majority.",
                   "The window is counted in cells: on a geographic (degree) grid it is not a fixed distance on the ground.",
                   "majority: ties go to the smallest value."]

    def validate(self, inputs, params) -> list[str]:
        m = _meta(inputs["raster"])
        if params.band > m.get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        if params.statistic in ("median", "majority") and params.radius > MAX_RADIUS_STACK:
            raise OperationValidationError(f"{params.statistic}: the radius is limited to {MAX_RADIUS_STACK} cells")
        w = []
        dt = (m.get("dtypes") or ["float32"])[params.band - 1] if m.get("dtypes") else "float32"
        if params.statistic == "majority" and dt.startswith("float"):
            w.append("majority counts equal values: it is meant for classes (integer values), not continuous data.")
        if params.statistic != "majority" and not dt.startswith("float") and (m.get("colorinterp") or [""])[0] in ("palette",):
            w.append("The raster looks categorical (palette): a mean or median of class codes has no meaning.")
        if CRS.from_wkt(inputs["raster"].crs_wkt).is_geographic:
            w.append("Geographic grid: the window is a number of cells, not a fixed distance on the ground.")
        return w

    def execute(self, ctx: ExecContext, params: FocalParams) -> list[Dataset]:
        r = ctx.inputs["raster"]
        fp = footprint(params.shape, params.radius)
        n_fp = int(fp.sum())
        min_count = max(1, math.ceil(params.min_valid * n_fp - 1e-9))
        rad = params.radius
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            H, W = src.height, src.width
            rows = 512 if params.statistic in LINEAR_STATS else max(1, min(512, STACK_BUDGET // max(1, W * n_fp)))
            prof = _write_float(src.profile, tmp, W, H, src.transform, src.crs)
            with rasterio.open(tmp, "w", **prof) as dst:
                for r0 in range(0, H, rows):
                    h = min(rows, H - r0)
                    a0, a1 = max(0, r0 - rad), min(H, r0 + h + rad)  # block with its halo
                    blk = src.read(params.band, window=Window(0, a0, W, a1 - a0), masked=True).astype("float64").filled(np.nan)
                    res = focal(blk, params.statistic, fp, min_count, params.keep_nodata)
                    dst.write(res[r0 - a0:r0 - a0 + h].astype("float32"), 1, window=Window(0, r0, W, h))
                    ctx.progress(0.9 * (r0 + h) / H, f"Rows {r0 + h}/{H}")
                dst.set_band_description(1, f"focal {params.statistic} ({params.shape}, r={rad})")
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        side = 2 * rad + 1
        return [_new_raster(ctx, out_id, cog, params.output_name or f"{r.name} — focal {params.statistic} {params.shape} {side}×{side}", self, params,
                            [str(r.id)], {"focal": {"statistic": params.statistic, "shape": params.shape, "radius_cells": rad, "window_cells": n_fp,
                                                    "min_valid_cells": min_count, "band": params.band}})]


# ------------------------------------------------------------------ polygonise

MAX_POLYGONS = 200_000


class PolygoniseParams(BaseModel):
    band: int = Field(1, ge=1)
    connectivity: Literal[4, 8] = Field(4, description="4: cells joined by edges only; 8: also by corners")
    field: str = Field("value", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,30}$", description="Name of the attribute holding the cell value")
    output_name: str | None = None


class PolygoniseOp(Operation):
    id = "raster.polygonise"
    title = "Polygonise (raster to polygons)"
    category = "Raster / Analysis"
    description = ("Connected cells with the same value become one polygon, with the value, the number of cells and the area. "
                   "For classes (integer values); NoData cells give no polygon.")
    inputs = [InputSpec("raster", "raster", "Raster of classes (integer values)")]
    Params = PolygoniseParams
    output_kind = "vector"
    references = ["GDAL GDALPolygonize (via rasterio.features.shapes): polygons follow cell edges exactly."]
    limitations = ["Polygon edges follow the cell edges (staircase); they are not smoothed.",
                   f"Up to {MAX_POLYGONS:,} polygons and {MAX_CELLS_IN_MEMORY:,} cells.",
                   "Continuous rasters must be classified first (e.g. raster calculator: floor(A / 100))."]

    def validate(self, inputs, params) -> list[str]:
        m = _meta(inputs["raster"])
        if params.band > m.get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        if m.get("width", 0) * m.get("height", 0) > MAX_CELLS_IN_MEMORY:
            raise OperationValidationError("Raster too large to polygonise in memory; clip or resample it first")
        return []

    def execute(self, ctx: ExecContext, params: PolygoniseParams) -> list[Dataset]:
        import geopandas as gpd
        from rasterio.features import shapes
        from shapely.geometry import shape

        from ..services.importers import _finish_vector_derived

        r = ctx.inputs["raster"]
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            a = src.read(params.band, masked=True)
            tr = src.transform
            crs = CRS.from_wkt(r.crs_wkt)
        valid = ~np.ma.getmaskarray(a)
        data = np.asarray(a.data)
        if np.issubdtype(data.dtype, np.floating):
            valid &= np.isfinite(data)
            v = data[valid]
            if v.size and not np.all(v == np.round(v)):
                raise OperationValidationError("The raster has non-integer values: polygonise needs classes. Classify it first, "
                                               "e.g. with the raster calculator: floor(A / 100)")
        if not valid.any():
            raise OperationValidationError("The band holds only NoData")
        vals = data[valid]
        if vals.min() < np.iinfo(np.int32).min or vals.max() > np.iinfo(np.int32).max:
            raise OperationValidationError("Values outside the 32-bit integer range")
        arr = np.where(valid, data, 0).astype("int32")
        ctx.progress(0.2, "Tracing polygons")
        recs = []
        cell = abs(tr.a * tr.e - tr.b * tr.d)
        for geom, val in shapes(arr, mask=valid, connectivity=params.connectivity, transform=tr):
            g = shape(geom)
            recs.append({params.field: int(val), "n_cells": int(round(g.area / cell)), "geometry": g})
            if len(recs) > MAX_POLYGONS:
                raise OperationValidationError(f"More than {MAX_POLYGONS:,} polygons: generalise the raster first (resample with 'mode', or focal majority)")
        gdf = gpd.GeoDataFrame(recs, geometry="geometry", crs=crs)
        if not crs.is_geographic:
            unit = crs.axis_info[0].unit_name if crs.axis_info else "unit"
            gdf["area"] = gdf.geometry.area
            if unit not in ("metre", "meter"):
                ctx.warnings.append(f"'area' is in square {unit}s of the raster CRS.")
        else:
            ctx.warnings.append("Geographic raster: no planar area is given (n_cells counts cells, which differ in ground area with latitude).")
        n_cls = len({rec[params.field] for rec in recs})
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed", source_format="derived",
                     name=params.output_name or f"{r.name} — polygons")
        return [_finish_vector_derived(ctx.db, ctx.project, nd, gdf, crs, "inherited", ctx.run_id,
                                       {"derived_from": str(r.id), "polygonise": {"band": params.band, "connectivity": params.connectivity,
                                                                                  "n_polygons": len(recs), "n_values": n_cls, "field": params.field}})]


# ------------------------------------------------------------------ mosaic

MosaicRule = Literal["first", "last", "min", "max", "mean"]


def snapped_union(t: Affine, bounds: list[tuple[float, float, float, float]]) -> tuple[Affine, int, int]:
    """Grid of transform ``t`` (north-up) covering all ``bounds`` (left, bottom, right, top), snapped outward to t's cells."""
    rx, ry = t.a, -t.e
    left = min(b[0] for b in bounds)
    bottom = min(b[1] for b in bounds)
    right = max(b[2] for b in bounds)
    top = max(b[3] for b in bounds)
    eps = 1e-6
    i0 = math.floor((left - t.c) / rx + eps)
    i1 = math.ceil((right - t.c) / rx - eps)
    j0 = math.floor((t.f - top) / ry + eps)
    j1 = math.ceil((t.f - bottom) / ry - eps)
    return Affine(rx, 0, t.c + i0 * rx, 0, -ry, t.f - j0 * ry), i1 - i0, j1 - j0


def combine(stack: list[np.ndarray], rule: str) -> np.ndarray:
    """Combine co-registered arrays (NaN = NoData) in input order."""
    s = np.stack(stack)
    ok = np.isfinite(s)
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN columns: handled below
        if rule == "first":
            idx = np.argmax(ok, axis=0)
            out = np.take_along_axis(s, idx[None], 0)[0]
        elif rule == "last":
            idx = s.shape[0] - 1 - np.argmax(ok[::-1], axis=0)
            out = np.take_along_axis(s, idx[None], 0)[0]
        elif rule == "min":
            out = np.nanmin(s, axis=0)
        elif rule == "max":
            out = np.nanmax(s, axis=0)
        elif rule == "mean":
            out = np.nanmean(s, axis=0)
        else:
            raise ValueError(f"Unknown rule {rule}")
    return np.where(ok.any(axis=0), out, np.nan)


class MosaicParams(BaseModel):
    rule: MosaicRule = Field("first", description="Where inputs overlap: first / last in the order A–F, minimum, maximum or mean")
    resampling: Literal["nearest", "bilinear", "cubic"] = Field("nearest", description="Only for inputs on another grid or CRS than A")
    output_name: str | None = None


class MosaicOp(Operation):
    id = "raster.mosaic"
    title = "Mosaic"
    category = "Raster / Analysis"
    description = ("Combines up to six rasters on the grid of A over the union of their extents. Overlaps: first, last, min, max or mean. "
                   "Inputs on another grid or CRS are warped onto A's grid.")
    inputs = [InputSpec("A", "raster", "Raster A (defines the grid and CRS)"), InputSpec("B", "raster", "Raster B")] + [
        InputSpec(v, "raster", f"Raster {v} (optional)", optional=True) for v in "CDEF"]
    Params = MosaicParams
    output_kind = "raster"
    references = ["Output grid: A's cell size and alignment, extended to the union of the inputs (whole cells)."]
    limitations = ["Output is float32 with NaN NoData.",
                   "Values are not levelled between inputs: differences in base level remain visible at the seams.",
                   f"Up to {MAX_CELLS_IN_MEMORY:,} output cells per band row block."]

    def _grid(self, inputs) -> tuple[Affine, int, int]:
        a = inputs["A"]
        crs_a = CRS.from_wkt(a.crs_wkt)
        bounds = []
        for v in "ABCDEF":
            if v not in inputs:
                continue
            ds = inputs[v]
            with rasterio.open(abs_from_data(ds.storage_path)) as src:
                b = src.bounds
                if CRS.from_wkt(ds.crs_wkt) != crs_a:
                    from rasterio.warp import transform_bounds

                    b = transform_bounds(src.crs, rasterio.crs.CRS.from_wkt(a.crs_wkt), *b, densify_pts=21)
                bounds.append(tuple(b))
                if v == "A":
                    t = src.transform
        if t.b or t.d or t.e >= 0:
            raise OperationValidationError("Raster A must be north-up (no rotation)")
        return snapped_union(t, bounds)

    def validate(self, inputs, params) -> list[str]:
        if len(inputs) < 2:
            raise OperationValidationError("Give at least two rasters")
        counts = {_meta(ds).get("count", 1) for ds in inputs.values()}
        if len(counts) > 1:
            raise OperationValidationError("All inputs must have the same number of bands")
        tr, W, H = self._grid(inputs)
        if W * H > 400_000_000:
            raise OperationValidationError(f"Output would have {W * H:,} cells")
        w = []
        crs_a = CRS.from_wkt(inputs["A"].crs_wkt)
        for v, ds in sorted(inputs.items()):
            if v == "A":
                continue
            if CRS.from_wkt(ds.crs_wkt) != crs_a:
                w.append(f"{v} ({ds.name}) is in another CRS: it will be reprojected onto A's grid with {params.resampling} resampling.")
            elif not self._aligned(inputs["A"], ds):
                w.append(f"{v} ({ds.name}) is not aligned with A's cells: it will be resampled onto A's grid ({params.resampling}).")
        return w

    @staticmethod
    def _aligned(a: Dataset, b: Dataset) -> bool:
        ta, tb = _meta(a).get("transform"), _meta(b).get("transform")
        if not ta or not tb:
            return False
        if abs(ta[0] - tb[0]) > 1e-9 * abs(ta[0]) or abs(ta[4] - tb[4]) > 1e-9 * abs(ta[4]) or ta[1] or ta[3] or tb[1] or tb[3]:
            return False
        fx = (tb[2] - ta[2]) / ta[0]
        fy = (tb[5] - ta[5]) / ta[4]
        return abs(fx - round(fx)) < 1e-6 and abs(fy - round(fy)) < 1e-6

    def execute(self, ctx: ExecContext, params: MosaicParams) -> list[Dataset]:
        order = [v for v in "ABCDEF" if v in ctx.inputs]
        tr, W, H = self._grid(ctx.inputs)
        a = ctx.inputs["A"]
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        srcs, vrts = [], []
        try:
            for v in order:
                s = rasterio.open(abs_from_data(ctx.inputs[v].storage_path))
                srcs.append(s)
                # every input, A included, is read through a VRT on the output grid: on A's own (aligned) grid this is
                # an exact copy of A's cells; elsewhere it is filled with NoData
                ds = ctx.inputs[v]
                on_a_grid = CRS.from_wkt(ds.crs_wkt) == CRS.from_wkt(a.crs_wkt) and (_same_grid(a, ds) or self._aligned(a, ds))
                rs = Resampling.nearest if v == "A" or on_a_grid else Resampling[params.resampling]
                vrts.append(WarpedVRT(s, crs=srcs[0].crs, transform=tr, width=W, height=H, resampling=rs,
                                      src_nodata=s.nodata, nodata=np.nan, dtype="float32"))
            count = srcs[0].count
            prof = _write_float(srcs[0].profile, tmp, W, H, tr, srcs[0].crs)
            prof["count"] = count
            with rasterio.open(tmp, "w", **prof) as dst:
                rows = max(1, min(512, MAX_CELLS_IN_MEMORY // max(1, W * len(vrts))))
                for r0 in range(0, H, rows):
                    h = min(rows, H - r0)
                    win = Window(0, r0, W, h)
                    for b in range(1, count + 1):
                        stack = [vr.read(b, window=win, masked=True).astype("float64").filled(np.nan) for vr in vrts]
                        dst.write(combine(stack, params.rule).astype("float32"), b, window=win)
                    ctx.progress(0.9 * (r0 + h) / H, f"Rows {r0 + h}/{H}")
                for i, ds_ in enumerate(srcs[0].descriptions):
                    if ds_:
                        dst.set_band_description(i + 1, ds_)
        finally:
            for x in vrts + srcs:
                x.close()
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        names = {v: ctx.inputs[v].name for v in order}
        return [_new_raster(ctx, out_id, cog, params.output_name or f"Mosaic ({params.rule}) of {len(order)} rasters", self, params,
                            [str(ctx.inputs[v].id) for v in order], {"mosaic": {"rule": params.rule, "inputs": names, "order": order,
                                                                               "resampling": params.resampling}})]


RASTER_TOOL_OPS = [FocalStatsOp, PolygoniseOp, MosaicOp]
