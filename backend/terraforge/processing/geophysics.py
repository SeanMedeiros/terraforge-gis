"""Geophysical processing operations: gridding of survey points and potential-field grid filters."""

from __future__ import annotations

import math
import uuid
from typing import ClassVar, Literal

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.transform import from_origin

from ..geophysics import krige2d as k2
from ..geophysics import mincurv as mcv
from ..geophysics import potential_field as pf
from ..geophysics import survey as sv
from ..models import Dataset
from ..services.geophysics import GeophysicsError, survey_arrays
from ..services.importers import _dataset_dir, register_raster, write_cog
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError

MAX_FFT_CELLS = 16_000_000
REF_BLAKELY = "Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press, ch. 12."
REF_ROEST = "Roest, W.R., Verhoef, J., Pilkington, M. (1992). Magnetic interpretation using the 3-D analytic signal. Geophysics 57(1), 116-125."
REF_BARANOV = "Baranov, V. (1957). A new method for interpretation of aeromagnetic maps: pseudo-gravimetric anomalies. Geophysics 22(2), 359-383."
REF_MACLEOD = "MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic field data at low magnetic latitudes. Exploration Geophysics 24, 679-688."
REF_BRIGGS = "Briggs, I.C. (1974). Machine contouring using minimum curvature. Geophysics 39(1), 39-48."
REF_SMITH_WESSEL = ("Smith, W.H.F., Wessel, P. (1990). Gridding with continuous curvature splines in tension. "
                    "Geophysics 55(3), 293-305.")
REF_QHULL = "Barber, C.B., Dobkin, D.P., Huhdanpaa, H. (1996). The Quickhull algorithm for convex hulls. ACM TOMS 22(4), 469-483."
FFT_LIMITS = [
    "Wavenumber-domain operator: the grid is detrended, padded by even reflection and tapered; results within about one "
    "source depth (or one pad width) of the data edge and of NoData holes are less reliable.",
    "NoData cells are filled with the nearest value for the transform only and are NoData again in the output.",
    "Requires a north-up grid in a projected CRS (metres).",
]


def _write_grid(ctx: ExecContext, z: np.ndarray, transform, crs_wkt: str, name: str, description: str, op_id: str, params: dict,
                inputs: list[str], meta: dict) -> Dataset:
    out_id = uuid.uuid4()
    d = _dataset_dir(out_id)
    tmp = d / "work.tif"
    with rasterio.open(tmp, "w", driver="GTiff", width=z.shape[1], height=z.shape[0], count=1, dtype="float32", crs=crs_wkt,
                       transform=transform, nodata=float("nan"), compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256) as dst:
        dst.write(z.astype("float32"), 1)
        dst.set_band_description(1, description)
    cog = d / "data.tif"
    write_cog(tmp, cog)
    tmp.unlink()
    ds = Dataset(id=out_id, project_id=ctx.project.id, kind="raster", data_status="processed", name=name, source_format="derived",
                 crs_origin="inherited")
    return register_raster(ctx.db, ctx.project, ds, cog, operation=op_id, params=params, inputs=inputs, run_id=ctx.run_id,
                           extra_meta={"derived_from": inputs[0], "operation": op_id, "geophysics": meta})


# ------------------------------------------------------------------ gridding




def _qc_for_channel(g: dict, channel: str | None) -> dict | None:
    """QC record for exactly this channel. Flags from another channel (e.g. eU spikes) are never applied to a different one
    (e.g. a K grid). Surveys registered before per-channel QC existed fall back to the single record, which was always
    computed on the registered channel."""
    by = g.get("qc_by_channel")
    if by:
        return by.get(channel)
    q = g.get("qc")
    return q if q and channel in (None, g.get("channel")) else None

class GridParams(BaseModel):
    cell_size: float = Field(..., gt=0, description="Grid cell size (m). Rule of thumb: 1/4 to 1/5 of the line spacing")
    method: Literal["linear", "cubic", "minimum_curvature", "ordinary_kriging"] = Field(
        "cubic", description="Delaunay linear, Clough-Tocher cubic, minimum curvature (Briggs 1974; with tension, Smith & "
                             "Wessel 1990), or ordinary kriging (with a kriging standard-deviation grid)")
    tension: float = Field(0.25, ge=0.0, le=1.0, description="Minimum curvature only: 0 = pure minimum curvature (smoothest, "
                           "may overshoot), 1 = harmonic (practically no overshoot). Smith & Wessel suggest 0.25 for potential-field data")
    blank_distance: float | None = Field(None, gt=0, description="NoData beyond this distance from the nearest sample (m); default: none (convex hull only)")
    channel: str | None = Field(None, description="Channel to grid (default: the registered channel)")
    exclude_flagged: bool = Field(True, description="Leave out records flagged by the last QC run")
    transform: Literal["none", "log10"] = Field("none", description="log10: interpolate log10(value) and back-transform (positive "
                                                                     "quantities spanning decades: resistivity, conductivity, EM decays)")
    # ordinary kriging
    variogram_type: Literal["spherical", "exponential", "gaussian"] | None = Field(
        None, description="Kriging: structure type. With sill and range_major given, the model is used as entered; otherwise "
                          "it is fitted to the data (all three types are tried when the type is not given)")
    nugget: float = Field(0.0, ge=0, description="Kriging: nugget (data units squared; log10 units with transform = log10)")
    sill: float | None = Field(None, gt=0, description="Kriging: sill of the structure (excluding the nugget)")
    range_major: float | None = Field(None, gt=0, description="Kriging: practical range along the major axis (m)")
    range_minor: float | None = Field(None, gt=0, description="Kriging: practical range across the major axis (m); default = range_major")
    azimuth: float = Field(0.0, ge=0, lt=180, description="Kriging: azimuth of the major axis, degrees clockwise from north")
    neighbours: int = Field(24, ge=1, le=k2.MAX_NEIGHBOURS, description="Kriging: neighbours per node")
    min_neighbours: int = Field(4, ge=1, le=k2.MAX_NEIGHBOURS, description="Kriging: nodes with fewer neighbours are left empty")
    search_radius: float | None = Field(None, gt=0, description="Kriging: search radius along the major axis (m); default: none")
    quadrant_search: bool = Field(True, description="Kriging: at most a quarter of the neighbours per quadrant (line surveys)")
    variogram_lag: float | None = Field(None, gt=0, description="Kriging (fitted model): lag (m); default: the cell size. Kriging "
                                        "depends on the variogram at short distances, within a few line spacings")
    variogram_lags: int = Field(20, ge=5, le=60, description="Kriging (fitted model): number of lags")
    output_name: str | None = None

    def relevant(self) -> dict:
        """Parameters that apply to the chosen method (recorded in provenance and grid metadata)."""
        d = self.model_dump()
        krig = {"variogram_type", "nugget", "sill", "range_major", "range_minor", "azimuth", "neighbours",
                "min_neighbours", "search_radius", "quadrant_search", "variogram_lag", "variogram_lags"}
        drop = (set() if self.method == "ordinary_kriging" else krig) | (set() if self.method == "minimum_curvature" else {"tension"})
        return {k: v for k, v in d.items() if k not in drop}


def survey_samples(db, ds: Dataset, channel: str | None, exclude_flagged: bool, transform: str,
                   warnings: list[str]) -> dict:
    """Samples of one channel ready for gridding: finite, QC-flagged records left out (if asked), log10 applied (if
    asked). Returns x, y, v (transformed), channel, meta, n_flagged_excluded and the QC record."""
    try:
        a = survey_arrays(db, ds, channel)
    except GeophysicsError as exc:
        raise OperationValidationError(str(exc)) from exc
    keep = np.isfinite(a["v"]) & np.isfinite(a["x"]) & np.isfinite(a["y"])
    vals = a["v"]
    if transform == "log10":
        n_np = int(np.sum(keep & ~(vals > 0)))
        if n_np:
            warnings.append(f"log10 gridding: {n_np} non-positive value(s) left out.")
        keep &= vals > 0
        vals = np.log10(np.where(vals > 0, vals, np.nan))
    n_flag, qrec = 0, {}
    if exclude_flagged:
        qrec = _qc_for_channel(a["meta"], a["channel"]) or {}
        flagged = np.isin(a["ids"], np.array(qrec.get("flagged_ids", []), dtype=np.int64))
        n_flag = int((keep & flagged).sum())
        keep &= ~flagged
    return {"x": a["x"][keep], "y": a["y"][keep], "v": vals[keep], "channel": a["channel"], "meta": a["meta"],
            "n_flagged": n_flag, "qc": qrec}


def default_lag(x: np.ndarray, y: np.ndarray, cell: float, n_lags: int) -> float:
    """The cell size: kriging uses neighbours within a few line spacings, so the variogram must be right at short
    distances. A lag spread over the whole survey fits the regional variance instead (on a synthetic dipole survey a
    lag of 1/60 of the survey put 80 % of the sill in the nugget and tripled the error at the anomaly)."""
    return float(cell)


def _channel_units(g: dict, channel: str, default):
    ri = g.get("radiometrics") or {}
    if ri:
        return {ri.get("k_field"): ri.get("k_units"), ri.get("u_field"): ri.get("u_units"), ri.get("th_field"): ri.get("th_units"),
                ri.get("tc_field"): ri.get("tc_units")}.get(channel, default)
    ei = g.get("em") or {}
    if ei:
        for c in ei.get("fdem_channels") or []:
            if channel in (c.get("inphase_field"), c.get("quadrature_field")):
                return c.get("units")
            if channel == c.get("sigma_field"):
                return "mS/m"
        for gt in ei.get("tdem_gates") or []:
            if channel == gt.get("field"):
                return ei.get("tdem_units") or g.get("units")
        if ei.get("height_field") == channel:
            return "m"
    return default


