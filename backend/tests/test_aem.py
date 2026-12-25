"""TDEM system geometry (offset receivers, polygonal loops, dipole transmitter, heights) and arbitrary waveforms.

Reference cases are independent of SimPEG: the closed-form transient field of a vertical magnetic dipole on a
half-space (Ward & Hohmann 1988, transient vertical dipole on a homogeneous half-space, dBz/dt = μ0 dHz/dt; a step-off of an upward dipole gives
dBz/dt > 0 at early times off the source and < 0 at late times) and
an adaptive quadrature of the analytic central-loop step-off response convolved with a piecewise-linear current.
The 1-D inversion of the SYNTHETIC airborne sample line is compared with its true model.
"""

import json
import math

import numpy as np
import pandas as pd
import pytest
from scipy.integrate import quad
from scipy.special import erf

from terraforge.geophysics import em, em1d
from terraforge.geophysics.em import MU0, EMError

from .conftest import SAMPLES
from .test_geophysics_api import import_csv, wait_job

HALF = em1d.Layers(np.array([]))


def vmd_dbzdt(sigma: float, r: float, t: np.ndarray) -> np.ndarray:
    """dBz/dt (T/s) at offset r on a half-space, unit vertical dipole on the surface, step-off at t = 0."""
    x = np.sqrt(MU0 * sigma / (4 * t)) * r
    return (9 * erf(x) - (2 * x / math.sqrt(math.pi)) * (9 + 6 * x ** 2 + 4 * x ** 4) * np.exp(-x ** 2)) / (2 * math.pi * sigma * r ** 5)


def test_dipole_offset_matches_closed_form():
    t = np.logspace(-5, -2, 13)
    for sigma, r in ((0.01, 100.0), (0.1, 30.0)):
        sim = em1d.tdem_simulation(t, em1d.TdemGeometry("dipole", rx_offset=(r, 0.0, 0.0)), HALF)
        d = sim.dpred(np.log([sigma]))
        ref = vmd_dbzdt(sigma, r, t)
        assert np.allclose(d, ref, rtol=1e-3, atol=0), (sigma, r, d / ref)
        assert d[0] > 0 > d[-1]


def test_wire_loop_equals_dipole_far_away_and_circle_at_centre():
    t = np.logspace(-5, -2, 9)
    s = 2.0
    far = em1d.tdem_simulation(t, em1d.TdemGeometry("polygon", vertices=em1d.square_vertices(s), rx_offset=(120.0, 0.0, 0.0)), HALF)
    dip = em1d.tdem_simulation(t, em1d.TdemGeometry("dipole", rx_offset=(120.0, 0.0, 0.0)), HALF)
    m = np.log([0.02])
    assert np.allclose(far.dpred(m) / s ** 2, dip.dpred(m), rtol=1e-3)
    # a 72-gon of equal area at the centre ≈ the circular loop (centre field of an inscribed polygon: 0.1 %)
    a = 25.0
    poly = em1d.tdem_simulation(t, em1d.TdemGeometry("polygon", vertices=em1d.regular_polygon(a)), HALF)
    circ = em1d.tdem_simulation(t, a, HALF)
    assert np.allclose(poly.dpred(m), circ.dpred(m), rtol=2e-3)
    assert em1d.polygon_area(em1d.regular_polygon(a)) == pytest.approx(math.pi * a * a, rel=1e-12)
    # the analytic central-loop solution, via the sign/area convention used for real data
    eta = em.central_loop_dbdt(0.02, t, a)
    assert np.allclose(circ.dpred(m), em1d.tdem_data_sign(eta, em1d.TdemGeometry("circle", radius=a)), rtol=1e-3)


def test_square_loop_offset_receiver_symmetry_and_sign_change():
    """Receiver outside a square loop: the early-time dBz/dt has the opposite sign to the one inside, and the
    response does not depend on which side the receiver is (in-line ±x, cross-line ±y)."""
    t = np.logspace(-6, -3, 12)
    v = em1d.square_vertices(20.0)
    m = np.log([0.05])
    d = {o: em1d.tdem_simulation(t, em1d.TdemGeometry("polygon", vertices=v, rx_offset=o), HALF).dpred(m)
         for o in ((0.0, 0.0, 0.0), (15.0, 0.0, 0.0), (-15.0, 0.0, 0.0), (0.0, 15.0, 0.0))}
    assert np.allclose(d[(15.0, 0.0, 0.0)], d[(-15.0, 0.0, 0.0)], rtol=1e-6)
    assert np.allclose(d[(15.0, 0.0, 0.0)], d[(0.0, 15.0, 0.0)], rtol=1e-6)
    assert d[(0.0, 0.0, 0.0)][0] < 0 < d[(15.0, 0.0, 0.0)][0]


