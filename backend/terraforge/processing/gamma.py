"""Multichannel gamma-ray spectrum processing: spectra → K %, eU ppm, eTh ppm (IAEA-TECDOC-1363, ch. 5)."""

from __future__ import annotations

import re
import uuid

import numpy as np
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS

from ..geophysics import gammaspec as gs
from ..models import Dataset
from .base import ExecContext, InputSpec, Operation, OperationValidationError

REF_IAEA = "IAEA (2003). Guidelines for radioelement mapping using gamma ray spectrometry data. IAEA-TECDOC-1363, Vienna."
REF_TRS323 = "IAEA (1991). Airborne gamma ray spectrometer surveying. Technical Reports Series No. 323, Vienna."
REF_HOVGAARD = ("Hovgaard, J. & Grasty, R.L. (1997). Reducing statistical noise in airborne gamma-ray data through spectral component "
                "analysis. Proceedings of Exploration 97, 753–764.")
REF_MINTY = "Minty, B. & McFadden, P. (1998). Improved NASVD smoothing of airborne gamma-ray spectra. Exploration Geophysics 29, 516–523."
WINDOWS = ("K", "U", "Th", "TC")
STORE_SPECTRA = 2000  # raw and cleaned spectra kept for the viewer (evenly spaced)


class PerWindow(BaseModel):
    K: float = Field(..., description="Potassium window (1370–1570 keV)")
    U: float = Field(..., description="Uranium window (1660–1860 keV)")
    Th: float = Field(..., description="Thorium window (2410–2810 keV)")
    TC: float = Field(0.0, description="Total count window (400–2810 keV)")


class Radioelements(BaseModel):
    K: float = Field(..., gt=0, description="Potassium, cps per % K")
    U: float = Field(..., gt=0, description="Uranium, cps per ppm eU")
    Th: float = Field(..., gt=0, description="Thorium, cps per ppm eTh")


class Attenuation(BaseModel):
    K: float = Field(..., gt=0, lt=0.05, description="Potassium window, 1/m")
    U: float = Field(..., gt=0, lt=0.05, description="Uranium window, 1/m")
    Th: float = Field(..., gt=0, lt=0.05, description="Thorium window, 1/m")
    TC: float | None = Field(None, gt=0, lt=0.05, description="Total count window, 1/m (optional: TC is then not height-corrected)")


class StrippingIn(BaseModel):
    alpha: float = Field(..., ge=0, lt=2, description="α: Th counts in the U window per Th-window count, on the ground")
    beta: float = Field(..., ge=0, lt=2, description="β: Th counts in the K window per Th-window count, on the ground")
    gamma: float = Field(..., ge=0, lt=3, description="γ: U counts in the K window per U-window count, on the ground")
    a: float = Field(0.0, ge=0, lt=1, description="a: U counts in the Th window per U-window count (reverse ratio)")
    b: float = Field(0.0, ge=0, lt=1, description="b: K counts in the Th window per K-window count (usually 0)")
    g: float = Field(0.0, ge=0, lt=1, description="g: K counts in the U window per K-window count (usually 0)")
    d_alpha: float = Field(gs.ALTITUDE_INCREMENTS["alpha"], ge=0, lt=0.01, description="Increase of α per metre of STP height (IAEA Table 5.1: 0.00049)")
    d_beta: float = Field(gs.ALTITUDE_INCREMENTS["beta"], ge=0, lt=0.01, description="Increase of β per metre (IAEA: 0.00065)")
    d_gamma: float = Field(gs.ALTITUDE_INCREMENTS["gamma"], ge=0, lt=0.01, description="Increase of γ per metre (IAEA: 0.00069)")


class Calibration(BaseModel):
    aircraft_cps: PerWindow = Field(..., description="Aircraft background per window (cps)")
    cosmic_per_cps: PerWindow = Field(..., description="Cosmic background per window, per cps of the cosmic channel")
    radon_cps: PerWindow = Field(..., description="Radon background per window (cps), as estimated for the survey")
    stripping: StrippingIn = Field(..., description="Compton stripping ratios")
    attenuation_per_m: Attenuation = Field(..., description="Window attenuation coefficients in air at STP")
    sensitivity: Radioelements = Field(..., description="Window sensitivities at the nominal height (stripped, background-free cps per unit concentration)")
    nominal_height_m: float = Field(..., gt=0, le=1000, description="Nominal survey height the sensitivities refer to (m)")