class GridOp(Operation):
    id = "geophysics.grid"
    title = "Grid survey data"
    category = "Geophysics"
    description = ("Interpolate a registered survey channel onto a regular grid: Delaunay linear, Clough-Tocher cubic, "
                   "minimum curvature with tension, or ordinary kriging (with its standard deviation); with blanking.")
    inputs = [InputSpec("survey", "vector", "Registered geophysical survey (points)", ["Point"])]
    Params = GridParams
    output_kind = "raster"
    references = [REF_QHULL, "Alfeld, P. (1984). A trivariate Clough-Tocher scheme for tetrahedral data. CAGD 1(2), 169-181.",
                  REF_BRIGGS, REF_SMITH_WESSEL, *mcv.REFERENCES, *k2.REFERENCES]
    limitations = [
        "No extrapolation outside the convex hull of the data (minimum curvature computes the whole rectangle and is then "
        "masked to the hull, or to the blanking distance).",
        "Line-direction aliasing: anomalies narrower than the line spacing are not resolved by any gridding method.",
        f"Minimum curvature is solved directly (sparse LU, up to about 3 GB of memory) up to {mcv.MAX_DIRECT_NODES:,} grid "
        f"nodes and iteratively (AMG-preconditioned MINRES, relative residual 1e-12) up to {mcv.MAX_NODES:,}: several "
        "minutes and under 2 GB (360 000 nodes: 3.6 min; 1 000 000 nodes: 8 min or more). Edge conditions are the natural ones of the curvature "
        "energy, not those of GMT surface; results agree away from the grid edges.",
        f"Above {mcv.MAX_NODES:,} nodes (up to {mcv.MAX_TILED_NODES:,}) minimum curvature is solved in overlapping tiles of "
        f"{mcv.TILE_CORE} x {mcv.TILE_CORE} nodes plus {mcv.TILE_OVERLAP} on each side, each exactly, blended across the "
        "overlap: an approximation of the global solution, used above that size to keep memory under 1 GB. Measured "
        "against the exact solution on line surveys: 1.1 million nodes, 6e-6 of the data range at most (125 s); on "
        "denser tilings, about 1e-4 away from data gaps and up to a few % inside gaps much wider than the overlap. The "
        "largest difference between overlapping tiles inside the gridded area is reported (in the measured cases 0.7 to "
        "12 times the true largest difference: an indicator, not a bound) and a warning is given above 0.1 % of the "
        "data range.",
        "Minimum curvature honours the block means of the samples in each grid square exactly; it does not smooth noise.",
        "Ordinary kriging uses a moving neighbourhood and a locally constant mean (no drift model); its standard "
        "deviation reflects the data configuration under the chosen variogram, not the adequacy of the variogram. A "
        "fitted variogram is omnidirectional (isotropic); anisotropy is set by hand. With transform = log10 the "
        "back-transformed estimate is 10^(kriged log10), a median-type estimate (lower than the mean), and the standard "
        "deviation grid is in log10 units.",
        f"Kriging is limited to {k2.MAX_NODES:,} grid nodes; the samples are averaged per grid square first.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = (ds.metadata_ or {}).get("geophysics")
        if not g:
            raise OperationValidationError("Register the layer as a geophysical survey first (Geophysics panel)")
        w = []
        if params.exclude_flagged and _qc_for_channel(g, params.channel or g.get("channel")) is None:
            raise OperationValidationError(f"exclude_flagged requires a QC run on channel {params.channel or g.get('channel')}; "
                                           "run QC on that channel or set exclude_flagged = false")
        if not params.exclude_flagged:
            qrec = _qc_for_channel(g, params.channel or g.get("channel")) or {}
            n_flagged = len(qrec.get("flagged_ids") or [])
            if n_flagged:
                w.append(f"{n_flagged} record(s) flagged by QC on {params.channel or g.get('channel')} will be INCLUDED "
                         "(dummies, spikes, out-of-range values)"
                         + ("; minimum curvature honours every value exactly, so a single outlier distorts a wide area."
                            if params.method == "minimum_curvature" else "."))
        ls = (g.get("survey") or {}).get("line_spacing_m")
        if ls and params.cell_size > ls / 2:
            w.append(f"Cell size {params.cell_size:g} m is more than half the line spacing ({ls:g} m).")
        if params.blank_distance is None:
            w.append("No blanking distance: interpolation spans every gap inside the convex hull of the data.")
        if params.method != "minimum_curvature" and params.tension != 0.25:
            w.append("Tension applies to minimum curvature only; it is ignored for this method.")
        if params.method == "ordinary_kriging":
            if params.min_neighbours > params.neighbours:
                raise OperationValidationError("min_neighbours cannot exceed neighbours")
            manual = params.sill is not None or params.range_major is not None
            if manual and not (params.sill is not None and params.range_major is not None and params.variogram_type):
                raise OperationValidationError("A variogram entered by hand needs variogram_type, sill and range_major")
            if not manual:
                w.append("The variogram will be fitted to the data (omnidirectional, isotropic); check it with Fit variogram.")
            if manual and params.variogram_type == "gaussian" and params.nugget == 0:
                w.append("A Gaussian variogram without nugget makes kriging systems nearly singular; add a small nugget.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        smp = survey_samples(ctx.db, ds, params.channel, params.exclude_flagged, params.transform, ctx.warnings)
        x, y, vals, g, channel = smp["x"], smp["y"], smp["v"], smp["meta"], smp["channel"]
        ctx.progress(0.1, f"Gridding {len(vals)} samples")
        std = None
        try:
            spec = sv.grid_spec(x, y, params.cell_size)
            mc_info = kr_info = None
            if params.method == "minimum_curvature":
                n_nodes = spec.nx * spec.ny
                mode = "tiled solver" if n_nodes > mcv.MAX_NODES else "iterative solver" if n_nodes > mcv.MAX_DIRECT_NODES else ""
                ctx.progress(0.15, f"Minimum curvature on {spec.nx} x {spec.ny} nodes (tension {params.tension:g})"
                             + (f", {mode}" if mode else ""))
                res = mcv.min_curvature(x, y, vals, spec, params.tension,
                                        progress=lambda it: ctx.progress(0.15 + 0.6 * min(it / 3000, 1.0),
                                                                         f"Minimum curvature: {it} iterations"),
                                        tile_progress=lambda d, t: ctx.progress(0.15 + 0.6 * d / t,
                                                                                f"Minimum curvature: tile {d} of {t}"))
                z = sv.mask_grid(x, y, res.z, spec, params.blank_distance)
                mc_info = {"tension": params.tension, "constraints": res.n_constraints, "max_misfit": res.max_misfit,
                           "nodes": n_nodes,
                           "solver": "sparse LU of the KKT system (exact)" if res.solver == "direct" else
                           f"MINRES on the augmented KKT system, AMG preconditioner, relative residual {mcv.RTOL:g} "
                           f"({res.iterations} iterations)" if res.solver == "iterative" else
                           "overlapping tiles, each by sparse LU of its KKT system, blended across the overlap (approximation)"}
                if res.solver == "tiled":
                    data_range = max(float(np.ptp(vals)), 1e-300)
                    sp_in = np.where(np.isfinite(z), res.spread, np.nan)
                    max_sp = float(np.nanmax(sp_in)) if np.isfinite(sp_in).any() else 0.0
                    mc_info["tiling"] = res.tiling | {"max_tile_spread": max_sp, "max_tile_spread_relative": max_sp / data_range}
                    if max_sp / data_range > 1e-3:
                        ctx.warnings.append(
                            f"Tiled minimum curvature: overlapping tiles differ by up to {max_sp:.4g} ({100 * max_sp / data_range:.2g} % "
                            "of the data range) inside the gridded area, typically in data gaps wider than the tile overlap. "
                            "Blank the gaps or use a larger cell size (exact solution up to "
                            f"{mcv.MAX_NODES:,} nodes).")
                    if res.tiling.get("empty"):
                        ctx.warnings.append(f"{res.tiling['empty']} tile(s) held too few data even with four times the "
                                            "overlap and are left empty.")
            elif params.method == "ordinary_kriging":
                z, std, kr_info = self._krige(ctx, params, x, y, vals, spec)
            else:
                z = sv.grid_points(x, y, vals, spec, params.method, params.blank_distance)
            if params.transform == "log10":
                z = np.power(10.0, z)
        except sv.SurveyError as exc:
            raise OperationValidationError(str(exc)) from exc
        if smp["n_flagged"]:
            ctx.warnings.append(f"{smp['n_flagged']} QC-flagged sample(s) excluded (QC run {smp['qc'].get('run_id')} on {channel}).")
        ctx.progress(0.85, "Writing grid")
        units = _channel_units(g, channel, g.get("units"))
        meta = {k: g.get(k) for k in ("method", "channel_kind", "field", "survey", "radiometrics")} | {"units": units,
            "channel": channel, "quantity": channel, "gridding": params.relevant() | {"n_samples": int(len(vals))}
            | ({"minimum_curvature": mc_info} if mc_info else {}) | ({"kriging": kr_info} if kr_info else {})}
        tf = from_origin(spec.x0, spec.y1, spec.dx, spec.dx)
        label = {"ordinary_kriging": "kriged"}.get(params.method, "grid")
        out = _write_grid(ctx, z, tf, ds.crs_wkt,
                          params.output_name or f"{ds.name} — {channel} {label} {params.cell_size:g} m",
                          f"{channel} ({units})", self.id, params.relevant(), [str(ds.id)], meta)
        if std is None:
            return [out]
        s_units = "log10 units" if params.transform == "log10" else units
        s_meta = meta | {"units": s_units, "quantity": f"kriging standard deviation of {channel}",
                         "channel_kind": "kriging_std", "kriging_estimate": str(out.id)}
        s_out = _write_grid(ctx, std, tf, ds.crs_wkt,
                            (params.output_name or f"{ds.name} — {channel} kriged {params.cell_size:g} m") + " — kriging std",
                            f"kriging standard deviation ({s_units})", self.id, params.relevant(), [str(ds.id)], s_meta)
        return [out, s_out]

    @staticmethod
    def _krige(ctx: ExecContext, params, x, y, vals, spec):
        fitted = None
        if params.sill is not None and params.range_major is not None and params.variogram_type:
            model = k2.model_2d(params.nugget, [(params.variogram_type, params.sill, params.range_major,
                                                 params.range_minor or params.range_major)], params.azimuth)
        else:
            col, row, vm, _ = mcv.block_mean(x, y, vals, spec)
            bx, by = spec.x0 + (col + 0.5) * spec.dx, spec.y1 - (row + 0.5) * spec.dx
            lag = params.variogram_lag or default_lag(bx, by, params.cell_size, params.variogram_lags)
            ctx.progress(0.12, "Fitting the variogram")
            fitted = k2.fit_survey_variogram(bx, by, vm, lag, params.variogram_lags,
                                             (params.variogram_type,) if params.variogram_type else k2.TYPES)
            c = fitted["chosen"]
            model = k2.model_2d(c["nugget"], [(c["type"], c["sill"], c["range"], c["range"])])
            for w_ in c.get("warnings", []):
                ctx.warnings.append(f"Variogram fit ({c['type']}): {w_}")
            ctx.warnings.append(f"Fitted variogram: {c['type']}, nugget {c['nugget']:.4g}, sill {c['sill']:.4g}, "
                                f"range {c['range']:.4g} m (omnidirectional).")
        ctx.progress(0.2, f"Ordinary kriging on {spec.nx} x {spec.ny} nodes")
        r = k2.krige_grid(x, y, vals, spec, model, params.neighbours, params.min_neighbours, params.search_radius,
                          params.quadrant_search, progress=lambda f: ctx.progress(0.2 + 0.6 * f, "Kriging"))
        z = sv.mask_grid(x, y, r.estimate, spec, params.blank_distance)
        std = np.where(np.isfinite(z), r.std, np.nan)
        if r.failed:
            ctx.warnings.append(f"{r.failed} node(s) had a singular or numerically unstable kriging system (sum of |weights| "
                                f"above {k2.UNSTABLE_WEIGHT_SUM:g}) and are left empty: add a nugget.")
        n_short = int(np.sum(np.isnan(r.estimate) & np.isfinite(sv.mask_grid(x, y, np.zeros_like(r.estimate), spec,
                                                                                params.blank_distance))))
        if n_short:
            ctx.warnings.append(f"{n_short} node(s) inside the gridded area have fewer than {params.min_neighbours} "
                                "neighbours within the search radius and are left empty.")
        info = {"model": model.to_dict(), "model_source": "fitted" if fitted else "entered",
                "samples_after_block_mean": r.n_samples, "neighbours": params.neighbours,
                "min_neighbours": params.min_neighbours, "search_radius": params.search_radius,
                "quadrant_search": params.quadrant_search, "singular": r.failed,
                "std_range": [float(np.nanmin(std)), float(np.nanmax(std))] if np.isfinite(std).any() else None}
        if fitted:
            info["variogram_fit"] = {k_: fitted[k_] for k_ in ("lag", "n_lags", "data_variance", "subset", "fits", "chosen")}
        return z, std, info


# ------------------------------------------------------------------ grid filters


class _FFTParams(BaseModel):
    pad_fraction: float = Field(0.5, ge=0.1, le=2.0, description="Padding as a fraction of the grid size (both sides together)")
    output_name: str | None = None


class _GridFilterOp(Operation):
    category = "Geophysics / Potential fields"
    output_kind = "raster"
    inputs = [InputSpec("grid", "raster", "Gridded potential-field data (projected CRS)")]
    limitations = FFT_LIMITS
    suffix: ClassVar[str] = ""

    def validate(self, inputs, params) -> list[str]:
        r = inputs["grid"]
        if r.kind != "raster":
            raise OperationValidationError("Input must be a raster grid")
        crs = CRS.from_wkt(r.crs_wkt)
        if not crs.is_projected:
            raise OperationValidationError("The grid must be in a projected CRS (metres)")
        m = r.metadata_ or {}
        t = m.get("transform", [1, 0, 0, 0, -1, 0])
        if abs(t[1]) > 1e-12 or abs(t[3]) > 1e-12:
            raise OperationValidationError("Rotated grids are not supported")
        if (m.get("width") or 0) * (m.get("height") or 0) > MAX_FFT_CELLS:
            raise OperationValidationError(f"Grid exceeds {MAX_FFT_CELLS} cells; resample it first")
        w = []
        if not (m.get("geophysics") or {}):
            w.append("The grid carries no geophysical metadata (units and field direction unknown).")
        return w + self.extra_validate(r, params)

    def extra_validate(self, r: Dataset, params) -> list[str]:
        return []

    def compute(self, z, dx, dy, params, meta, ctx: ExecContext) -> tuple[np.ndarray, str, str]:
        """Return (grid, quantity description, units)."""
        raise NotImplementedError

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        r = ctx.inputs["grid"]
        meta = dict((r.metadata_ or {}).get("geophysics") or {})
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            z = src.read(1, masked=True).astype("float64").filled(np.nan)
            dx, dy = abs(src.transform.a), abs(src.transform.e)
            transform, crs_wkt = src.transform, src.crs.to_wkt()
        ctx.progress(0.2, "Transforming")
        try:
            out, quantity, units = self.compute(z, dx, dy, params, meta, ctx)
        except pf.PotentialFieldError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.progress(0.8, "Writing grid")
        chain = list(meta.get("chain") or []) + [{"operation": self.id, "parameters": params.model_dump()}]
        new_meta = meta | {"quantity": quantity, "units": units, "chain": chain}
        return [_write_grid(ctx, out, transform, crs_wkt, params.output_name or f"{r.name} — {self.suffix}", f"{quantity} ({units})",
                            self.id, params.model_dump(), [str(r.id)], new_meta)]


def _units(meta: dict) -> str:
    return meta.get("units") or "units"


class UpParams(_FFTParams):
    height: float = Field(..., gt=0, le=100000, description="Continuation height above the observation surface (m)")


class UpwardContinuationOp(_GridFilterOp):
    id = "potential.upward_continuation"
    title = "Upward continuation"
    description = "Field at a higher level: multiplies the spectrum by exp(-|k| h). Attenuates short wavelengths (shallow sources, noise)."
    Params = UpParams
    references = [REF_BLAKELY]
    suffix = "upward continued"

    def compute(self, z, dx, dy, p, meta, ctx):
        return pf.upward_continuation(z, dx, dy, p.height, pad_fraction=p.pad_fraction), f"{meta.get('quantity', 'field')} up {p.height:g} m", _units(meta)


class DownParams(_FFTParams):
    depth: float = Field(..., gt=0, description="Continuation distance downward (m)")
    cutoff_wavelength: float = Field(..., gt=0, description="Low-pass cut-off wavelength (m); shorter wavelengths are removed")


class DownwardContinuationOp(_GridFilterOp):
    id = "potential.downward_continuation"
    title = "Downward continuation (stabilised)"
    description = "Field at a lower level: exp(+|k| h) with a cosine low-pass. Inherently unstable; the maximum amplification is reported."
    Params = DownParams
    references = [REF_BLAKELY]
    limitations = FFT_LIMITS + ["Amplifies noise exponentially; continuing below the top of the sources is physically meaningless."]
    suffix = "downward continued"

    def extra_validate(self, r, p):
        w = []
        gs = (r.metadata_ or {}).get("geophysics", {}).get("survey") or {}
        if gs.get("sensor_height_m") is not None and p.depth > gs["sensor_height_m"]:
            w.append(f"Continuation depth {p.depth:g} m exceeds the sensor height ({gs['sensor_height_m']:g} m): the level lies below the ground surface.")
        return w

    def compute(self, z, dx, dy, p, meta, ctx):
        out, amp = pf.downward_continuation(z, dx, dy, p.depth, p.cutoff_wavelength, pad_fraction=p.pad_fraction)
        ctx.warnings.append(f"Maximum amplification applied: {amp:.3g}× (noise at the cut-off wavelength is multiplied by this factor).")
        if amp > 50:
            ctx.warnings.append("Amplification > 50×: the result is probably dominated by noise; increase the cut-off wavelength or reduce the depth.")
        return out, f"{meta.get('quantity', 'field')} down {p.depth:g} m (λc {p.cutoff_wavelength:g} m, max gain {amp:.3g})", _units(meta)


class VDParams(_FFTParams):
    order: int = Field(1, ge=1, le=3, description="Derivative order")


class VerticalDerivativeOp(_GridFilterOp):
    id = "potential.vertical_derivative"
    title = "Vertical derivative"
    description = "n-th vertical derivative (z positive down): spectrum multiplied by |k|^n. Sharpens shallow sources."
    Params = VDParams
    references = [REF_BLAKELY]
    suffix = "vertical derivative"

    def compute(self, z, dx, dy, p, meta, ctx):
        u = _units(meta)
        return (pf.vertical_derivative(z, dx, dy, p.order, pad_fraction=p.pad_fraction), f"d{'' if p.order == 1 else p.order}/dz{'' if p.order == 1 else p.order} (z down)",
                f"{u}/m" if p.order == 1 else f"{u}/m^{p.order}")


class HDParams(_FFTParams):
    component: Literal["x", "y", "total"] = Field("total", description="x = east, y = north, total = sqrt(x² + y²)")


class HorizontalDerivativeOp(_GridFilterOp):
    id = "potential.horizontal_derivative"
    title = "Horizontal derivative / total horizontal gradient"
    description = "dT/dx (east), dT/dy (north) or the total horizontal gradient, computed in the wavenumber domain (i·k)."
    Params = HDParams
    references = [REF_BLAKELY]
    suffix = "horizontal derivative"

    def compute(self, z, dx, dy, p, meta, ctx):
        u = f"{_units(meta)}/m"
        if p.component == "total":
            return pf.total_horizontal_gradient(z, dx, dy, pad_fraction=p.pad_fraction), "total horizontal gradient", u
        gx, gy = pf.horizontal_derivatives(z, dx, dy, pad_fraction=p.pad_fraction)
        return (gx, "d/dx (east)", u) if p.component == "x" else (gy, "d/dy (north)", u)


class ASParams(_FFTParams):
    pass


class AnalyticSignalOp(_GridFilterOp):
    id = "magnetics.analytic_signal"
    title = "Analytic signal amplitude (3-D)"
    description = "sqrt((dT/dx)² + (dT/dy)² + (dT/dz)²). Peaks over source edges; weakly dependent on magnetisation direction."
    Params = ASParams
    references = [REF_ROEST, REF_MACLEOD]
    suffix = "analytic signal"

    def compute(self, z, dx, dy, p, meta, ctx):
        return pf.analytic_signal(z, dx, dy, pad_fraction=p.pad_fraction), "analytic signal amplitude", f"{_units(meta)}/m"


class _DirParams(_FFTParams):
    inclination: float | None = Field(None, ge=-90, le=90, description="Field inclination (degrees, + down). Default: registered survey value")
    declination: float | None = Field(None, ge=-180, le=180, description="Field declination (degrees, east +). Default: registered survey value")
    magnetisation_inclination: float | None = Field(None, ge=-90, le=90, description="Only for known remanence; default induced (= field)")
    magnetisation_declination: float | None = Field(None, ge=-180, le=180, description="Only for known remanence; default induced (= field)")


def _field(r: Dataset, p) -> tuple[tuple[float, float], tuple[float, float] | None]:
    if ((r.metadata_ or {}).get("geophysics") or {}).get("method") == "gravity":
        raise OperationValidationError("Reduction to the pole/equator applies to magnetic data, not gravity")
    f = ((r.metadata_ or {}).get("geophysics") or {}).get("field") or {}
    inc = p.inclination if p.inclination is not None else f.get("inclination")
    dec = p.declination if p.declination is not None else f.get("declination")
    if inc is None or dec is None:
        raise OperationValidationError("Geomagnetic inclination and declination are required (the survey has none registered). "
                                       "TerraForge does not compute IGRF; obtain them for the survey date and location (e.g. NOAA/BGS calculators).")
    mag = None
    if p.magnetisation_inclination is not None or p.magnetisation_declination is not None:
        if p.magnetisation_inclination is None or p.magnetisation_declination is None:
            raise OperationValidationError("Give both magnetisation inclination and declination, or neither (induced)")
        mag = (p.magnetisation_inclination, p.magnetisation_declination)
    return (inc, dec), mag


def _amp_warning(ctx: ExecContext, amp: float) -> None:
    ctx.warnings.append(f"Maximum filter amplitude {amp:.3g}× (values > 10 indicate noise amplification perpendicular to the declination).")


class RTPOp(_GridFilterOp):
    id = "magnetics.reduction_to_pole"
    title = "Reduction to the pole"
    description = "Transforms the anomaly to what it would be with vertical field and magnetisation (Baranov 1957; Blakely eq. 12.31)."
    Params = _DirParams
    references = [REF_BARANOV, REF_BLAKELY, REF_MACLEOD]
    limitations = FFT_LIMITS + [
        "Assumes induced magnetisation unless a remanent direction is given; unknown remanence makes RTP misleading.",
        "Unstable at low magnetic latitudes (|I| < ~20°): the filter amplitude is reported and a warning is raised; no amplitude correction is applied.",
        "A linear regional is not preserved (only the mean); remove the regional first if needed.",
    ]
    suffix = "RTP"

    def extra_validate(self, r, p):
        (inc, _), _ = _field(r, p)
        if abs(inc) < 20:
            return [f"|I| = {abs(inc):g}° < 20°: reduction to the pole is unstable at this magnetic latitude; consider reduction to the equator or the analytic signal."]
        return []

    def compute(self, z, dx, dy, p, meta, ctx):
        f, m = _field(ctx.inputs["grid"], p)
        out, amp = pf.reduce_direction(z, dx, dy, f, m, (90.0, 0.0), pad_fraction=p.pad_fraction)
        _amp_warning(ctx, amp)
        return out, f"RTP (I {f[0]:g}°, D {f[1]:g}°{'' if m is None else f'; M {m[0]:g}°/{m[1]:g}°'})", _units(meta)



class RTEOp(RTPOp):
    id = "magnetics.reduction_to_equator"
    title = "Reduction to the equator"
    description = "Transforms the anomaly to horizontal field and magnetisation with the same declination. Stable alternative to RTP at low latitudes (anomalies become negative lows over sources)."
    suffix = "RTE"

    def extra_validate(self, r, p):
        return []

    def compute(self, z, dx, dy, p, meta, ctx):
        f, m = _field(ctx.inputs["grid"], p)
        out, amp = pf.reduce_direction(z, dx, dy, f, m, (0.0, f[1]), pad_fraction=p.pad_fraction)
        _amp_warning(ctx, amp)
        return out, f"RTE (I {f[0]:g}°, D {f[1]:g}°)", _units(meta)


class RegResParams(_FFTParams):
    method: Literal["polynomial", "upward_continuation"] = Field("polynomial", description="Regional estimate")
    order: int = Field(1, ge=0, le=3, description="Polynomial order (method = polynomial)")
    height: float | None = Field(None, gt=0, description="Continuation height for the regional (method = upward_continuation)")
    output: Literal["residual", "regional"] = Field("residual", description="Grid written: the residual (data − regional) or the regional")


class RegionalResidualOp(_GridFilterOp):
    id = "potential.regional_residual"
    title = "Regional–residual separation"
    description = "Regional = least-squares polynomial surface or the upward-continued field; residual = data − regional."
    Params = RegResParams
    references = [REF_BLAKELY, "Telford, W.M., Geldart, L.P., Sheriff, R.E. (1990). Applied Geophysics, 2nd ed., §2.7. Cambridge University Press."]
    limitations = FFT_LIMITS + ["The separation is not unique: the choice of order or height determines what is called 'regional'."]
    suffix = "residual"

    def extra_validate(self, r, p):
        if p.method == "upward_continuation" and p.height is None:
            raise OperationValidationError("height is required for an upward-continuation regional")
        return []

    def compute(self, z, dx, dy, p, meta, ctx):
        if p.method == "polynomial":
            reg = pf.polynomial_trend(z, p.order)
            label = f"polynomial order {p.order}"
        else:
            reg = pf.upward_continuation(z, dx, dy, p.height, pad_fraction=p.pad_fraction)
            label = f"upward continued {p.height:g} m"
        if p.output == "regional":
            return reg, f"regional ({label})", _units(meta)
        return z - reg, f"residual (regional: {label})", _units(meta)


GEOPHYSICS_OPS = (GridOp, UpwardContinuationOp, DownwardContinuationOp, VerticalDerivativeOp, HorizontalDerivativeOp,
                  AnalyticSignalOp, RTPOp, RTEOp, RegionalResidualOp)


# ------------------------------------------------------------------ gravity reduction


class GravityReduceParams(BaseModel):
    density: float = Field(2.67, gt=0.5, lt=4.0, description="Reduction (Bouguer and terrain) density, g/cm³")
    atmospheric: bool = Field(True, description="Apply the atmospheric correction (Hinze et al. 2005)")
    terrain_dem_id: str | None = Field(None, description="DEM dataset for the terrain correction (none: simple Bouguer only)")
    tc_inner_radius: float = Field(1000.0, gt=0, le=20000, description="Terrain correction inner zone radius (m), DEM resolution")
    tc_outer_radius: float = Field(5000.0, gt=0, le=20000, description="Terrain correction outer radius (m), block-averaged DEM")
    tc_outer_cell: float | None = Field(None, gt=0, description="Outer-zone cell size (m); default 4 DEM cells")
    tc_near_cells: int = Field(3, ge=0, le=10, description="Terrain correction near zone: DEM cells on each side of the "
                                                         "station's cell re-gridded finely around the station (0: off)")
    tc_near_subdivision: int = Field(5, ge=1, le=25, description="Near zone: sub-cells per DEM cell (bilinear heights; "
                                                               "1: off)")
    tc_curvature: bool = Field(True, description="Lower distant terrain by the Earth-curvature drop d²/2R relative to "
                                                 "the station's tangent plane")
    bouguer_geometry: Literal["slab", "spherical_cap"] = Field(
        "slab", description="Bouguer correction: infinite slab, or spherical cap of 166.735 km arc (slab + Bullard B, "
                            "Hinze et al. 2005). With the cap, the terrain correction is measured from the sphere "
                            "through the station")
    earth_tide: bool = Field(False, description="Remove the Earth tide from relative readings (Moon and Sun, astropy "
                                                "ephemerides). Leave off if the meter already applied a tide correction")
    tide_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="Survey date (YYYY-MM-DD) when the "
                                                                                     "times are hours of the day")
    tide_utc_offset_h: float = Field(0.0, ge=-14, le=14, description="Local time - UTC (h) of times without a time zone "
                                                                     "(e.g. -3 for Brasília)")
    tide_factor: float = Field(1.16, gt=0.9, lt=1.4, description="Gravimetric factor (1.16 elastic Earth; Longman 1959 "
                                                                 "used 1.20)")
    geoid_model: Literal["none", "egm96"] = Field("none", description="Geoid undulation N for orthometric heights without a geoid "
                                                                      "field: built-in EGM96 (15′ grid, NGA, public domain)")
    geoid_dataset_id: str | None = Field(None, description="Geoid grid imported as a raster (N in metres, e.g. EGM2008 or a national "
                                                           "model); takes precedence over geoid_model")
    ocean_loading_blq: str | None = Field(None, max_length=500_000, description="Ocean tide loading: BLQ text with the gravity "
                                                                           "('GRAV') coefficients of one or more sites (e.g. from the "
                                                                           "Onsala ocean-loading service); each station uses the nearest site")
    ocean_loading_convention: Literal["positive_up", "positive_increase"] = Field(
        "positive_up", description="Sign of the BLQ gravity values: positive upwards = decrease of g (Onsala, SPOTL), or positive = "
                                   "increase of g")
    ocean_loading_units: Literal["scf", "nm/s2", "ugal", "mgal"] = Field("scf", description="Units of the BLQ gravity row; 'scf': "
                                                                                           "from the record's SCF factor")
    water_density: float = Field(1.03, gt=0.9, lt=1.2, description="Sea-water density for the marine Bouguer correction, g/cm³")
    tc_regional_dem_id: str | None = Field(None, description="Regional terrain model for the terrain correction beyond the "
                                                             "outer radius (spherical cap only), e.g. a 30-arc-second DEM")
    tc_regional_radius: float = Field(166735.0, gt=0, le=166735.0, description="Regional zone outer arc distance (m); "
                                                                               "Hinze et al. 2005 use 166.735 km")
    output_name: str | None = None


class GravityReduceOp(Operation):
    id = "gravity.reduce"
    title = "Gravity reduction (free-air, Bouguer, terrain)"
    category = "Geophysics / Gravity"
    description = ("Drift correction of relative readings (if registered as such), WGS 84 normal gravity, second-order free-air, "
                   "atmospheric, Bouguer slab or spherical cap, and optional prism terrain correction. Produces a new station layer with every term.")
    inputs = [InputSpec("survey", "vector", "Registered gravity survey (stations)", ["Point"])]
    Params = GravityReduceParams
    output_kind = "vector"
    references = [
        "NIMA (2000). TR8350.2: Department of Defense World Geodetic System 1984, 3rd ed.",
        "Hinze, W.J. et al. (2005). New standards for reducing gravity data: the North American gravity database. Geophysics 70(4), J25-J32.",
        "Bullard, E.C. (1936). Gravity measurements in East Africa. Phil. Trans. R. Soc. London A 235, 445-531.",
        "LaFehr, T.R. (1991). An exact solution for the gravity curvature (Bullard B) correction. Geophysics 56(8), 1179-1184.",
        ("Argast, D., Bacchin, M., Tracey, R. (2009). An extension of the closed-form solution for the gravity curvature "
         "(Bullard B) correction in the marine and airborne cases. ASEG Extended Abstracts 2009, 1-6."),
        "Nagy, D. (1966). The gravitational attraction of a right rectangular prism. Geophysics 31(2), 362-371.",
    ]
    limitations = [
        ("Spherical cap (option): a uniform shell of the station's height out to 166.735 km on a sphere of the GRS80 "
         "mean radius; terrain beyond the terrain-correction radius (max 20 km) is not corrected, so the cap stands "
         "for it as a uniform layer."),
        ("Terrain correction limited to the DEM extent and the outer radius (max 20 km): flat-topped vertical prisms, "
         "with the Earth-curvature drop applied to their heights (not a spherical prism geometry); beyond the outer "
         "radius the flat Bouguer slab stands."),
        ("Near the station the DEM is interpolated bilinearly between cell centres: relief finer than the DEM cell "
         "(a cliff, a road cut) is not seen; station elevations and DEM heights must agree (misfits are reported)."),
        ("Earth tide (option) from the Moon and Sun with one gravimetric factor (no frequency-dependent Love numbers, no "
         "tidal tilt); drift is linear between base readings only, no extrapolation."),
        ("Ocean tide loading (option) from BLQ coefficients that the user supplies (11 constituents, spline-interpolated "
         "admittance to 342 tides); each station uses the nearest BLQ site."),
        ("With orthometric heights and no geoid undulation (field, model or grid) the anomalies are the classical (geoidal) "
         "ones; with N they use ellipsoidal heights h = H + N and the indirect effect (classical minus ellipsoidal) is reported."),
        ("Marine: the water layer below the sea surface is replaced by rock (marine Bouguer anomaly); the layer between the "
         "geoid and the ellipsoid is not modelled. Airborne: the terrain below the aircraft is a uniform layer (slab or cap) "
         "seen from the aircraft altitude. Their prism terrain correction replaces that layer by the DEM (sea floor or terrain) "
         "and can be negative; the regional zone is for ground surveys only."),
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = (ds.metadata_ or {}).get("geophysics") or {}
        if g.get("method") != "gravity":
            raise OperationValidationError("Input must be registered as a gravity survey")
        if g.get("channel_kind") not in ("observed_gravity", "relative_reading"):
            raise OperationValidationError("The registered channel is already an anomaly; reduction needs observed gravity or relative readings")
        if params.tc_outer_radius < params.tc_inner_radius:
            raise OperationValidationError("Outer radius must be >= inner radius")
        w = []
        gi = g.get("gravity") or {}
        stype = gi.get("survey_type") or "ground"
        if stype != "ground" and params.tc_regional_dem_id:
            raise OperationValidationError(f"The regional terrain zone is for ground surveys; this survey is {stype}")
        if stype != "ground" and params.terrain_dem_id:
            w.append("Marine/airborne terrain correction: the DEM must hold sea-floor depths as negative heights (marine) "
                     "or the terrain (airborne), in the same vertical datum as the survey's heights; the correction can be "
                     "negative.")
        if params.geoid_dataset_id or params.geoid_model != "none":
            if gi.get("height_type") != "orthometric":
                w.append("The heights are ellipsoidal already: the geoid model is not used.")
            elif gi.get("geoid_field"):
                w.append("The survey has a geoid undulation field: it is used instead of the geoid model.")
        if params.terrain_dem_id is None and stype == "ground":
            w.append("No DEM: only the simple Bouguer anomaly is computed (no terrain correction).")
        if params.earth_tide:
            gi = (inputs["survey"].metadata_ or {}).get("geophysics", {})
            if gi.get("channel_kind") != "relative_reading":
                raise OperationValidationError("The Earth tide is removed from relative meter readings (with their times)")
            w.append("Earth tide on: make sure the meter did not already apply a tide correction (CG-5/CG-6 can), or it "
                     "is removed twice.")
        if params.ocean_loading_blq:
            if g.get("channel_kind") != "relative_reading":
                raise OperationValidationError("Ocean loading is removed from relative meter readings (with their times)")
            w.append("Ocean loading on: make sure the meter or its software did not already remove it.")
        if params.tc_regional_dem_id:
            if params.bouguer_geometry != "spherical_cap":
                raise OperationValidationError("A regional terrain zone goes with the spherical-cap Bouguer correction "
                                               "(Hinze et al. 2005); choose the spherical cap")
            if params.terrain_dem_id is None:
                raise OperationValidationError("The regional terrain zone starts at the outer radius: give a local DEM "
                                               "for the zones inside it")
            if params.tc_regional_radius <= params.tc_outer_radius:
                raise OperationValidationError("The regional radius must exceed the outer radius")
        return w

    def _geoid(self, ctx, params, gi, gdf, num):
        """Geoid undulation N at the stations, or (None, None) when the heights need none or none is available."""
        from ..geophysics import geoid as gd

        if gi.get("height_type") != "orthometric":
            return None, None
        if gi.get("geoid_field"):
            return num(gi["geoid_field"]), f"field {gi['geoid_field']}"
        lon, lat = gdf["_lon"].to_numpy(), gdf["_lat"].to_numpy()
        if params.geoid_dataset_id:
            gds = ctx.db.get(Dataset, uuid.UUID(params.geoid_dataset_id))
            if gds is None or gds.kind != "raster" or gds.project_id != ctx.project.id:
                raise OperationValidationError("Geoid grid not found in this project")
            N = gd.undulation(lon, lat, abs_from_data(gds.storage_path))
            label = f"grid {gds.name}"
        elif params.geoid_model == "egm96":
            N, label = gd.undulation(lon, lat), gd.EGM96_LABEL
        else:
            return None, None
        bad = int(np.isnan(N).sum())
        if bad:
            ctx.warnings.append(f"{bad} station(s) outside the geoid grid (or next to its NoData): their anomalies are blank.")
        return N, label

    @staticmethod
    def _utc_times(params, traw, what: str):
        """UTC times of the readings: date-times (naive ones shifted by the UTC offset) or hours of the day + the date."""
        import pandas as pd

        hours = pd.to_numeric(traw, errors="coerce")
        if hours.notna().any() and hours.notna().mean() > 0.5:
            if not params.tide_date:
                raise OperationValidationError(f"The times are hours of the day: give the survey date for the {what}")
            return pd.Timestamp(params.tide_date) + pd.to_timedelta(hours - params.tide_utc_offset_h, unit="h")
        dt = pd.to_datetime(traw, errors="coerce")
        if getattr(dt.dt, "tz", None) is not None:
            return dt.dt.tz_convert("UTC").dt.tz_localize(None)
        return dt - pd.to_timedelta(params.tide_utc_offset_h, unit="h")

    def _ocean_loading(self, ctx, params, gdf, traw, info) -> np.ndarray:
        """Change of measured gravity (mGal) from ocean tide loading at every reading (nearest BLQ site)."""
        from pyproj import Geod

        from ..geophysics import oceanload as ol

        try:
            sites = [s for s in ol.parse_blq(params.ocean_loading_blq) if s.kind == "gravity"]
        except ol.OceanLoadingError as exc:
            raise OperationValidationError(str(exc)) from exc
        if not sites:
            raise OperationValidationError("The BLQ text has no gravity record (the site line must say GRAV, as in the "
                                           "Onsala 'gravity + tilt' output)")
        t = self._utc_times(params, traw, "ocean loading")
        lon, lat = gdf["_lon"].to_numpy(), gdf["_lat"].to_numpy()
        ok = t.notna().to_numpy() & np.isfinite(lon) & np.isfinite(lat)
        if len(sites) == 1 and sites[0].lon is None:
            idx, dist = np.zeros(len(gdf), int), np.full(len(gdf), np.nan)
            ctx.warnings.append("The BLQ record gives no position: it is used for every station.")
        else:
            if any(s.lon is None for s in sites):
                raise OperationValidationError("With several BLQ sites, every record needs its lon/lat line")
            g = Geod(ellps="WGS84")
            d = np.array([g.inv(lon, lat, np.full(len(lon), s.lon), np.full(len(lat), s.lat))[2] for s in sites])
            idx, dist = np.argmin(d, axis=0), np.min(d, axis=0)
            far = int(np.sum(dist[ok] > 10_000))
            if far:
                ctx.warnings.append(f"{far} reading(s) more than 10 km from the nearest BLQ site: near the coast the loading "
                                    "changes over short distances; compute coefficients for those stations.")
        units = None if params.ocean_loading_units == "scf" else params.ocean_loading_units
        out = np.full(len(gdf), np.nan)
        try:
            for k, s in enumerate(sites):
                sel = ok & (idx == k)
                if sel.any():
                    out[sel] = ol.gravity_change(s, t[sel].to_numpy(dtype="datetime64[ns]"), params.ocean_loading_convention, units)
        except ol.OceanLoadingError as exc:
            raise OperationValidationError(str(exc)) from exc
        info["ocean_loading"] = {"method": "BLQ admittances interpolated to 342 tides (method of IERS HARDISP, Agnew)",
                                 "sites": [{"name": s.name, "lon": s.lon, "lat": s.lat, "scf": s.scale} for s in sites],
                                 "convention": params.ocean_loading_convention, "units": params.ocean_loading_units,
                                 "max_distance_km": None if np.all(np.isnan(dist)) else round(float(np.nanmax(dist[ok])) / 1000, 3),
                                 "range_mgal": [float(np.nanmin(out)), float(np.nanmax(out))]}
        return out

    def _tide(self, ctx, params, gdf, traw, elev, info) -> np.ndarray:
        """Earth tide (mGal) at every reading: UTC times from date-times (naive ones shifted by the UTC offset) or from
        hours of the day + the survey date; longitudes/latitudes from the stations."""
        from sqlalchemy import text as sqltext

        from ..geophysics import gravity as gr

        t = self._utc_times(params, traw, "Earth tide")
        ok = t.notna().to_numpy() & np.isfinite(elev)
        if not ok.any():
            raise OperationValidationError("No reading has a usable time for the Earth tide")
        ll = dict((str(k), (x, y)) for k, x, y in ctx.db.execute(sqltext(
            "SELECT id, ST_X(geom_wgs84), ST_Y(geom_wgs84) FROM features WHERE dataset_id = :d"),
            {"d": str(ctx.inputs["survey"].id)}).all())
        lon = np.array([ll.get(str(f), (np.nan, np.nan))[0] for f in gdf["tf_fid"]], dtype=float)
        lat = gdf["_lat"].to_numpy(dtype=float)
        ok &= np.isfinite(lon) & np.isfinite(lat)
        tide = np.full(len(gdf), np.nan)
        ctx.progress(0.08, "Earth tide (Moon and Sun)")
        tide[ok] = gr.earth_tide(lat[ok], lon[ok], elev[ok], t[ok].to_numpy(dtype="datetime64[ns]"), params.tide_factor)
        if (~ok).any():
            ctx.warnings.append(f"{int((~ok).sum())} reading(s) without time or position: no tide, left blank.")
        info["tide"] = {"method": "Newtonian point-mass tide of the Moon and Sun (all degrees), vertical component, "
                                  "times gravimetric factor", "ephemeris": "astropy built-in (ERFA), offline",
                        "gravimetric_factor": params.tide_factor, "utc_offset_h": params.tide_utc_offset_h,
                        "survey_date": params.tide_date, "range_mgal": [float(np.nanmin(tide)), float(np.nanmax(tide))],
                        "utc_span": [str(t[ok].min()), str(t[ok].max())]}
        return tide

    MAX_REGIONAL_CELLS = 25_000_000

    def _regional(self, ctx, params, ds, gdf, elev, info) -> np.ndarray:
        """Regional zone (outer radius -> regional radius) from a terrain model in geographic coordinates (other CRSs
        are resampled to longitude/latitude at about their own resolution)."""
        from rasterio.warp import Resampling, calculate_default_transform, reproject
        from rasterio.windows import from_bounds

        from ..geophysics import gravity as gr
        from ..services.crs_service import transformer

        rdem = ctx.db.get(Dataset, uuid.UUID(params.tc_regional_dem_id))
        if rdem is None or rdem.kind != "raster" or rdem.project_id != ctx.project.id:
            raise OperationValidationError("Regional terrain model not found in this project")
        sx = np.array([p.x for p in gdf.geometry])
        sy = np.array([p.y for p in gdf.geometry])
        lon, lat = (np.asarray(a) for a in transformer(CRS.from_wkt(ds.crs_wkt), CRS.from_epsg(4326)).transform(sx, sy))
        ok = np.isfinite(elev) & np.isfinite(lon) & np.isfinite(lat)
        rdeg = params.tc_regional_radius / 111000.0 * 1.1
        lat_pad = rdeg
        lon_pad = rdeg / max(0.05, math.cos(math.radians(min(89.0, float(np.nanmax(np.abs(lat[ok])))))))
        bounds = (float(np.nanmin(lon[ok])) - lon_pad, float(np.nanmin(lat[ok])) - lat_pad,
                  float(np.nanmax(lon[ok])) + lon_pad, float(np.nanmax(lat[ok])) + lat_pad)
        with rasterio.open(abs_from_data(rdem.storage_path)) as src:
            rcrs = CRS.from_wkt(src.crs.to_wkt())
            if rcrs.is_geographic:
                b = tuple(transformer(CRS.from_epsg(4326), rcrs).transform_bounds(*bounds)) if rcrs != CRS.from_epsg(4326) \
                    else bounds
                win = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
                win = win.intersection(rasterio.windows.Window(0, 0, src.width, src.height))
                if win.width * win.height > self.MAX_REGIONAL_CELLS:
                    raise OperationValidationError("The regional terrain model is too fine for this area: resample it "
                                                   "to 30 arc seconds (about 1 km) or coarser")
                z = src.read(1, window=win, masked=True).astype("float64").filled(np.nan)
                t = src.window_transform(win)
                if abs(t.b) > 1e-12 or abs(t.d) > 1e-12:
                    raise OperationValidationError("Rotated regional grids are not supported")
                west, north, dlon, dlat = t.c, t.f, t.a, -t.e
            else:
                tr, w, h = calculate_default_transform(src.crs, "EPSG:4326", src.width, src.height, *src.bounds)
                if w * h > self.MAX_REGIONAL_CELLS:
                    raise OperationValidationError("The regional terrain model is too large: resample it to about 1 km")
                z = np.full((h, w), np.nan)
                reproject(rasterio.band(src, 1), z, dst_transform=tr, dst_crs="EPSG:4326", dst_nodata=np.nan,
                          resampling=Resampling.average)
                west, north, dlon, dlat = tr.c, tr.f, tr.a, -tr.e
                ctx.warnings.append("The regional terrain model was resampled to longitude/latitude (cell averages).")
        ny, nx = z.shape
        # coverage: how far the model reaches from each station (to its nearest edge)
        east, south = west + nx * dlon, north - ny * dlat
        reach_lat = np.minimum(north - lat[ok], lat[ok] - south) * 111195.0
        reach_lon = np.minimum(east - lon[ok], lon[ok] - west) * 111195.0 * np.cos(np.radians(lat[ok]))
        reach = float(np.min(np.minimum(reach_lat, reach_lon)))
        if reach < params.tc_regional_radius:
            ctx.warnings.append(f"The regional terrain model reaches only {reach / 1000:.1f} km from some stations "
                                f"(regional radius {params.tc_regional_radius / 1000:.1f} km): terrain beyond it is "
                                "missing from the correction.")
        cell_m = dlat * 111195.0
        if cell_m > params.tc_outer_radius / 2:
            ctx.warnings.append(f"Regional cells (~{cell_m / 1000:.1f} km) are coarse for an outer radius of "
                                f"{params.tc_outer_radius / 1000:.1f} km.")
        out = np.full(len(gdf), np.nan)
        vals, rinfo = gr.regional_terrain_correction(
            z, west, north, dlon, dlat, lon[ok], lat[ok], elev[ok], params.density, params.tc_outer_radius,
            params.tc_regional_radius, progress=lambda f: ctx.progress(0.9 + 0.08 * f, "Regional terrain correction"))
        out[ok] = vals
        info["terrain"]["regional"] = rinfo | {"dem_id": str(rdem.id), "dem_name": rdem.name, "coverage_m": reach,
                                               "nodata_cells": int(np.isnan(z).sum())}
        return out

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd
        from sqlalchemy import text as sqltext

        from ..geophysics import gravity as gr
        from ..services.export import dataset_gdf
        from ..services.importers import _finish_vector_derived

        ds = ctx.inputs["survey"]
        g = ds.metadata_["geophysics"]
        gi = g["gravity"]
        gdf = dataset_gdf(ctx.db, ds)
        ll = {r[0]: (r[1], r[2]) for r in ctx.db.execute(
            sqltext("SELECT id, ST_X(geom_wgs84), ST_Y(geom_wgs84) FROM features WHERE dataset_id = :d"), {"d": str(ds.id)}).all()}
        gdf["_lon"] = gdf["tf_fid"].map(lambda i: ll[i][0]).astype(float)
        gdf["_lat"] = gdf["tf_fid"].map(lambda i: ll[i][1]).astype(float)

        def num(col):
            return pd.to_numeric(gdf[col], errors="coerce").to_numpy(dtype=float) if col else None

        val = num(g["channel"])
        elev = num(gi["elevation_field"])
        notes: list[str] = []
        info: dict = {}
        tide_vals = None
        load_vals = None
        if g["channel_kind"] == "relative_reading":
            traw = gdf[gi["time_field"]]
            t = pd.to_numeric(traw, errors="coerce")
            if t.isna().all():
                dt = pd.to_datetime(traw, errors="coerce", utc=True)
                t = (dt - dt.min()).dt.total_seconds() / 3600.0
                notes.append("Times parsed as date-times; drift rates are per hour.")
            base = gdf[gi["base_field"]].astype(str).str.strip().str.lower().isin(["1", "true", "yes", "y", "t", "base"])
            if params.earth_tide:
                tide_vals = self._tide(ctx, params, gdf, traw, elev, info)
                val = val - tide_vals / (gi.get("calibration_factor") or 1.0)
            if params.ocean_loading_blq:
                load_vals = self._ocean_loading(ctx, params, gdf, traw, info)
                val = val - load_vals / (gi.get("calibration_factor") or 1.0)
            try:
                gobs, dinfo = gr.drift_correct(t.to_numpy(dtype=float), val, base.to_numpy(), gi["base_gravity_mgal"], gi.get("calibration_factor") or 1.0)
            except gr.GravityError as exc:
                raise OperationValidationError(str(exc)) from exc
            info.update(dinfo)
            if info["outside_base_span"]:
                ctx.warnings.append(f"{info['outside_base_span']} reading(s) outside the time span of the base occupations: left blank (no extrapolation).")
        else:
            gobs = val
        ctx.progress(0.15, "Normal gravity and corrections")
        stype = gi.get("survey_type") or "ground"
        N, geoid_src = self._geoid(ctx, params, gi, gdf, num)
        if N is not None:
            h = elev + N
            notes.append(f"Ellipsoidal height h = H + N ({geoid_src}) used for normal gravity and corrections.")
        else:
            h = elev
            if gi["height_type"] == "orthometric":
                notes.append("Orthometric heights without geoid undulation: classical (geoidal) anomalies.")
        cap = params.bouguer_geometry == "spherical_cap"
        lat_ = gdf["_lat"].to_numpy()

        def reduce_at(hh, nn):
            """Free-air and Bouguer terms for sensor heights hh; nn = geoid undulation added to the terrain heights."""
            gamma_ = gr.normal_gravity(lat_)
            hc_ = gr.height_correction(lat_, hh)
            atm_ = gr.atmospheric_correction(hh) if params.atmospheric else np.zeros_like(hh)
            faa_ = gobs - (gamma_ + hc_) + atm_
            if stype == "ground":
                slab_ = gr.bouguer_slab(hh, params.density)
                bc_ = gr.bouguer_cap(hh, params.density) if cap else slab_
            else:
                if stype == "marine":
                    t_ = -np.abs(num(gi["water_depth_field"]))  # depth below the sea surface (geoid): not shifted by N
                else:
                    t_ = num(gi["terrain_height_field"]) + nn
                slab_ = gr.bouguer_layer(hh, t_, params.density, params.water_density, "slab")
                bc_ = gr.bouguer_layer(hh, t_, params.density, params.water_density, "spherical_cap") if cap else slab_
            return gamma_, hc_, atm_, faa_, slab_, bc_

        gamma, hc, atm, faa, slab, bc = reduce_at(h, N if N is not None else 0.0)
        sba = faa - bc
        indirect = None
        if N is not None:  # geophysical indirect effect: classical (geoid heights) minus ellipsoidal anomalies
            _, _, _, faa_c, _, bc_c = reduce_at(elev, 0.0)
            indirect = (faa_c - faa, (faa_c - bc_c) - sba)
            info["indirect_effect"] = {"geoid": geoid_src, "n_min_m": float(np.nanmin(N)), "n_max_m": float(np.nanmax(N)),
                                       "faa_mgal_range": [float(np.nanmin(indirect[0])), float(np.nanmax(indirect[0]))],
                                       "sba_mgal_range": [float(np.nanmin(indirect[1])), float(np.nanmax(indirect[1]))]}
        if stype != "ground":
            info["survey_type"] = stype
            notes.append("Marine Bouguer: the water layer is replaced by rock of the reduction density (water "
                         f"{params.water_density} g/cm³)." if stype == "marine" else
                         "Airborne Bouguer: the terrain below the aircraft as a uniform layer seen from the aircraft altitude.")
        tc = None
        if params.terrain_dem_id:
            dem = ctx.db.get(Dataset, uuid.UUID(params.terrain_dem_id))
            if dem is None or dem.kind != "raster" or dem.project_id != ctx.project.id:
                raise OperationValidationError("Terrain DEM not found in this project")
            with rasterio.open(abs_from_data(dem.storage_path)) as src:
                dcrs = CRS.from_wkt(src.crs.to_wkt())
                if not dcrs.is_projected:
                    raise OperationValidationError("The terrain DEM must be in a projected CRS (metres)")
                if abs(abs(src.transform.a) - abs(src.transform.e)) > 1e-6 * abs(src.transform.a):
                    raise OperationValidationError("The terrain DEM must have square cells")
                z = src.read(1, masked=True).astype("float64").filled(np.nan)
                cell, x0, y1 = abs(src.transform.a), src.transform.c, src.transform.f
            from ..services.crs_service import transformer

            sx = np.array([p.x for p in gdf.geometry])
            sy = np.array([p.y for p in gdf.geometry])
            scrs = CRS.from_wkt(ds.crs_wkt)
            if scrs != dcrs:
                sx, sy = (np.asarray(a) for a in transformer(scrs, dcrs).transform(sx, sy))
            if stype == "ground":
                surface = None
                ok = np.isfinite(elev)
            elif stype == "marine":
                surface = -np.abs(num(gi["water_depth_field"]))
                ok = np.isfinite(elev) & np.isfinite(surface)
            else:
                surface = num(gi["terrain_height_field"])
                ok = np.isfinite(elev) & np.isfinite(surface)
            tc = np.full(len(gdf), np.nan)
            try:
                vals, tinfo = gr.terrain_correction(z, x0, y1, cell, sx[ok], sy[ok], elev[ok], params.density, params.tc_inner_radius,
                                                    params.tc_outer_radius, params.tc_outer_cell,
                                                    progress=lambda f: ctx.progress(0.2 + 0.7 * f, "Terrain correction"),
                                                    near_cells=params.tc_near_cells, near_subdivision=params.tc_near_subdivision,
                                                    curvature=params.tc_curvature,
                                                    reference="sphere" if cap else "plane",
                                                    surface=None if surface is None else surface[ok], water_density=params.water_density)
            except gr.GravityError as exc:
                raise OperationValidationError(str(exc)) from exc
            tc[ok] = vals
            info["terrain"] = tinfo | {"dem_id": str(dem.id), "dem_name": dem.name}
            # station (ground), terrain below the aircraft or sea floor (marine) vs DEM: vertical datum / position check
            ref_h = elev if surface is None else surface
            mis = np.abs(gr.dem_at(z, x0, y1, cell, sx, sy) - ref_h)  # bilinear DEM height at the station
            nbad = int(np.nansum(mis > 10))
            info["terrain"]["station_dem_misfit_m"] = {"median": float(np.nanmedian(mis)), "max": float(np.nanmax(mis))}
            what = {"ground": "station(s) differ", "airborne": "terrain height(s) below the aircraft differ",
                    "marine": "water depth(s) differ"}[stype]
            if nbad:
                ctx.warnings.append(f"{nbad} {what} from the DEM by more than 10 m (position, DEM resolution or vertical datum): check before trusting the terrain correction.")
            notes.append("Terrain correction uses station elevations as given against DEM heights (same vertical datum assumed).")
            if tinfo["skipped_nodata_cells"]:
                ctx.warnings.append(f"{tinfo['skipped_nodata_cells']} DEM NoData cell(s) inside the correction radius were skipped.")
        tc_reg = None
        if params.tc_regional_dem_id and tc is not None:
            tc_reg = self._regional(ctx, params, ds, gdf, elev, info)
            tc = tc + tc_reg
        cba = sba + tc if tc is not None else None
        out = gdf.drop(columns=["tf_fid", "_lat", "_lon"]).copy()
        r3 = lambda a: np.round(a, 4)  # noqa: E731
        out["g_obs_mgal"] = r3(gobs)
        if tide_vals is not None:
            out["tide_mgal"] = r3(tide_vals)
        if load_vals is not None:
            out["ocean_load_mgal"] = r3(load_vals)
        out["h_used_m"] = r3(h)
        if N is not None:
            out["geoid_n_m"] = r3(N)
            out["ie_faa_mgal"] = r3(indirect[0])
            out["ie_sba_mgal"] = r3(indirect[1])
        out["gamma_mgal"] = r3(gamma)
        out["fa_corr_mgal"] = r3(-hc)
        out["atm_corr_mgal"] = r3(atm)
        out["faa_mgal"] = r3(faa)
        out["bouguer_corr_mgal"] = r3(bc)
        if cap:
            out["bullard_b_mgal"] = r3(bc - slab)
        if tc_reg is not None:
            out["tc_regional_mgal"] = r3(tc_reg)
        out["sba_mgal"] = r3(sba)
        if tc is not None:
            out["tc_mgal"] = r3(tc)
            out["cba_mgal"] = r3(cba)
        # repeat stations
        if gi.get("station_field"):
            st = out.assign(_g=gobs).groupby(gdf[gi["station_field"]].astype(str))["_g"]
            rep = st.agg(["count", "std", lambda s: s.max() - s.min()])
            rep = rep[rep["count"] > 1]
            if len(rep):
                info["repeats"] = {"n_stations": int(len(rep)), "max_range_mgal": round(float(rep.iloc[:, 2].max()), 4),
                                   "mean_std_mgal": round(float(rep["std"].mean()), 4)}
        reduction = {"density_g_cm3": params.density, "atmospheric": params.atmospheric, "normal_gravity": "WGS 84 Somigliana (TR8350.2)",
                     "free_air": "second order, Hinze et al. 2005",
                     "bouguer": ("spherical cap, 166.735 km arc, R = 6371008.77 m (slab + Bullard B)" if cap
                                 else "infinite slab (no Bullard B)"),
                     "survey_type": stype,
                     "height_type": gi["height_type"], "notes": notes, **info}
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed",
                     name=params.output_name or f"{ds.name} — reduced (ρ {params.density:g})", source_format="derived")
        meta = {"derived_from": str(ds.id),
                "geophysics": {**{k: g.get(k) for k in ("method", "units", "line_field", "order_field", "survey")}, "gravity": gi,
                               "channel": "cba_mgal" if tc is not None else "sba_mgal", "channel_kind": "bouguer_anomaly", "units": "mGal",
                               "data_status": "processed", "field": None, "reduction": reduction,
                               "quantity": "complete Bouguer anomaly" if tc is not None else "simple Bouguer anomaly"}}
        nd = _finish_vector_derived(ctx.db, ctx.project, nd, out, CRS.from_wkt(ds.crs_wkt), "inherited", ctx.run_id, meta)
        for n_ in notes:
            ctx.warnings.append(n_)
        return [nd]


GEOPHYSICS_OPS = GEOPHYSICS_OPS + (GravityReduceOp,)


# ------------------------------------------------------------------ resistivity / IP inversion


class ERTInvertParams(BaseModel):
    rel_error: float = Field(0.03, gt=0, le=0.5, description="Relative data error (fraction of |R|)")
    floor: float | None = Field(None, gt=0, description="Absolute error floor (Ω); default 0.1 % of the median |R|")
    max_iter: int = Field(15, ge=1, le=50, description="Maximum Gauss-Newton iterations")
    cell_size: float | None = Field(None, gt=0, description="Horizontal cell size (m); default half the electrode spacing")
    depth: float | None = Field(None, gt=0, description="Model depth below the highest electrode (m); default 1.5 × the largest median depth")
    exclude_flagged: bool = Field(True, description="Leave out data flagged by the last QC run")
    invert_ip: bool = Field(True, description="Also invert chargeability when IP data are present")
    ip_rel_error: float = Field(0.05, gt=0, le=0.5, description="Relative error of the apparent chargeability (fraction)")
    ip_floor_mv_v: float = Field(2.0, gt=0, description="IP absolute error floor (mV/V)")
    regularisation: Literal["smooth", "blocky"] = Field("smooth", description="smooth (L2) or blocky (IRLS, L1 on the gradients)")
    max_irls: int = Field(15, ge=1, le=40, description="Maximum IRLS (re-weighting) iterations for the blocky model")
    doi: bool = Field(False, description="Depth-of-investigation index (two more inversions with low and high reference models)")
    doi_factor: float = Field(10.0, ge=2, le=100, description="The two DOI reference resistivities are ρ0/f and ρ0·f")
    doi_cutoff: float = Field(0.1, gt=0, lt=1, description="Cells with |R| at or above this value are below the depth of investigation")
    doi_alpha_scale: float = Field(1.0, ge=1e-3, le=10, description="Smallness weight of the two DOI inversions relative to the model's (smaller: deeper, less conservative DOI)")
    output_name: str | None = None


class ERTInvertOp(Operation):
    id = "resistivity.invert"
    title = "2-D resistivity / IP inversion (SimPEG)"
    category = "Geophysics / Resistivity–IP"
    description = ("Smoothness-constrained Gauss-Newton inversion of transfer resistances for ln(ρ) on a 2.5-D tensor mesh with topography; "
                   "optional linear IP inversion for intrinsic chargeability in the recovered model. Reports χ², coverage and modelling error.")
    inputs = [InputSpec("survey", "ert", "Resistivity/IP line survey")]
    Params = ERTInvertParams
    output_kind = "ert_model"
    references = [
        "Cockett, R. et al. (2015). SimPEG: an open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.",
        "Oldenburg, D.W., Li, Y. (1994). Inversion of induced polarization data. Geophysics 59(9), 1327-1341.",
        "Oldenburg, D.W., Li, Y. (1999). Estimating depth of investigation in DC resistivity and IP surveys. Geophysics 64(2), 403-416.",
        "Farquharson, C.G., Oldenburg, D.W. (1998). Non-linear inversion using general measures of data misfit and model structure. Geophysical Journal International 134(1), 213-227.",
        "Fournier, D., Oldenburg, D.W. (2019). Inversion using spatially variable mixed ℓp norms. Geophysical Journal International 218(1), 268-282.",
        "Edwards, L.S. (1977). A modified pseudosection for resistivity and IP. Geophysics 42(5), 1020-1036.",
    ]
    limitations = [
        "2-D assumption: structures are assumed infinite perpendicular to the line; 3-D bodies off the line are mapped into the section.",
        "Smoothness regularisation produces smooth models: boundaries are blurred and values attenuated; models are non-unique.",
        "Low-coverage cells (see coverage) are controlled by the reference model, not by the data.",
        "IP inversion is linear (DC model fixed) and assumes small chargeabilities.",
        "Blocky models (IRLS) favour piecewise-constant structure aligned with the mesh axes; they are not more 'true' than smooth models, only a different assumption.",
        "The DOI index depends on the reference factor and the smallness weight; it is a guide, not a hard limit.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        if ds.kind != "ert":
            raise OperationValidationError("Input must be a resistivity/IP survey")
        e = (ds.metadata_ or {}).get("ert", {})
        w = []
        if params.exclude_flagged and not e.get("qc"):
            raise OperationValidationError("exclude_flagged requires a QC run; run QC or set exclude_flagged = false")
        if params.invert_ip and not e.get("has_ip"):
            w.append("No IP data: only resistivity is inverted.")
        if e.get("ip_units") == "ms" and params.invert_ip:
            raise OperationValidationError("IP in ms (integral chargeability) cannot be inverted as mV/V; set invert_ip = false")
        if e.get("n_data", 0) > 3000:
            w.append(f"{e['n_data']} data: the inversion may take several minutes.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:

        from ..geophysics import ert_inversion as ei
        from ..geophysics import resistivity as rs
        from ..services.ert import load_tables

        ds = ctx.inputs["survey"]
        el, dat = load_tables(ds)
        keep = np.isfinite(dat.r.to_numpy(float)) & (dat.rhoa.to_numpy(float) > 0)
        n_bad = int((~keep).sum())
        if params.exclude_flagged:
            fl = dat["flags"].fillna("").astype(str).str.len() > 0
            n_flag = int((keep & fl).sum())
            keep &= ~fl.to_numpy()
            if n_flag:
                ctx.warnings.append(f"{n_flag} QC-flagged datum/data excluded.")
        if n_bad:
            ctx.warnings.append(f"{n_bad} non-finite or non-positive datum/data excluded.")
        d = dat[keep]
        ex, ez = el.x.to_numpy(float), el.z.to_numpy(float)
        a, b, m, n = (d[c].to_numpy(int) for c in ("a", "b", "m", "n"))
        spec = None
        if params.cell_size or params.depth:
            base = ei.default_mesh(ex, float(np.nanmax(rs.median_depth(ex - ex.min(), a, b, m, n))))
            spec = ei.MeshSpec(dx=params.cell_size or base.dx, dz=(params.cell_size or base.dx) / 2, depth=params.depth or base.depth)
        try:
            span = 0.3 if params.doi else 0.6
            res, ictx = ei.invert_dc(ex, ez, a, b, m, n, d.r.to_numpy(float), rel_error=params.rel_error, floor=params.floor, spec=spec,
                                     max_iter=params.max_iter, regularisation=params.regularisation, max_irls=params.max_irls,
                                     progress=lambda f, msg: ctx.progress(0.05 + span * f, msg))
            doi = None
            if params.doi:
                rho0 = res.settings["regularisation"]["reference_rho"]
                mspec = ei.MeshSpec(**{k: res.settings["mesh"][k] for k in ("dx", "dz", "depth", "n_pad", "pad_rate")})
                doi = ei.doi_index(ex, ez, a, b, m, n, d.r.to_numpy(float), factor=params.doi_factor, rho0=rho0, rel_error=params.rel_error,
                                   floor=res.settings["errors"]["floor_ohm"], spec=mspec, max_iter=max(2 * params.max_iter, 20),
                                   alpha_s=res.settings["regularisation"]["alpha_s"] * params.doi_alpha_scale, regularisation=params.regularisation, max_irls=params.max_irls,
                                   progress=lambda f, msg: ctx.progress(0.35 + 0.35 * f, msg))
                if max(doi["chi2"]) > 2:
                    ctx.warnings.append(f"A DOI inversion did not reach the target misfit (χ² {max(doi['chi2']):.2f}): its index is less reliable.")
        except ei.InversionError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.warnings.extend(res.warnings)
        k = d.k.to_numpy(float)
        payload = {"x_nodes": res.x_nodes, "z_nodes": res.z_nodes, "rho": res.values, "coverage": res.coverage, "ex": ex, "ez": ez,
                   "obs_rhoa": d.rhoa.to_numpy(float), "pred_rhoa": k * res.predicted, "pseudo_x": d.pseudo_x.to_numpy(float),
                   "median_depth": d.median_depth.to_numpy(float)}
        doi_info = None
        if doi is not None:
            xc = (res.x_nodes[:-1] + res.x_nodes[1:]) / 2
            surf = np.interp(xc, ex, ez)
            dd = ei.doi_depth(res.z_nodes, doi["index"], surf, params.doi_cutoff)
            payload["doi_index"] = doi["index"]
            payload["doi_depth"] = dd
            ctx.warnings.extend(doi["warnings"])
            inner = (xc >= ex.min()) & (xc <= ex.max())
            fin = dd[inner][np.isfinite(dd[inner])]
            doi_info = {"method": "Oldenburg & Li (1999), two reference models", "factor": params.doi_factor, "cutoff": params.doi_cutoff,
                        "alpha_s": res.settings["regularisation"]["alpha_s"] * params.doi_alpha_scale, "alpha_scale": params.doi_alpha_scale,
                        "reference_rho": doi["reference_rho"], "chi2": doi["chi2"], "iterations": doi["iterations"],
                        "depth_median": float(np.median(fin)) if fin.size else None,
                        "depth_range": [float(fin.min()), float(fin.max())] if fin.size else None}
            if fin.size == 0:
                ctx.warnings.append("The DOI index stays below the cut-off down to the model base: the depth of investigation is deeper than the model.")
        ip_info = None
        if params.invert_ip and (ds.metadata_ or {}).get("ert", {}).get("has_ip"):
            ipv = d.ip.to_numpy(float)
            ok = np.isfinite(ipv)
            if ok.sum() < 10:
                ctx.warnings.append("Fewer than 10 IP values: IP not inverted.")
            elif not ok.all():
                ctx.warnings.append(f"{int((~ok).sum())} datum/data without IP: IP inverted only where present is not supported; IP skipped.")
            else:
                ri = ei.invert_ip(ictx, ipv / 1000.0, rel_error=params.ip_rel_error, floor=params.ip_floor_mv_v / 1000.0,
                                  progress=lambda f, msg: ctx.progress(0.7 + 0.2 * f, msg))
                payload["eta"] = ri.values
                payload["obs_ip"] = ipv
                payload["pred_ip"] = ri.predicted * 1000.0
                ip_info = ri.settings | {"chi2_history": ri.chi2_history}
        out_id = uuid.uuid4()
        out_dir = _dataset_dir(out_id)
        np.savez_compressed(out_dir / "model.npz", **payload)
        e = (ds.metadata_ or {}).get("ert", {})
        line = e.get("line", {})
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="ert_model", data_status="processed",
                     name=params.output_name or f"{ds.name} — inverted model", source_format="derived", crs_wkt=ds.crs_wkt,
                     crs_epsg=ds.crs_epsg, crs_name=ds.crs_name, crs_origin="inherited", bounds_native=ds.bounds_native,
                     bounds_wgs84=ds.bounds_wgs84, produced_by_run_id=ctx.run_id, storage_path=None)
        rho_fin = res.values[np.isfinite(res.values)]
        nd.metadata_ = {"derived_from": str(ds.id), "operation": self.id, "ert_model": {
            "survey_id": str(ds.id), "line": line, "crs_name": ds.crs_name, "n_data_used": int(keep.sum()),
            "settings": res.settings, "chi2_history": res.chi2_history, "beta_history": res.beta_history, "ip": ip_info, "doi": doi_info,
            "rho_range": [float(rho_fin.min()), float(rho_fin.max())] if rho_fin.size else None, "warnings": res.warnings,
            "units": {"rho": "ohm.m", "eta": "V/V (×1000 = mV/V)", "coverage": "log10 normalised"}}}
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


class ERTTimeLapseParams(BaseModel):
    method: Literal["difference", "independent"] = Field("difference", description="difference (LaBrecque & Yang 2001) or independent inversions")
    rel_error: float = Field(0.03, gt=0, le=0.5, description="Relative error of the baseline (and, independent, monitor) data")
    change_rel_error: float = Field(0.01, gt=0, le=0.5, description="Relative error of the shifted monitor data: the repeatability")
    floor: float | None = Field(None, gt=0, description="Absolute error floor (Ω); default 0.1 % of the median |R|")
    max_iter: int = Field(15, ge=1, le=50, description="Maximum Gauss-Newton iterations of each inversion")
    cell_size: float | None = Field(None, gt=0, description="Horizontal cell size (m); default half the electrode spacing")
    depth: float | None = Field(None, gt=0, description="Model depth below the highest electrode (m); default 1.5 × the largest median depth")
    exclude_flagged: bool = Field(True, description="Leave out data flagged by the last QC run of either survey")
    max_electrode_shift: float = Field(0.05, gt=0, description="Electrodes of the two surveys may differ by at most this (m)")
    output_name: str | None = None


class ERTTimeLapseOp(Operation):
    id = "resistivity.timelapse"
    title = "Resistivity time-lapse inversion"
    category = "Geophysics / Resistivity-IP"
    description = ("Change in resistivity between a baseline and a monitor survey of the same line (same electrodes and "
                   "quadripoles): difference inversion (the monitor model regularised towards the baseline model) or two "
                   "independent inversions on the same mesh.")
    version = "1.0"
    inputs = [InputSpec("baseline", "ert", "Baseline survey"), InputSpec("monitor", "ert", "Monitor survey (same line, later)")]
    Params = ERTTimeLapseParams
    output_kind = "ert_model"
    references = [
        "LaBrecque, D.J., Yang, X. (2001). Difference inversion of ERT data: a fast inversion method for 3-D in situ monitoring. Journal of Environmental and Engineering Geophysics 6(2), 83-89.",
        "Daily, W., Ramirez, A., LaBrecque, D., Nitao, J. (1992). Electrical resistivity tomography of vadose water movement. Water Resources Research 28(5), 1429-1442.",
        "Cockett, R., Kang, S., Heagy, L.J., Pidlisecky, A., Oldenburg, D.W. (2015). SimPEG: An open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.",
    ]
    limitations = [
        "2.5-D, one line; both surveys must use the same electrodes and share quadripoles (only the common ones are used).",
        "Difference inversion assumes the baseline model is adequate and the repeat error is given correctly; too small a repeat error makes noise look like change.",
        "No temperature correction of resistivity, and no 4-D (space-time regularised) inversion of more than two surveys.",
        "Resistivity only (no IP time-lapse).",
    ]

    def validate(self, inputs, params) -> list[str]:
        b, m = inputs["baseline"], inputs["monitor"]
        for ds in (b, m):
            if ds.kind != "ert":
                raise OperationValidationError("Both inputs must be resistivity/IP surveys")
            if params.exclude_flagged and not (ds.metadata_ or {}).get("ert", {}).get("qc"):
                raise OperationValidationError(f"exclude_flagged requires a QC run on '{ds.name}'; run QC or set exclude_flagged = false")
        if b.id == m.id:
            raise OperationValidationError("Choose two different surveys")
        nb, nm = ((ds.metadata_ or {}).get("ert", {}).get("n_electrodes") for ds in (b, m))
        if nb and nm and nb != nm:
            raise OperationValidationError(f"The surveys have different electrode counts ({nb} and {nm})")
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..geophysics import ert_inversion as ei
        from ..geophysics import resistivity as rs
        from ..services.ert import load_tables

        bds, mds = ctx.inputs["baseline"], ctx.inputs["monitor"]
        el0, d0 = load_tables(bds)
        el1, d1 = load_tables(mds)
        if len(el0) != len(el1):
            raise OperationValidationError("The surveys have different electrode counts")
        shift = float(np.max(np.hypot(el0.x.to_numpy(float) - el1.x.to_numpy(float), el0.z.to_numpy(float) - el1.z.to_numpy(float))))
        if shift > params.max_electrode_shift:
            raise OperationValidationError(f"Electrode positions differ by up to {shift:.3g} m (limit {params.max_electrode_shift:g} m)")

        def usable(dat, name):
            keep = np.isfinite(dat.r.to_numpy(float)) & (dat.rhoa.to_numpy(float) > 0)
            if params.exclude_flagged:
                keep &= ~(dat["flags"].fillna("").astype(str).str.len() > 0).to_numpy()
            return dat[keep]

        u0, u1 = usable(d0, bds.name), usable(d1, mds.name)
        key = ["a", "b", "m", "n"]
        j = u0.merge(u1[key + ["r", "rhoa"]], on=key, suffixes=("", "_mon"))
        n_common = len(j)
        if n_common < 10:
            raise OperationValidationError(f"Only {n_common} usable quadripoles are common to both surveys")
        dropped = max(len(d0), len(d1)) - n_common
        if dropped:
            ctx.warnings.append(f"{dropped} quadripole(s) not usable in both surveys were left out; {n_common} used.")
        ex, ez = el0.x.to_numpy(float), el0.z.to_numpy(float)
        a, b, m, n = (j[c].to_numpy(int) for c in key)
        spec = None
        if params.cell_size or params.depth:
            base = ei.default_mesh(ex, float(np.nanmax(rs.median_depth(ex - ex.min(), a, b, m, n))))
            spec = ei.MeshSpec(dx=params.cell_size or base.dx, dz=(params.cell_size or base.dx) / 2, depth=params.depth or base.depth)
        r0, rt = j.r.to_numpy(float), j.r_mon.to_numpy(float)
        try:
            R = ei.invert_timelapse(ex, ez, a, b, m, n, r0, rt, method=params.method, spec=spec, rel_error=params.rel_error,
                                    change_rel_error=params.change_rel_error, floor=params.floor, max_iter=params.max_iter,
                                    progress=lambda f, msg: ctx.progress(0.05 + 0.9 * f, ("baseline: " if f < 0.5 else "monitor: ") + msg))
        except ei.InversionError as exc:
            raise OperationValidationError(str(exc)) from exc
        base, mon = R["baseline"], R["monitor"]
        ctx.warnings.extend(R["warnings"])
        k = j.k.to_numpy(float)
        pred_t = mon.predicted - base.predicted + r0 if params.method == "difference" else mon.predicted
        payload = {"x_nodes": mon.x_nodes, "z_nodes": mon.z_nodes, "rho": mon.values, "rho_baseline": base.values, "change": R["change"],
                   "coverage": mon.coverage, "ex": ex, "ez": ez, "obs_rhoa": j.rhoa_mon.to_numpy(float), "pred_rhoa": k * pred_t,
                   "pseudo_x": j.pseudo_x.to_numpy(float), "median_depth": j.median_depth.to_numpy(float)}
        out_id = uuid.uuid4()
        out_dir = _dataset_dir(out_id)
        np.savez_compressed(out_dir / "model.npz", **payload)
        ch = R["change"][np.isfinite(R["change"])]
        rho_fin = mon.values[np.isfinite(mon.values)]
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="ert_model", data_status="processed",
                     name=params.output_name or f"{mds.name} vs {bds.name} — time-lapse", source_format="derived", crs_wkt=mds.crs_wkt,
                     crs_epsg=mds.crs_epsg, crs_name=mds.crs_name, crs_origin="inherited", bounds_native=mds.bounds_native,
                     bounds_wgs84=mds.bounds_wgs84, produced_by_run_id=ctx.run_id, storage_path=None)
        nd.metadata_ = {"derived_from": str(mds.id), "operation": self.id, "ert_model": {
            "survey_id": str(mds.id), "line": (mds.metadata_ or {}).get("ert", {}).get("line", {}), "crs_name": mds.crs_name,
            "n_data_used": n_common, "settings": mon.settings, "chi2_history": mon.chi2_history, "beta_history": mon.beta_history,
            "ip": None, "doi": None, "rho_range": [float(rho_fin.min()), float(rho_fin.max())] if rho_fin.size else None,
            "warnings": R["warnings"],
            "timelapse": {"method": params.method, "baseline_id": str(bds.id), "baseline_name": bds.name, "monitor_id": str(mds.id),
                          "monitor_name": mds.name, "n_common": n_common, "electrode_shift_m": shift,
                          "change_rel_error": params.change_rel_error if params.method == "difference" else None,
                          "baseline_chi2": base.settings["final_chi2"], "monitor_chi2": mon.settings["final_chi2"],
                          "change_range": [float(np.percentile(ch, 2)), float(np.percentile(ch, 98))] if ch.size else None},
            "units": {"rho": "ohm.m", "change": "% (100·(ρ_monitor/ρ_baseline − 1))", "coverage": "log10 normalised"}}}
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


class ERT3DParams(BaseModel):
    rel_error: float = Field(0.03, gt=0, le=0.5, description="Relative data error")
    floor: float | None = Field(None, gt=0, description="Absolute error floor (Ω); default 0.1 % of the median |R|")
    max_iter: int = Field(10, ge=1, le=30, description="Maximum Gauss-Newton iterations")
    cell_size: float | None = Field(None, gt=0, description="Horizontal cell size (m); default the electrode spacing")
    depth: float | None = Field(None, gt=0, description="Model depth below the lowest electrode (m)")
    exclude_flagged: bool = Field(True, description="Leave out data flagged by the last QC run of each line")
    output_name: str | None = None


class ERT3DInvertOp(Operation):
    id = "resistivity.invert3d"
    title = "Resistivity 3-D inversion of several lines"
    category = "Geophysics / Resistivity-IP"
    description = ("3-D DC resistivity inversion (SimPEG Simulation3DNodal, smooth regularisation) of 2 to 8 survey lines "
                   "in the same CRS, with topography from the electrode elevations. Output: a resistivity volume.")
    version = "1.0"
    inputs = [InputSpec("line1", "ert", "Survey line 1"), InputSpec("line2", "ert", "Survey line 2")] + [
        InputSpec(f"line{i}", "ert", f"Survey line {i}", optional=True) for i in range(3, 9)]
    Params = ERT3DParams
    output_kind = "ert_model3d"
    references = [
        "Cockett, R., Kang, S., Heagy, L.J., Pidlisecky, A., Oldenburg, D.W. (2015). SimPEG: An open source framework for simulation and gradient based parameter estimation in geophysical applications. Computers & Geosciences 85, 142-154.",
        "Loke, M.H., Barker, R.D. (1996). Practical techniques for 3D resistivity surveys and data inversion. Geophysical Prospecting 44(3), 499-523.",
        "Oldenburg, D.W., Li, Y. (2005). Inversion for applied geophysics: a tutorial. In Butler, D.K. (ed.), Near-Surface Geophysics, SEG, 89-150.",
    ]
    limitations = [
        "Smooth (L2) regularisation only; resistivity only (no IP); no DOI index.",
        "Tensor mesh with uniform core cells; at most 80 000 active cells, so large areas need coarser cells.",
        "Topography is interpolated linearly between the electrodes (nearest electrode outside them); the ground between distant lines is assumed smooth.",
        "Parallel 2-D lines constrain the ground between them weakly: structure between lines comes largely from the regularisation (see the coverage).",
        "Direct sparse solver (SuperLU): run time grows quickly with the mesh; minutes for a few thousand data on ~20 000 cells.",
    ]

    def _lines(self, inputs):
        return [inputs[f"line{i}"] for i in range(1, 9) if inputs.get(f"line{i}") is not None]

    def validate(self, inputs, params) -> list[str]:
        lines = self._lines(inputs)
        if len({d.id for d in lines}) != len(lines):
            raise OperationValidationError("The same survey is given twice")
        crs = {d.crs_wkt for d in lines}
        if len(crs) > 1:
            raise OperationValidationError("All lines must be in the same CRS")
        for ds in lines:
            if ds.kind != "ert":
                raise OperationValidationError("All inputs must be resistivity/IP surveys")
            if params.exclude_flagged and not (ds.metadata_ or {}).get("ert", {}).get("qc"):
                raise OperationValidationError(f"exclude_flagged requires a QC run on '{ds.name}'; run QC or set exclude_flagged = false")
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..geophysics import ert3d as e3
        from ..geophysics import ert_inversion as ei
        from ..services.ert import load_tables
        from .blockmodel import write_block_vti

        lines = self._lines(ctx.inputs)
        self.validate(ctx.inputs, params)
        els, A, B, M, N, R, line_of, src = [], [], [], [], [], [], [], []
        off = 0
        for li, ds in enumerate(lines):
            el, dat = load_tables(ds)
            keep = np.isfinite(dat.r.to_numpy(float)) & (dat.rhoa.to_numpy(float) > 0)
            if params.exclude_flagged:
                keep &= ~(dat["flags"].fillna("").astype(str).str.len() > 0).to_numpy()
            d = dat[keep]
            els.append(np.column_stack([el.easting.to_numpy(float), el.northing.to_numpy(float), el.z.to_numpy(float)]))
            for c, lst in zip("abmn", (A, B, M, N)):
                lst.append(d[c].to_numpy(int) + off)
            R.append(d.r.to_numpy(float))
            line_of.append(np.full(len(d), li))
            src.append({"id": str(ds.id), "name": ds.name, "n_used": int(len(d)), "n_total": int(len(dat)), "electrodes": [off, off + len(el)]})
            off += len(el)
        el = np.vstack(els)
        a, b, m, n, r = (np.concatenate(v) for v in (A, B, M, N, R))
        spec = e3.default_spec(el, a, b, m, n)
        if params.cell_size:
            spec.dx, spec.dz, spec.margin = params.cell_size, params.cell_size / 2, 2 * params.cell_size
        if params.depth:
            spec.depth = params.depth
        try:
            res = e3.invert(el, a, b, m, n, r, rel_error=params.rel_error, floor=params.floor, spec=spec, max_iter=params.max_iter,
                            progress=lambda f, msg: ctx.progress(0.05 + 0.9 * f, msg))
        except ei.InversionError as exc:
            raise OperationValidationError(str(exc)) from exc
        ctx.warnings.extend(res.warnings)
        from ..geophysics.resistivity import geometric_factor

        k = geometric_factor(el[:, :2], a, b, m, n)
        out_id = uuid.uuid4()
        out_dir = _dataset_dir(out_id)
        size = [float(res.h[0][0]), float(res.h[1][0]), float(res.h[2][0])]
        np.savez_compressed(out_dir / "model3d.npz", origin=res.origin, size=np.array(size), rho=res.rho, coverage=res.coverage,
                            electrodes=el, a=a, b=b, m=m, n=n, line=np.concatenate(line_of), obs_rhoa=k * r, pred_rhoa=k * res.predicted)
        nz, ny, nx = res.rho.shape
        write_block_vti(out_dir / "model3d.vti", res.origin.tolist(), size, (nx, ny, nz),
                        {"resistivity_ohm_m": res.rho.ravel().astype(np.float32), "log10_coverage": res.coverage.ravel().astype(np.float32)})
        fin = res.rho[np.isfinite(res.rho)]
        first = lines[0]
        x0, y0 = res.origin[0], res.origin[1]
        x1, y1 = x0 + nx * size[0], y0 + ny * size[1]
        from pyproj import CRS

        from ..services.crs_service import transformer

        lon, lat = transformer(CRS.from_wkt(first.crs_wkt), CRS.from_epsg(4326)).transform([x0, x1, x1, x0], [y0, y0, y1, y1])
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="ert_model3d", data_status="processed",
                     name=params.output_name or f"{first.name} + {len(lines) - 1} line(s) — 3-D model", source_format="derived",
                     crs_wkt=first.crs_wkt, crs_epsg=first.crs_epsg, crs_name=first.crs_name, crs_origin="inherited",
                     bounds_native=[x0, y0, x1, y1], bounds_wgs84=[min(lon), min(lat), max(lon), max(lat)], produced_by_run_id=ctx.run_id,
                     storage_path=None)
        nd.metadata_ = {"derived_from": [s["id"] for s in src], "operation": self.id, "ert_model3d": {
            "lines": src, "crs_name": first.crs_name, "origin": res.origin.tolist(), "cell_size": size, "shape": [nx, ny, nz],
            "n_data_used": int(len(r)), "settings": res.settings, "chi2_history": res.chi2_history, "beta_history": res.beta_history,
            "rho_range": [float(np.percentile(fin, 2)), float(np.percentile(fin, 98))] if fin.size else None, "warnings": res.warnings,
            "units": {"rho": "ohm.m", "coverage": "log10 normalised"}}}
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


