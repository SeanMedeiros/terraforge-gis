"""IGRF removal: magnetic anomaly = total field - F(IGRF-14) at each sample's position, height and date.

Writes a new survey layer (the input is never modified) with the IGRF total intensity, inclination and declination at
each record and the anomaly channel; the new layer is registered as an anomaly with the IGRF field direction at the
survey centre (for RTP/RTE), and carries over the QC flags of the input.
"""

from __future__ import annotations

from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from ..geophysics import igrf
from ..models import Dataset
from ..services.export import dataset_gdf
from .base import ExecContext, InputSpec, Operation, OperationValidationError
from .levelling import _flagged, _survey_meta, _write_survey

REF_IGRF = ("Beggan, C.D. et al. (2026). International geomagnetic reference field: the fourteenth generation. Earth, "
            "Planets and Space 78, 127. https://doi.org/10.1186/s40623-025-02360-0")
REF_COEFFS = ("IAGA Division V, Working Group V-MOD (2024). IGRF-14 coefficients (CC BY 4.0). "
              "https://doi.org/10.5281/zenodo.14012302")


class IgrfParams(BaseModel):
    date_source: Literal["constant", "field"] = Field(
        "constant", description="constant: one date for the whole survey; field: a date or date-time per record")
    date: str | None = Field(None, max_length=40, description="constant: decimal year (2024.62) or ISO date "
                                                              "(2024-08-14). Default: the registered acquisition date")
    date_field: str | None = Field(None, description="field: column with ISO dates/date-times or decimal years")
    height_source: Literal["constant", "field"] = Field(
        "constant", description="Sensor height above the WGS84 ellipsoid: one value, or a column (e.g. GNSS height)")
    height_m: float | None = Field(None, ge=-500, le=100_000, description="constant: height above the ellipsoid (m)")
    height_field: str | None = Field(None, description="field: column with the height above the ellipsoid (m)")
    output_name: str | None = None


def _dates(gdf: pd.DataFrame, params: IgrfParams, g: dict) -> tuple[np.ndarray, str]:
    if params.date_source == "constant":
        raw = params.date or ((g.get("survey") or {}).get("acquisition_date"))
        if not raw:
            raise OperationValidationError("Give the survey date (decimal year or ISO date): no acquisition date is "
                                           "registered")
        try:
            return np.full(len(gdf), igrf.parse_date(raw)), f"constant {raw}"
        except ValueError as exc:
            raise OperationValidationError(f"Survey date: {exc}") from exc
    col = gdf[params.date_field]
    num = pd.to_numeric(col, errors="coerce")
    if num.notna().all():
        return num.to_numpy(dtype=float), f"field {params.date_field} (decimal years)"
    ts = pd.to_datetime(col.astype(str), errors="coerce", utc=True, format="mixed")
    if ts.isna().any():
        bad = col[ts.isna()].iloc[0]
        raise OperationValidationError(f"Date field {params.date_field!r}: {int(ts.isna().sum())} value(s) are not "
                                       f"dates (first: {bad!r}). Times of day alone carry no date: use date-times.")
    ts = ts.dt.tz_localize(None)
    start = pd.to_datetime(ts.dt.year.astype(str) + "-01-01")
    end = pd.to_datetime((ts.dt.year + 1).astype(str) + "-01-01")
    return (ts.dt.year + (ts - start) / (end - start)).to_numpy(dtype=float), f"field {params.date_field} (date-times)"


