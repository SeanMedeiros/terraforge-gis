"""Continuation between a draped and a level surface by equivalent sources: drape-to-level for line data, level-to-drape
for grids (new grid; input unchanged)."""

from __future__ import annotations

import math

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject

from ..geophysics import eqsource as eq
from ..geophysics import survey as sv
from ..models import Dataset
from ..services.geophysics import GeophysicsError, survey_arrays
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .geophysics import _channel_units, _qc_for_channel, _write_grid

REFERENCES = [
    "Dampney, C.N.G. (1969). The equivalent source technique. Geophysics 34(1), 39-53.",
    "Cordell, L. (1992). A scattered equivalent-source method for interpolation and gridding of potential-field data in "
    "three dimensions. Geophysics 57(4), 629-636.",
    "Hansen, R.O., Miyazaki, Y. (1984). Continuation of potential fields between arbitrary surfaces. Geophysics 49(6), "
    "787-795.",
    "Paige, C.C., Saunders, M.A. (1982). LSQR: an algorithm for sparse linear equations and sparse least squares. "
    "ACM Transactions on Mathematical Software 8(1), 43-71.",
]


class DrapeParams(BaseModel):
    height_field: str = Field(..., description="Field with the sensor height (m, same vertical datum as the level), e.g. "
                                               "GPS altitude, or terrain height + clearance")
    level_height: float = Field(..., description="Height of the level surface (m)")
    cell_size: float = Field(..., gt=0, description="Output grid cell size (m)")
    block_size: float | None = Field(None, gt=0, description="Observations are averaged in blocks of this size before the "
                                                             "fit (default: the cell size)")
    depth: float | None = Field(None, gt=0, description="Depth of the sources below the observations (m; default 3 x "
                                                        "block size). Deeper: smoother")
    damping: float = Field(1e-3, ge=0, le=1, description="Relative damping of the source strengths (0 = none)")
    channel: str | None = Field(None, description="Channel (default: the registered channel)")
    exclude_flagged: bool = Field(True, description="Leave out records flagged by the last QC run")
    blank_distance: float | None = Field(None, gt=0, description="NoData beyond this distance from the nearest "
                                                                 "observation (m); default: convex hull only")
    output_name: str | None = None