GEOPHYSICS_OPS = GEOPHYSICS_OPS + (ERTInvertOp, ERTTimeLapseOp, ERT3DInvertOp)


# ------------------------------------------------------------------ radiometrics


REF_IAEA = "IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna."


class RadDerivedParams(BaseModel):
    min_k: float = Field(0.25, ge=0, description="Ratios with K in the denominator are blank below this K (%)")
    min_th: float = Field(2.0, ge=0, description="Ratios with eTh in the denominator are blank below this eTh (ppm)")
    output_name: str | None = None


class RadDerivedOp(Operation):
    id = "radiometrics.derived"
    title = "Radiometric dose rate and ratios"
    category = "Geophysics / Radiometrics"
    description = "Air absorbed dose rate (IAEA 2003) and eU/eTh, eU/K, eTh/K ratios with low-denominator masking, as a new survey layer."
    inputs = [InputSpec("survey", "vector", "Registered radiometric survey (K %, eU ppm, eTh ppm)", ["Point"])]
    Params = RadDerivedParams
    output_kind = "vector"
    references = [REF_IAEA, "Grasty, R.L. et al. (1984). Natural background radiation in Canada. GSC Bulletin 360."]
    limitations = ["Requires corrected ground concentrations (from spectra: radiometrics.spectral).",
                   "Ratios are blank where the denominator is below the stated threshold."]

    def validate(self, inputs, params) -> list[str]:
        g = (inputs["survey"].metadata_ or {}).get("geophysics") or {}
        if g.get("method") != "radiometrics":
            raise OperationValidationError("Input must be registered as a radiometric survey")
        ri = g.get("radiometrics") or {}
        if (ri.get("k_units"), ri.get("u_units"), ri.get("th_units")) != ("%", "ppm", "ppm"):
            raise OperationValidationError("Dose rate and ratios need K in % and eU/eTh in ppm (not cps)")
        return [] if g.get("data_status") != "raw" else ["Data registered as raw: concentrations are assumed corrected anyway."]

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd

        from ..geophysics import radiometrics as rad
        from ..services.export import dataset_gdf
        from ..services.importers import _finish_vector_derived

        ds = ctx.inputs["survey"]
        g = ds.metadata_["geophysics"]
        ri = g["radiometrics"]
        gdf = dataset_gdf(ctx.db, ds)
        num = lambda c: pd.to_numeric(gdf[c], errors="coerce").to_numpy(float)  # noqa: E731
        k, u, th = num(ri["k_field"]), num(ri["u_field"]), num(ri["th_field"])
        out = gdf.drop(columns=["tf_fid"]).copy()
        out["dose_ngy_h"] = np.round(rad.dose_rate(k, u, th), 4)
        out["u_th"] = np.round(rad.ratio(u, th, params.min_th), 5)
        out["u_k"] = np.round(rad.ratio(u, k, params.min_k), 5)
        out["th_k"] = np.round(rad.ratio(th, k, params.min_k), 5)
        nneg = {c: int(np.sum(v < 0)) for c, v in (("K", k), ("eU", u), ("eTh", th))}
        if any(nneg.values()):
            ctx.warnings.append("Negative concentrations (counting statistics after corrections): " + ", ".join(f"{c} {n}" for c, n in nneg.items() if n)
                                + "; kept as measured.")
        blank = {c: int(np.isnan(out[c]).sum()) for c in ("u_th", "u_k", "th_k")}
        ctx.warnings.append(f"Ratios left blank (low denominator): {blank}.")
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed",
                     name=params.output_name or f"{ds.name} — dose rate and ratios", source_format="derived")
        meta = {"derived_from": str(ds.id), "geophysics": {**{k_: g.get(k_) for k_ in ("method", "line_field", "order_field", "survey", "radiometrics")},
                                                           "channel": "dose_ngy_h", "channel_kind": "dose_rate", "units": "nGy/h", "data_status": "processed",
                                                           "field": None, "derived": {"dose": "13.078 K + 5.675 eU + 2.494 eTh (IAEA 2003)",
                                                                                      "min_k": params.min_k, "min_th": params.min_th, "negative_counts": nneg}}}
        return [_finish_vector_derived(ctx.db, ctx.project, nd, out, CRS.from_wkt(ds.crs_wkt), "inherited", ctx.run_id, meta)]