class IgrfAnomalyOp(Operation):
    id = "magnetics.igrf_anomaly"
    title = "IGRF removal (magnetic anomaly)"
    category = "Geophysics / Magnetics"
    description = ("Compute the IGRF-14 main field at every record (position, height above the WGS84 ellipsoid, date) "
                   "and subtract its total intensity: anomaly = TMI - F(IGRF). Writes a new survey layer with "
                   "IGRF_F, IGRF_I, IGRF_D and the anomaly channel, registered as an anomaly with the IGRF field "
                   "direction at the survey centre.")
    inputs = [InputSpec("survey", "vector", "Registered magnetic survey (total field)", ["Point"])]
    Params = IgrfParams
    output_kind = "vector"
    references = [REF_IGRF, REF_COEFFS]
    limitations = [
        ("IGRF models the core field to degree 13 only; its uncertainty (of order 10 nT for recent definitive models, "
         "more for old and for predictive epochs) is a near-constant offset or very long-wavelength trend over a survey."),
        ("Removes the main field only: apply the diurnal correction (external field) separately and first."),
        ("Heights are above the ellipsoid; using heights above sea level instead shifts F by about 0.03 nT per metre of "
         "geoid undulation (up to about 3 nT)."),
        "IGRF-14 is defined from 1900.0 to 2035.0 and intended for use up to 2030.0.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = _survey_meta(ds)
        if g.get("method") != "magnetics":
            raise OperationValidationError("IGRF removal applies to magnetic surveys")
        if g.get("channel_kind") != "total_field":
            raise OperationValidationError("The registered channel must be the total field (the IGRF is already removed "
                                           "from an anomaly)")
        fields = {f["name"] for f in (ds.metadata_ or {}).get("fields", [])}
        if params.date_source == "field" and (not params.date_field or params.date_field not in fields):
            raise OperationValidationError("Choose the date field (date_field)")
        if params.height_source == "field" and (not params.height_field or params.height_field not in fields):
            raise OperationValidationError("Choose the height field (height_field)")
        if params.height_source == "constant" and params.height_m is None:
            raise OperationValidationError("Give the sensor height above the WGS84 ellipsoid (height_m): ground "
                                           "elevation plus sensor height, or the GNSS height")
        if params.date_source == "constant":
            raw = params.date or (g.get("survey") or {}).get("acquisition_date")
            if not raw:
                raise OperationValidationError("Give the survey date: no acquisition date is registered")
            try:
                igrf.check_dates(igrf.parse_date(raw))
            except ValueError as exc:
                raise OperationValidationError(str(exc)) from exc
        w = []
        if g.get("processing_applied") or (g.get("survey") or {}).get("processing_applied"):
            text = str((g.get("survey") or {}).get("processing_applied") or g.get("processing_applied"))
            if "igrf" in text.lower():
                w.append(f"The survey metadata say corrections were applied by the source ({text!r}); check that the "
                         "IGRF was not removed already.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        ds = ctx.inputs["survey"]
        g = _survey_meta(ds)
        ch = g["channel"]
        gdf = dataset_gdf(ctx.db, ds)
        if gdf.crs is None:
            raise OperationValidationError("The survey layer has no CRS: positions cannot be converted to latitude and "
                                           "longitude")
        geo = gdf.geometry.to_crs(4326)
        lon, lat = geo.x.to_numpy(dtype=float), geo.y.to_numpy(dtype=float)
        dates, date_desc = _dates(gdf, params, g)
        if params.height_source == "constant":
            hgt = np.full(len(gdf), float(params.height_m))
            height_desc = f"constant {params.height_m:g} m above the WGS84 ellipsoid"
        else:
            hgt = pd.to_numeric(gdf[params.height_field], errors="coerce").to_numpy(dtype=float)
            height_desc = f"field {params.height_field} (m above the WGS84 ellipsoid)"
        v = pd.to_numeric(gdf[ch], errors="coerce").to_numpy(dtype=float)
        flagged = np.isin(gdf["tf_fid"].to_numpy(), np.array(sorted(_flagged(g, ch)), dtype=np.int64))
        ok = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(hgt) & np.isfinite(dates)
        if not ok.any():
            raise OperationValidationError("No record has a valid position, height and date")
        try:
            warnings = igrf.check_dates(dates[ok])
        except ValueError as exc:
            raise OperationValidationError(str(exc)) from exc
        F, inc, dec = (np.full(len(gdf), np.nan) for _ in range(3))
        r = igrf.field(lat[ok], lon[ok], hgt[ok] / 1000.0, dates[ok])
        F[ok], inc[ok], dec[ok] = r.f, r.i, r.d
        anomaly = v - F
        anomaly[flagged] = np.nan
        new_ch = f"{ch}_IGRF"
        out = gdf.copy()
        out["IGRF_F"] = np.round(F, 3)
        out["IGRF_I"] = np.round(inc, 5)
        out["IGRF_D"] = np.round(dec, 5)
        out[new_ch] = np.round(anomaly, 3)

        # Field direction at the survey centre (mean position, height and date of the valid records), for RTP/RTE.
        clat, clon = float(np.mean(lat[ok])), float(np.degrees(np.arctan2(np.mean(np.sin(np.radians(lon[ok]))),
                                                                          np.mean(np.cos(np.radians(lon[ok]))))))
        cdate, chgt = float(np.mean(dates[ok])), float(np.mean(hgt[ok]))
        centre = igrf.field(clat, clon, chgt / 1000.0, cdate)
        d0, d1 = float(dates[ok].min()), float(dates[ok].max())
        record = {"operation": self.id, "run_id": str(ctx.run_id), "model": igrf.MODEL_NAME,
                  "coefficients": "terraforge/geophysics/data/igrf14coeffs.txt (IAGA, CC BY 4.0)",
                  "dates": date_desc, "date_range": [d0, d1], "heights": height_desc,
                  "definitive": bool(igrf.is_definitive(d0) and igrf.is_definitive(d1)),
                  "igrf_f_range_nT": [float(np.nanmin(F)), float(np.nanmax(F))],
                  "inclination_range": [float(np.nanmin(inc)), float(np.nanmax(inc))],
                  "declination_range": [float(np.nanmin(dec)), float(np.nanmax(dec))],
                  "centre": {"latitude": clat, "longitude": clon, "height_m": chgt, "date": cdate,
                             **centre.as_dict()}, "n_without_igrf": int((~ok).sum())}
        g2 = {**g, "channel_kind": "anomaly",
              "field": {"inclination": round(float(centre.i[0]), 4), "declination": round(float(centre.d[0]), 4),
                        "intensity_nt": round(float(centre.f[0]), 1), "model": "IGRF-14 (computed by TerraForge)",
                        "epoch": f"{cdate:.3f}", "latitude": round(clat, 6), "longitude": round(clon, 6),
                        "height_m": round(chgt, 1)}}
        ctx.warnings.extend(warnings)
        if not record["definitive"]:
            ctx.warnings.append("Dates outside 1945.0-2020.0: the IGRF-14 model used is not definitive (it may be "
                                "revised by later generations).")
        ctx.warnings.append(f"IGRF F {record['igrf_f_range_nT'][0]:.1f}-{record['igrf_f_range_nT'][1]:.1f} nT; I "
                            f"{record['inclination_range'][0]:.2f} to {record['inclination_range'][1]:.2f} deg, D "
                            f"{record['declination_range'][0]:.2f} to {record['declination_range'][1]:.2f} deg over the "
                            "survey.")
        if (~ok).any():
            ctx.warnings.append(f"{int((~ok).sum())} record(s) without a valid position, height or date: left blank.")
        if flagged.any():
            ctx.warnings.append(f"{int(flagged.sum())} QC-flagged record(s) left blank in {new_ch} (flags carried over).")
        nd = _write_survey(ctx, ds, out, params.output_name or f"{ds.name} — IGRF removed", g2, new_ch, record)
        return [nd]


IGRF_OPS = (IgrfAnomalyOp,)
