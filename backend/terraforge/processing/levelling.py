"""Levelling operations on registered line surveys: diurnal correction and tie-line levelling.

Both write a new survey layer (the input is never modified). It contains every original field plus the correction and
the corrected channel, is registered with the corrected channel, and carries over the QC flags of the input (records
flagged as dummies, spikes or out of range stay flagged on the new layer, for every channel).
"""

from __future__ import annotations

import uuid
from typing import Literal

import geopandas as gpd
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from pyproj import CRS
from sqlalchemy import select

from ..geophysics import levelling as lv
from ..models import Dataset, Feature
from ..services.export import dataset_gdf
from ..services.geophysics import GeophysicsError, survey_arrays
from ..services.importers import _finish_vector_derived
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_LUYENDYK = "Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO J. Aust. Geol. Geophys. 17(2), 31-38."
REF_HUANG = ("Huang, H. (2008). Airborne geophysical data leveling based on line-to-line correlations. Geophysics 73(3), "
             "F83-F89.")
REF_HUBER = "Huber, P.J. (1964). Robust estimation of a location parameter. Ann. Math. Statist. 35(1), 73-101."


def _survey_meta(ds: Dataset) -> dict:
    g = (ds.metadata_ or {}).get("geophysics")
    if not g:
        raise OperationValidationError("Register the layer as a geophysical survey first (Geophysics panel)")
    return g


def _flagged(g: dict, channel: str) -> set[int]:
    """Union of the QC flags of every channel (a dummy or a bad position is bad for every quantity of the record)."""
    out: set[int] = set()
    for rec in (g.get("qc_by_channel") or {}).values():
        out |= set(rec.get("flagged_ids") or [])
    if not g.get("qc_by_channel") and g.get("qc"):
        out |= set(g["qc"].get("flagged_ids") or [])
    return out


def _write_survey(ctx: ExecContext, src: Dataset, gdf: gpd.GeoDataFrame, name: str, g: dict, new_channel: str,
                  correction_record: dict) -> Dataset:
    """New survey layer from `gdf` (rows in the order of the source features), registered on `new_channel`, with the
    source's QC flags mapped onto the new feature ids."""
    old_ids = gdf["tf_fid"].to_numpy()
    out = gdf.drop(columns=["tf_fid"])
    nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="corrected", name=name,
                 source_format="derived")
    corrections = list(g.get("corrections") or []) + [correction_record]
    meta_g = {**{k: v for k, v in g.items() if k not in ("qc", "qc_by_channel")}, "channel": new_channel,
              "data_status": "corrected", "corrections": corrections}
    meta = {"derived_from": str(src.id), "geophysics": meta_g}
    nd = _finish_vector_derived(ctx.db, ctx.project, nd, out, CRS.from_wkt(src.crs_wkt), "inherited", ctx.run_id, meta)
    new_ids = np.array(ctx.db.scalars(select(Feature.id).where(Feature.dataset_id == nd.id).order_by(Feature.id)).all())
    if len(new_ids) == len(old_ids) and (g.get("qc_by_channel") or g.get("qc")):
        id_map = dict(zip(old_ids.tolist(), new_ids.tolist(), strict=True))
        by_ch = {}
        for ch, rec in (g.get("qc_by_channel") or {g.get("channel"): g.get("qc")}).items():
            if not rec:
                continue
            ids = [id_map[i] for i in rec.get("flagged_ids") or [] if i in id_map]
            by_ch[ch] = {"run_id": rec.get("run_id"), "flagged_ids": ids, "counts": rec.get("counts"),
                         "inherited_from": str(src.id)}
        src_rec = by_ch.get(g.get("channel"))
        if src_rec is not None:
            by_ch[new_channel] = {**src_rec, "inherited_channel": g.get("channel")}
        m = dict(nd.metadata_)
        m["geophysics"] = {**m["geophysics"], "qc_by_channel": by_ch}
        nd.metadata_ = m
        ctx.db.commit()
    return nd


# --------------------------------------------------------------------------------------------------- diurnal correction