class TernaryParams(BaseModel):
    p_low: float = Field(2.0, ge=0, lt=50, description="Lower percentile of each channel stretch")
    p_high: float = Field(98.0, gt=50, le=100, description="Upper percentile of each channel stretch")
    output_name: str | None = None


def _read_grid(ds: Dataset):
    with rasterio.open(abs_from_data(ds.storage_path)) as src:
        return src.read(1, masked=True).astype("float64").filled(np.nan), src.transform, src.crs.to_wkt(), (src.width, src.height)


class TernaryOp(Operation):
    id = "radiometrics.ternary"
    title = "Ternary K–eTh–eU image"
    category = "Geophysics / Radiometrics"
    description = "RGB composite (red = K, green = eTh, blue = eU) with a per-channel percentile stretch; NoData transparent."
    inputs = [InputSpec("k", "raster", "K grid (%)"), InputSpec("th", "raster", "eTh grid (ppm)"), InputSpec("u", "raster", "eU grid (ppm)")]
    Params = TernaryParams
    output_kind = "raster"
    references = [REF_IAEA, "Wilford, J.R., Bierwirth, P.N., Craig, M.A. (1997). AGSO Journal of Australian Geology & Geophysics 17(2), 201-216."]
    limitations = ["Colours depend on the stretch: compare images only with the same percentiles; the stretch limits are recorded."]

    def validate(self, inputs, params) -> list[str]:
        shapes = set()
        for n in ("k", "th", "u"):
            m = inputs[n].metadata_ or {}
            shapes.add((m.get("width"), m.get("height"), tuple(np.round(m.get("transform") or [], 6))))
        if len(shapes) != 1:
            raise OperationValidationError("The three grids must share size and georeferencing (grid them with the same cell size)")
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..geophysics import radiometrics as rad

        k, tr, crs_wkt, _ = _read_grid(ctx.inputs["k"])
        th, *_ = _read_grid(ctx.inputs["th"])
        u, *_ = _read_grid(ctx.inputs["u"])
        rgba, limits = rad.ternary(k, th, u, params.p_low, params.p_high)
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        tmp = d / "work.tif"
        with rasterio.open(tmp, "w", driver="GTiff", width=rgba.shape[2], height=rgba.shape[1], count=4, dtype="uint8", crs=crs_wkt,
                           transform=tr, photometric="RGB", alpha="YES", compress="DEFLATE", tiled=True, blockxsize=256, blockysize=256) as dst:
            dst.write(rgba)
            dst.colorinterp = [rasterio.enums.ColorInterp.red, rasterio.enums.ColorInterp.green, rasterio.enums.ColorInterp.blue, rasterio.enums.ColorInterp.alpha]
            for i, n in enumerate(("K (red)", "eTh (green)", "eU (blue)", "alpha"), 1):
                dst.set_band_description(i, n)
        cog = d / "data.tif"
        write_cog(tmp, cog)
        tmp.unlink()
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="raster", data_status="processed", name=params.output_name or "Ternary K–eTh–eU",
                     source_format="derived", crs_origin="inherited")
        ins = [str(ctx.inputs[n].id) for n in ("k", "th", "u")]
        return [register_raster(ctx.db, ctx.project, nd, cog, operation=self.id, params=params.model_dump(), inputs=ins, run_id=ctx.run_id,
                                extra_meta={"derived_from": ins[0], "operation": self.id, "ternary": limits | {"inputs": ins}})]


