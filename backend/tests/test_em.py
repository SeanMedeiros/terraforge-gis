"""Electromagnetics: half-space responses (two independent evaluations each), LIN and late-time limits, exact
apparent-value inversions, and the FDEM/TDEM workflows on the SYNTHETIC sample surveys."""

import json
import math

import numpy as np
import pandas as pd
import pytest
from scipy import special

from terraforge.geophysics import em

from .conftest import SAMPLES
from .test_geophysics_api import import_csv, job


@pytest.mark.parametrize("sigma,f,r", [(0.001, 6400, 10), (0.01, 9800, 10), (0.1, 9800, 10), (1.0, 1000, 20), (0.05, 50000, 4)])
def test_hcp_closed_form_matches_hankel_filter(sigma, f, r):
    a, b = em.hcp_halfspace(sigma, f, r), em.hcp_halfspace_closed(sigma, f, r)
    assert abs(a - b) <= 1e-8 * abs(b)


def test_hcp_low_induction_limit_and_height():
    f, r = 6400.0, 10.0
    devs = []
    for s in (1e-8, 1e-6, 1e-4, 1e-2):
        lin = 2 * math.pi * f * em.MU0 * s * r * r / 4
        b = em.induction_number(s, f, r)
        for q in (em.hcp_halfspace(s, f, r).imag, em.hcp_halfspace_closed(s, f, r).imag):
            # leading correction of the series g²/4 − 4g³/15 + …: Q/Q_LIN − 1 ≈ −(16/15)·B
            assert q / lin - 1 == pytest.approx(-16 / 15 * b, rel=0.05 + b, abs=3e-5)  # abs: filter accuracy floor
        devs.append(abs(q / lin - 1))
        assert em.fdem_lin_sigma(q, f, r) / s == pytest.approx(q / lin)
    assert devs == sorted(devs)
    # raising the coils reduces the response monotonically
    qs = [em.hcp_halfspace(0.01, f, r, h).imag for h in (0, 5, 10, 30)]
    assert all(b < a for a, b in zip(qs, qs[1:]))


def test_fdem_halfspace_inversion_exact_and_branch():
    f, r = 900.0, 8.0
    for h in (0.0, 30.0):
        sig = np.array([1e-4, 1e-3, 1e-2, 1e-1])
        q = np.array([em.hcp_halfspace(s, f, r, h).imag for s in sig])
        assert np.allclose(em.fdem_halfspace_sigma(q, f, r, h) / sig, 1, atol=1e-7)
    assert np.isnan(em.fdem_halfspace_sigma([0.9], 900, 8)[0])  # above the quadrature maximum
    assert np.isnan(em.fdem_halfspace_sigma([-1e-4], 900, 8)[0])


def test_central_loop_shape_identity():
    for x in (0.3, 1.0, 2.0, 4.0):
        erf_form = 3 * special.erf(x) - 2 / math.sqrt(math.pi) * x * (3 + 2 * x * x) * math.exp(-x * x)
        assert em._central_shape(np.array([x]))[0] == pytest.approx(erf_form, rel=1e-12)
    x = 1e-3  # late time: series 8x⁵/(5√π)
    assert em._central_shape(np.array([x]))[0] == pytest.approx(8 * x ** 5 / (5 * math.sqrt(math.pi)), rel=1e-6)


def test_tdem_exact_halfspace_agrees_with_simpeg_1d():
    """Two independent implementations: the closed form (W&H 4.98) and SimPEG's 1-D layered Hankel solution."""
    from simpeg import maps
    from simpeg.electromagnetics import time_domain as tdem

    a, sigma = 28.209, 0.02
    t = np.logspace(-5, -2.5, 12)
    rx = tdem.receivers.PointMagneticFluxTimeDerivative(np.array([[0.0, 0.0, 0.0]]), t, orientation="z")
    src = tdem.sources.CircularLoop(receiver_list=[rx], location=np.array([0.0, 0.0, 0.0]), radius=a,
                                    waveform=tdem.sources.StepOffWaveform(), current=1.0)
    sim = tdem.Simulation1DLayered(survey=tdem.Survey([src]), thicknesses=np.array([]), sigmaMap=maps.IdentityMap(nP=1))
    simpeg = -sim.dpred(np.array([sigma])) / (math.pi * a * a)
    assert np.allclose(simpeg / em.central_loop_dbdt(sigma, t, a), 1, atol=1e-4)


