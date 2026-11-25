"""Electromagnetic processing operations: FDEM apparent conductivity, TDEM apparent resistivity."""

from __future__ import annotations

import re
import uuid
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field
from pyproj import CRS

from ..geophysics import em
from ..models import Dataset
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_MCNEILL = "McNeill, J.D. (1980). Electromagnetic terrain conductivity measurement at low induction numbers. Geonics Technical Note TN-6."
REF_WH = "Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.), EM Methods in Applied Geophysics 1, SEG."
REF_KEY = "Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. Geophysics 74(2), F9-F20 (Hankel filter, via libdlf)."
REF_SF = "Spies, B.R. & Frischknecht, F.C. (1991). Electromagnetic sounding. In Nabighian (ed.), EM Methods in Applied Geophysics 2, SEG."
REF_SE = "Spies, B.R. & Eggers, D.E. (1986). The use and misuse of apparent resistivity in electromagnetic methods. Geophysics 51(7), 1462-1471."


def _em_meta(ds: Dataset, system: str) -> dict:
    g = (ds.metadata_ or {}).get("geophysics") or {}
    if g.get("method") != "electromagnetics":
        raise OperationValidationError("Input must be registered as an electromagnetic survey")
    ei = g.get("em") or {}
    if ei.get("system") != system:
        raise OperationValidationError(f"Input must be a {system.upper()} survey (registered: {ei.get('system')})")
    if g.get("channel_kind") != "em_response":
        raise OperationValidationError("Input must hold measured responses (channel kind em_response), not derived apparent values")
    return g


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def _heights(gdf, ei: dict, survey: dict) -> tuple[np.ndarray, str]:
    import pandas as pd

    n = len(gdf)
    if ei.get("height_field"):
        return pd.to_numeric(gdf[ei["height_field"]], errors="coerce").to_numpy(float), f"field {ei['height_field']}"
    if ei.get("height_m") is not None:
        return np.full(n, float(ei["height_m"])), f"constant {ei['height_m']:g} m"
    if survey.get("sensor_height_m") is not None:
        return np.full(n, float(survey["sensor_height_m"])), f"survey sensor height {survey['sensor_height_m']:g} m"
    return np.zeros(n), "0 m (not stated; coils assumed on the ground)"


def _finish(ctx: ExecContext, ds: Dataset, out, name: str, g: dict, em_info: dict, channel: str, kind: str, units: str, derived: dict) -> Dataset:
    from ..services.importers import _finish_vector_derived

    nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed", name=name, source_format="derived")
    meta = {"derived_from": str(ds.id), "geophysics": {**{k: g.get(k) for k in ("method", "line_field", "order_field", "survey")},
                                                       "em": em_info, "channel": channel, "channel_kind": kind, "units": units,
                                                       "data_status": "processed", "field": None, "derived": derived}}
    return _finish_vector_derived(ctx.db, ctx.project, nd, out, CRS.from_wkt(ds.crs_wkt), "inherited", ctx.run_id, meta)


class FdemSigmaParams(BaseModel):
    method: Literal["halfspace", "lin"] = Field("halfspace", description="halfspace: exact homogeneous half-space (HCP, any height); "
                                                                         "lin: McNeill low-induction-number formula (HCP/VCP on the ground)")
    output_name: str | None = None


