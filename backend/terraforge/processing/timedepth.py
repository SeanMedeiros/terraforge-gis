"""Time–depth conversion of two-way times: point layers with a TWT field, and the horizons of a seismic line."""

from __future__ import annotations

import uuid
from typing import Literal

import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from sqlalchemy import select

from ..geophysics import timedepth as td
from ..models import Dataset, SeismicHorizon
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REFS = ["Claerbout, J.F. Basic Earth Imaging. Stanford Exploration Project (velocity increasing linearly with depth).",
        "Al-Chalabi, M. (1997). Time–depth relationships for multilayer depth conversion. Geophysical Prospecting 45(4), 715–720."]
LIMITS = [("Vertical propagation from the seismic reference datum (where two-way time is zero): no ray bending, no lateral "
           "velocity change — one velocity function for the whole layer or line."),
          "Depths are only as good as the velocity model: tie them to wells (checkshots, VSP, well tops) before relying on them.",
          ("Table: piecewise linear in time (constant interval velocity between points); below the last point the last "
           "interval velocity is extrapolated. linear_fit: least squares in two-way time, depths taken as exact.")]


class ModelParams(BaseModel):
    model: Literal["table", "linear_fit", "linear", "constant"] = Field("table", description="Velocity model: constant, linear (v = v0 + k·z), a time–depth table (checkshot) or linear_fit (v0, k fitted to the table)")
    velocity_ms: float | None = Field(None, ge=100, le=10000, description="constant: velocity (m/s)")
    v0_ms: float | None = Field(None, ge=100, le=10000, description="linear: velocity at the datum (m/s)")
    k_per_s: float | None = Field(None, ge=0, le=10, description="linear: velocity gradient k (m/s per m)")
    table: list[str] = Field(default_factory=list, max_length=2000,
                             description="table / linear_fit: 'two-way time ms : depth m' pairs below the datum, increasing (e.g. 0:0, 250:230, 500:480)")
    datum_elevation_m: float = Field(0.0, ge=-12000, le=9000, description="Elevation of the seismic reference datum (m); ELEV_M = datum − depth")

    @model_validator(mode="after")
    def _need(self):
        if self.model == "constant" and self.velocity_ms is None:
            raise ValueError("The constant model needs velocity_ms")
        if self.model == "linear" and (self.v0_ms is None or self.k_per_s is None):
            raise ValueError("The linear model needs v0_ms and k_per_s")
        if self.model in ("table", "linear_fit") and len(self.table) < 1:
            raise ValueError(f"The {self.model} model needs 'time:depth' pairs in table")
        return self

    def build(self):
        try:
            if self.model == "constant":
                return td.Constant(self.velocity_ms)
            if self.model == "linear":
                return td.Linear(self.v0_ms, self.k_per_s)
            tab = td.parse_table(self.table)
            if self.model == "linear_fit":
                return td.fit_linear(tab)[0]
            return tab
        except td.TimeDepthError as exc:
            raise OperationValidationError(str(exc)) from exc

    def describe(self) -> dict:
        m = self.build()
        d = {"model": self.model, "datum_elevation_m": self.datum_elevation_m}
        if self.model == "constant":
            d["velocity_ms"] = self.velocity_ms
        elif self.model == "linear":
            d |= {"v0_ms": self.v0_ms, "k_per_s": self.k_per_s}
        elif self.model == "linear_fit":
            lin, rms = td.fit_linear(td.parse_table(self.table))
            d |= {"fitted_v0_ms": round(lin.v0, 2), "fitted_k_per_s": round(lin.k, 5), "fit_rms_twt_ms": round(rms * 1000, 3), "n_table_points": len(self.table)}
        else:
            d |= {"twt_ms": [round(float(x) * 1000, 3) for x in m.twt_s], "depth_m": [float(x) for x in m.z],
                  "interval_velocity_ms": [round(float(x), 1) for x in m.vint]}
        return d


def _extrapolation_warning(model, twt_ms: np.ndarray) -> str | None:
    if isinstance(model, td.Table) and np.isfinite(twt_ms).any() and np.nanmax(twt_ms) / 1000 > model.twt_s[-1]:
        n = int(np.sum(twt_ms / 1000 > model.twt_s[-1]))
        return (f"{n} times beyond the last table point ({model.twt_s[-1] * 1000:.0f} ms): the last interval velocity "
                f"({model.vint[-1]:.0f} m/s) is extrapolated there.")
    return None