class GridRatioParams(BaseModel):
    min_denominator: float = Field(..., ge=0, description="Blank where the denominator grid is below this value")
    output_name: str | None = None


class GridRatioOp(Operation):
    id = "radiometrics.grid_ratio"
    title = "Ratio of two grids (masked)"
    category = "Geophysics / Radiometrics"
    description = "numerator / denominator on aligned grids, blank where the denominator is below a threshold (e.g. eU/eTh)."
    inputs = [InputSpec("numerator", "raster", "Numerator grid"), InputSpec("denominator", "raster", "Denominator grid")]
    Params = GridRatioParams
    output_kind = "raster"
    references = [REF_IAEA]
    limitations = ["Ratios of gridded data smooth the statistics; thresholds avoid ratios of near-zero counts."]

    def validate(self, inputs, params) -> list[str]:
        a, b = (inputs[n].metadata_ or {} for n in ("numerator", "denominator"))
        if (a.get("width"), a.get("height"), a.get("transform")) != (b.get("width"), b.get("height"), b.get("transform")):
            raise OperationValidationError("Both grids must share size and georeferencing")
        return []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from ..geophysics import radiometrics as rad

        n, tr, crs_wkt, _ = _read_grid(ctx.inputs["numerator"])
        dd, *_ = _read_grid(ctx.inputs["denominator"])
        r = rad.ratio(n, dd, params.min_denominator)
        names = [ctx.inputs["numerator"].name, ctx.inputs["denominator"].name]
        gm = ((ctx.inputs["numerator"].metadata_ or {}).get("geophysics") or {})
        q = f"{(gm.get('channel') or names[0])} / {(((ctx.inputs['denominator'].metadata_ or {}).get('geophysics') or {}).get('channel') or names[1])}"
        return [_write_grid(ctx, r, tr, crs_wkt, params.output_name or f"Ratio {q}", q, self.id, params.model_dump(),
                            [str(ctx.inputs["numerator"].id), str(ctx.inputs["denominator"].id)],
                            {"method": gm.get("method"), "quantity": q, "units": "ratio", "min_denominator": params.min_denominator})]


