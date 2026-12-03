"""Micro-levelling (directional decorrugation) of a gridded line survey: writes the levelled grid and the correction."""

from __future__ import annotations

import numpy as np
import pandas as pd
import rasterio
from pydantic import BaseModel, Field

from ..geophysics import microlevel as ml
from ..geophysics import potential_field as pf
from ..models import Dataset
from ..services.storage import abs_from_data
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .geophysics import FFT_LIMITS, _GridFilterOp, _write_grid
from .levelling import _flagged, _survey_meta, _write_survey

REF_MINTY = ("Minty, B.R.S. (1991). Simple micro-levelling for aeromagnetic data. Exploration Geophysics 22(4), 591-592. "
             "https://doi.org/10.1071/EG991591")


class MicroLevelParams(BaseModel):
    line_azimuth: float | None = Field(None, ge=0, lt=360, description="Flight-line direction, degrees clockwise from grid "
                                       "north (0 = N-S lines, 90 = E-W lines). Default: the survey registration")
    line_spacing: float | None = Field(None, gt=0, le=100_000, description="Traverse-line spacing (m). Default: the survey "
                                                                         "registration")
    across_cutoff: float | None = Field(None, gt=0, description="Cut-off wavelength across the lines (m); default 4 x "
                                                               "line spacing. Shorter across-line variation is treated as noise")
    along_cutoff: float | None = Field(None, gt=0, description="Cut-off wavelength along the lines (m); default 20 x line "
                                                              "spacing. Noise must vary more slowly than this along a line")
    order: int = Field(6, ge=1, le=12, description="Butterworth filter order")
    max_correction: float | None = Field(None, gt=0, description="Largest correction allowed (grid units); larger "
                                                                "estimates are clipped. Recommended")
    pad_fraction: float = Field(0.5, ge=0.1, le=2.0, description="Padding as a fraction of the grid size")
    output_name: str | None = None


def _lines(r: Dataset, p: MicroLevelParams) -> tuple[float, float, str]:
    """(azimuth, spacing, source) from the parameters, else from the survey registration carried by the grid."""
    sv = ((r.metadata_ or {}).get("geophysics") or {}).get("survey") or {}
    az = p.line_azimuth if p.line_azimuth is not None else sv.get("line_direction_deg")
    sp = p.line_spacing if p.line_spacing is not None else sv.get("line_spacing_m")
    if az is None or sp is None:
        missing = [n for n, v in (("line_azimuth", az), ("line_spacing", sp)) if v is None]
        raise OperationValidationError(f"Give {' and '.join(missing)}: the grid's survey registration does not record it")
    src = "parameters" if p.line_azimuth is not None and p.line_spacing is not None else "survey registration"
    return float(az) % 180.0, float(sp), src