def _depth_columns(df: pd.DataFrame, twt_ms: np.ndarray, model, datum: float) -> pd.DataFrame:
    t = twt_ms / 1000.0
    z = model.depth(t)
    df["DEPTH_M"] = np.round(z, 2)
    df["ELEV_M"] = np.round(datum - z, 2)
    with np.errstate(invalid="ignore", divide="ignore"):
        df["VAVG_MS"] = np.round(np.where(t > 0, 2 * z / t, np.nan), 1)
    return df


class TimeToDepthParams(ModelParams):
    twt_field: str = Field("TWT_MS", min_length=1, description="Field with the two-way time (ms below the datum)")
    output_name: str | None = None


class TimeToDepthOp(Operation):
    id = "seismic.time_to_depth"
    title = "Two-way time → depth (constant, linear or checkshot velocity)"
    category = "Geophysics / Seismic"
    description = ("Converts a two-way-time field to depth below the seismic reference datum with a vertical velocity model: constant, "
                   "linear in depth (v = v0 + k·z) or a time–depth table (checkshot/VSP). Adds DEPTH_M, ELEV_M (datum − depth) and "
                   "VAVG_MS (average velocity 2z/t). Typically run on horizon points exported from a seismic line.")
    version = "1.0"
    inputs = [InputSpec("layer", "vector", "Layer with a two-way-time field (e.g. exported horizon points)")]
    Params = TimeToDepthParams
    output_kind = "vector"
    references = REFS
    limitations = LIMITS

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["layer"]
        names = [f["name"] for f in (ds.metadata_ or {}).get("fields", [])]
        if params.twt_field not in names:
            raise OperationValidationError(f"Field '{params.twt_field}' not found")
        params.build()
        w = []
        if params.model == "linear_fit":
            d = params.describe()
            w.append(f"Fitted v0 = {d['fitted_v0_ms']:.0f} m/s, k = {d['fitted_k_per_s']:.3f} 1/s (RMS time residual {d['fit_rms_twt_ms']:.2f} ms).")
        if params.model == "constant":
            w.append("Constant velocity ignores the increase of velocity with depth; prefer a checkshot table where one exists.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..services.export import dataset_gdf
        from ..services.importers import _finish_vector_derived

        src = ctx.inputs["layer"]
        gdf = dataset_gdf(ctx.db, src).drop(columns=["tf_fid"], errors="ignore")
        t = pd.to_numeric(gdf[params.twt_field], errors="coerce").to_numpy(float)
        bad = ~np.isfinite(t) | (t < 0)
        if bad.all():
            raise OperationValidationError(f"No valid two-way times in '{params.twt_field}'")
        if bad.any():
            ctx.warnings.append(f"{int(bad.sum())} features without a valid two-way time: no depth.")
        t = np.where(bad, np.nan, t)
        model = params.build()
        if (w := _extrapolation_warning(model, t)):
            ctx.warnings.append(w)
        gdf = _depth_columns(gdf, t, model, params.datum_elevation_m)
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="interpreted",
                     name=params.output_name or f"{src.name} — depth", source_format="derived")
        meta = {"derived_from": str(src.id), "time_depth": params.describe() | {"twt_field": params.twt_field}}
        return [_finish_vector_derived(ctx.db, ctx.project, nd, gdf, CRS.from_wkt(src.crs_wkt), "inherited", ctx.run_id, meta)]


class HorizonsToDepthParams(ModelParams):
    horizons: list[str] = Field(default_factory=list, max_length=200, description="Horizons to convert (empty = all on the line), in any order")
    method: Literal["function", "layer_cake"] = Field("function",
                        description="function: the velocity model for every horizon; layer_cake: one interval velocity per layer")
    interval_velocities: list[float] = Field(default_factory=list, max_length=200,
                                             description="layer_cake: interval velocity (m/s) of the layer above each horizon, top horizon first")
    output_name: str | None = None

    @model_validator(mode="after")
    def _need(self):
        if self.method == "layer_cake":
            if not self.interval_velocities:
                raise ValueError("layer_cake needs interval_velocities (one per horizon, top first)")
            return self
        return ModelParams._need(self)