class DrapeToLevelOp(Operation):
    id = "geophysics.drape_to_level"
    title = "Drape to level (equivalent sources)"
    category = "Geophysics"
    description = ("Continue potential-field data measured at varying heights (draped survey) to a level surface: a layer "
                   "of equivalent point sources under the observations is fitted to them and evaluated on a grid at "
                   "the level height.")
    inputs = [InputSpec("survey", "vector", "Registered magnetic or gravity survey (points) with a sensor-height field",
                        ["Point"])]
    Params = DrapeParams
    output_kind = "raster"
    references = REFERENCES
    limitations = [
        "The field must be harmonic above the sources: gravity anomalies, and total-field magnetic anomalies that are "
        "small compared with the main field. Not for radiometrics, EM or resistivity.",
        "Where the level is below the observations, this is downward continuation: noise and short wavelengths are "
        "amplified (the operation reports how much of the data is above the level).",
        "One source per block, at a constant depth below it: the depth and the damping trade fit against smoothness; "
        "results within about one source depth of the survey edge are less reliable.",
        f"At most {eq.MAX_SOURCES} blocks: larger surveys use larger blocks automatically (reported).",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = (inputs["survey"].metadata_ or {}).get("geophysics") or {}
        if not g:
            raise OperationValidationError("The layer is not registered as a geophysical survey")
        if g.get("method") not in ("magnetics", "gravity"):
            raise OperationValidationError("Drape-to-level continuation applies to magnetic and gravity surveys")
        w = []
        ls = (g.get("survey") or {}).get("line_spacing_m")
        if ls and (params.block_size or params.cell_size) > ls:
            w.append(f"Block size larger than the line spacing ({ls:g} m): along-line detail is averaged out.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        try:
            a = survey_arrays(ctx.db, ds, params.channel)
            h = survey_arrays(ctx.db, ds, params.height_field)
        except GeophysicsError as exc:
            raise OperationValidationError(str(exc)) from exc
        if not np.array_equal(a["ids"], h["ids"]):
            raise OperationValidationError("Internal error: channel and height records do not match")
        g = a["meta"]
        z = h["v"]
        if not np.isfinite(z).any():
            raise OperationValidationError(f"No numeric heights in field {params.height_field!r}")
        keep = np.isfinite(a["v"]) & np.isfinite(a["x"]) & np.isfinite(a["y"]) & np.isfinite(z)
        n_noz = int((np.isfinite(a["v"]) & ~np.isfinite(z)).sum())
        if n_noz:
            ctx.warnings.append(f"{n_noz} record(s) without a height left out.")
        if params.exclude_flagged:
            qrec = _qc_for_channel(g, a["channel"]) or {}
            flagged = np.isin(a["ids"], np.array(qrec.get("flagged_ids", []), dtype=np.int64))
            if int((keep & flagged).sum()):
                ctx.warnings.append(f"{int((keep & flagged).sum())} QC-flagged record(s) excluded.")
            keep &= ~flagged
        x, y, zz, v = a["x"][keep], a["y"][keep], z[keep], a["v"][keep]
        if len(x) < 10:
            raise OperationValidationError("Fewer than 10 usable observations")
        block = params.block_size or params.cell_size
        bx, by, bz, bv, cnt = eq.block_mean(x, y, zz, v, block)
        while len(bx) > eq.MAX_SOURCES:
            block *= math.sqrt(len(bx) / eq.MAX_SOURCES) * 1.05
            bx, by, bz, bv, cnt = eq.block_mean(x, y, zz, v, block)
        if block != (params.block_size or params.cell_size):
            ctx.warnings.append(f"Block size increased to {block:.1f} m to stay within {eq.MAX_SOURCES} sources.")
        depth = params.depth or 3.0 * block
        top = float(np.max(bz)) - depth
        if params.level_height <= top + 0.25 * depth:
            raise OperationValidationError(
                f"The level ({params.level_height:g} m) must be above the sources (highest at {top:.1f} m); "
                "use a smaller depth or a higher level")
        above = float(np.mean(zz > params.level_height))
        if above > 0:
            ctx.warnings.append(f"{100 * above:.1f} % of the observations are above the level (up to "
                                f"{float(np.max(zz)) - params.level_height:.1f} m): downward continuation there.")
        ctx.progress(0.1, f"Fitting {len(bx)} equivalent sources (depth {depth:g} m)")
        try:
            model = eq.fit(bx, by, bz, bv, depth, params.damping)
            spec = sv.grid_spec(x, y, params.cell_size)
        except (eq.EqSourceError, sv.SurveyError) as exc:
            raise OperationValidationError(str(exc)) from exc
        if spec.nx * spec.ny > 2_000_000:
            raise OperationValidationError(f"Output grid of {spec.nx} x {spec.ny} cells: use a larger cell size")
        ctx.progress(0.6, f"Evaluating on {spec.nx} x {spec.ny} nodes at {params.level_height:g} m")
        GX, GY = np.meshgrid(spec.xs, spec.ys)
        zg = model.predict(GX, GY, np.full(GX.shape, params.level_height),
                           progress=lambda f: ctx.progress(0.6 + 0.3 * f, "Evaluating the level grid")).reshape(GX.shape)
        zg = sv.mask_grid(x, y, zg, spec, params.blank_distance)
        span = float(np.ptp(bv)) or 1.0
        if model.rms_misfit > 0.02 * span:
            ctx.warnings.append(f"Fit misfit RMS {model.rms_misfit:.3g} is {100 * model.rms_misfit / span:.1f} % of the data "
                                "range: lower the damping or the block size.")
        units = _channel_units(g, a["channel"], g.get("units"))
        info = {"level_height_m": params.level_height, "height_field": params.height_field, "n_observations": int(len(x)),
                "n_sources": int(len(bx)), "block_size_m": block, "source_depth_m": depth, "damping": params.damping,
                "lsqr_iterations": model.iterations, "rms_misfit": model.rms_misfit, "max_misfit": model.max_misfit,
                "observation_heights_m": [float(np.min(zz)), float(np.max(zz))], "fraction_above_level": above}
        meta = {k: g.get(k) for k in ("method", "channel_kind", "field", "survey")} | {
            "units": units, "channel": a["channel"], "quantity": a["channel"], "drape_to_level": info,
            "gridding": {"cell_size": params.cell_size, "method": "equivalent sources", "n_samples": int(len(x))}}
        out = _write_grid(ctx, zg, from_origin(spec.x0, spec.y1, spec.dx, spec.dx), ds.crs_wkt,
                          params.output_name or f"{ds.name} — {a['channel']} at {params.level_height:g} m",
                          f"{a['channel']} ({units}) at {params.level_height:g} m", self.id, params.model_dump(),
                          [str(ds.id)], meta)
        return [out]


MAX_LEVEL_TO_DRAPE_NODES = 2_000_000


class LevelToDrapeParams(BaseModel):
    level_height: float | None = Field(None, description="Height of the grid's observation level (m; default: the level "
                                                         "recorded by a drape-to-level run)")
    clearance: float = Field(..., ge=0, le=5000, description="Height of the drape surface above the terrain model (m)")
    block_size: float | None = Field(None, gt=0, description="Grid nodes are averaged in blocks of this size before the "
                                                             "fit (default: the grid cell size, enlarged to stay within "
                                                             "the source limit)")
    depth: float | None = Field(None, gt=0, description="Depth of the sources below the level (m; default 3 x block "
                                                        "size). It must exceed the deepest downward continuation")
    damping: float = Field(1e-3, ge=0, le=1, description="Relative damping of the source strengths (0 = none)")
    output_name: str | None = None


class LevelToDrapeOp(Operation):
    id = "geophysics.level_to_drape"
    title = "Level to drape (equivalent sources)"
    category = "Geophysics"
    description = ("Continue a potential-field grid observed on a level surface to a drape surface that follows the "
                   "terrain at a given clearance (e.g. to compare or merge with a draped survey): a layer of equivalent "
                   "point sources under the level is fitted to the grid and evaluated at the terrain height + clearance "
                   "of every node.")
    inputs = [InputSpec("grid", "raster", "Potential-field grid observed at a constant height (projected CRS)"),
              InputSpec("dem", "raster", "Terrain model (heights in m, same vertical datum as the level)")]
    Params = LevelToDrapeParams
    output_kind = "raster"
    references = REFERENCES
    limitations = [
        "The field must be harmonic above the sources: gravity anomalies, and total-field magnetic anomalies that are "
        "small compared with the main field.",
        "Where the drape surface is below the level, this is downward continuation: short wavelengths and noise are "
        "amplified, and the sources must lie deeper than the lowest drape point (the operation refuses otherwise "
        "and reports how far it continues downward).",
        "The drape surface is the terrain model + clearance at each node: a real aircraft cannot follow steep terrain, "
        "so supply a smoothed terrain model to imitate a flown drape.",
        f"One source per block of nodes, at most {eq.MAX_SOURCES}; results within about one source depth of the grid "
        "edge are less reliable.",
    ]

    def validate(self, inputs, params) -> list[str]:
        r = inputs["grid"]
        if r.kind != "raster" or inputs["dem"].kind != "raster":
            raise OperationValidationError("Both inputs must be raster grids")
        if not CRS.from_wkt(r.crs_wkt).is_projected:
            raise OperationValidationError("The grid must be in a projected CRS (metres)")
        m = r.metadata_ or {}
        t = m.get("transform", [1, 0, 0, 0, -1, 0])
        if abs(t[1]) > 1e-12 or abs(t[3]) > 1e-12:
            raise OperationValidationError("Rotated grids are not supported")
        if (m.get("width") or 0) * (m.get("height") or 0) > MAX_LEVEL_TO_DRAPE_NODES:
            raise OperationValidationError(f"Grid exceeds {MAX_LEVEL_TO_DRAPE_NODES} nodes; resample it first")
        g = m.get("geophysics") or {}
        if g.get("method") and g["method"] not in ("magnetics", "gravity"):
            raise OperationValidationError("Level-to-drape continuation applies to magnetic and gravity grids")
        if params.level_height is None and (g.get("drape_to_level") or {}).get("level_height_m") is None:
            raise OperationValidationError("Give the level height: the grid does not record one")
        w = []
        if not g:
            w.append("The grid carries no geophysical metadata: make sure it is a magnetic or gravity field.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        r, dem_ds = ctx.inputs["grid"], ctx.inputs["dem"]
        g = dict((r.metadata_ or {}).get("geophysics") or {})
        level = params.level_height if params.level_height is not None else float(g["drape_to_level"]["level_height_m"])
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            v = src.read(1, masked=True).astype("float64").filled(np.nan)
            tr, crs, (ny, nx) = src.transform, src.crs, (src.height, src.width)
        cell = abs(tr.a)
        # terrain at the grid nodes (bilinear; reprojected when the CRSs differ)
        terrain = np.full((ny, nx), np.nan)
        with rasterio.open(abs_from_data(dem_ds.storage_path)) as dsrc:
            reproject(rasterio.band(dsrc, 1), terrain, dst_transform=tr, dst_crs=crs, dst_nodata=np.nan,
                      resampling=Resampling.bilinear)
        xs = tr.c + (np.arange(nx) + 0.5) * tr.a
        ys = tr.f + (np.arange(ny) + 0.5) * tr.e
        GX, GY = np.meshgrid(xs, ys)
        ok = np.isfinite(v)
        if ok.sum() < 10:
            raise OperationValidationError("Fewer than 10 grid nodes with data")
        n_noterrain = int((ok & ~np.isfinite(terrain)).sum())
        if n_noterrain == int(ok.sum()):
            raise OperationValidationError("The terrain model does not cover the grid")
        if n_noterrain:
            ctx.warnings.append(f"{n_noterrain} node(s) outside the terrain model are left blank.")
        block = params.block_size or cell
        x, y, vv = GX[ok], GY[ok], v[ok]
        bx, by, bz, bv, _ = eq.block_mean(x, y, np.full(x.shape, level), vv, block)
        while len(bx) > eq.MAX_SOURCES:
            block *= math.sqrt(len(bx) / eq.MAX_SOURCES) * 1.05
            bx, by, bz, bv, _ = eq.block_mean(x, y, np.full(x.shape, level), vv, block)
        if block != (params.block_size or cell):
            ctx.warnings.append(f"Block size increased to {block:.1f} m to stay within {eq.MAX_SOURCES} sources.")
        depth = params.depth or 3.0 * block
        target = terrain + params.clearance
        tgt = ok & np.isfinite(target)
        lowest = float(np.min(target[tgt]))
        top = level - depth
        if lowest <= top + 0.25 * depth:
            raise OperationValidationError(
                f"The drape surface goes down to {lowest:.1f} m, too close to the sources at {top:.1f} m "
                f"(level {level:g} m − depth {depth:g} m): use a larger depth (more than "
                f"{(level - lowest) / 0.75:.0f} m) or a larger clearance")
        below = float(np.mean(target[tgt] < level))
        down = max(0.0, level - lowest)
        if below > 0:
            ctx.warnings.append(f"{100 * below:.1f} % of the nodes are below the level (by up to {down:.1f} m): downward "
                                "continuation there amplifies short wavelengths and noise.")
        ctx.progress(0.1, f"Fitting {len(bx)} equivalent sources (depth {depth:g} m)")
        try:
            model = eq.fit(bx, by, bz, bv, depth, params.damping)
        except eq.EqSourceError as exc:
            raise OperationValidationError(str(exc)) from exc
        span = float(np.ptp(bv)) or 1.0
        if model.rms_misfit > 0.02 * span:
            ctx.warnings.append(f"Fit misfit RMS {model.rms_misfit:.3g} is {100 * model.rms_misfit / span:.1f} % of the data "
                                "range: lower the damping or the block size.")
        ctx.progress(0.5, f"Evaluating on {int(tgt.sum())} nodes of the drape surface")
        out = np.full((ny, nx), np.nan)
        out[tgt] = model.predict(GX[tgt], GY[tgt], target[tgt],
                                 progress=lambda f: ctx.progress(0.5 + 0.4 * f, "Evaluating the drape surface"))
        units = g.get("units") or "units"
        info = {"level_height_m": level, "clearance_m": params.clearance, "terrain_model": str(dem_ds.id),
                "terrain_model_name": dem_ds.name, "n_sources": int(len(bx)), "block_size_m": block,
                "source_depth_m": depth, "damping": params.damping, "lsqr_iterations": model.iterations,
                "rms_misfit": model.rms_misfit, "max_misfit": model.max_misfit,
                "drape_heights_m": [lowest, float(np.max(target[tgt]))], "fraction_below_level": below,
                "max_downward_continuation_m": down}
        chain = list(g.get("chain") or []) + [{"operation": self.id, "parameters": params.model_dump()}]
        meta = g | {"units": units, "level_to_drape": info, "chain": chain,
                    "quantity": f"{g.get('quantity') or g.get('channel') or 'field'} on drape {params.clearance:g} m"}
        meta.pop("drape_to_level", None)
        name = params.output_name or f"{r.name} — draped {params.clearance:g} m"
        return [_write_grid(ctx, out, tr, r.crs_wkt, name, f"{meta['quantity']} ({units})", self.id, params.model_dump(),
                            [str(r.id), str(dem_ds.id)], meta)]


DRAPE_OPS = [DrapeToLevelOp, LevelToDrapeOp]