class FdemSigmaOp(Operation):
    id = "em.fdem_apparent_conductivity"
    title = "FDEM apparent conductivity"
    category = "Geophysics / Electromagnetics"
    description = ("Apparent conductivity (mS/m) per channel from the quadrature response, as a new survey layer: exact homogeneous "
                   "half-space (HCP coils, sensor height honoured) or McNeill's low-induction-number formula. Induction numbers are reported.")
    inputs = [InputSpec("survey", "vector", "Registered FDEM survey (em_response)", ["Point"])]
    Params = FdemSigmaParams
    output_kind = "vector"
    references = [REF_WH, REF_MCNEILL, REF_KEY]
    limitations = [
        "Each sample is interpreted as a homogeneous half-space: layered ground gives an apparent, not a true, conductivity.",
        "Magnetic susceptibility and displacement currents are ignored (μ = μ0, quasi-static).",
        "Half-space solution: HCP only, rising branch of Q(σ); samples above the quadrature maximum are left blank.",
        "LIN: valid for induction numbers B ≪ 1 and coils on the ground; it underestimates σ as B grows.",
        "Instrument calibration, drift and levelling are assumed done by the source.",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = _em_meta(inputs["survey"], "fdem")
        ch = [c for c in g["em"]["fdem_channels"] if c.get("quadrature_field")]
        if not ch:
            raise OperationValidationError("No channel has a quadrature field")
        w = []
        if params.method == "halfspace":
            if not any(c["coil"] == "HCP" for c in ch):
                raise OperationValidationError("The half-space solution is implemented for HCP channels only; use method = lin for VCP")
            if any(c["coil"] == "VCP" for c in ch):
                w.append("VCP channels are skipped by the half-space solution (not substituted by LIN).")
        else:
            ei = g["em"]
            h = ei.get("height_m") or (g.get("survey") or {}).get("sensor_height_m") or 0
            if ei.get("height_field") or h > 0.05 * min(c["separation_m"] for c in ch):
                w.append("LIN assumes coils on the ground; with the stated sensor height it is biased low. Prefer the half-space solution.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd

        from ..services.export import dataset_gdf

        ds = ctx.inputs["survey"]
        g = ds.metadata_["geophysics"]
        ei = g["em"]
        gdf = dataset_gdf(ctx.db, ds)
        out = gdf.drop(columns=["tf_fid"]).copy()
        h, h_src = _heights(gdf, ei, g.get("survey") or {})
        sign = ei.get("quadrature_sign", 1)
        new_ch, summary, first = [], [], None
        chans = [c for c in ei["fdem_channels"] if c.get("quadrature_field") and (params.method == "lin" or c["coil"] == "HCP")]
        for k, c in enumerate(chans):
            ctx.progress(0.05 + 0.9 * k / len(chans), f"{c['coil']} {c['frequency_hz']:g} Hz")
            q = sign * pd.to_numeric(gdf[c["quadrature_field"]], errors="coerce").to_numpy(float) * em.FDEM_UNITS[c["units"]]
            f, s = c["frequency_hz"], c["separation_m"]
            if params.method == "lin":
                sig = em.fdem_lin_sigma(q, f, s)
                sig = np.where(q > 0, sig, np.nan)
            else:
                sig = em.fdem_halfspace_sigma(q, f, s, h_values=h)
            b = em.induction_number(sig, f, s)
            tag = _slug(f"{c['coil']} {f:g}hz {s:g}m")
            fs, fb = f"sa_{tag}", f"b_{tag}"
            out[fs] = np.round(sig * 1000, 5)  # mS/m
            out[fb] = np.round(b, 5)
            first = first or fs
            n_ok = int(np.isfinite(sig).sum())
            n_q_bad = int(np.sum(~(q > 0) & np.isfinite(q)))
            n_high_b = int(np.sum(b > 0.3)) if params.method == "lin" else 0
            summary.append({"channel": c.get("label") or tag, "field": fs, "induction_field": fb, "n_valid": n_ok, "n_blank": int(len(q) - n_ok),
                            "n_nonpositive_q": n_q_bad, "n_lin_b_over_0_3": n_high_b,
                            "median_mS_m": None if not n_ok else round(float(np.nanmedian(sig)) * 1000, 4)})
            new_ch.append({**c, "label": (c.get("label") or tag) + " σa", "quadrature_field": None, "inphase_field": None, "sigma_field": fs})
            if n_q_bad:
                ctx.warnings.append(f"{c.get('label') or tag}: {n_q_bad} sample(s) with quadrature ≤ 0 left blank (check the quadrature sign or noise).")
            if n_high_b:
                ctx.warnings.append(f"{c.get('label') or tag}: {n_high_b} sample(s) with induction number B > 0.3 — LIN is biased low there.")
            blank = len(q) - n_ok - n_q_bad
            if params.method == "halfspace" and blank > 0:
                ctx.warnings.append(f"{c.get('label') or tag}: {blank} sample(s) above the half-space quadrature maximum (or missing height) left blank.")
        em_info = {**ei, "fdem_channels": new_ch, "derived_kind": "fdem_apparent_conductivity"}
        derived = {"method": params.method, "heights": h_src, "quadrature_sign": sign, "channels": summary,
                   "units": "mS/m", "formula": "exact HCP half-space (Ward & Hohmann 1988)" if params.method == "halfspace" else "σa = 4Q/(ωμ0 s²) (McNeill 1980)"}
        name = params.output_name or f"{ds.name} — σa ({'half-space' if params.method == 'halfspace' else 'LIN'})"
        return [_finish(ctx, ds, out, name, g, em_info, first, "apparent_conductivity", "mS/m", derived)]


class TdemRhoParams(BaseModel):
    method: Literal["late_time", "halfspace"] = Field("late_time", description="late_time: asymptotic formula; "
                                                                                 "halfspace: exact central-loop half-space solution on the late-time branch")
    output_name: str | None = None


class TdemRhoOp(Operation):
    id = "em.tdem_apparent_resistivity"
    title = "TDEM apparent resistivity (central loop)"
    category = "Geophysics / Electromagnetics"
    description = ("Apparent resistivity (Ω·m) for every gate of central-loop step-off dBz/dt data, as a new survey layer: late-time "
                   "asymptote or the exact half-space solution on its late-time branch.")
    inputs = [InputSpec("survey", "vector", "Registered TDEM survey (em_response, central loop)", ["Point"])]
    Params = TdemRhoParams
    output_kind = "vector"
    references = [REF_SF, REF_SE, REF_WH]
    limitations = [
        "Apparent resistivity is a transform of the data, not a model: use a 1-D inversion for layered interpretation.",
        "Central-loop, step-off, ground-level geometry; the receiver is assumed at the loop centre.",
        "Late-time ρa is biased high at early times (θa not small); the exact solution has no late-branch root at some early gates (blank).",
        "Negative (sign-reversed) values are blank: they indicate IP, superparamagnetic or 3-D effects, or noise.",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = _em_meta(inputs["survey"], "tdem")
        ei = g["em"]
        if ei.get("configuration") != "central_loop":
            raise OperationValidationError(f"Apparent resistivity is implemented for the central-loop configuration only (registered: {ei.get('configuration')})")
        if params.method == "halfspace":
            try:
                em.loop_radius(ei.get("tx_loop_side_m"), ei.get("tx_loop_area_m2"), ei.get("tx_loop_radius_m"))
            except em.EMError as exc:
                raise OperationValidationError(str(exc) + " (needed by the exact half-space solution)") from exc
        w = []
        if ei.get("tx_loop_side_m") and not ei.get("tx_loop_radius_m") and params.method == "halfspace":
            w.append("Square loop treated as the circular loop of equal area (radius = side/√π).")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd

        from ..services.export import dataset_gdf

        ds = ctx.inputs["survey"]
        g = ds.metadata_["geophysics"]
        ei = g["em"]
        gdf = dataset_gdf(ctx.db, ds)
        out = gdf.drop(columns=["tf_fid"]).copy()
        scale = em.TDEM_UNITS[ei["tdem_units"]]
        a = None
        if params.method == "halfspace":
            a = em.loop_radius(ei.get("tx_loop_side_m"), ei.get("tx_loop_area_m2"), ei.get("tx_loop_radius_m"))
        ramp = ei.get("turn_off_ramp_s") or 0.0
        gates, n_neg, n_blank, affected = [], 0, 0, []
        for k, gt in enumerate(ei["tdem_gates"]):
            ctx.progress(0.05 + 0.9 * k / len(ei["tdem_gates"]), f"gate {k + 1}")
            eta = pd.to_numeric(gdf[gt["field"]], errors="coerce").to_numpy(float) * scale
            neg = eta <= 0
            n_neg += int(np.sum(neg & np.isfinite(eta)))
            t = gt["time_s"]
            rho = em.tdem_late_time_rho(eta, t) if a is None else em.tdem_halfspace_rho(eta, t, a)
            rho = np.where(neg, np.nan, rho)
            n_blank += int(np.sum(~np.isfinite(rho) & np.isfinite(eta) & ~neg))
            fld = f"rhoa_g{k + 1:02d}"
            out[fld] = np.round(rho, 4)
            if ramp and t < 5 * ramp:
                affected.append(fld)
            gates.append({"field": fld, "time_s": t, "source_field": gt["field"]})
        if n_neg:
            ctx.warnings.append(f"{n_neg} gate value(s) ≤ 0 (sign reversals or noise) left blank.")
        if n_blank:
            ctx.warnings.append(f"{n_blank} gate value(s) without a late-time-branch half-space solution (early times) left blank.")
        if affected:
            ctx.warnings.append(f"Gates earlier than 5× the turn-off ramp ({ramp:g} s) are affected by the ramp, which is not modelled: {', '.join(affected)}.")
        em_info = {**ei, "tdem_gates": gates, "tdem_units": None, "derived_kind": "tdem_apparent_resistivity"}
        derived = {"method": params.method, "loop_radius_m": a, "units": "ohm.m", "ramp_affected": affected, "n_nonpositive": n_neg, "n_no_solution": n_blank,
                   "formula": ("ρa = μ0/(4πt)·[2μ0/(5tη)]^(2/3) (late time)" if a is None
                               else "exact central-loop half-space (Ward & Hohmann 1988, eq. 4.98), late-time branch")}
        mid = gates[len(gates) // 2]["field"]
        name = params.output_name or f"{ds.name} — ρa ({'late time' if a is None else 'half-space'})"
        return [_finish(ctx, ds, out, name, g, em_info, mid, "apparent_resistivity", "ohm.m", derived)]


EM_OPS = [FdemSigmaOp, TdemRhoOp]