class HorizonsToDepthOp(Operation):
    id = "seismic.horizons_to_depth"
    title = "Seismic horizons → depth points"
    category = "Geophysics / Seismic"
    description = ("Converts the horizons of a seismic line to depth below the seismic reference datum, either with one velocity "
                   "function for all (constant, linear, checkshot table) or layer by layer with an interval velocity per layer "
                   "(layer cake: z_n = z_(n−1) + v_n·(t_n − t_(n−1))/2 on every trace). Output: one point layer with every pick, "
                   "its two-way time, depth, elevation and average velocity.")
    version = "1.0"
    inputs = [InputSpec("line", "seismic", "2-D seismic line with horizons")]
    Params = HorizonsToDepthParams
    output_kind = "vector"
    references = REFS
    limitations = LIMITS + [("Layer cake: horizons are ordered by their median time; where a horizon lies above the one before "
                             "it on a trace (crossing picks) or a horizon above is not picked, the depth is left empty there.")]

    def validate(self, inputs, params) -> list[str]:
        if params.method == "function":
            params.build()
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..services.horizons import as_table
        from ..services.importers import _finish_vector_derived

        src = ctx.inputs["line"]
        hs = list(ctx.db.scalars(select(SeismicHorizon).where(SeismicHorizon.dataset_id == src.id)))
        if params.horizons:
            missing = set(params.horizons) - {h.name for h in hs}
            if missing:
                raise OperationValidationError(f"Not on {src.name}: {', '.join(sorted(missing))}")
            hs = [h for h in hs if h.name in params.horizons]
        hs = [h for h in hs if (h.picks or {}).get("trace")]
        if not hs:
            raise OperationValidationError(f"No picked horizon on {src.name}")
        hs.sort(key=lambda h: float(np.median(h.picks["t_ms"])))
        tables = [as_table(src, h).assign(HORIZON=h.name) for h in hs]
        meta_model: dict
        if params.method == "layer_cake":
            if len(params.interval_velocities) != len(hs):
                raise OperationValidationError(f"{len(hs)} horizons ({', '.join(h.name for h in hs)}) but "
                                               f"{len(params.interval_velocities)} interval velocities")
            ntr = src.metadata_["seismic"]["n_traces"]
            grid = []
            for tb in tables:
                g = np.full(ntr, np.nan)
                g[tb.TRACE.to_numpy(int)] = tb.TWT_MS.to_numpy(float) / 1000.0
                grid.append(g)
            try:
                depths, crossed = td.layer_cake(grid, params.interval_velocities)
            except td.TimeDepthError as exc:
                raise OperationValidationError(str(exc)) from exc
            if crossed:
                ctx.warnings.append(f"{crossed} trace positions where a horizon lies above the one before it: depth left empty there.")
            for tb, z in zip(tables, depths):
                zz = z[tb.TRACE.to_numpy(int)]
                tb["DEPTH_M"] = np.round(zz, 2)
                tb["ELEV_M"] = np.round(params.datum_elevation_m - zz, 2)
                with np.errstate(invalid="ignore", divide="ignore"):
                    tb["VAVG_MS"] = np.round(2 * zz / (tb.TWT_MS.to_numpy(float) / 1000.0), 1)
            meta_model = {"method": "layer_cake", "datum_elevation_m": params.datum_elevation_m,
                          "layers": [{"horizon": h.name, "interval_velocity_ms": v} for h, v in zip(hs, params.interval_velocities)]}
        else:
            model = params.build()
            for tb in tables:
                _depth_columns(tb, tb.TWT_MS.to_numpy(float), model, params.datum_elevation_m)
            if (w := _extrapolation_warning(model, np.concatenate([tb.TWT_MS.to_numpy(float) for tb in tables]))):
                ctx.warnings.append(w)
            meta_model = {"method": "function"} | params.describe()
        df = pd.concat(tables, ignore_index=True)
        df = df[["HORIZON"] + [c for c in df.columns if c != "HORIZON"]]
        nodepth = int(df.DEPTH_M.isna().sum())
        if nodepth:
            ctx.warnings.append(f"{nodepth} picks without a depth.")
        crs = CRS.from_wkt(src.crs_wkt)
        gdf = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df.X, df.Y), crs=crs)
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="interpreted",
                     name=params.output_name or f"{src.name} — horizons in depth", source_format="derived")
        meta = {"derived_from": str(src.id), "time_depth": meta_model,
                "seismic_horizons": [{"name": h.name, "version": h.version, "event": h.event} for h in hs]}
        return [_finish_vector_derived(ctx.db, ctx.project, nd, gdf, crs, "inherited", ctx.run_id, meta)]


TIMEDEPTH_OPS = (TimeToDepthOp, HorizonsToDepthOp)