class SpectralParams(BaseModel):
    spectrum_prefix: str = Field("CH", min_length=1, max_length=32,
                                 description="Spectrum fields are this prefix followed by the channel number (e.g. CH000 … CH255)")
    gain_kev: float = Field(..., gt=0, le=100, description="Energy calibration: keV per channel")
    offset_kev: float = Field(0.0, ge=-500, le=500, description="Energy calibration: energy of channel 0 (keV, channel centre)")
    live_time_field: str | None = Field(None, description="Field with the live time of each spectrum (s)")
    live_time_s: float | None = Field(None, gt=0, le=3600, description="Constant live time (s), when there is no live-time field")
    cosmic_field: str = Field(..., description="Cosmic channel field (above 3 MeV)")
    cosmic_units: str = Field("counts", pattern="^(counts|cps)$", description="Units of the cosmic field: counts (divided by the live time) or cps")
    height_field: str = Field(..., description="Height above ground (radar altimeter, m)")
    temperature_field: str | None = Field(None, description="Air temperature field (°C)")
    temperature_c: float | None = Field(None, gt=-80, lt=70, description="Constant air temperature (°C), when there is no field")
    pressure_field: str | None = Field(None, description="Air pressure field (kPa)")
    pressure_kpa: float | None = Field(None, gt=30, lt=120, description="Constant air pressure (kPa), when there is no field")
    nasvd_components: int = Field(8, ge=0, le=64, description="NASVD: spectral components kept (0 = no noise reduction; IAEA: typically 8)")
    calibration: Calibration = Field(..., description="Spectrometer calibration (system file)")
    output_name: str | None = None

    @model_validator(mode="after")
    def _one_of(self):
        for f, c, lbl in (("live_time_field", "live_time_s", "live time"), ("temperature_field", "temperature_c", "temperature"),
                          ("pressure_field", "pressure_kpa", "pressure")):
            if (getattr(self, f) is None) == (getattr(self, c) is None):
                raise ValueError(f"Give either a {lbl} field or a constant {lbl}, not both or neither")
        return self


def spectrum_fields(names: list[str], prefix: str) -> list[str]:
    """Fields named prefix + digits, ordered by channel number; the channels must be 0..n−1 without gaps."""
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    found = sorted(((int(m.group(1)), n) for n in names if (m := pat.match(n))), key=lambda t: t[0])
    if not found:
        raise OperationValidationError(f"No spectrum fields named '{prefix}<channel>'")
    nums = [c for c, _ in found]
    if nums != list(range(len(nums))):
        raise OperationValidationError(f"Spectrum channels must run from 0 without gaps (found {nums[0]}–{nums[-1]}, {len(nums)} fields)")
    if len(nums) < 64:
        raise OperationValidationError(f"Only {len(nums)} spectrum channels: at least 64 are needed")
    return [n for _, n in found]


