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
    method: Literal["halfspace", "lin"] = Field("halfspace", description="halfspace: exact homogeneous half-space (HCP or VCP, any height); "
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
        "Half-space solution: rising branch of Q(σ); samples above the quadrature maximum are left blank.",
        "LIN: valid for induction numbers B ≪ 1 and coils on the ground; it underestimates σ as B grows.",
        "Instrument calibration, drift and levelling are assumed done by the source.",
    ]

    def validate(self, inputs, params) -> list[str]:
        g = _em_meta(inputs["survey"], "fdem")
        ch = [c for c in g["em"]["fdem_channels"] if c.get("quadrature_field")]
        if not ch:
            raise OperationValidationError("No channel has a quadrature field")
        w = []
        if params.method != "halfspace":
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
        chans = [c for c in ei["fdem_channels"] if c.get("quadrature_field")]
        for k, c in enumerate(chans):
            ctx.progress(0.05 + 0.9 * k / len(chans), f"{c['coil']} {c['frequency_hz']:g} Hz")
            q = sign * pd.to_numeric(gdf[c["quadrature_field"]], errors="coerce").to_numpy(float) * em.FDEM_UNITS[c["units"]]
            f, s = c["frequency_hz"], c["separation_m"]
            if params.method == "lin":
                sig = em.fdem_lin_sigma(q, f, s)
                sig = np.where(q > 0, sig, np.nan)
            else:
                sig = em.fdem_halfspace_sigma(q, f, s, h_values=h, coil=c["coil"])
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
                   "units": "mS/m", "formula": "exact HCP/VCP half-space (Ward & Hohmann 1988)" if params.method == "halfspace" else "σa = 4Q/(ωμ0 s²) (McNeill 1980)"}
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


REF_CPC = "Constable, S.C., Parker, R.L., Constable, C.G. (1987). Occam's inversion: a practical algorithm for generating smooth models from electromagnetic sounding data. Geophysics 52(3), 289-300."
REF_SIMPEG = ("Heagy, L.J., Cockett, R., Kang, S., Rosenkjaer, G.K., Oldenburg, D.W. (2017). A framework for simulation and inversion in "
              "electromagnetics. Computers & Geosciences 107, 1-19.")


def _tdem_geometry(ei: dict):
    """Transmitter/receiver geometry of a registered offset-loop or airborne TDEM system (receiver offset: constant)."""
    from ..geophysics import em1d

    comp = ei.get("rx_component") or "z"
    off = tuple(float(v) for v in (ei.get("rx_offset_m") or (0.0, 0.0, 0.0)))
    if ei.get("tx_model") == "dipole":
        return em1d.TdemGeometry("dipole", rx_offset=off, component=comp), "vertical magnetic dipole (data per unit moment)"
    if comp != "z":
        raise OperationValidationError("The x component is modelled only with the dipole transmitter model")
    if ei.get("tx_loop_vertices_m"):
        v = np.asarray(ei["tx_loop_vertices_m"], float)
        return em1d.TdemGeometry("polygon", vertices=v, rx_offset=off), f"{len(v)}-vertex loop, {em1d.polygon_area(v):.1f} m²"
    if ei.get("tx_loop_side_m"):
        side = float(ei["tx_loop_side_m"])
        return em1d.TdemGeometry("polygon", vertices=em1d.square_vertices(side), rx_offset=off), f"square loop {side:g} m"
    if ei.get("tx_loop_radius_m") or ei.get("tx_loop_area_m2"):
        a = em.loop_radius(None, ei.get("tx_loop_area_m2"), ei.get("tx_loop_radius_m"))
        return em1d.TdemGeometry("circle", radius=a, rx_offset=off), f"circular loop r = {a:.2f} m (72-gon of equal area off-centre)"
    raise OperationValidationError("The loop geometry is not registered (polygon, side, radius or area), and the transmitter is not a dipole")


