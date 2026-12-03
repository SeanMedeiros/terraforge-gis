"""Lag and heading corrections of registered line surveys (new survey layers; the input is never modified)."""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from ..geophysics import lagheading as lh
from ..geophysics import levelling as lv
from ..models import Dataset
from ..services.export import dataset_gdf
from ..services.geophysics import GeophysicsError, survey_arrays
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .levelling import REF_LUYENDYK, _flagged, _survey_meta, _write_survey

REF_REEVES = "Reeves, C. (2005). Aeromagnetic Surveys: Principles, Practice & Interpretation. Geosoft."


def _lines(ctx: ExecContext, ds: Dataset, channel: str | None):
    g = _survey_meta(ds)
    try:
        a = survey_arrays(ctx.db, ds, channel)
    except GeophysicsError as exc:
        raise OperationValidationError(str(exc)) from exc
    ch = a["channel"]
    flagged = np.isin(a["ids"], np.array(sorted(_flagged(g, ch)), dtype=np.int64))
    v = np.where(flagged, np.nan, a["v"])
    # every positioned record belongs to its line's track; flagged or empty values stay NaN
    lines = lv.build_lines(a["line"], a["order"], a["x"], a["y"], v, np.ones(len(v), bool))
    return g, a, ch, flagged, lines


def _rows(ctx: ExecContext, ds: Dataset, a: dict, per_record: dict[str, np.ndarray]):
    """GeoDataFrame of the survey with the per-record arrays (in survey_arrays order) mapped onto its rows."""
    gdf = dataset_gdf(ctx.db, ds)
    pos = pd.Series(np.arange(len(a["ids"])), index=a["ids"])
    hit = gdf["tf_fid"].isin(pos.index).to_numpy()
    take = pos[gdf["tf_fid"][hit]].to_numpy()
    out = gdf.copy()
    for k, arr in per_record.items():
        col = np.full(len(gdf), np.nan)
        col[hit] = arr[take]
        out[k] = np.round(col, 4)
    return out


def _check_line_survey(g: dict) -> list[str]:
    w = []
    if not g.get("line_field"):
        w.append("No line field registered: the whole survey is treated as one line.")
    if not g.get("order_field"):
        w.append("No order (fiducial/time) field registered: storage order is taken as the direction of travel.")
    return w


# ------------------------------------------------------------------------------------------------------------ lag

class LagParams(BaseModel):
    channel: str | None = Field(None, description="Channel to correct (default: the registered channel)")
    mode: Literal["distance", "samples"] = Field("distance", description="distance: lag in metres along the track; "
                                                                        "samples: lag in fiducials")
    lag_m: float | None = Field(None, ge=-1000, le=1000, description="Lag in metres; positive when the sensor is behind "
                                                                     "the positioning antenna or the reading is late")
    lag_samples: int | None = Field(None, ge=-1000, le=1000, description="Lag in samples (same sign convention)")
    output_name: str | None = None


class LagCorrectionOp(Operation):
    id = "geophysics.lag_correction"
    title = "Lag (parallax) correction"
    category = "Geophysics / Levelling"
    description = ("Move the readings along each line by the lag between sensor and positioning: the value at a point "
                   "is the one recorded L metres (or k samples) later in the direction of travel. Positions are kept; "
                   "writes a new survey layer with the lag-corrected channel.")
    inputs = [InputSpec("survey", "vector", "Registered line survey", ["Point"])]
    Params = LagParams
    output_kind = "vector"
    references = [REF_LUYENDYK, REF_REEVES]
    limitations = [
        "One lag for the whole survey; a lag that depends on speed is approximated by its mean when given in metres.",
        "Values are interpolated linearly along the track; the first or last |L| metres of each line are left blank.",
        "The direction of travel is the fiducial order: lines without an order field use the storage order.",
        "The lag itself is not estimated: take it from the installation geometry, the system delay, or a test line "
        "flown in both directions (the lag that best aligns the two profiles).",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = _survey_meta(inputs["survey"])
        if params.mode == "distance" and params.lag_m is None:
            raise OperationValidationError("Give lag_m (metres)")
        if params.mode == "samples" and params.lag_samples is None:
            raise OperationValidationError("Give lag_samples")
        return _check_line_survey(g)

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        g, a, ch, flagged, lines = _lines(ctx, ds, params.channel)
        out_v = np.full(len(a["ids"]), np.nan)
        spacing = []
        for ln in lines.values():
            if params.mode == "distance":
                out_v[ln.idx] = lh.lag_shift_distance(ln.s, ln.v, float(params.lag_m))
            else:
                out_v[ln.idx] = lh.lag_shift_samples(ln.v, int(params.lag_samples))
            if len(ln.s) > 1:
                spacing.append(np.median(np.diff(ln.s)))
        sp = float(np.median(spacing)) if spacing else float("nan")
        lag_m = float(params.lag_m) if params.mode == "distance" else int(params.lag_samples) * sp
        if params.mode == "distance" and np.isfinite(sp) and abs(lag_m) < 0.05 * sp:
            ctx.warnings.append(f"The lag ({lag_m:g} m) is under 5 % of the sample spacing ({sp:.2f} m).")
        blank = int((np.isnan(out_v) & np.isfinite(a["v"]) & ~flagged).sum())
        if blank:
            ctx.warnings.append(f"{blank} record(s) at line ends left blank (no reading {abs(lag_m):.1f} m "
                                f"{'ahead' if lag_m >= 0 else 'behind'} on the line).")
        new_ch = f"{ch}_LAG"
        out = _rows(ctx, ds, a, {new_ch: out_v})
        record = {"operation": self.id, "run_id": str(ctx.run_id), "channel": ch, "mode": params.mode,
                  "lag_m": params.lag_m, "lag_samples": params.lag_samples, "median_sample_spacing_m": sp,
                  "n_lines": len(lines), "n_blank_at_ends": blank}
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — lag corrected", g | {"channel": ch}, new_ch,
                           record)
        return [nd]