def test_tdem_apparent_resistivity_late_time_and_exact():
    a, sigma = 28.209, 0.02
    t = np.logspace(-5, -2, 13)
    eta = em.central_loop_dbdt(sigma, t, a)
    late = em.tdem_late_time_rho(eta, t) * sigma
    assert late[-1] == pytest.approx(1, abs=1e-3)  # converges at late time
    assert late[0] > 1.2  # biased high at early time (θa ≈ 0.7 at 10 µs)
    assert np.all(np.diff(late) < 0)
    assert np.allclose(em.tdem_halfspace_rho(eta, t, a) * sigma, 1, rtol=1e-8)
    # above the response maximum there is no late-branch solution
    k = em.central_loop_dbdt(4 * 1e-5 * em._x_peak() ** 2 / (em.MU0 * a * a), 1e-5, a)
    assert np.isnan(em.tdem_halfspace_rho([k * 1.01], 1e-5, a)[0])
    assert em.loop_radius(side_m=50) == pytest.approx(50 / math.sqrt(math.pi))


def _fdem_reg():
    sysinfo = json.loads((SAMPLES / "synthetic_fdem_system.json").read_text())
    return {"method": "electromagnetics", "channel": "Q_10M_PPM", "channel_kind": "em_response", "units": "ppm", "line_field": "LINE",
            "order_field": "FID", "data_status": "corrected", "survey": {"platform": "ground", "line_spacing_m": 200},
            "em": {"system": "fdem", "height_m": 0, "station_field": "STATION",
                   "fdem_channels": [c | {"coil": "HCP", "units": "ppm"} for c in sysinfo["channels"]]}}


def test_fdem_workflow_recovers_synthetic_conductivity(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_fdem_ground_utm23s.csv")
    reg = _fdem_reg()
    bad = json.loads(json.dumps(reg))
    bad["em"]["fdem_channels"][0]["quadrature_field"] = "NOPE"
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=bad).status_code == 422
    bad = json.loads(json.dumps(reg))
    bad["em"]["fdem_channels"][0] |= {"quadrature_field": None, "inphase_field": None}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=bad).status_code == 422
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg | {"channel_kind": "total_field"}).status_code == 422
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg)
    assert r.status_code == 200, r.text
    truth = pd.read_csv(SAMPLES / "synthetic_fdem_truth.csv").set_index("STATION")

    def values(dsid, field):
        feats, off = [], 0
        while True:
            page = client.get(f"/api/datasets/{dsid}/features", params={"limit": 1000, "offset": off}).json()["features"]
            feats += page
            off += 1000
            if len(page) < 1000:
                break
        df = pd.DataFrame([f["properties"] for f in feats]).set_index("STATION")
        return df[field].astype(float) / truth.sigma_true_mS_m

    hj = job(client, project, "em.fdem_apparent_conductivity", {"survey": ds["id"]}, {"method": "halfspace"})
    hs = client.get(f"/api/datasets/{hj['output_dataset_ids'][0]}").json()
    g = hs["metadata"]["geophysics"]
    assert g["channel_kind"] == "apparent_conductivity" and g["units"] == "mS/m" and len(g["derived"]["channels"]) == 3
    for c in g["derived"]["channels"]:
        ratio = values(hs["id"], c["field"])
        assert ratio.median() == pytest.approx(1, abs=0.005), c
        assert ratio.quantile(0.99) < 1.05 and ratio.quantile(0.01) > 0.95
    lj = job(client, project, "em.fdem_apparent_conductivity", {"survey": ds["id"]}, {"method": "lin"})
    assert any("B > 0.3" in w for w in lj["warnings"])
    lin = client.get(f"/api/datasets/{lj['output_dataset_ids'][0]}").json()
    f40 = lin["metadata"]["geophysics"]["derived"]["channels"][2]["field"]
    fz = truth.source == "fault zone"
    lr = values(lin["id"], f40)
    assert lr[fz].median() < 0.75  # LIN biased low where B is large (fault zone)
    assert lr[~fz].median() > lr[fz].median()
    # profiles and soundings, gridding a derived channel in log space
    prof = client.get(f"/api/datasets/{hs['id']}/em/profile", params={"line": "3100"}).json()
    assert prof["system"] == "fdem" and len(prof["channels"]) == 3 and len(prof["distance"]) == len(prof["channels"][0]["values"]) > 10
    assert {c["component"] for c in prof["channels"]} == {"sigma_a"}
    raw = client.get(f"/api/datasets/{ds['id']}/em/profile", params={"line": "3100"}).json()
    snd = client.get(f"/api/datasets/{ds['id']}/em/sounding", params={"fid": raw["ids"][0]}).json()
    assert {c["component"] for c in snd["channels"]} == {"inphase", "quadrature"} and len(snd["channels"]) == 6
    gj = job(client, project, "geophysics.grid", {"survey": hs["id"]}, {"channel": g["channel"], "cell_size": 50, "method": "linear",
                                                                        "exclude_flagged": False, "transform": "log10"})
    grid = client.get(f"/api/datasets/{gj['output_dataset_ids'][0]}").json()
    assert grid["metadata"]["geophysics"]["units"] == "mS/m" and grid["metadata"]["geophysics"]["gridding"]["transform"] == "log10"