GEOPHYSICS_OPS = GEOPHYSICS_OPS + (RadDerivedOp, TernaryOp, GridRatioOp)


# ------------------------------------------------------------------ seismic


class SeismicFilterParams(BaseModel):
    low: float | None = Field(None, gt=0, description="Low cut (Hz); empty = no high-pass")
    high: float | None = Field(None, gt=0, description="High cut (Hz); empty = no low-pass")
    agc_ms: float | None = Field(None, gt=0, le=5000, description="AGC window (ms); empty = no gain")
    output_name: str | None = None


class SeismicFilterOp(Operation):
    id = "seismic.filter"
    title = "Seismic band-pass / AGC (new SEG-Y)"
    category = "Geophysics / Seismic"
    description = "Zero-phase Butterworth band-pass (order 4, forward-backward) and RMS AGC; writes a new SEG-Y with the original headers."
    inputs = [InputSpec("line", "seismic", "Post-stack 2-D seismic line")]
    Params = SeismicFilterParams
    output_kind = "seismic"
    references = ["Yilmaz, Ö. (2001). Seismic Data Analysis, 2nd ed. SEG.", "SEG (2017). SEG-Y rev 2.0 Data Exchange format."]
    limitations = ["AGC destroys relative amplitudes: do not use AGC'd data for amplitude analysis.",
                   "Output samples are IEEE float32 (format 5) whatever the input format."]

    def validate(self, inputs, params) -> list[str]:
        from ..geophysics import seismic as sm

        if not (params.low or params.high or params.agc_ms):
            raise OperationValidationError("Choose at least one of low cut, high cut or AGC")
        dt = (inputs["line"].metadata_ or {}).get("seismic", {}).get("dt_ms", 1) / 1000.0
        try:
            sm.bandpass(np.zeros((1, 512)), dt, params.low, params.high)
        except sm.SeismicError as exc:
            raise OperationValidationError(str(exc)) from exc
        return ["AGC applied: relative amplitudes are not preserved."] if params.agc_ms else []

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import shutil as _sh

        from ..services import seismic as ss
        from ..services.storage import rel_to_data

        src = ctx.inputs["line"]
        out_id = uuid.uuid4()
        d = _dataset_dir(out_id)
        out = d / "data.sgy"
        ctx.progress(0.2, "Filtering")
        ss.write_filtered(src, ss.DisplayIn(low=params.low, high=params.high, agc_ms=params.agc_ms), out)
        _sh.copy2(_dataset_dir(src.id) / "traces.csv", d / "traces.csv")
        meta = dict(src.metadata_ or {})
        sm_meta = dict(meta.get("seismic", {}))
        sm_meta["processing"] = list(sm_meta.get("processing", [])) + [{"operation": self.id, "parameters": params.model_dump(), "run_id": str(ctx.run_id)}]
        sm_meta["format_code"] = 5
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="seismic", data_status="processed", name=params.output_name or f"{src.name} — filtered",
                     source_format="derived", crs_wkt=src.crs_wkt, crs_epsg=src.crs_epsg, crs_name=src.crs_name, crs_origin="inherited",
                     bounds_native=src.bounds_native, bounds_wgs84=src.bounds_wgs84, feature_count=src.feature_count, produced_by_run_id=ctx.run_id,
                     storage_path=rel_to_data(out))
        nd.metadata_ = {"seismic": sm_meta, "derived_from": str(src.id), "operation": self.id}
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


GEOPHYSICS_OPS = GEOPHYSICS_OPS + (SeismicFilterOp,)