class MicroLevelOp(_GridFilterOp):
    id = "geophysics.micro_level"
    title = "Micro-levelling (decorrugation)"
    category = "Geophysics / Levelling"
    description = ("Removes residual line-to-line level differences (corrugations) from a gridded line survey (Minty "
                   "1991): the part of the grid that varies quickly across the lines and slowly along them is estimated "
                   "by directional Butterworth filters, clipped and subtracted. Writes the levelled grid and the "
                   "correction grid.")
    Params = MicroLevelParams
    references = [REF_MINTY]
    limitations = FFT_LIMITS + [
        ("Cannot tell line noise from real anomalies elongated parallel to the lines with across-line wavelengths "
         "shorter than the across-line cut-off: these are attenuated too. Inspect the correction grid, and limit it "
         "with max_correction."),
        ("Level differences that vary over many line spacings (longer than the across-line cut-off) are not removed: "
         "they belong to tie-line levelling."),
        "Needs a grid cell no larger than about a quarter of the line spacing.",
    ]

    def extra_validate(self, r: Dataset, p) -> list[str]:
        az, spacing, src = _lines(r, p)
        p = p.model_copy(update={"line_azimuth": az, "line_spacing": spacing})
        m = r.metadata_ or {}
        t = m.get("transform", [1, 0, 0, 0, -1, 0])
        cell = max(abs(t[0]), abs(t[4]))
        w = [f"Lines: azimuth {az:g}°, spacing {spacing:g} m (from the {src})."] if src != "parameters" else []
        if cell > p.line_spacing / 2:
            raise OperationValidationError(f"Grid cell ({cell:g} m) is larger than half the line spacing "
                                           f"({p.line_spacing:g} m): corrugations cannot be represented")
        if cell > p.line_spacing / 4:
            w.append(f"Grid cell ({cell:g} m) is larger than a quarter of the line spacing; the correction will be coarse.")
        across = p.across_cutoff or 4 * p.line_spacing
        along = p.along_cutoff or 20 * p.line_spacing
        if across < 2 * p.line_spacing:
            w.append("Across-line cut-off below twice the line spacing: corrugations (period 2 x spacing or more) are "
                     "mostly kept.")
        if along <= across:
            w.append("Along-line cut-off not longer than the across-line cut-off: the filter is no longer directional and "
                     "will remove geology in every direction.")
        if p.max_correction is None:
            w.append("No max_correction: every estimate is subtracted in full, including any elongate anomaly parallel "
                     "to the lines. Check the correction grid.")
        g = m.get("geophysics") or {}
        if any(c.get("operation") == self.id for c in g.get("chain") or []):
            w.append("This grid has already been micro-levelled.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        r = ctx.inputs["grid"]
        az, spacing, _src = _lines(r, params)
        params = params.model_copy(update={"line_azimuth": az, "line_spacing": spacing})
        meta = dict((r.metadata_ or {}).get("geophysics") or {})
        with rasterio.open(abs_from_data(r.storage_path)) as src:
            z = src.read(1, masked=True).astype("float64").filled(np.nan)
            dx, dy = abs(src.transform.a), abs(src.transform.e)
            transform, crs_wkt = src.transform, src.crs.to_wkt()
        ctx.progress(0.2, "Filtering")
        try:
            res = ml.micro_level(z, dx, dy, params.line_azimuth, params.line_spacing, params.across_cutoff,
                                 params.along_cutoff, params.order, params.max_correction, params.pad_fraction)
        except pf.PotentialFieldError as exc:
            raise OperationValidationError(str(exc)) from exc
        e = res.error[np.isfinite(res.error)]
        units = meta.get("units") or "units"
        stats = {"correction_rms": float(np.sqrt(np.mean(e ** 2))) if e.size else 0.0,
                 "correction_max_abs": float(np.abs(e).max()) if e.size else 0.0,
                 "clipped_cells": res.n_clipped,
                 "across_cutoff_m": params.across_cutoff or 4 * params.line_spacing,
                 "along_cutoff_m": params.along_cutoff or 20 * params.line_spacing}
        ctx.warnings.append(f"Correction RMS {stats['correction_rms']:.3g} {units}, largest {stats['correction_max_abs']:.3g} "
                            f"{units}" + (f"; {res.n_clipped} cell(s) clipped at ±{params.max_correction:g}"
                                          if params.max_correction else "") + ".")
        ctx.progress(0.8, "Writing grids")
        link = {"operation": self.id, "parameters": params.model_dump(), "statistics": stats}
        chain = list(meta.get("chain") or []) + [link]
        q = meta.get("quantity", "field")
        out_meta = meta | {"quantity": f"{q} micro-levelled", "chain": chain}
        err_meta = meta | {"quantity": f"micro-levelling correction of {q}", "chain": chain, "role": "micro_level_correction"}
        name = params.output_name or f"{r.name} — micro-levelled"
        levelled = _write_grid(ctx, res.levelled, transform, crs_wkt, name, f"{q} micro-levelled ({units})", self.id,
                               params.model_dump(), [str(r.id)], out_meta)
        corr = _write_grid(ctx, res.error, transform, crs_wkt, f"{name} (correction)",
                           f"micro-levelling correction subtracted ({units})", self.id, params.model_dump(), [str(r.id)],
                           err_meta)
        return [levelled, corr]


def _is_correction(r: Dataset) -> bool:
    g = (r.metadata_ or {}).get("geophysics") or {}
    chain = g.get("chain") or []
    return g.get("role") == "micro_level_correction" or (
        bool(chain) and chain[-1].get("operation") == MicroLevelOp.id
        and str(g.get("quantity", "")).startswith("micro-levelling correction"))


class ApplyToLinesParams(BaseModel):
    output_name: str | None = None


class MicroLevelLinesOp(Operation):
    id = "geophysics.micro_level_lines"
    title = "Apply micro-levelling to line data"
    category = "Geophysics / Levelling"
    description = ("Samples the correction grid written by Micro-levelling at every survey record (bilinear) and "
                   "subtracts it: <channel>_ML = <channel> - correction. Writes a new survey layer with the correction "
                   "(ML_CORR) and the micro-levelled channel; QC flags are carried over.")
    inputs = [InputSpec("survey", "vector", "Registered survey (the one that was gridded)", ["Point"]),
              InputSpec("correction", "raster", "Correction grid written by Micro-levelling")]
    Params = ApplyToLinesParams
    output_kind = "vector"
    references = [REF_MINTY]
    limitations = [
        "The correction is the grid's estimate, interpolated between nodes: it carries the grid's resolution and the "
        "limitations of micro-levelling (elongate anomalies parallel to the lines are partly treated as noise).",
        "Records outside the correction grid, or over its NoData cells, get no correction and are left blank.",
        ("Keep the tie-line levelled channel as well: for quantitative work (inversion, modelling) the micro-levelled "
         "channel is a cosmetic product."),
    ]

    def validate(self, inputs, params) -> list[str]:
        ds, corr = inputs["survey"], inputs["correction"]
        g = _survey_meta(ds)
        if corr.kind != "raster" or not _is_correction(corr):
            raise OperationValidationError("The correction input must be the correction grid written by Micro-levelling")
        cg = (corr.metadata_ or {}).get("geophysics") or {}
        w = []
        if cg.get("channel") and cg.get("channel") != g.get("channel"):
            w.append(f"The correction was computed from a grid of channel {cg.get('channel')!r}; the survey is registered on "
                     f"{g.get('channel')!r}.")
        if cg.get("units") and g.get("units") and cg.get("units") != g.get("units"):
            raise OperationValidationError(f"Units differ: correction in {cg.get('units')}, survey in {g.get('units')}")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        from pyproj import CRS, Transformer

        from ..services.export import dataset_gdf

        ds, corr = ctx.inputs["survey"], ctx.inputs["correction"]
        g = _survey_meta(ds)
        ch = g["channel"]
        gdf = dataset_gdf(ctx.db, ds)
        with rasterio.open(abs_from_data(corr.storage_path)) as src:
            z = src.read(1, masked=True).astype("float64").filled(np.nan)
            t = src.transform
            grid_crs = src.crs
        x, y = gdf.geometry.x.to_numpy(dtype=float), gdf.geometry.y.to_numpy(dtype=float)
        if CRS.from_wkt(ds.crs_wkt) != CRS.from_wkt(grid_crs.to_wkt()):
            x, y = Transformer.from_crs(CRS.from_wkt(ds.crs_wkt), grid_crs, always_xy=True).transform(x, y)
        corr_v = sample_bilinear(z, t, x, y)
        v = pd.to_numeric(gdf[ch], errors="coerce").to_numpy(dtype=float)
        flagged = np.isin(gdf["tf_fid"].to_numpy(), np.array(sorted(_flagged(g, ch)), dtype=np.int64))
        out_v = v - corr_v
        out_v[flagged] = np.nan
        new_ch = f"{ch}_ML"
        out = gdf.copy()
        out["ML_CORR"] = np.round(corr_v, 4)
        out[new_ch] = np.round(out_v, 4)
        ok = np.isfinite(corr_v)
        n_out = int((~ok).sum())
        c = corr_v[ok]
        stats = {"records": int(len(v)), "without_correction": n_out,
                 "correction_rms": float(np.sqrt(np.mean(c ** 2))) if c.size else 0.0,
                 "correction_max_abs": float(np.abs(c).max()) if c.size else 0.0}
        record = {"operation": self.id, "run_id": str(ctx.run_id), "correction_grid": str(corr.id),
                  "micro_level": ((corr.metadata_ or {}).get("geophysics") or {}).get("chain", [{}])[-1],
                  "statistics": stats}
        units = g.get("units") or ""
        ctx.warnings.append(f"Correction at the records: RMS {stats['correction_rms']:.3g} {units}, largest "
                            f"{stats['correction_max_abs']:.3g} {units}.")
        if n_out:
            ctx.warnings.append(f"{n_out} record(s) outside the correction grid or over NoData: left blank in {new_ch}.")
        if flagged.any():
            ctx.warnings.append(f"{int(flagged.sum())} QC-flagged record(s) left blank in {new_ch} (flags carried over).")
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — micro-levelled", g, new_ch, record)
        return [nd]


def sample_bilinear(z: np.ndarray, transform, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear interpolation of a north-up grid at (x, y); NaN outside the node area or next to NoData. Nodes are cell
    centres. Points in the outer half cell take the nearest edge value along that axis."""
    inv = ~transform
    col, row = inv * (x, y)
    col, row = np.asarray(col) - 0.5, np.asarray(row) - 0.5
    ny, nx = z.shape
    out = np.full(len(col), np.nan)
    inside = (col >= -0.5) & (col <= nx - 0.5) & (row >= -0.5) & (row <= ny - 0.5)
    c = np.clip(col, 0, nx - 1)
    r = np.clip(row, 0, ny - 1)
    i0 = np.clip(np.floor(c).astype(int), 0, max(nx - 2, 0))
    j0 = np.clip(np.floor(r).astype(int), 0, max(ny - 2, 0))
    fx, fy = c - i0, r - j0
    i1, j1 = np.minimum(i0 + 1, nx - 1), np.minimum(j0 + 1, ny - 1)
    i0, j0, i1, j1 = (np.where(inside, a, 0) for a in (i0, j0, i1, j1))
    v = ((1 - fx) * (1 - fy) * z[j0, i0] + fx * (1 - fy) * z[j0, i1] + (1 - fx) * fy * z[j1, i0] + fx * fy * z[j1, i1])
    out[inside] = v[inside]
    return out


MICROLEVEL_OPS = (MicroLevelOp, MicroLevelLinesOp)
