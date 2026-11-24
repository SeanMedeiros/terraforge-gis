"""Geophysical processing operations: gridding of survey points and potential-field grid filters."""

from __future__ import annotations

import uuid
from typing import ClassVar, Literal

import numpy as np
import rasterio
from pydantic import BaseModel, Field
from pyproj import CRS
from rasterio.transform import from_origin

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


class GridParams(BaseModel):
    cell_size: float = Field(..., gt=0, description="Grid cell size (m). Rule of thumb: 1/4 to 1/5 of the line spacing")
    method: Literal["linear", "cubic"] = Field("cubic", description="Delaunay linear or Clough-Tocher cubic (no extrapolation)")
    blank_distance: float | None = Field(None, gt=0, description="NoData beyond this distance from the nearest sample (m); default: none (convex hull only)")
    channel: str | None = Field(None, description="Channel to grid (default: the registered channel)")
    exclude_flagged: bool = Field(True, description="Leave out records flagged by the last QC run")
    output_name: str | None = None


class GridOp(Operation):
    id = "geophysics.grid"
    title = "Grid survey data"
    category = "Geophysics"
    description = "Interpolate a registered survey channel onto a regular grid (Delaunay linear or Clough-Tocher cubic), with blanking."
    inputs = [InputSpec("survey", "vector", "Registered geophysical survey (points)", ["Point"])]
    Params = GridParams
    output_kind = "raster"
    references = [REF_QHULL, "Alfeld, P. (1984). A trivariate Clough-Tocher scheme for tetrahedral data. CAGD 1(2), 169-181."]
    limitations = [
        "No extrapolation outside the convex hull of the data.",
        "Line-direction aliasing: anomalies narrower than the line spacing are not resolved by any gridding method.",
        "Minimum-curvature and kriging gridding are not implemented.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = (ds.metadata_ or {}).get("geophysics")
        if not g:
            raise OperationValidationError("Register the layer as a geophysical survey first (Geophysics panel)")
        w = []
        if params.exclude_flagged and not g.get("qc"):
            raise OperationValidationError("exclude_flagged requires a QC run; run QC or set exclude_flagged = false")
        ls = (g.get("survey") or {}).get("line_spacing_m")
        if ls and params.cell_size > ls / 2:
            w.append(f"Cell size {params.cell_size:g} m is more than half the line spacing ({ls:g} m).")
        if params.blank_distance is None:
            w.append("No blanking distance: interpolation spans every gap inside the convex hull of the data.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        try:
            a = survey_arrays(ctx.db, ds, params.channel)
        except GeophysicsError as exc:
            raise OperationValidationError(str(exc)) from exc
        keep = np.isfinite(a["v"]) & np.isfinite(a["x"]) & np.isfinite(a["y"])
        g = a["meta"]
        n_flag = 0
        if params.exclude_flagged:
            flagged = np.isin(a["ids"], np.array((g.get("qc") or {}).get("flagged_ids", []), dtype=np.int64))
            n_flag = int((keep & flagged).sum())
            keep &= ~flagged
        ctx.progress(0.1, f"Gridding {int(keep.sum())} samples")
        try:
            spec = sv.grid_spec(a["x"][keep], a["y"][keep], params.cell_size)
            z = sv.grid_points(a["x"][keep], a["y"][keep], a["v"][keep], spec, params.method, params.blank_distance)
        except sv.SurveyError as exc:
            raise OperationValidationError(str(exc)) from exc
        if n_flag:
            ctx.warnings.append(f"{n_flag} QC-flagged sample(s) excluded (QC run {(g.get('qc') or {}).get('run_id')}).")
        ctx.progress(0.8, "Writing grid")
        meta = {k: g.get(k) for k in ("method", "channel_kind", "units", "field", "survey")} | {
            "channel": a["channel"], "quantity": a["channel"], "gridding": params.model_dump() | {"n_samples": int(keep.sum())}}
        out = _write_grid(ctx, z, from_origin(spec.x0, spec.y1, spec.dx, spec.dx), ds.crs_wkt,
                          params.output_name or f"{ds.name} — {a['channel']} grid {params.cell_size:g} m",
                          f"{a['channel']} ({g.get('units')})", self.id, params.model_dump(), [str(ds.id)], meta)
        return [out]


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
    magnetisation_declination: float | None = Field(None, ge=-180, le=180)


def _field(r: Dataset, p) -> tuple[tuple[float, float], tuple[float, float] | None]:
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
    output: Literal["residual", "regional"] = "residual"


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