def _tdem_reg(config="central_loop"):
    s = json.loads((SAMPLES / "synthetic_tdem_system.json").read_text())
    return {"method": "electromagnetics", "channel": "G10", "channel_kind": "em_response", "units": s["units"], "line_field": "LINE",
            "order_field": "DIST_M", "data_status": "corrected", "survey": {"platform": "ground"},
            "em": {"system": "tdem", "tdem_gates": s["gates"], "tdem_units": s["units"], "configuration": config,
                   "tx_loop_side_m": s["tx_loop_side_m"], "turn_off_ramp_s": 0, "station_field": "STATION"}}


def test_tdem_workflow_apparent_resistivity(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_tdem_soundings_utm23s.csv")
    bad = _tdem_reg()
    bad["em"]["tdem_gates"] = list(reversed(bad["em"]["tdem_gates"]))
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=bad).status_code == 422
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=_tdem_reg("coincident_loop"))
    assert r.status_code == 200 and any("central-loop" in w for w in r.json()["warnings"])
    rj = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "em.tdem_apparent_resistivity", "inputs": {"survey": ds["id"]}, "parameters": {}})
    assert rj.status_code == 422
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_tdem_reg()).status_code == 200
    out = {}
    for m in ("late_time", "halfspace"):
        j = job(client, project, "em.tdem_apparent_resistivity", {"survey": ds["id"]}, {"method": m})
        d = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
        feats = client.get(f"/api/datasets/{d['id']}/features", params={"limit": 100}).json()["features"]
        out[m] = (d, pd.DataFrame([f["properties"] for f in feats]).set_index("STATION"))
    d, hs = out["halfspace"]
    late = out["late_time"][1]
    g = d["metadata"]["geophysics"]
    assert g["channel_kind"] == "apparent_resistivity" and len(g["em"]["tdem_gates"]) == 20
    assert g["derived"]["loop_radius_m"] == pytest.approx(50 / math.sqrt(math.pi))
    truth = pd.read_csv(SAMPLES / "synthetic_tdem_model_truth.csv").set_index("STATION")
    # early times see the 50 ohm.m regolith; the late-time formula overestimates there, the exact one does not
    assert hs["rhoa_g01"].median() == pytest.approx(50, rel=0.2)
    assert late["rhoa_g01"].median() > 1.2 * hs["rhoa_g01"].median()
    # late gates: both transforms agree; the conductive fault-zone bedrock gives the lowest values
    assert np.allclose(hs["rhoa_g20"], late["rhoa_g20"], rtol=0.02)
    fz = truth.bedrock == "fault zone"
    assert hs.loc[fz[fz].index, "rhoa_g20"].max() < hs.loc[fz[~fz].index, "rhoa_g20"].min()
    prof = client.get(f"/api/datasets/{d['id']}/em/profile", params={"line": "A"}).json()
    assert len(prof["ids"]) == 25 and prof["distance"][-1] == pytest.approx(4800, abs=1)
    snd = client.get(f"/api/datasets/{d['id']}/em/sounding", params={"fid": prof["ids"][0]}).json()
    assert snd["system"] == "tdem" and [c["time_s"] for c in snd["channels"]] == sorted(c["time_s"] for c in snd["channels"])
    assert snd["channels"][0]["component"] == "rho_a"
