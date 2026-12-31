"""Multichannel gamma-ray spectrum processing (IAEA-TECDOC-1363 ch. 5) — numerical checks and the API.

The SYNTHETIC sample spectra come from a simplified response model in scripts/make_sample_data.py; its calibration
file is derived from the same model (as pads and test lines would). Noise-free spectra measure the error of the
processing approximations (linear stripping-ratio change with height, one exponential per window); noisy spectra
measure the counting noise and what NASVD removes.
"""

import importlib.util
import json
import math

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import gammaspec as gs

from .conftest import ROOT, SAMPLES, wait_job
from .test_geophysics_api import import_csv

SYS = json.loads((SAMPLES / "synthetic_gamma_system.json").read_text())


def _gen():
    spec = importlib.util.spec_from_file_location("msd", ROOT / "scripts" / "make_sample_data.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------------ library


def test_window_weights_split_straddling_channels():
    w = gs.window_weights(256, 12.0, 0.0, (1370.0, 1570.0))
    assert w.sum() == pytest.approx(200.0 / 12.0)
    # channel 114 spans 1362–1374 keV: 4 keV inside → 1/3
    assert w[114] == pytest.approx(4 / 12) and w[115] == 1.0 and w[113] == 0.0
    with pytest.raises(gs.SpectrumError):
        gs.window_weights(200, 12.0, 0.0, (2410.0, 2810.0))  # spectrum ends at 2394 keV


def test_stripping_closed_form_equals_matrix_and_inverts_mixing():
    s = gs.Stripping(0.25, 0.40, 0.80, a=0.05, d_alpha=0.00049, d_beta=0.00065, d_gamma=0.00069)
    h = np.array([0.0, 80.0, 150.0])
    true = np.array([[300.0, 40.0, 60.0], [100.0, 10.0, 20.0], [50.0, 30.0, 5.0]])  # K, U, Th at each height
    al, be, ga = s.at(h)
    obs_k = true[:, 0] + ga * true[:, 1] + be * true[:, 2]
    obs_u = true[:, 1] + al * true[:, 2]
    obs_th = true[:, 2] + s.a * true[:, 1]
    k, u, th = gs.strip(obs_k, obs_u, obs_th, s, h)
    np.testing.assert_allclose(np.c_[k, u, th], true, rtol=1e-12)
    # general (matrix) branch with the reverse K ratios: n_obs = M n_true
    s2 = gs.Stripping(0.25, 0.40, 0.80, a=0.05, b=0.01, g=0.02)
    al, be, ga = s2.at(h)
    obs = np.array([[[1, ga[i], be[i]], [s2.g, 1, al[i]], [s2.b, s2.a, 1]] for i in range(3)]) @ true[:, :, None]
    k2, u2, th2 = gs.strip(obs[:, 0, 0], obs[:, 1, 0], obs[:, 2, 0], s2, h)
    np.testing.assert_allclose(np.c_[k2, u2, th2], true, rtol=1e-12)


def test_stp_height_and_attenuation():
    assert gs.stp_height(100.0, 0.0, 101.325) == pytest.approx(100.0)
    assert gs.stp_height(100.0, 30.0, 95.0) == pytest.approx(100 * 273.15 / 303.15 * 95 / 101.325)
    # a rate measured at 70 m and corrected to 100 m: exp(−μ·30)
    assert gs.height_correct(100.0, 70.0, 100.0, 0.007) == pytest.approx(100 * math.exp(-0.21))


def test_nasvd_removes_poisson_noise_of_a_low_rank_set():
    rng = np.random.default_rng(1)
    e = np.arange(128)
    shapes = np.array([np.exp(-0.5 * ((e - c) / 4.0) ** 2) + 0.2 * np.exp(-e / 30) for c in (40, 70, 100)])
    amp = rng.uniform(5, 40, (2000, 3))
    expected = amp @ shapes
    counts = rng.poisson(expected).astype(float)
    r = gs.nasvd(counts, 3)
    err_raw = np.sqrt(np.mean((counts - expected) ** 2))
    err_nasvd = np.sqrt(np.mean((r.spectra - expected) ** 2))
    assert err_nasvd < err_raw / 4
    assert r.explained[:3].sum() > 0.9 and r.explained[3] < 0.01
    # keeping every component returns the input
    np.testing.assert_allclose(gs.nasvd(counts[:50], 50).spectra, counts[:50], atol=1e-8)
    with pytest.raises(gs.SpectrumError):
        gs.nasvd(-counts, 3)


def test_synthetic_noise_free_spectra_give_the_true_concentrations():
    """Processing error alone: expected (noise-free) spectra of the sample through the full chain."""
    m = _gen()
    d = pd.read_csv(SAMPLES / "synthetic_gamma_spectra_utm23s.csv")
    t = pd.read_csv(SAMPLES / "synthetic_gamma_truth.csv")
    air, cos_s, rad = m.gs_backgrounds()
    live = d.LIVE_S.to_numpy()
    cos_cps = d.COSMIC.to_numpy() / live
    hs = gs.stp_height(d.RADALT_M, d.TEMP_C, d.PRES_KPA)
    assert np.abs(hs - t.H_STP_M).max() < 0.01
    rate = np.array([r.K_PCT * m.gs_source("K", h) + r.EU_PPM * m.gs_source("U", h) + r.ETH_PPM * m.gs_source("Th", h) + air + c * cos_s + rad
                     for r, h, c in zip(t.itertuples(), t.H_STP_M, cos_cps)])
    w = gs.windows(rate, SYS["gain_kev"], SYS["offset_kev"])
    net = {k: w[k] - gs.background(cos_cps, SYS["aircraft_cps"][k], SYS["cosmic_per_cps"][k]) - SYS["radon_cps"][k] for k in ("K", "U", "Th")}
    k, u, th = gs.strip(net["K"], net["U"], net["Th"], gs.Stripping(**SYS["stripping"]), hs)
    H = SYS["nominal_height_m"]
    for v, name, col, tol in ((k, "K", "K_PCT", 0.01), (u, "U", "EU_PPM", 0.03), (th, "Th", "ETH_PPM", 0.01)):
        c = gs.height_correct(v, hs, H, SYS["attenuation_per_m"][name]) / SYS["sensitivity"][name]
        assert np.max(np.abs(c / t[col].to_numpy() - 1)) < tol, name


# ------------------------------------------------------------------ operation and API


def _params(nasvd):
    keys = ("aircraft_cps", "cosmic_per_cps", "radon_cps", "stripping", "attenuation_per_m", "sensitivity", "nominal_height_m")
    return {"spectrum_prefix": SYS["spectrum_prefix"], "gain_kev": SYS["gain_kev"], "offset_kev": SYS["offset_kev"],
            "live_time_field": SYS["live_time_field"], "cosmic_field": SYS["cosmic_field"], "cosmic_units": SYS["cosmic_units"],
            "height_field": SYS["height_field"], "temperature_field": SYS["temperature_field"], "pressure_field": SYS["pressure_field"],
            "nasvd_components": nasvd, "calibration": {k: SYS[k] for k in keys}}


def _run(client, project, ds, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "radiometrics.spectral", "inputs": {"spectra": ds["id"]}, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 600)
    assert j["status"] == "succeeded", j
    return j["output_dataset_ids"][0]


def _values(client, oid):
    feats = client.get(f"/api/datasets/{oid}/features", params={"limit": 5000}).json()["features"]
    return pd.DataFrame([f["properties"] for f in feats]).sort_values("FID").reset_index(drop=True)


def test_spectral_operation_on_the_sample(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_gamma_spectra_utm23s.csv")
    t = pd.read_csv(SAMPLES / "synthetic_gamma_truth.csv")
    # validation
    bad = _params(4) | {"spectrum_prefix": "XX"}
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "radiometrics.spectral", "inputs": {"spectra": ds["id"]}, "parameters": bad})
    assert "No spectrum fields" in v.text
    both = _params(4) | {"temperature_c": 20.0}
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "radiometrics.spectral", "inputs": {"spectra": ds["id"]}, "parameters": both})
    assert "either a temperature field or a constant" in v.text

    o4 = _run(client, project, ds, _params(4))
    o0 = _run(client, project, ds, _params(0))
    a, b = _values(client, o4), _values(client, o0)
    assert len(a) == len(t) and "CH000" not in a.columns
    err = {}
    for col in ("K_PCT", "EU_PPM", "ETH_PPM"):
        e4, e0 = a[col].to_numpy() - t[col].to_numpy(), b[col].to_numpy() - t[col].to_numpy()
        err[col] = (np.std(e0), np.std(e4))
        # mean error: counting noise of this realization (NASVD keeps the mean of the noise); 20 other realizations
        # of the same spectra give −0.008 ± 0.007 ppm eU on average, this one +0.08
        assert abs(np.mean(e4)) < {"K_PCT": 0.02, "EU_PPM": 0.12, "ETH_PPM": 0.12}[col]
    # counting noise without NASVD; NASVD reduces eU about 4x, eTh about 3x, K hardly
    assert err["EU_PPM"][1] < err["EU_PPM"][0] / 3 and err["ETH_PPM"][1] < err["ETH_PPM"][0] / 2.5
    assert err["K_PCT"][1] < err["K_PCT"][0] and err["K_PCT"][1] < 0.2
    meta = client.get(f"/api/datasets/{o4}").json()["metadata"]
    g = meta["geophysics"]
    assert g["method"] == "radiometrics" and g["radiometrics"]["k_units"] == "%" and "stripping" in g["radiometrics"]["corrections_applied"]
    assert meta["gamma_spectral"]["nasvd_components"] == 4 and meta["gamma_spectral"]["n_processed"] == len(t)
    # the output is a regular radiometric survey: dose rate and ratios run on it
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "radiometrics.derived", "inputs": {"survey": o4}, "parameters": {}})
    assert wait_job(client, r.json()["id"], 300)["status"] == "succeeded"
    # viewer API
    s = client.get(f"/api/datasets/{o4}/gamma/spectra").json()
    assert len(s["energy_kev"]) == 256 and s["nasvd"]["n_components"] == 4 and len(s["nasvd"]["components"]) == 4
    assert s["windows"]["K"] == [1370.0, 1570.0] and s["n_stored"] == len(t)
    assert sum(s["nasvd"]["explained"][:4]) > 0.9
    raw, clean = np.array(s["raw"]), np.array(s["clean"])
    assert np.std(np.diff(clean[100:200])) < np.std(np.diff(raw[100:200]))  # the cleaned spectrum is smoother
    assert client.get(f"/api/datasets/{o4}/gamma/spectra", params={"sample": 10 ** 6}).status_code == 422
    assert client.get(f"/api/datasets/{ds['id']}/gamma/spectra").status_code == 422