class Em1DParams(BaseModel):
    n_layers: int = Field(20, ge=3, le=60, description="Layers including the basal half-space")
    first_thickness: float | None = Field(None, gt=0, description="Thickness of the top layer (m); default FDEM 0.1 × the smallest coil separation, TDEM 2 m")
    depth: float | None = Field(None, gt=0, description="Depth to the top of the basal half-space (m); default FDEM 1.5 × the largest separation on the ground, 100 m in the air; TDEM 300 m")
    rel_error: float = Field(0.05, gt=0, le=1, description="Relative data error")
    floor: float | None = Field(None, gt=0, description="Absolute error floor (FDEM ppm; TDEM in the data units); default FDEM 20 ppm, TDEM 1 % of the median of the last gate")
    susceptibility: float = Field(0.0, ge=0, le=1, description="FDEM: uniform magnetic susceptibility (SI) held fixed (ignored when it is inverted)")
    invert_susceptibility: bool = Field(False, description="FDEM: invert one uniform magnetic susceptibility per sounding with the conductivities (needs the in-phase)")
    use_inphase: bool = Field(True, description="FDEM: invert the in-phase as well as the quadrature")
    stride: int = Field(1, ge=1, description="Invert every n-th sounding")
    max_iter: int = Field(40, ge=1, le=100, description="Maximum Gauss-Newton iterations per sounding (LCI: per segment)")
    mode: Literal["independent", "lci"] = Field("independent", description="Invert soundings one by one, or each line together with lateral constraints (LCI)")
    lateral: float = Field(1.0, gt=0, le=1000, description="LCI: weight of the lateral smoothness (1: a ln σ change between neighbouring soundings costs as much as between neighbouring layers)")
    gap_factor: float = Field(3.0, ge=1.5, le=100, description="LCI: a gap longer than this × the median spacing splits a line into separately constrained segments")
    output_name: str | None = None


MAX_SOUNDINGS = 3000
MAX_LCI_SEGMENT = 300