def test_height_reduces_response_and_receiver_below_ground_is_refused():
    t = np.logspace(-5, -3, 6)
    geo = em1d.TdemGeometry("polygon", vertices=em1d.square_vertices(20.0), rx_offset=(-12.0, 0.0, 2.0))
    m = np.log([0.05])
    lo = em1d.tdem_simulation(t, geo, HALF, h=20.0).dpred(m)
    hi = em1d.tdem_simulation(t, geo, HALF, h=60.0).dpred(m)
    assert np.all(np.abs(hi) < np.abs(lo))
    with pytest.raises(EMError, match="below the ground"):
        em1d.tdem_simulation(t, em1d.TdemGeometry("dipole", rx_offset=(-50.0, 0.0, -30.0)), HALF, h=20.0)
    with pytest.raises(EMError, match="x component"):
        em1d.tdem_simulation(t, em1d.TdemGeometry("polygon", vertices=em1d.square_vertices(20.0), component="x"), HALF)


def _convolve_central(sigma, a, t, wt, wi):
    def step(tau, tt):
        return em.central_loop_dbdt(sigma, np.array([tt - tau]), a)[0]

    out = []
    for tt in t:
        v = 0.0
        for k in range(len(wt) - 1):
            slope = (wi[k + 1] - wi[k]) / (wt[k + 1] - wt[k])
            if slope:
                v -= slope * quad(step, wt[k], wt[k + 1], args=(tt,), limit=200, epsrel=1e-10)[0]
        out.append(v)
    return np.array(out)


def test_piecewise_waveform_matches_independent_convolution():
    sigma, a = 0.02, 20.0
    t = np.logspace(-5, -2.5, 8)
    wt, wi = np.array([-2e-3, -1.5e-3, -1e-4, 0.0]), np.array([0.0, 1.0, 1.0, 0.0])  # trapezoid, 100 µs turn-off
    sim = em1d.tdem_simulation(t, a, HALF, waveform=(wt, wi))
    d = sim.dpred(np.log([sigma]))
    ref = _convolve_central(sigma, a, t, wt, wi)  # |dBz/dt|/m convolved
    assert np.allclose(d, -ref * math.pi * a * a, rtol=1e-3)
    # the 100 µs turn-off lowers the early gates; the 0.5 ms on-time lowers the late ones (the field never settles)
    step = em1d.tdem_simulation(t, a, HALF).dpred(np.log([sigma]))
    assert abs(d[0]) < 0.6 * abs(step[0]) and abs(d[-1]) < 0.8 * abs(step[-1])
    # the linear ramp-off of earlier versions is the same as the two-point waveform
    ramp = em1d.tdem_simulation(t, a, HALF, ramp_s=1e-4).dpred(np.log([sigma]))
    pl = em1d.tdem_simulation(t, a, HALF, waveform=(np.array([-1e-4, 0.0]), np.array([1.0, 0.0]))).dpred(np.log([sigma]))
    assert np.allclose(ramp, pl, rtol=1e-6)


def test_waveform_validation():
    _, c, notes = em1d.check_waveform([-1e-3, -5e-4, 0.0], [0.0, 8.0, 0.0])
    assert c.max() == 1.0 and notes and "peak" in notes[0]
    for bad, msg in ((([-1e-3, 0.0, -5e-4], [0, 1, 0]), "increase"), (([-1e-3, -1e-4], [1, 0]), "t = 0"),
                     (([-1e-3, 0.0], [1, 0.5]), "zero current"), (([0.0], [0.0]), "two")):
        with pytest.raises(EMError, match=msg):
            em1d.check_waveform(*bad)


def job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 900)
    assert j["status"] == "succeeded", j
    return j


def _aem_reg(**over):
    s = json.loads((SAMPLES / "synthetic_aem_system.json").read_text())
    em_ = {"system": "tdem", "tdem_gates": s["gates"], "tdem_units": s["units"], "configuration": s["configuration"], "tx_model": s["tx_model"],
           "tx_loop_vertices_m": s["tx_loop_vertices_m"], "rx_offset_m": s["rx_offset_m"], "rx_component": s["rx_component"],
           "tdem_sign": s["tdem_sign"], "height_field": s["height_field"], "waveform": s["waveform"], "station_field": "FID"}
    em_.update(over)
    return {"method": "electromagnetics", "channel": "Z08", "channel_kind": "em_response", "units": s["units"], "line_field": "LINE",
            "order_field": "DIST_M", "data_status": "corrected", "survey": {"platform": "airborne"}, "em": em_}


