"""General raster operations: calculator, clip by polygons, resample, contours, zonal statistics.

* Calculator: the expression is parsed into a Python AST and evaluated node by node with NumPy; only arithmetic,
  comparisons, boolean logic, a fixed list of functions and the variables A–F (band 1) or A_2… (band n) are
  accepted — nothing is passed to ``eval``. Inputs on a different grid are warped onto A's grid (true
  reprojection with the chosen resampling) and this is stated in the warnings.
* Clip: cells whose centre lies outside every polygon (or touched by none, with ``all_touched``) become NoData.
* Resample: GDAL warp to a new cell size in the same CRS; the grid origin is kept.
* Contours: marching squares (scikit-image ``find_contours``) with linear interpolation between cell centres;
  NoData cells are excluded by a mask; no smoothing.
* Zonal statistics: per polygon, cells whose centre is inside (or touched, with ``all_touched``) and not NoData.
"""

from __future__ import annotations

import ast
import math
import re
import uuid
from typing import Literal

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window

from ..models import Dataset
from ..services.importers import _dataset_dir, register_raster, write_cog
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError

BLOCK_ROWS = 512
MAX_CELLS_IN_MEMORY = 60_000_000

# ------------------------------------------------------------------ safe expression evaluation

FUNCS = {
    "sqrt": np.sqrt, "log": np.log, "log10": np.log10, "exp": np.exp, "abs": np.abs, "sin": np.sin, "cos": np.cos, "tan": np.tan,
    "arcsin": np.arcsin, "arccos": np.arccos, "arctan": np.arctan, "arctan2": np.arctan2, "minimum": np.minimum, "maximum": np.maximum,
    "where": np.where, "clip": np.clip, "floor": np.floor, "ceil": np.ceil, "round": np.round, "degrees": np.degrees, "radians": np.radians,
    "isnan": np.isnan,
}
CONSTS = {"pi": math.pi, "e": math.e, "nan": float("nan")}
VAR_RE = re.compile(r"^([A-F])(?:_([1-9][0-9]?))?$")
_BIN = {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.true_divide, ast.Pow: np.power, ast.Mod: np.mod,
        ast.FloorDiv: np.floor_divide}
_CMP = {ast.Lt: np.less, ast.LtE: np.less_equal, ast.Gt: np.greater, ast.GtE: np.greater_equal, ast.Eq: np.equal, ast.NotEq: np.not_equal}


class ExpressionError(ValueError):
    pass


def parse_expression(expr: str) -> tuple[ast.Expression, set[tuple[str, int]]]:
    """Parse and check an expression; return the tree and the (input, band) variables it uses."""
    if not expr or len(expr) > 1000:
        raise ExpressionError("Expression must have 1–1000 characters")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"Syntax error at column {exc.offset}: {exc.msg}") from exc
    used: set[tuple[str, int]] = set()
    n = 0
    for node in ast.walk(tree):
        n += 1
        if isinstance(node, ast.Expression | ast.Load):
            continue
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _BIN:
                raise ExpressionError(f"Operator {type(node.op).__name__} is not allowed")
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.USub | ast.UAdd | ast.Not):
                raise ExpressionError(f"Operator {type(node.op).__name__} is not allowed")
        elif isinstance(node, ast.Compare):
            if any(type(o) not in _CMP for o in node.ops):
                raise ExpressionError("Only <, <=, >, >=, ==, != comparisons are allowed")
        elif isinstance(node, ast.BoolOp):
            pass
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS or node.keywords:
                name = getattr(node.func, "id", "?")
                raise ExpressionError(f"Function '{name}' is not allowed (allowed: {', '.join(sorted(FUNCS))})")
        elif isinstance(node, ast.Name):
            if node.id in FUNCS or node.id in CONSTS:
                continue
            m = VAR_RE.match(node.id)
            if not m:
                raise ExpressionError(f"Unknown name '{node.id}': use A–F (band 1) or A_2 for band 2, constants pi, e, nan")
            used.add((m.group(1), int(m.group(2) or 1)))
        elif isinstance(node, ast.Constant):
            if not isinstance(node.value, int | float) or isinstance(node.value, bool):
                raise ExpressionError("Only numeric constants are allowed")
        elif isinstance(node, ast.boolop | ast.cmpop | ast.operator | ast.unaryop):
            continue
        else:
            raise ExpressionError(f"'{type(node).__name__}' is not allowed in expressions")
    if n > 400:
        raise ExpressionError("Expression too complex")
    if not used:
        raise ExpressionError("The expression uses no input raster")
    return tree, used