class Em1DInvertOp(Operation):
    id = "em.invert_1d"
    title = "EM 1-D inversion (layered earth)"
    category = "Geophysics / Electromagnetics"
    description = ("Smooth layered-earth model under every FDEM station or TDEM sounding (SimPEG Simulation1DLayered): conductivity of "
                   "a fixed stack of layers thickening with depth. FDEM: HCP and VCP coils at the stated height, in-phase and "
                   "quadrature, susceptibility fixed or inverted (one uniform value per sounding). TDEM: central loop, offset loop or airborne system (polygonal loop "
                   "or dipole transmitter at a height, receiver at any offset, z or x component), step-off, ramp-off or any "
                   "piecewise-linear waveform.")
    version = "1.3"
    inputs = [InputSpec("survey", "vector", "Registered FDEM or TDEM survey (em_response)", ["Point"])]
    Params = Em1DParams
    output_kind = "em_model"
    references = [REF_CPC, REF_SIMPEG, REF_WH, REF_KEY]
    limitations = [
        "1-D: every sounding is interpreted as horizontal layers under it; lateral changes and 3-D bodies produce artefacts.",
        "Smooth models: sharp interfaces are spread over several layers; depths of interfaces are approximate.",
        "Independent mode: no lateral constraints; LCI: lateral smoothness of ln σ only (not of susceptibility).",
        ("FDEM susceptibility is either fixed or inverted as ONE uniform value per sounding (all layers): a susceptible layer "
         "at depth gives an apparent, smaller value, and its depth is not resolved. TDEM ignores susceptibility and induced polarisation."),
        ("TDEM: the receiver offset is constant or per sample (in-line, vertical), the transmitter level; loop pitch/roll, "
         "receiver tilt, the system's low-pass filters, gate-window integration and the repetition of the waveform "
         "(previous half-cycles) are not modelled; coincident loops are not supported."),
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["survey"]
        g = (ds.metadata_ or {}).get("geophysics") or {}
        system = (g.get("em") or {}).get("system")
        if system not in ("fdem", "tdem"):
            raise OperationValidationError("Input must be a registered FDEM or TDEM survey")
        g = _em_meta(ds, system)
        ei = g["em"]
        w = []
        if system == "fdem":
            ch = [c for c in ei["fdem_channels"] if c.get("quadrature_field")]
            if not ch:
                raise OperationValidationError("No channel has a quadrature field")
            if len(ch) * (2 if params.use_inphase else 1) < 3:
                raise OperationValidationError("Fewer than 3 data per station: a layered model is not constrained")
            if params.invert_susceptibility:
                if not params.use_inphase or not all(c.get("inphase_field") for c in ch):
                    raise OperationValidationError("Inverting susceptibility needs the in-phase of every channel (use_inphase)")
                if params.susceptibility:
                    w.append("The fixed susceptibility is ignored: susceptibility is inverted.")
        else:
            conf = ei.get("configuration")
            if conf not in ("central_loop", "offset_loop", "airborne"):
                raise OperationValidationError(f"TDEM 1-D inversion is implemented for central-loop, offset-loop and airborne systems (registered: {conf})")
            if conf == "central_loop":
                try:
                    em.loop_radius(ei.get("tx_loop_side_m"), ei.get("tx_loop_area_m2"), ei.get("tx_loop_radius_m"))
                except em.EMError as exc:
                    raise OperationValidationError(str(exc)) from exc
            else:
                _tdem_geometry(ei)
                sv = (g.get("survey") or {}).get("sensor_height_m")
                if conf == "airborne" and not (ei.get("height_field") or ei.get("height_m") is not None or sv is not None):
                    raise OperationValidationError("Airborne TDEM needs the transmitter height (height field or constant height)")
            if params.susceptibility or params.invert_susceptibility:
                w.append("Susceptibility is ignored for TDEM.")
        n = (ds.feature_count or 0) // params.stride
        if n > MAX_SOUNDINGS:
            raise OperationValidationError(f"{n:,} soundings; at most {MAX_SOUNDINGS:,} — raise the stride")
        if n > 500:
            w.append(f"{n:,} soundings at about 1 s each: this takes a while.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd

        from ..geophysics import em1d
        from ..services.export import dataset_gdf
        from ..services.importers import _dataset_dir

        ds = ctx.inputs["survey"]
        g = ds.metadata_["geophysics"]
        ei = g["em"]
        system = ei["system"]
        gdf = dataset_gdf(ctx.db, ds)
        lf, of = g.get("line_field"), g.get("order_field")
        gdf["_line"] = gdf[lf].astype(str) if lf and lf in gdf else "1"
        if of and of in gdf:
            gdf = gdf.sort_values(["_line", of], kind="stable")
        gdf = gdf.iloc[:: params.stride].reset_index(drop=True)
        xs, ys = gdf.geometry.x.to_numpy(float), gdf.geometry.y.to_numpy(float)
        dist = np.zeros(len(gdf))
        for _, idx in gdf.groupby("_line").indices.items():
            d = np.r_[0.0, np.cumsum(np.hypot(np.diff(xs[idx]), np.diff(ys[idx])))]
            dist[idx] = d
        warns: list[str] = []
        if system == "fdem":
            chans = [c for c in ei["fdem_channels"] if c.get("quadrature_field")]
            first = params.first_thickness or 0.1 * min(c["separation_m"] for c in chans)
            sign = ei.get("quadrature_sign", 1)
            h, h_src = _heights(gdf, ei, g.get("survey") or {})
            # on the ground the coil separation sets the depth of investigation; in the air (a bird or sensor tens of
            # metres up, lower frequencies) a fixed 100 m is a conservative default
            airborne = bool(np.nanmedian(h) > 1.0) if np.isfinite(h).any() else False
            depth = params.depth or (100.0 if airborne else 1.5 * max(c["separation_m"] for c in chans))
            use_i = params.use_inphase and all(c.get("inphase_field") for c in chans)
            inv_chi = bool(params.invert_susceptibility and use_i)
            if params.use_inphase and not use_i:
                warns.append("Some channels have no in-phase field: only the quadrature is inverted.")
            channels = [em1d.FdemChannel(c["frequency_hz"], c["separation_m"], c["coil"]) for c in chans]
            cols = []
            for c in chans:
                sc = em.FDEM_UNITS[c["units"]] * 1e6  # → ppm
                ip = pd.to_numeric(gdf[c["inphase_field"]], errors="coerce").to_numpy(float) * sc if use_i else np.full(len(gdf), np.nan)
                q = sign * pd.to_numeric(gdf[c["quadrature_field"]], errors="coerce").to_numpy(float) * sc
                cols += [ip, q]
            D = np.column_stack(cols)
            floor = params.floor if params.floor is not None else 20.0
            units = "ppm"
            setting = {"channels": [{"frequency_hz": c.frequency_hz, "separation_m": c.separation_m, "coil": c.coil} for c in channels],
                       "heights": h_src, "inphase_used": use_i,
                       "susceptibility": "inverted (one uniform value per sounding, bounded 0–1 SI)" if inv_chi else params.susceptibility}
        else:
            conf = ei.get("configuration")
            general = conf in ("offset_loop", "airborne")
            if general:
                geo, tx_desc = _tdem_geometry(ei)
                h, h_src = _heights(gdf, ei, g.get("survey") or {})
                n_ = len(gdf)
                dxs = pd.to_numeric(gdf[ei["rx_dx_field"]], errors="coerce").to_numpy(float) if ei.get("rx_dx_field") else np.full(n_, geo.rx_offset[0])
                dzs = pd.to_numeric(gdf[ei["rx_dz_field"]], errors="coerce").to_numpy(float) if ei.get("rx_dz_field") else np.full(n_, geo.rx_offset[2])
            else:
                a = em.loop_radius(ei.get("tx_loop_side_m"), ei.get("tx_loop_area_m2"), ei.get("tx_loop_radius_m"))
                geo, tx_desc = em1d.TdemGeometry("circle", radius=a), f"central loop r = {a:.2f} m"
                if ei.get("tx_loop_side_m") and not ei.get("tx_loop_radius_m"):
                    warns.append("Square loop modelled as the circular loop of equal area.")
            gates = ei["tdem_gates"]
            times = np.array([gt["time_s"] for gt in gates], float)
            scale = em.TDEM_UNITS[ei["tdem_units"]]
            eta = np.column_stack([pd.to_numeric(gdf[gt["field"]], errors="coerce").to_numpy(float) * scale for gt in gates])
            sign = int(ei.get("tdem_sign") or 1)
            D = em1d.tdem_data_sign(eta, geo, sign)
            first = params.first_thickness or 2.0
            depth = params.depth or 300.0
            ramp = float(ei.get("turn_off_ramp_s") or 0.0)
            wave = None
            if ei.get("waveform"):
                wt, wc, wnotes = em1d.check_waveform([w["time_s"] for w in ei["waveform"]], [w["current"] for w in ei["waveform"]])
                wave, ramp = (wt, wc), 0.0
                warns.extend(wnotes)
            last = eta[:, -1]
            floor_eta = params.floor * scale if params.floor is not None else 0.01 * float(np.nanmedian(np.abs(last)))
            floor = floor_eta * geo.area
            units = "V/(A·m⁴) × Tx area (dB/dt per unit current)" if geo.tx != "dipole" else "V/(A·m⁴) (dB/dt per unit moment)"
            if wave is not None:
                wdesc = f"piecewise linear, {len(wave[0])} points from {wave[0][0] * 1e3:g} ms"
            else:
                wdesc = f"ramp-off {ramp:g} s" if ramp else "step-off"
            setting = {"configuration": conf, "transmitter": tx_desc, "component": geo.component, "data_sign": sign, "waveform": wdesc,
                       "gate_times_s": times.tolist(), "floor_data_units": floor_eta / scale}
            if not general:
                setting["loop_radius_m"] = geo.radius
            else:
                setting |= {"rx_offset_m": list(geo.rx_offset), "rx_offset_fields": [ei.get("rx_dx_field"), ei.get("rx_dz_field")], "heights": h_src}
        if system != "fdem":
            inv_chi = False
        layers = em1d.geometric_layers(first, depth, params.n_layers)
        n = len(gdf)
        chis = np.full(n, np.nan)
        n_bounded = 0
        sig = np.full((n, layers.n), np.nan)
        chi2 = np.full(n, np.nan)
        iters = np.zeros(n, int)
        pred = np.full(D.shape, np.nan)
        failed = 0
        prep: dict[int, tuple] = {}
        segment = np.full(n, -1, int)
        lci = params.mode == "lci"
        for i in range(n):
            if i % 5 == 0:
                ctx.progress(0.02 + (0.3 if lci else 0.95) * i / n, f"sounding {i + 1}/{n}")
            d = D[i]
            std = params.rel_error * np.abs(d) + floor
            if np.isfinite(d).sum() < 3:
                failed += 1
                continue
            try:
                if system == "fdem":
                    if not np.isfinite(h[i]) or h[i] < 0:
                        failed += 1
                        continue
                    sim = em1d.fdem_simulation(channels, float(h[i]), layers, 0.0 if inv_chi else params.susceptibility, invert_chi=inv_chi)
                    qs = d[1::2] * 1e-6
                    s0 = np.nanmedian(np.where(qs > 0, em.fdem_lin_sigma(qs, np.array([c.frequency_hz for c in channels]),
                                                                          np.array([c.separation_m for c in channels])), np.nan))
                    if h[i] > 0:  # the LIN estimate assumes coils on the ground: at height use the best half-space instead
                        s0 = em1d.halfspace_start(sim if not inv_chi else em1d.fdem_simulation(channels, float(h[i]), layers), d, std, layers.n)
                elif general:
                    if not (np.isfinite(h[i]) and h[i] >= 0 and np.isfinite(dxs[i]) and np.isfinite(dzs[i])):
                        failed += 1
                        continue
                    gi = em1d.TdemGeometry(geo.tx, geo.radius, geo.vertices, (float(dxs[i]), geo.rx_offset[1], float(dzs[i])), geo.component)
                    sim = em1d.tdem_simulation(times, gi, layers, h=float(h[i]), ramp_s=ramp, waveform=wave)
                    s0 = em1d.halfspace_start(sim, d, std, layers.n)
                else:
                    sim = em1d.tdem_simulation(times, geo, layers, ramp_s=ramp, waveform=wave)
                    e = -d / geo.area
                    s0 = 1 / np.nanmedian(np.where(e > 0, em.tdem_late_time_rho(e, times), np.nan))
                if not np.isfinite(s0) or s0 <= 0:
                    s0 = 0.01
                s0 = float(np.clip(s0, 1e-5, 10))
                if lci:
                    prep[i] = (sim, d, std, s0)
                    continue
                r = em1d.invert_sounding(sim, d, std, layers, s0, max_iter=params.max_iter, invert_chi=inv_chi)
            except Exception as exc:  # noqa: BLE001 — one sounding must not stop the others
                failed += 1
                if failed <= 3:
                    warns.append(f"Sounding {i + 1}: {exc}")
                continue
            sig[i], chi2[i], iters[i], pred[i] = r.sigma, r.chi2, r.iterations, r.predicted
            if r.chi is not None:
                chis[i] = r.chi
            if any("bounded" in w for w in r.warnings):
                n_bounded += 1
        if n_bounded:
            warns.append(f"{n_bounded} sounding(s): the unbounded inversion failed and was repeated with σ bounded to 1e-5–10 S/m.")
        lci_info: dict = {}
        if lci:
            segs = []
            for idx in gdf.groupby("_line").indices.values():
                idx = np.array([j for j in idx if j in prep], int)
                if idx.size == 0:
                    continue
                for seg in em1d.line_segments(dist[idx], params.gap_factor):
                    seg = idx[seg]
                    segs += [seg[k:k + MAX_LCI_SEGMENT] for k in range(0, seg.size, MAX_LCI_SEGMENT)]
                    if seg.size > MAX_LCI_SEGMENT:
                        warns.append(f"A segment of {seg.size} soundings was split into pieces of at most {MAX_LCI_SEGMENT} (no constraint across the cuts).")
            alphas, seg_chi = [], []
            done = 0
            for k, seg in enumerate(segs):
                ctx.progress(0.35 + 0.6 * done / max(1, len(prep)), f"segment {k + 1}/{len(segs)} ({seg.size} soundings)")
                done += seg.size
                try:
                    if seg.size == 1:
                        i = int(seg[0])
                        r = em1d.invert_sounding(*prep[i][:3], layers, prep[i][3], max_iter=params.max_iter, invert_chi=inv_chi)
                        sig[i], chi2[i], iters[i], pred[i] = r.sigma, r.chi2, r.iterations, r.predicted
                        if r.chi is not None:
                            chis[i] = r.chi
                        segment[i] = k
                        continue
                    s0 = float(np.exp(np.median(np.log([prep[int(i)][3] for i in seg]))))
                    rl = em1d.invert_line([prep[int(i)][0] for i in seg], [prep[int(i)][1] for i in seg], [prep[int(i)][2] for i in seg],
                                          layers, dist[seg], s0, lateral=params.lateral, max_iter=params.max_iter, invert_chi=inv_chi)
                except Exception as exc:  # noqa: BLE001 — one segment must not stop the others
                    failed += seg.size
                    warns.append(f"Segment {k + 1} ({seg.size} soundings): {exc}")
                    continue
                for j, i in enumerate(seg):
                    sig[i], chi2[i], iters[i], pred[i], segment[i] = rl.sigma[j], rl.chi2[j], rl.iterations, rl.predicted[j], k
                    if rl.chi is not None:
                        chis[i] = rl.chi[j]
                alphas.append(rl.lateral_alpha)
                seg_chi.append(rl.chi2_total)
                warns.extend(f"Segment {k + 1}: {w}" for w in rl.warnings)
            lci_info = {"lateral": params.lateral, "gap_factor": params.gap_factor, "segments": len(segs),
                        "segment_sizes": [int(sg.size) for sg in segs], "alpha_x": [round(a, 4) for a in alphas],
                        "segment_chi2": [round(c, 3) for c in seg_chi]}
        if failed:
            warns.append(f"{failed} sounding(s) not inverted (too few data, no height or a solver failure).")
        bad = int(np.sum(chi2 > 2))
        if bad:
            cause = ("the lateral constraint smooths a sharp lateral change, or lateral effects, noise or wrong errors — compare with independent soundings"
                     if lci else "lateral effects, noise or wrong errors")
            warns.append(f"{bad} sounding(s) end with χ² > 2: the 1-D model does not fit them ({cause}).")
        ctx.warnings.extend(warns)
        stations = np.asarray(gdf[ei["station_field"]].astype(str).to_numpy(), dtype=str) if ei.get("station_field") and ei["station_field"] in gdf else np.arange(1, n + 1).astype(str)
        out_id = uuid.uuid4()
        dd = _dataset_dir(out_id)
        np.savez_compressed(dd / "em_model.npz", x=xs, y=ys, distance=dist, line=np.asarray(gdf["_line"].to_numpy(), dtype=str), station=stations,
                            tops=layers.tops, sigma=sig, chi2=chi2, iterations=iters, dobs=D, dpred=pred, segment=segment,
                            **({"chi": chis} if inv_chi else {}))
        fin = sig[np.isfinite(sig)]
        x0, y0, x1, y1 = float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())
        nd = Dataset(id=out_id, project_id=ctx.project.id, kind="em_model", data_status="interpreted", name=params.output_name or f"{ds.name} — 1-D models",
                     source_format="derived", crs_wkt=ds.crs_wkt, crs_epsg=ds.crs_epsg, crs_name=ds.crs_name, crs_origin="inherited",
                     bounds_native=[x0, y0, x1, y1], bounds_wgs84=ds.bounds_wgs84, produced_by_run_id=ctx.run_id, storage_path=None)
        ok = np.isfinite(chi2)
        nd.metadata_ = {"derived_from": str(ds.id), "operation": self.id, "em_model": {
            "system": system, "survey_id": str(ds.id), "survey_name": ds.name, "n_soundings": n, "n_inverted": int(ok.sum()), "stride": params.stride,
            "layers": {"n": layers.n, "first_thickness_m": first, "halfspace_top_m": depth, "tops_m": layers.tops.round(3).tolist()},
            "errors": {"relative": params.rel_error, "floor": floor if system == "fdem" else setting["floor_data_units"], "floor_units": "ppm" if system == "fdem" else ei["tdem_units"]},
            "data_units": units, "settings": setting | {"engine": "SimPEG Simulation1DLayered", "regularisation": "smooth (WeightedLeastSquares, α_s = 1e-3, α_z = 1)", "max_iter": params.max_iter,
                                                   "inversion": ("laterally constrained along each line (SimPEG MetaSimulation, α_x on the distance × layer mesh)" if lci else "independent soundings")}
                         | ({"lci": lci_info} if lci else {}),
            "chi2": {"median": float(np.median(chi2[ok])) if ok.any() else None, "n_over_2": bad},
            **({"susceptibility_SI": {"median": float(np.nanmedian(chis)), "max": float(np.nanmax(chis))}} if inv_chi and np.isfinite(chis).any() else {}),
            "sigma_range_S_m": [float(np.percentile(fin, 2)), float(np.percentile(fin, 98))] if fin.size else None,
            "lines": sorted(set(gdf["_line"].astype(str))), "warnings": warns}}
        ctx.db.add(nd)
        ctx.db.flush()
        return [nd]


EM_OPS = [FdemSigmaOp, TdemRhoOp, Em1DInvertOp]