class SpectralOp(Operation):
    id = "radiometrics.spectral"
    title = "Gamma-ray spectra → K, eU, eTh (NASVD, background, stripping, height, sensitivities)"
    category = "Geophysics / Radiometrics"
    description = ("Reduces multichannel gamma-ray spectra to ground concentrations following IAEA-TECDOC-1363 ch. 5: live time, optional "
                   "NASVD noise reduction, standard windows, aircraft + cosmic and radon backgrounds, Compton stripping at the STP height, "
                   "attenuation to the nominal height and conversion with the window sensitivities. Output: a radiometric survey in %/ppm.")
    version = "1.0"
    inputs = [InputSpec("spectra", "vector", "Point layer with one spectrum per point (fields prefix + channel number)", ["Point"])]
    Params = SpectralParams
    output_kind = "vector"
    references = [REF_IAEA, REF_TRS323,
                  "Hovgaard, J. (1997). A new processing technique for airborne gamma-ray spectrometer data (noise adjusted singular value "
                  "decomposition). ANS Sixth Topical Meeting on Emergency Preparedness and Response, 123–127.",
                  REF_HOVGAARD, REF_MINTY]
    limitations = [
        "All calibration constants come from the system file: nothing is estimated from the survey (no radon estimation from upward "
        "detectors or spectral ratios: radon is a constant per window).",
        "Energy calibration is linear and fixed for the survey (no spectrum-by-spectrum drift correction); dead time must already be in the live time.",
        "Height correction: one exponential per window (eq. 5.12), adequate for about 50–250 m over subdued topography; no topographic "
        "or footprint (deconvolution) correction.",
        "NASVD on the whole dataset at once (no clustering by spectral shape, no MNF); it can suppress real but rare spectral shapes. "
        "Too few components remove signal, too many keep noise: inspect the singular values.",
        "No levelling or micro-levelling of the concentrations.",
    ]

    def validate(self, inputs, params) -> list[str]:
        ds = inputs["spectra"]
        names = [f["name"] for f in (ds.metadata_ or {}).get("fields", [])]
        chans = spectrum_fields(names, params.spectrum_prefix)
        for f in (params.live_time_field, params.cosmic_field, params.height_field, params.temperature_field, params.pressure_field):
            if f and f not in names:
                raise OperationValidationError(f"Field '{f}' not found")
        top = params.offset_kev + params.gain_kev * (len(chans) - 0.5)
        if top < gs.STANDARD_WINDOWS["Th"][1]:
            raise OperationValidationError(f"The spectrum ends at {top:.0f} keV: the Th window needs 2810 keV")
        if params.nasvd_components > len(chans):
            raise OperationValidationError("More NASVD components than channels")
        if ds.crs_wkt and not CRS.from_wkt(ds.crs_wkt).is_projected:
            raise OperationValidationError("The layer must be in a projected CRS (metres)")
        w = []
        if params.nasvd_components == 0:
            w.append("NASVD off: the concentrations keep the full counting noise.")
        if not params.calibration.attenuation_per_m.TC:
            w.append("No TC attenuation coefficient: total count is background-corrected but not height-corrected.")
        return w

    def execute(self, ctx: ExecContext, params) -> list[Dataset]:
        import pandas as pd

        from ..services.export import dataset_gdf
        from ..services.importers import _dataset_dir, _finish_vector_derived

        ds = ctx.inputs["spectra"]
        cal = params.calibration
        gdf = dataset_gdf(ctx.db, ds)
        chans = spectrum_fields([c for c in gdf.columns], params.spectrum_prefix)
        num = lambda c: pd.to_numeric(gdf[c], errors="coerce").to_numpy(float)  # noqa: E731
        counts = np.column_stack([num(c) for c in chans])
        n = len(gdf)
        live = num(params.live_time_field) if params.live_time_field else np.full(n, params.live_time_s)
        cos = num(params.cosmic_field)
        h = num(params.height_field)
        temp = num(params.temperature_field) if params.temperature_field else np.full(n, params.temperature_c)
        pres = num(params.pressure_field) if params.pressure_field else np.full(n, params.pressure_kpa)
        ok = np.all(np.isfinite(counts), axis=1) & (counts >= 0).all(axis=1) & np.isfinite(live) & (live > 0) & np.isfinite(cos) \
            & np.isfinite(h) & np.isfinite(temp) & np.isfinite(pres) & (counts.sum(axis=1) > 0)
        nbad = int((~ok).sum())
        if ok.sum() < 3:
            raise OperationValidationError("Fewer than 3 complete spectra (counts, live time, cosmic, height, temperature, pressure)")
        if nbad:
            ctx.warnings.append(f"{nbad} spectra skipped (missing or invalid counts, live time, cosmic, height, temperature or pressure).")
        ctx.progress(0.1, "Spectra read")

        c_ok = counts[ok]
        res = None
        if params.nasvd_components:
            k = min(params.nasvd_components, *c_ok.shape)
            res = gs.nasvd(c_ok, k)
            clean = res.spectra
            ctx.progress(0.5, "NASVD done")
        else:
            clean = c_ok
        rate = clean / live[ok, None]
        cos_cps = cos[ok] / live[ok] if params.cosmic_units == "counts" else cos[ok]
        hs = gs.stp_height(h[ok], temp[ok], pres[ok])
        win = gs.windows(rate, params.gain_kev, params.offset_kev)
        net = {w: win[w] - gs.background(cos_cps, getattr(cal.aircraft_cps, w), getattr(cal.cosmic_per_cps, w)) - getattr(cal.radon_cps, w)
               for w in WINDOWS}
        st = gs.Stripping(**cal.stripping.model_dump())
        kc, uc, thc = gs.strip(net["K"], net["U"], net["Th"], st, hs)
        H = cal.nominal_height_m
        conc = {"K": gs.height_correct(kc, hs, H, cal.attenuation_per_m.K) / cal.sensitivity.K,
                "U": gs.height_correct(uc, hs, H, cal.attenuation_per_m.U) / cal.sensitivity.U,
                "Th": gs.height_correct(thc, hs, H, cal.attenuation_per_m.Th) / cal.sensitivity.Th}
        tc = gs.height_correct(net["TC"], hs, H, cal.attenuation_per_m.TC) if cal.attenuation_per_m.TC else net["TC"]
        far = np.abs(hs - H) > 150
        if far.any():
            ctx.warnings.append(f"{int(far.sum())} spectra more than 150 m (STP) from the nominal height: the exponential height correction is uncertain there.")

        out = gdf.drop(columns=["tf_fid", *chans]).copy()
        put = lambda name, v, d: out.__setitem__(name, np.where(ok, np.round(_fill(v, ok), d), np.nan))  # noqa: E731
        put("H_STP_M", hs, 2)
        for w, nm in (("K", "K_WIN_CPS"), ("U", "U_WIN_CPS"), ("Th", "TH_WIN_CPS"), ("TC", "TC_WIN_CPS")):
            put(nm, win[w], 3)
        put("TC_CORR_CPS", tc, 3)
        put("K_PCT", conc["K"], 4)
        put("EU_PPM", conc["U"], 4)
        put("ETH_PPM", conc["Th"], 4)
        nneg = {k: int(np.sum(v < 0)) for k, v in conc.items()}
        if any(nneg.values()):
            ctx.warnings.append("Negative concentrations (counting statistics): " + ", ".join(f"{k} {v}" for k, v in nneg.items() if v) + "; kept.")
        ctx.progress(0.8, "Concentrations computed")

        chain = ["live time", f"NASVD ({res.n_components} components)" if res else "no NASVD", "standard IAEA windows",
                 "aircraft + cosmic background (eq. 5.4)", "radon (constant per window)", "stripping at STP height (eq. 5.11, Table 5.1)",
                 f"attenuation to {H:g} m (eq. 5.12)", "sensitivities (eq. 5.14)"]
        lf = next((c for c in out.columns if c.upper() == "LINE"), None)
        of = next((c for c in out.columns if c.upper() in ("FID", "FIDUCIAL", "TIME")), None)
        summary = {"n_spectra": n, "n_processed": int(ok.sum()), "n_channels": len(chans), "gain_kev": params.gain_kev, "offset_kev": params.offset_kev,
                   "windows_kev": gs.STANDARD_WINDOWS, "nasvd_components": res.n_components if res else 0, "chain": chain,
                   "calibration": cal.model_dump(), "negative": nneg,
                   "medians": {k: float(np.nanmedian(v)) for k, v in conc.items()}}
        if res is not None:
            summary["nasvd_explained_first"] = [float(x) for x in res.explained[:16]]
        nd = Dataset(id=uuid.uuid4(), project_id=ctx.project.id, kind="vector", data_status="processed",
                     name=params.output_name or f"{ds.name} — K, eU, eTh", source_format="derived")
        meta = {"derived_from": str(ds.id), "gamma_spectral": summary,
                "geophysics": {"method": "radiometrics", "channel": "K_PCT", "channel_kind": "concentration", "units": "%", "data_status": "processed",
                               "line_field": lf, "order_field": of, "field": None, "survey": {"platform": "airborne"},
                               "radiometrics": {"k_field": "K_PCT", "u_field": "EU_PPM", "th_field": "ETH_PPM", "tc_field": "TC_CORR_CPS",
                                                "k_units": "%", "u_units": "ppm", "th_units": "ppm", "tc_units": "cps",
                                                "corrections_applied": "TerraForge radiometrics.spectral: " + "; ".join(chain)}}}
        nd = _finish_vector_derived(ctx.db, ctx.project, nd, out, CRS.from_wkt(ds.crs_wkt), "inherited", ctx.run_id, meta)
        # viewer sidecar: mean spectra, NASVD singular values/components, a subset of raw and cleaned spectra (cps)
        idx = np.unique(np.linspace(0, int(ok.sum()) - 1, min(STORE_SPECTRA, int(ok.sum()))).round().astype(int))
        fids = np.asarray(gdf["tf_fid"])[ok][idx] if "tf_fid" in gdf.columns else idx
        raw_rate = c_ok / live[ok, None]
        np.savez_compressed(
            _dataset_dir(nd.id) / "gamma_spectra.npz",
            energy=gs.channel_energies(len(chans), params.gain_kev, params.offset_kev),
            mean_raw=raw_rate.mean(axis=0), mean_clean=rate.mean(axis=0),
            singular_values=res.singular_values if res else np.zeros(0), explained=res.explained if res else np.zeros(0),
            components=res.components if res else np.zeros((0, len(chans))), n_components=np.array(res.n_components if res else 0),
            sample_index=idx, sample_fid=fids, raw=raw_rate[idx].astype("float32"), clean=rate[idx].astype("float32"),
            windows=np.array([gs.STANDARD_WINDOWS[w] for w in WINDOWS]), window_names=np.array(WINDOWS),
        )
        return [nd]


def _fill(v, ok):
    full = np.full(ok.shape, np.nan)
    full[ok] = v
    return full


GAMMA_OPS = (SpectralOp,)