# -------------------------------------------------------------------------------------------------------- heading

class HeadingParams(BaseModel):
    channel: str | None = Field(None, description="Channel to correct (default: the registered channel)")
    headings: list[float] = Field(..., min_length=1, max_length=36,
                                  description="Headings of the cloverleaf test (degrees from grid north, direction of "
                                              "travel), e.g. 0, 90, 180, 270")
    offsets: list[float] = Field(..., min_length=1, max_length=36,
                                 description="Heading error measured on each heading (nT), subtracted from the data")
    output_name: str | None = None


class HeadingCorrectionOp(Operation):
    id = "magnetics.heading_correction"
    title = "Heading correction (cloverleaf)"
    category = "Geophysics / Magnetics"
    description = ("Subtract the heading error measured by a cloverleaf test: each line gets the offset of its direction "
                   "of travel, interpolated between the test headings. Writes a new survey layer with HEADING_DEG, "
                   "HEADING_CORR and the corrected channel.")
    inputs = [InputSpec("survey", "vector", "Registered magnetic line survey", ["Point"])]
    Params = HeadingParams
    output_kind = "vector"
    references = [REF_LUYENDYK, REF_REEVES]
    limitations = [
        "The heading of a line is the direction from its first to its last sample (grid north of the layer CRS, which "
        "differs from true north by the meridian convergence); curved lines get one heading.",
        "Offsets are interpolated linearly between the test headings; the error is assumed constant along a line and in "
        "time (one cloverleaf test for the survey).",
        "The level of the corrected data depends on the offsets given: tie-line levelling afterwards fixes the relative "
        "levels whatever their sum.",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = _survey_meta(inputs["survey"])
        if g.get("method") != "magnetics":
            raise OperationValidationError("Heading correction applies to magnetic surveys")
        if len(params.headings) != len(params.offsets):
            raise OperationValidationError("Give one offset per heading")
        try:
            lh.heading_offset(0.0, params.headings, params.offsets)
        except lh.LagHeadingError as exc:
            raise OperationValidationError(str(exc)) from exc
        w = _check_line_survey(g)
        if len(params.headings) < 4:
            w.append("Fewer than 4 test headings: offsets between them are interpolated over wide angles.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        g, a, ch, flagged, lines = _lines(ctx, ds, params.channel)
        head = np.full(len(a["ids"]), np.nan)
        corr = np.full(len(a["ids"]), np.nan)
        per_line = {}
        for name, ln in lines.items():
            try:
                az = lh.travel_azimuth(ln.x, ln.y)
            except lh.LagHeadingError:
                ctx.warnings.append(f"Line {name}: starts and ends at the same point, not corrected.")
                continue
            off = float(lh.heading_offset(az, params.headings, params.offsets))
            head[ln.idx] = az
            corr[ln.idx] = off
            per_line[name] = {"heading_deg": round(az, 2), "offset": round(off, 4)}
        v = np.where(flagged, np.nan, a["v"])
        new_ch = f"{ch}_HC"
        out = _rows(ctx, ds, a, {"HEADING_DEG": head, "HEADING_CORR": corr, new_ch: v - corr})
        offs = [p["offset"] for p in per_line.values()]
        if offs:
            ctx.warnings.append(f"{len(per_line)} line(s) corrected; offsets {min(offs):.3f} to {max(offs):.3f}.")
        record = {"operation": self.id, "run_id": str(ctx.run_id), "channel": ch, "headings": params.headings,
                  "offsets": params.offsets, "lines": per_line}
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — heading corrected", g | {"channel": ch},
                           new_ch, record)
        return [nd]


LAG_HEADING_OPS = [LagCorrectionOp, HeadingCorrectionOp]