class DiurnalParams(BaseModel):
    source: Literal["base_record", "survey_column"] = Field(
        "base_record", description="base_record: a base-station layer (e.g. an attribute table) with time and value; "
                                   "survey_column: base values already interpolated onto the survey records")
    survey_time_field: str | None = Field(None, description="Survey time field (default: the registered order field)")
    base_time_field: str | None = Field(None, description="Base record: time field")
    base_value_field: str | None = Field(None, description="Base record: field with the base magnetometer reading")
    base_column: str | None = Field(None, description="survey_column: field of the survey holding the base reading")
    datum: Literal["mean", "median", "value"] = Field("mean", description="Level kept: mean or median of the base over "
                                                                          "the survey period, or a given value")
    datum_value: float | None = Field(None, description="Datum (nT) when datum = value")
    max_base_gap: float | None = Field(None, gt=0, description="No correction inside base-record gaps longer than this "
                                                               "(in the time unit: seconds for date-times)")
    base_despike_window: float | None = Field(None, gt=0, description="Base record: remove spikes, judged against the "
                                              "median of this time window (Hampel filter; time unit of the record)")
    base_despike_k: float = Field(4.0, ge=2, le=20, description="Base record: spike threshold in robust standard "
                                                                "deviations (1.4826 x MAD)")
    base_lowpass_window: float | None = Field(None, gt=0, description="Base record: running-mean low-pass over this time "
                                                                      "window (time unit of the record)")
    base_time_shift: float = Field(0.0, ge=-86400, le=86400,
                                   description="Base record: how much later the survey sees a variation than the base "
                                               "records it (time unit of the record: seconds for date-times and "
                                               "HH:MM:SS; negative if the survey sees it first). The base is read at "
                                               "t - shift. Set from knowledge of the survey, not estimated")
    base_scale: float = Field(1.0, gt=0, le=10, description="Base record: amplitude ratio survey / base applied to the "
                                                            "variation about the datum (1 = same amplitude)")
    output_name: str | None = None