def test_aem_registration_validation(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_aem_line_utm23s.csv")
    url = f"/api/datasets/{ds['id']}/geophysics"
    bad_wave = _aem_reg(waveform=[{"time_s": -1e-3, "current": 1}, {"time_s": -1e-5, "current": 0}])
    r = client.put(url, json=bad_wave)
    assert r.status_code == 422 and "t = 0" in r.text
    r = client.put(url, json=_aem_reg(tx_loop_vertices_m=[[0, 0], [1, 1]]))
    assert r.status_code == 422 and "3 vertices" in r.text
    r = client.put(url, json=_aem_reg(rx_component="x"))
    assert r.status_code == 422 and "dipole" in r.text
    r = client.put(url, json=_aem_reg(rx_dz_field="NOPE"))
    assert r.status_code == 422
    r = client.put(url, json=_aem_reg(height_field=None, rx_offset_m=None))
    assert r.status_code == 200
    w = " ".join(r.json().get("warnings", []))
    assert "Receiver offset not given" in w and "transmitter height" in w
    # the 1-D inversion refuses an airborne system without height
    rj = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "em.invert_1d", "inputs": {"survey": ds["id"]}, "parameters": {}})
    assert "height" in rj.text


def test_aem_sample_line_1d(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_aem_line_utm23s.csv")
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_aem_reg()).status_code == 200
    # errors: 5 % + the noise floor of the sample data (0.001 pV/(A·m⁴))
    j = job(client, project, "em.invert_1d", {"survey": ds["id"]}, {"stride": 5, "floor": 0.001})
    oid = j["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{oid}").json()["metadata"]["em_model"]
    st = meta["settings"]
    assert meta["n_inverted"] == 10 and meta["chi2"]["median"] < 1.0 and meta["chi2"]["n_over_2"] == 0, meta["chi2"]
    assert meta["errors"]["floor"] == pytest.approx(0.001) and meta["errors"]["floor_units"] == "pV/(A·m⁴)"
    assert st["configuration"] == "airborne" and st["transmitter"].startswith("8-vertex loop, 357") and st["heights"] == "field TX_ALT"
    assert st["waveform"].startswith("piecewise linear, 5 points") and st["rx_offset_m"] == [-15.0, 0.0, 2.0]
    top_r, bot_r = _ratios(client, oid)
    print("cover", np.median(top_r), "bedrock", np.median(bot_r))
    assert 0.8 < np.median(top_r) < 1.25 and 0.5 < np.median(bot_r) < 1.6
    # ignoring the geometry (central loop on the ground, step-off) also fits these data — 1-D equivalence — but with
    # the wrong model: the 30-45 m of air and the offset are absorbed into a resistive top and a shifted conductor
    reg = _aem_reg(configuration="central_loop", tx_loop_area_m2=357.0, waveform=None, height_field=None)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg).status_code == 200
    j2 = job(client, project, "em.invert_1d", {"survey": ds["id"]}, {"stride": 10, "floor": 0.001})
    top2, bot2 = _ratios(client, j2["output_dataset_ids"][0])
    print("ignoring the geometry: cover", np.median(top2), "bedrock", np.median(bot2))
    assert not (0.8 < np.median(top2) < 1.25 and 0.5 < np.median(bot2) < 1.6)


def _ratios(client, oid):
    m = client.get(f"/api/datasets/{oid}/em/model").json()
    tops = np.array(m["tops"])
    mid = (tops[:-1] + tops[1:]) / 2
    truth = pd.read_csv(SAMPLES / "synthetic_aem_model_truth.csv").set_index("FID")
    top_r, bot_r = [], []
    for fid, sg in zip(m["station"], m["sigma"]):
        s = np.array(sg, float)
        t = truth.loc[int(fid)]
        top_r.append(np.exp(np.mean(np.log(s[:-1][mid < 0.5 * t.cover_thickness_m]))) / t.cover_sigma_S_m)
        bot_r.append(np.exp(np.mean(np.log(s[:-1][(mid > 2.5 * t.cover_thickness_m) & (mid < 200)]))) / t.bedrock_sigma_S_m)
    return top_r, bot_r