def evaluate(tree: ast.Expression, env: dict[str, np.ndarray]) -> np.ndarray:
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in CONSTS:
                return CONSTS[node.id]
            m = VAR_RE.match(node.id)
            return env[f"{m.group(1)}_{int(m.group(2) or 1)}"]
        if isinstance(node, ast.BinOp):
            return _BIN[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            return np.negative(v) if isinstance(node.op, ast.USub) else (np.logical_not(v) if isinstance(node.op, ast.Not) else v)
        if isinstance(node, ast.Compare):
            left, out = ev(node.left), None
            for op, comp in zip(node.ops, node.comparators):
                right = ev(comp)
                r = _CMP[type(op)](left, right)
                out = r if out is None else np.logical_and(out, r)
                left = right
            return out
        if isinstance(node, ast.BoolOp):
            vals = [ev(v) for v in node.values]
            f = np.logical_and if isinstance(node.op, ast.And) else np.logical_or
            out = vals[0]
            for v in vals[1:]:
                out = f(out, v)
            return out
        if isinstance(node, ast.Call):
            return FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise ExpressionError(f"Unsupported node {type(node).__name__}")

    with np.errstate(all="ignore"):
        return np.asarray(ev(tree), dtype=np.float64)


# ------------------------------------------------------------------ helpers


def _meta(ds: Dataset) -> dict:
    return ds.metadata_ or {}


def _same_grid(a: Dataset, b: Dataset) -> bool:
    ma, mb = _meta(a), _meta(b)
    if (ma.get("width"), ma.get("height")) != (mb.get("width"), mb.get("height")):
        return False
    if not np.allclose(ma.get("transform", [0] * 6), mb.get("transform", [1] * 6), rtol=0, atol=1e-9 * max(1.0, abs(ma.get("transform", [1])[0]))):
        return False
    return CRS.from_wkt(a.crs_wkt) == CRS.from_wkt(b.crs_wkt)


def _new_raster(ctx: ExecContext, out_id, path, name: str, op: Operation, params: BaseModel, inputs: list[str], extra: dict) -> Dataset:
    ds = Dataset(id=out_id, project_id=ctx.project.id, kind="raster", data_status="processed", name=name, source_format="derived", crs_origin="inherited")
    return register_raster(ctx.db, ctx.project, ds, path, operation=op.id, params=params.model_dump(), inputs=inputs, run_id=ctx.run_id,
                           extra_meta={"derived_from": inputs[0], "operation": op.id, **extra})


def _write_float(src_profile: dict, path, width: int, height: int, transform, crs) -> dict:
    prof = {k: v for k, v in src_profile.items() if k not in ("photometric", "interleave", "blockxsize", "blockysize", "tiled")}
    prof.update(driver="GTiff", count=1, dtype="float32", nodata=float("nan"), width=width, height=height, transform=transform, crs=crs,
                compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
    return prof


# ------------------------------------------------------------------ calculator


class CalcParams(BaseModel):
    expression: str = Field(..., min_length=1, max_length=1000,
                            description="e.g. (A - B) / (A + B), where(A > 1000, 1, 0), sqrt(A_1**2 + A_2**2); A–F = band 1, A_2 = band 2")
    resampling: Literal["nearest", "bilinear", "cubic"] = Field("nearest", description="Used only to bring inputs on another grid onto A's grid")
    output_name: str | None = None


class RasterCalculatorOp(Operation):
    id = "raster.calculator"
    title = "Raster calculator"
    category = "Raster / Analysis"
    description = ("Cell-by-cell expression of up to six rasters (A–F) on the grid of A: arithmetic, comparisons (1/0), and/or/not, "
                   f"functions {', '.join(sorted(FUNCS))}. NoData in any input gives NoData; division by zero gives NoData.")
    inputs = [InputSpec("A", "raster", "Raster A (defines the output grid)")] + [
        InputSpec(v, "raster", f"Raster {v} (optional)", optional=True) for v in "BCDEF"]
    Params = CalcParams
    output_kind = "raster"
    references = ["Tomlin, C.D. (1990). Geographic Information Systems and Cartographic Modeling. Prentice Hall (map algebra)."]
    limitations = ["Output is float32 with NaN NoData.", "Inputs on another grid are resampled onto A's grid (stated in the warnings).",
                   "Units are not tracked: the expression is responsible for unit consistency."]

    def validate(self, inputs, params) -> list[str]:
        try:
            _tree, used = parse_expression(params.expression)
        except ExpressionError as exc:
            raise OperationValidationError(str(exc)) from exc
        w = []
        for v, band in sorted(used):
            if v not in inputs:
                raise OperationValidationError(f"The expression uses {v} but no raster {v} is selected")
            cnt = _meta(inputs[v]).get("count", 1)
            if band > cnt:
                raise OperationValidationError(f"{v}_{band}: raster {v} has {cnt} band(s)")
        for v, ds in inputs.items():
            if v != "A" and v in {u for u, _ in used} and not _same_grid(inputs["A"], ds):
                w.append(f"{v} ({ds.name}) is not on A's grid: it will be warped onto A's grid with {params.resampling} resampling.")
        unused = sorted(set(inputs) - {u for u, _ in used})
        if unused:
            w.append(f"Selected but unused: {', '.join(unused)}.")
        return w

    def execute(self, ctx: ExecContext, params: CalcParams) -> list[Dataset]:
        tree, used = parse_expression(params.expression)
        a = ctx.inputs["A"]
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        n_div = 0
        opened = {}
        try:
            with rasterio.open(abs_from_data(a.storage_path)) as ra:
                H, W = ra.height, ra.width
                for v in sorted({u for u, _ in used}):
                    ds = ctx.inputs[v]
                    src = rasterio.open(abs_from_data(ds.storage_path))
                    opened[v] = src if v == "A" or _same_grid(a, ds) else WarpedVRT(src, crs=ra.crs, transform=ra.transform, width=W, height=H,
                                                                                    resampling=Resampling[params.resampling])
                    if v != "A" and opened[v] is not src:
                        opened[f"_{v}"] = src
                prof = _write_float(ra.profile, tmp, W, H, ra.transform, ra.crs)
                with rasterio.open(tmp, "w", **prof) as dst:
                    for r0 in range(0, H, BLOCK_ROWS):
                        win = Window(0, r0, W, min(BLOCK_ROWS, H - r0))
                        env = {}
                        for v, band in used:
                            arr = opened[v].read(band, window=win, masked=True)
                            env[f"{v}_{band}"] = arr.astype("float64").filled(np.nan)
                        out = evaluate(tree, env)
                        out = np.broadcast_to(out, (win.height, W)).astype("float64")
                        bad = ~np.isfinite(out) & ~np.isnan(out)
                        n_div += int(bad.sum())
                        out = np.where(np.isfinite(out), out, np.nan)
                        dst.write(out.astype("float32"), 1, window=win)
                        ctx.progress(0.9 * (r0 + win.height) / H, f"Rows {r0 + win.height}/{H}")
                    dst.set_band_description(1, params.expression)
        finally:
            for s in opened.values():
                s.close()
        if n_div:
            ctx.warnings.append(f"{n_div:,} cell(s) gave ±infinity (e.g. division by zero) and were set to NoData.")
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        names = {v: ctx.inputs[v].name for v in sorted({u for u, _ in used})}
        return [_new_raster(ctx, out_id, cog, params.output_name or f"Calc: {params.expression[:60]}", self, params,
                            [str(ctx.inputs[v].id) for v in sorted({u for u, _ in used})],
                            {"calculator": {"expression": params.expression, "variables": names}})]


# ------------------------------------------------------------------ clip


class ClipParams(BaseModel):
    band: int | None = Field(None, ge=1, description="Single band to keep (default: all bands)")
    crop: bool = Field(True, description="Crop the output to the polygons' extent")
    all_touched: bool = Field(False, description="Keep every cell touched by a polygon (default: cell centre inside)")
    nodata: float | None = Field(None, description="NoData value for integer rasters that have none")
    output_name: str | None = None


class ClipOp(Operation):
    id = "raster.clip"
    title = "Clip raster by polygons"
    category = "Raster / Analysis"
    description = "Sets cells outside the polygons to NoData and optionally crops to their extent. Polygons are transformed to the raster CRS."
    inputs = [InputSpec("raster", "raster", "Raster to clip"), InputSpec("mask", "vector", "Polygon layer", ["Polygon", "MultiPolygon"])]
    Params = ClipParams
    output_kind = "raster"
    references = ["GDAL/rasterio rasterisation: a cell is inside when its centre is inside (or touched, with all_touched)."]
    limitations = ["The clipped window is processed in memory (up to 60 million cells per band)."]

    def validate(self, inputs, params) -> list[str]:
        r = inputs["raster"]
        m = _meta(r)
        if params.band and params.band > m.get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        dt = (m.get("dtypes") or ["float32"])[0]
        nod = (m.get("nodata") or [None])[0]
        if not dt.startswith("float") and nod is None and params.nodata is None:
            raise OperationValidationError(f"The raster is {dt} without NoData: give a NoData value for the cells outside the polygons")
        return []

    def execute(self, ctx: ExecContext, params: ClipParams) -> list[Dataset]:
        from rasterio.mask import mask as rio_mask

        from ..services.export import dataset_gdf

        r, mk = ctx.inputs["raster"], ctx.inputs["mask"]
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            gdf = dataset_gdf(ctx.db, mk, CRS.from_wkt(r.crs_wkt))
            geoms = [g for g in gdf.geometry if g is not None and not g.is_empty]
            if not geoms:
                raise OperationValidationError("The mask layer has no polygons")
            nod = src.nodata if src.nodata is not None else (float("nan") if src.dtypes[0].startswith("float") else params.nodata)
            idx = [params.band] if params.band else None
            try:
                arr, tr = rio_mask(src, geoms, crop=params.crop, all_touched=params.all_touched, nodata=nod, filled=True, indexes=idx)
            except ValueError as exc:
                raise OperationValidationError(f"The polygons do not overlap the raster ({exc})") from exc
            if arr.ndim == 2:
                arr = arr[None]
            if arr[0].size > MAX_CELLS_IN_MEMORY:
                raise OperationValidationError("Clipped window too large for in-memory processing")
            prof = {k: v for k, v in src.profile.items() if k not in ("photometric", "interleave", "blockxsize", "blockysize", "tiled")}
            prof.update(driver="GTiff", count=arr.shape[0], height=arr.shape[1], width=arr.shape[2], transform=tr, nodata=nod, compress="DEFLATE")
            descs = [src.descriptions[(params.band or i + 1) - 1] for i in range(arr.shape[0])]
            colorinterp = src.colorinterp if not params.band else None
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        with rasterio.open(tmp, "w", **prof) as dst:
            dst.write(arr)
            for i, ds_ in enumerate(descs):
                if ds_:
                    dst.set_band_description(i + 1, ds_)
            if colorinterp and len(colorinterp) == arr.shape[0]:
                dst.colorinterp = colorinterp
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        return [_new_raster(ctx, out_id, cog, params.output_name or f"{r.name} — clipped by {mk.name}", self, params, [str(r.id), str(mk.id)],
                            {"clip": {"mask": mk.name, "n_polygons": len(geoms)}})]


# ------------------------------------------------------------------ resample


class ResampleParams(BaseModel):
    resolution: float = Field(..., gt=0, description="New cell size in the raster CRS units")
    method: Literal["nearest", "bilinear", "cubic", "cubic_spline", "lanczos", "average", "mode", "min", "max", "med"] = Field(
        "average", description="average/mode/min/max/med for coarsening; bilinear/cubic for smooth refinement; nearest for categories")
    output_name: str | None = None


class ResampleOp(Operation):
    id = "raster.resample"
    title = "Resample (change cell size)"
    category = "Raster / Analysis"
    description = "Warps the raster to a new cell size in the same CRS, keeping the grid origin (top-left corner)."
    inputs = [InputSpec("raster", "raster", "Raster to resample")]
    Params = ResampleParams
    output_kind = "raster"
    references = ["GDAL warp resampling kernels (gdalwarp -r)."]
    limitations = ["Refining (smaller cells) interpolates; it does not add information.", "Use nearest or mode for categorical rasters."]

    def validate(self, inputs, params) -> list[str]:
        m = _meta(inputs["raster"])
        t = m.get("transform", [1, 0, 0, 0, -1, 0])
        res = abs(t[0])
        n = math.ceil(m.get("width", 1) * res / params.resolution) * math.ceil(m.get("height", 1) * abs(t[4]) / params.resolution)
        if n > 400_000_000:
            raise OperationValidationError(f"Output would have {n:,} cells")
        w = []
        if params.resolution < res:
            w.append(f"Refining from {res:g} to {params.resolution:g}: interpolation adds no information.")
        if params.resolution > res and params.method in ("nearest", "bilinear", "cubic"):
            w.append(f"Coarsening with '{params.method}' samples rather than aggregates; 'average' (continuous) or 'mode' (categories) are usually preferable.")
        return w

    def execute(self, ctx: ExecContext, params: ResampleParams) -> list[Dataset]:
        from rasterio.transform import Affine

        r = ctx.inputs["raster"]
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            t = src.transform
            W = math.ceil(src.width * abs(t.a) / params.resolution)
            H = math.ceil(src.height * abs(t.e) / params.resolution)
            nt = Affine(params.resolution, 0, t.c, 0, -params.resolution, t.f)
            with WarpedVRT(src, crs=src.crs, transform=nt, width=W, height=H, resampling=Resampling[params.method]) as vrt:
                prof = {k: v for k, v in src.profile.items() if k not in ("photometric", "interleave", "blockxsize", "blockysize", "tiled")}
                prof.update(driver="GTiff", width=W, height=H, transform=nt, compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256, BIGTIFF="IF_SAFER")
                with rasterio.open(tmp, "w", **prof) as dst:
                    for r0 in range(0, H, BLOCK_ROWS):
                        win = Window(0, r0, W, min(BLOCK_ROWS, H - r0))
                        dst.write(vrt.read(window=win), window=win)
                        ctx.progress(0.9 * (r0 + win.height) / H, f"Rows {r0 + win.height}/{H}")
                    for i, ds_ in enumerate(src.descriptions):
                        if ds_:
                            dst.set_band_description(i + 1, ds_)
                    dst.colorinterp = src.colorinterp
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        return [_new_raster(ctx, out_id, cog, params.output_name or f"{r.name} — {params.resolution:g} ({params.method})", self, params, [str(r.id)],
                            {"resample": {"from": abs(_meta(r).get("transform", [1])[0]), "to": params.resolution, "method": params.method}})]


# ------------------------------------------------------------------ contours


def contour_lines(arr: np.ndarray, transform, levels) -> list[tuple[float, np.ndarray]]:
    """Contour polylines in map coordinates for each level (marching squares between cell centres)."""
    from skimage.measure import find_contours

    valid = np.isfinite(arr)
    filled = np.where(valid, arr, np.nanmin(arr) if valid.any() else 0)
    out = []
    for lev in levels:
        for c in find_contours(filled, level=lev, mask=valid):
            if len(c) < 2:
                continue
            rows, cols = c[:, 0] + 0.5, c[:, 1] + 0.5
            x = transform.c + cols * transform.a + rows * transform.b
            y = transform.f + cols * transform.d + rows * transform.e
            out.append((float(lev), np.column_stack([x, y])))
    return out


class ContourParams(BaseModel):
    band: int = Field(1, ge=1, description="Raster band used")
    interval: float | None = Field(None, gt=0, description="Contour interval (raster units)")
    base: float = Field(0.0, description="Contours are base + k·interval")
    levels: str | None = Field(None, max_length=2000, description="Explicit levels, comma-separated (overrides the interval)")
    index_every: int = Field(5, ge=0, le=100, description="Every n-th contour (counted from base) is an index contour; 0 = none")
    output_name: str | None = None


class ContourOp(Operation):
    id = "raster.contours"
    title = "Contours"
    category = "Raster / Analysis"
    description = "Contour lines by marching squares with linear interpolation between cell centres; NoData areas are not crossed; no smoothing."
    inputs = [InputSpec("raster", "raster", "Raster (e.g. DEM, anomaly grid)")]
    Params = ContourParams
    output_kind = "vector"
    references = ["Lorensen, W.E. & Cline, H.E. (1987). Marching cubes: a high resolution 3D surface construction algorithm. SIGGRAPH 21(4), 163-169 (2-D case).",
                  "scikit-image measure.find_contours."]
    limitations = ["Lines are as accurate as linear interpolation between cell centres; they are not smoothed.",
                   f"The band is processed in memory (up to {MAX_CELLS_IN_MEMORY:,} cells)."]

    def _levels(self, params, lo: float, hi: float) -> list[float]:
        if params.levels:
            try:
                lv = sorted({float(v) for v in params.levels.replace(";", ",").split(",") if v.strip()})
            except ValueError as exc:
                raise OperationValidationError("Levels must be numbers separated by commas") from exc
            return [v for v in lv if lo <= v <= hi]
        if not params.interval:
            raise OperationValidationError("Give an interval or explicit levels")
        k0 = math.ceil((lo - params.base) / params.interval)
        k1 = math.floor((hi - params.base) / params.interval)
        if k1 - k0 + 1 > 1000:
            raise OperationValidationError(f"{k1 - k0 + 1} levels: increase the interval")
        return [params.base + k * params.interval for k in range(k0, k1 + 1)]

    def validate(self, inputs, params) -> list[str]:
        m = _meta(inputs["raster"])
        if params.band > m.get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        if m.get("width", 0) * m.get("height", 0) > MAX_CELLS_IN_MEMORY:
            raise OperationValidationError("Raster too large for contouring in memory; resample or clip it first")
        st = (m.get("stats") or [{}])[params.band - 1] if m.get("stats") else {}
        if st.get("min") is not None:
            lv = self._levels(params, st["min"], st["max"])
            if not lv:
                raise OperationValidationError(f"No level between the raster minimum {st['min']:g} and maximum {st['max']:g}")
            return [f"{len(lv)} contour level(s) from {lv[0]:g} to {lv[-1]:g}."]
        if not (params.interval or params.levels):
            raise OperationValidationError("Give an interval or explicit levels")
        return []

    def execute(self, ctx: ExecContext, params: ContourParams) -> list[Dataset]:
        import geopandas as gpd
        from shapely.geometry import LineString

        from ..services.importers import _finish_vector_derived

        r = ctx.inputs["raster"]
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            arr = src.read(params.band, masked=True).astype("float64").filled(np.nan)
            tr = src.transform
        if not np.isfinite(arr).any():
            raise OperationValidationError("The band holds only NoData")
        levels = self._levels(params, float(np.nanmin(arr)), float(np.nanmax(arr)))
        ctx.progress(0.2, f"{len(levels)} levels")
        lines = contour_lines(arr, tr, levels)
        recs = []
        for lev, xy in lines:
            k = round((lev - params.base) / params.interval) if params.interval and not params.levels else None
            recs.append({"elev": lev, "index": bool(params.index_every and k is not None and k % params.index_every == 0),
                         "closed": bool(np.allclose(xy[0], xy[-1])), "geometry": LineString(xy)})
        if not recs:
            raise OperationValidationError("No contour line produced")
        gdf = gpd.GeoDataFrame(recs, geometry="geometry", crs=CRS.from_wkt(r.crs_wkt))
        default = f"{r.name} — contours {params.interval:g}" if params.interval and not params.levels else f"{r.name} — contours"
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed", source_format="derived",
                     name=params.output_name or default)
        return [_finish_vector_derived(ctx.db, ctx.project, nd, gdf, CRS.from_wkt(r.crs_wkt), "inherited", ctx.run_id,
                                       {"derived_from": str(r.id), "contours": {"levels": levels[:200], "n_levels": len(levels), "interval": params.interval,
                                                                               "base": params.base, "band": params.band}})]


# ------------------------------------------------------------------ zonal statistics


class ZonalParams(BaseModel):
    band: int = Field(1, ge=1, description="Raster band used")
    all_touched: bool = Field(False, description="Use every cell touched by the polygon (default: cell centre inside)")
    prefix: str = Field("zs_", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,10}$", description="Prefix of the statistics fields added to the polygons (zs_mean, zs_std, …)")
    output_name: str | None = None


def zonal_stats(arr: np.ndarray, valid: np.ndarray) -> dict:
    v = arr[valid]
    if not v.size:
        return {"count": 0, "mean": None, "std": None, "min": None, "max": None, "median": None, "sum": None}
    return {"count": int(v.size), "mean": float(v.mean()), "std": float(v.std(ddof=0)), "min": float(v.min()), "max": float(v.max()),
            "median": float(np.median(v)), "sum": float(v.sum())}


class ZonalStatsOp(Operation):
    id = "raster.zonal_stats"
    title = "Zonal statistics"
    category = "Raster / Analysis"
    description = "Statistics of a raster band inside each polygon (count, mean, std, min, max, median, sum, NoData cells), as a new polygon layer."
    inputs = [InputSpec("raster", "raster", "Raster with the values"), InputSpec("zones", "vector", "Polygon layer (zones)", ["Polygon", "MultiPolygon"])]
    Params = ZonalParams
    output_kind = "vector"
    references = ["Cell selection by rasterisation (cell centre inside, or touched)."]
    limitations = ["Cells are not weighted by the fraction covered by the polygon.", "Polygons are transformed to the raster CRS."]

    def validate(self, inputs, params) -> list[str]:
        if params.band > _meta(inputs["raster"]).get("count", 1):
            raise OperationValidationError(f"Band {params.band} does not exist")
        return []

    def execute(self, ctx: ExecContext, params: ZonalParams) -> list[Dataset]:
        from rasterio.features import geometry_mask, geometry_window

        from ..services.export import dataset_gdf
        from ..services.importers import _finish_vector_derived

        r, z = ctx.inputs["raster"], ctx.inputs["zones"]
        rcrs = CRS.from_wkt(r.crs_wkt)
        zcrs = CRS.from_wkt(z.crs_wkt)
        gdf = dataset_gdf(ctx.db, z)
        geoms_r = gdf.to_crs(rcrs).geometry if zcrs != rcrs else gdf.geometry
        p = params.prefix
        rows = {k: [] for k in ("count", "nodata", "mean", "std", "min", "max", "median", "sum")}
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            for i, g in enumerate(geoms_r):
                if g is None or g.is_empty:
                    st, nn = zonal_stats(np.array([]), np.array([], bool)), 0
                else:
                    try:
                        win = geometry_window(src, [g], boundless=False)
                    except Exception:  # noqa: BLE001 - polygon outside the raster
                        win = None
                    if win is None or win.width == 0 or win.height == 0:
                        st, nn = zonal_stats(np.array([]), np.array([], bool)), 0
                    else:
                        a = src.read(params.band, window=win, masked=True)
                        inside = ~geometry_mask([g], out_shape=a.shape, transform=src.window_transform(win), all_touched=params.all_touched)
                        data = a.astype("float64").filled(np.nan)
                        valid = inside & np.isfinite(data)
                        st, nn = zonal_stats(data, valid), int((inside & ~np.isfinite(data)).sum())
                for k in rows:
                    rows[k].append(nn if k == "nodata" else st[k])
                if i % 50 == 0:
                    ctx.progress(0.9 * i / max(1, len(gdf)), f"Zone {i + 1}/{len(gdf)}")
        out = gdf.drop(columns=["tf_fid"], errors="ignore").copy()
        for k, v in rows.items():
            out[f"{p}{k}"] = v
        empty = sum(1 for c in rows["count"] if c == 0)
        if empty:
            ctx.warnings.append(f"{empty} zone(s) contain no valid cell (outside the raster, NoData, or smaller than a cell).")
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed", source_format="derived",
                     name=params.output_name or f"{z.name} — zonal statistics of {r.name}")
        return [_finish_vector_derived(ctx.db, ctx.project, nd, out, zcrs, "inherited", ctx.run_id,
                                       {"derived_from": str(z.id), "zonal_stats": {"raster": r.name, "raster_id": str(r.id), "band": params.band,
                                                                                  "all_touched": params.all_touched, "prefix": p}})]


RASTER_OPS = [RasterCalculatorOp, ClipOp, ResampleOp, ContourOp, ZonalStatsOp]