class DiurnalOp(Operation):
    id = "magnetics.diurnal"
    title = "Diurnal correction (base station)"
    category = "Geophysics / Magnetics"
    description = ("Remove the time variation of the geomagnetic field recorded by a base station: corrected = observed "
                   "- (base(t) - datum). Writes a new survey layer with the correction and the corrected channel.")
    inputs = [InputSpec("survey", "vector", "Registered magnetic survey", ["Point"]),
              InputSpec("base", "vector", "Base-station record (attribute table or points with time and value)",
                        optional=True)]
    Params = DiurnalParams
    output_kind = "vector"
    references = [REF_LUYENDYK]
    limitations = [
        ("Linear interpolation of the base record in time, after optional despiking (Hampel) and running-mean low-pass."),
        ("A distant base station sees the variation with a phase and amplitude difference. base_time_shift and base_scale "
         "apply one constant shift and one constant ratio that the user supplies; they are not estimated, and a single "
         "constant cannot represent differences that change with the period or the source of the variation (e.g. "
         "local-time-dependent Sq versus storm-time variations that arrive almost simultaneously)."),
        ("The low-pass also smooths real short-period variations (pulsations) that the survey did record: keep its "
         "window short compared with the variations to remove."),
        "Survey samples outside the base record, or in a gap longer than max_base_gap, are left blank (no extrapolation).",
        "Both time series must share the time reference: same units for numbers, same time zone for date-times.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = _survey_meta(ds)
        if g.get("method") != "magnetics":
            raise OperationValidationError("Diurnal correction applies to magnetic surveys")
        if g.get("channel_kind") != "total_field":
            raise OperationValidationError("The registered channel must be the total field (not an anomaly)")
        fields = {f["name"] for f in (ds.metadata_ or {}).get("fields", [])}
        tf = params.survey_time_field or g.get("order_field")
        w = []
        if params.source == "base_record":
            base = inputs.get("base")
            if base is None:
                raise OperationValidationError("Choose the base-station record layer")
            bfields = {f["name"] for f in (base.metadata_ or {}).get("fields", [])}
            for f in (params.base_time_field, params.base_value_field):
                if not f or f not in bfields:
                    raise OperationValidationError(f"Base record field {f!r} not found; choose base_time_field and "
                                                   "base_value_field")
            if not tf or tf not in fields:
                raise OperationValidationError("The survey needs a time field (survey_time_field or the registered "
                                               "order field)")
            if params.max_base_gap is None:
                w.append("No max_base_gap: the base record is interpolated across gaps of any length.")
            if params.base_time_shift or params.base_scale != 1.0:
                w.append(f"Base record shifted by {params.base_time_shift:g} and scaled by {params.base_scale:g}: values "
                         "supplied by the user, not estimated from the data.")
        elif params.base_despike_window or params.base_lowpass_window:
            raise OperationValidationError("Base-record filtering applies to a base-station record (source = base_record)")
        elif params.base_time_shift or params.base_scale != 1.0:
            raise OperationValidationError("base_time_shift and base_scale apply to a base-station record "
                                           "(source = base_record)")
        else:
            if not params.base_column or params.base_column not in fields:
                raise OperationValidationError("Choose the survey field holding the base reading (base_column)")
        if params.datum == "value" and params.datum_value is None:
            raise OperationValidationError("datum_value is required when datum = value")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        g = _survey_meta(ds)
        ch = g["channel"]
        gdf = dataset_gdf(ctx.db, ds)
        v = pd.to_numeric(gdf[ch], errors="coerce").to_numpy(dtype=float)
        flagged = np.isin(gdf["tf_fid"].to_numpy(), np.array(sorted(_flagged(g, ch)), dtype=np.int64))
        record: dict = {"operation": self.id, "run_id": str(ctx.run_id), "source": params.source, "datum_mode": params.datum}
        try:
            if params.source == "base_record":
                base = ctx.inputs["base"]
                bdf = dataset_gdf(ctx.db, base)
                t, kind = lv.parse_times(gdf[params.survey_time_field or g["order_field"]])
                tb, kind_b = lv.parse_times(bdf[params.base_time_field])
                if kind != kind_b:
                    raise OperationValidationError(f"Survey times are {kind} but base times are {kind_b}: use the same "
                                                   "kind of time in both")
                bb = pd.to_numeric(bdf[params.base_value_field], errors="coerce").to_numpy(dtype=float)
                if params.base_despike_window or params.base_lowpass_window:
                    fb = lv.filter_base(tb, bb, despike_window=params.base_despike_window, despike_k=params.base_despike_k,
                                        lowpass_window=params.base_lowpass_window)
                    tb, bb = fb.t, fb.b
                    record |= {"base_filter": {"despike_window": params.base_despike_window, "despike_k": params.base_despike_k,
                                               "lowpass_window": params.base_lowpass_window, "n_spikes": fb.n_spikes,
                                               "spike_times": fb.spikes[:200].tolist(), "max_change_nT": fb.max_change}}
                    ctx.warnings.append(f"Base record: {fb.n_spikes} spike(s) removed; filtering changed the readings by up "
                                        f"to {fb.max_change:.2f} nT.")
                datum = params.datum_value if params.datum == "value" else params.datum
                res = lv.diurnal_correct(t, np.where(flagged, np.nan, v), tb, bb, datum=datum, max_gap=params.max_base_gap,
                                         time_shift=params.base_time_shift, scale=params.base_scale)
                corr = res.correction
                record |= {"base_dataset": str(base.id), "time_kind": kind, "datum_nT": res.datum,
                           "base_span": res.base_span, "base_range_nT": res.base_range, "n_outside_base": res.n_outside,
                           "n_in_base_gaps": res.n_in_gaps, "max_base_gap": params.max_base_gap,
                           "base_time_shift": res.time_shift, "base_scale": res.scale}
                if res.n_outside:
                    ctx.warnings.append(f"{res.n_outside} survey record(s) outside the base-station record: left blank.")
                if res.n_in_gaps:
                    ctx.warnings.append(f"{res.n_in_gaps} survey record(s) inside base-record gaps: left blank.")
            else:
                b = pd.to_numeric(gdf[params.base_column], errors="coerce").to_numpy(dtype=float)
                ok = np.isfinite(b) & ~flagged
                if ok.sum() < 2:
                    raise OperationValidationError("The base column has fewer than 2 valid values")
                d = (params.datum_value if params.datum == "value" else
                     float(np.mean(b[ok])) if params.datum == "mean" else float(np.median(b[ok])))
                corr = b - d
                record |= {"base_column": params.base_column, "datum_nT": d, "base_range_nT": float(np.ptp(b[ok]))}
        except lv.LevellingError as exc:
            raise OperationValidationError(str(exc)) from exc
        corrected = v - corr
        corrected[flagged] = np.nan
        new_ch = f"{ch}_DC"
        out = gdf.copy()
        out["diurnal_nT"] = np.round(corr, 4)
        out[new_ch] = np.round(corrected, 4)
        ctx.warnings.append(f"Datum {record['datum_nT']:.2f} nT; diurnal range {record['base_range_nT']:.2f} nT over the "
                            "survey.")
        if flagged.any():
            ctx.warnings.append(f"{int(flagged.sum())} QC-flagged record(s) left blank in {new_ch} (flags carried over).")
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — diurnal corrected", g, new_ch, record)
        return [nd]


# --------------------------------------------------------------------------------------------------- tie-line levelling

class TieLevelParams(BaseModel):
    channel: str | None = Field(None, description="Channel to level (default: the registered channel)")
    tie_lines: list[str] | None = Field(None, description="Tie line identifiers; default: detected from line direction")
    direction_tolerance: float = Field(30.0, gt=0, lt=45, description="Automatic detection: lines within this many "
                                                                      "degrees of perpendicular to the traverse direction "
                                                                      "are tie lines")
    method: Literal["dc", "dc_trend"] = Field("dc_trend", description="dc: one constant per line; dc_trend: also a "
                                                                      "linear drift along each traverse line")
    min_trend_crossings: int = Field(3, ge=2, description="Fewest crossings for a traverse-line trend")
    max_gap: float | None = Field(None, gt=0, description="Crossings farther than this from the nearest sample on either "
                                                          "line are discarded (m); default: 5 x median sample spacing")
    robust: bool = Field(True, description="Huber-weighted (robust) adjustment")
    output_name: str | None = None


class TieLineLevellingOp(Operation):
    id = "geophysics.tie_line_levelling"
    title = "Tie-line levelling"
    category = "Geophysics"
    description = ("Level a line survey with its tie lines: crossing differences, robust network adjustment of one "
                   "constant per line (and a drift per traverse line), statistics before and after. Writes a levelled "
                   "survey layer and a layer of crossings with their misfits.")
    inputs = [InputSpec("survey", "vector", "Registered line survey with traverse and tie lines", ["Point"])]
    Params = TieLevelParams
    output_kind = "vector"
    references = [REF_LUYENDYK, REF_HUANG, REF_HUBER]
    limitations = [
        ("Levelling fixes relative levels only: the absolute level is set by the gauge (tie-line corrections sum to zero "
         "in each connected part of the network)."),
        ("With the trend model, a linear gradient along the traverse direction cannot be observed at the crossings; the "
         "tie lines keep theirs (their corrections are given no such gradient). Any error in the tie lines' own "
         "regional gradient therefore stays in the result."),
        ("Traverse lines with fewer crossings than min_trend_crossings get a constant only; lines without crossings are "
         "not corrected (both reported)."),
        ("Heading, lag and micro-levelling are separate operations (magnetics.heading_correction, geophysics.lag_correction, "
         "geophysics.micro_level)."),
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = _survey_meta(ds)
        if not g.get("line_field"):
            raise OperationValidationError("The survey must be registered with a line field")
        w = []
        if not g.get("order_field"):
            w.append("No order (fiducial/time) field registered: storage order is taken as along-line order.")
        if not _flagged(g, params.channel or g["channel"]) and not g.get("qc_by_channel"):
            w.append("No QC run: dummies and spikes would enter the crossing differences (the robust adjustment limits "
                     "their weight). Running QC first is recommended.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        g = _survey_meta(ds)
        try:
            a = survey_arrays(ctx.db, ds, params.channel)
        except GeophysicsError as exc:
            raise OperationValidationError(str(exc)) from exc
        ch = a["channel"]
        flagged = np.isin(a["ids"], np.array(sorted(_flagged(g, ch)), dtype=np.int64))
        usable = np.isfinite(a["v"]) & ~flagged
        lines = lv.build_lines(a["line"], a["order"], a["x"], a["y"], a["v"], usable)
        if len(lines) < 2:
            raise OperationValidationError("At least two lines with valid data are needed")
        if params.tie_lines:
            ties = {str(t) for t in params.tie_lines} & set(lines)
            missing = sorted({str(t) for t in params.tie_lines} - set(lines))
            if missing:
                ctx.warnings.append(f"Tie lines not found or without valid data: {', '.join(missing[:20])}")
        else:
            ties = lv.classify_ties(lines, (g.get("survey") or {}).get("line_direction_deg"), params.direction_tolerance)
        if not ties or len(ties) == len(lines):
            raise OperationValidationError("Could not separate tie lines from traverse lines; list them in tie_lines")
        spacing = np.median(np.concatenate([np.diff(ln.s) for ln in lines.values() if len(ln.s) > 1]))
        max_gap = params.max_gap or float(5 * spacing)
        ctx.progress(0.2, f"Crossings of {len(lines) - len(ties)} traverse and {len(ties)} tie lines")
        crossings, skipped = lv.find_crossings(lines, ties, max_gap)
        if skipped:
            ctx.warnings.append(f"{skipped} crossing(s) discarded: no sample within {max_gap:.1f} m on one of the lines.")
        try:
            res = lv.adjust(lines, ties, crossings, trend=params.method == "dc_trend",
                            min_trend_crossings=params.min_trend_crossings, robust=params.robust)
        except lv.LevellingError as exc:
            raise OperationValidationError(str(exc)) from exc
        stats = lv.crossing_stats(crossings, res, lines)
        if res.unconnected:
            ctx.warnings.append(f"{len(res.unconnected)} line(s) without usable crossings left uncorrected: "
                                f"{', '.join(res.unconnected[:15])}")
        if res.dc_only:
            ctx.warnings.append(f"{len(res.dc_only)} traverse line(s) with fewer than {params.min_trend_crossings} "
                                f"crossings got a constant only: {', '.join(res.dc_only[:15])}")
        ctx.warnings.append(f"Crossing differences: RMS {stats['before']['rms']:.3f} -> {stats['after']['rms']:.3f}, "
                            f"max |d| {stats['before']['max_abs']:.3f} -> {stats['after']['max_abs']:.3f} "
                            f"({stats['n']} crossings).")
        ctx.progress(0.7, "Writing levelled survey")
        corr = np.full(len(a["ids"]), np.nan)
        for ln in lines.values():
            corr[ln.idx] = res.correction(ln)
        # records not on a levelled line (flagged, or lines without crossings): no correction known -> blank
        gdf = dataset_gdf(ctx.db, ds)
        pos = pd.Series(np.arange(len(a["ids"])), index=a["ids"])
        corr_rows = np.full(len(gdf), np.nan)
        hit = gdf["tf_fid"].isin(pos.index).to_numpy()
        corr_rows[hit] = corr[pos[gdf["tf_fid"][hit]].to_numpy()]
        vals = pd.to_numeric(gdf[ch], errors="coerce").to_numpy(dtype=float)
        new_ch = f"{ch}_LEV"
        out = gdf.copy()
        out["level_corr"] = np.round(corr_rows, 4)
        out[new_ch] = np.round(vals + corr_rows, 4)
        record = {"operation": self.id, "run_id": str(ctx.run_id), "channel": ch, "method": params.method,
                  "robust": params.robust, "tie_lines": sorted(ties), "max_gap_m": max_gap, "crossings": stats,
                  "iterations": res.iterations, "unconnected_lines": res.unconnected, "constant_only_lines": res.dc_only,
                  "line_corrections": {k: {"dc": round(v, 4), **({"trend_a": round(res.trend[k][0], 4),
                                                                  "trend_b_per_km": round(res.trend[k][1] * 1000, 4)}
                                                                 if k in res.trend else {})}
                                       for k, v in res.dc.items()}}
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — levelled", g | {"channel": ch}, new_ch, record)
        # crossings layer, for QC
        xg = gpd.GeoDataFrame({
            "traverse": [c.traverse for c in crossings], "tie": [c.tie for c in crossings],
            "v_traverse": np.round([c.v_traverse for c in crossings], 4), "v_tie": np.round([c.v_tie for c in crossings], 4),
            "misfit_before": np.round([c.misfit for c in crossings], 4),
            "misfit_after": np.round([lv.after_misfit(c, res) for c in crossings], 4),
        }, geometry=gpd.points_from_xy([c.x for c in crossings], [c.y for c in crossings]), crs=CRS.from_wkt(ds.crs_wkt))
        xd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed",
                     name=f"{ds.name} — tie-line crossings", source_format="derived")
        xd = _finish_vector_derived(ctx.db, ctx.project, xd, xg, CRS.from_wkt(ds.crs_wkt), "inherited", ctx.run_id,
                                    {"derived_from": str(ds.id), "levelling_crossings": {"channel": ch, "stats": stats}})
        return [nd, xd]


LEVELLING_OPS = (DiurnalOp, TieLineLevellingOp)
