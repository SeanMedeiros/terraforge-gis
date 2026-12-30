"""FDEM 1-D inversion with magnetic susceptibility (one uniform value per sounding).

Reference data come from SimPEG's 1-D layered FDEM simulation with a fixed μ = μ0 (1 + χ), independent of the
inversion's ChiMap parametrisation. Checks: model derivatives against finite differences, recovery of a uniform
susceptibility and of the conductivities, χ → 0 where there is none, and the *apparent* (smaller) value for a
susceptible layer at depth (documented limitation). The SYNTHETIC helicopter FDEM sample line is inverted through the
API and compared with its true model.
"""

import json

import numpy as np
import pandas as pd
import pytest
from simpeg import maps
from simpeg.electromagnetics import frequency_domain as sfdem

from terraforge.geophysics import em1d
from terraforge.geophysics.em import MU0

from .conftest import SAMPLES
from .conftest import wait_job
from .test_geophysics_api import import_csv

FREQS = [400.0, 1800.0, 8200.0, 40000.0, 140000.0]
CH = [em1d.FdemChannel(f, 8.0, "HCP") for f in FREQS]
H = 30.0


def _data(thick, sigmas, mu_r, seed, h=H):
    sim = sfdem.Simulation1DLayered(survey=em1d._fdem_survey(CH, h), thicknesses=np.asarray(thick, float),
                                    sigmaMap=maps.ExpMap(nP=len(sigmas)), mu=MU0 * np.asarray(mu_r, float))
    d = sim.dpred(np.log(sigmas))
    std = 0.02 * np.abs(d) + 5.0
    return d + np.random.default_rng(seed).normal(0, std), std


def test_susceptibility_derivative_matches_finite_differences():
    layers = em1d.geometric_layers(1.5, 150.0, 12)
    sim = em1d.fdem_simulation(CH, H, layers, invert_chi=True)
    rng = np.random.default_rng(3)
    m = np.r_[np.log(rng.uniform(0.002, 0.05, layers.n)), 0.02]
    v = np.r_[rng.normal(0, 1, layers.n), 0.01]
    eps = 1e-6
    fd = (sim.dpred(m + eps * v) - sim.dpred(m - eps * v)) / (2 * eps)
    jv = sim.Jvec(m, v)
    assert np.linalg.norm(jv - fd) / np.linalg.norm(fd) < 1e-5
    # adjoint: w·(J v) = (Jᵀ w)·v
    w = rng.normal(0, 1, jv.size)
    assert float(w @ jv) == pytest.approx(float(sim.Jtvec(m, w) @ v), rel=1e-8)


def test_uniform_susceptibility_is_recovered_with_the_conductivities():
    layers = em1d.geometric_layers(1.5, 150.0, 25)
    d, std = _data([25.0], [0.01, 0.002], [1.02, 1.02], seed=1)
    r = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers, invert_chi=True), d, std, layers, 0.005, invert_chi=True)
    assert r.chi == pytest.approx(0.02, abs=0.004) and r.chi2 < 1.5
    mid = (layers.tops[:-1] + layers.tops[1:]) / 2
    top = np.exp(np.mean(np.log(r.sigma[:-1][mid < 12])))
    assert 0.6 < top / 0.01 < 1.6
    # the same data with χ held at 0 cannot be fitted: the low-frequency in-phase has the wrong sign
    r0 = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers), d, std, layers, 0.005)
    assert r0.chi2 > 5 * r.chi2 and r0.chi is None


def test_bounded_retry_only_after_a_failure():
    layers = em1d.geometric_layers(1.5, 150.0, 25)
    d, std = _data([25.0], [0.01, 0.002], [1.0, 1.0], seed=5)
    r = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers), d, std, layers, 0.005)
    assert not r.warnings and r.chi2 < 1.5  # converges unbounded: no retry
    # strongly susceptible data inverted with μ = μ0: whatever happens, the result is finite (bounded retry if needed)
    d2, std2 = _data([25.0], [0.01, 0.002], [1.1, 1.1], seed=6)
    r2 = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers), d2, std2, layers, 0.005)
    assert np.all(np.isfinite(r2.sigma)) and np.all((r2.sigma > 0)) and r2.chi2 > 5


def test_no_susceptibility_gives_about_zero():
    layers = em1d.geometric_layers(1.5, 150.0, 25)
    d, std = _data([25.0], [0.01, 0.002], [1.0, 1.0], seed=2)
    r = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers, invert_chi=True), d, std, layers, 0.005, invert_chi=True)
    assert 0.0 <= r.chi < 0.005 and r.chi2 < 1.5


def test_buried_susceptible_layer_gives_a_smaller_apparent_value():
    # χ = 0.05 only between 20 and 50 m: one uniform χ fits the data but is an apparent, smaller value
    layers = em1d.geometric_layers(1.5, 150.0, 25)
    d, std = _data([20.0, 30.0], [0.01, 0.01, 0.002], [1.0, 1.05, 1.0], seed=3)
    r = em1d.invert_sounding(em1d.fdem_simulation(CH, H, layers, invert_chi=True), d, std, layers, 0.005, invert_chi=True)
    assert 0.001 < r.chi < 0.03 and r.chi2 < 2


def test_lci_inverts_one_susceptibility_per_sounding():
    layers = em1d.geometric_layers(1.5, 150.0, 20)
    x = np.arange(6) * 50.0
    truth = np.array([0, 0, 0.03, 0.03, 0, 0])
    sims, D, S = [], [], []
    for k, c in enumerate(truth):
        d, s = _data([25.0], [0.01, 0.002], [1 + c, 1 + c], seed=10 + k)
        sims.append(em1d.fdem_simulation(CH, H, layers, invert_chi=True))
        D.append(d)
        S.append(s)
    r = em1d.invert_line(sims, D, S, layers, x, 0.005, invert_chi=True)
    assert r.chi.shape == (6,) and r.chi2_total < 1.5
    assert np.all(np.abs(r.chi - truth) < 0.006), r.chi


def job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 900)
    assert j["status"] == "succeeded", j
    return j


def _hem_reg():
    s = json.loads((SAMPLES / "synthetic_hem_system.json").read_text())
    return {"method": "electromagnetics", "channel": "Q8200", "channel_kind": "em_response", "units": "ppm", "line_field": "LINE",
            "order_field": "DIST_M", "data_status": "corrected", "survey": {"platform": "airborne"},
            "em": {"system": "fdem", "height_field": s["height_field"], "station_field": "FID",
                   "fdem_channels": [c | {"coil": s["coil"], "units": s["units"]} for c in s["channels"]]}}


def test_hem_sample_line_susceptibility(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_hem_line_utm23s.csv")
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_hem_reg()).status_code == 200
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "em.invert_1d", "inputs": {"survey": ds["id"]},
                                                                         "parameters": {"invert_susceptibility": True, "use_inphase": False}})
    assert "in-phase" in v.text
    # errors: 2 % + 5 ppm, the noise of the sample
    j = job(client, project, "em.invert_1d", {"survey": ds["id"]},
            {"stride": 5, "rel_error": 0.02, "floor": 5.0, "invert_susceptibility": True})
    oid = j["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{oid}").json()["metadata"]["em_model"]
    assert meta["chi2"]["median"] < 1.5 and meta["settings"]["susceptibility"].startswith("inverted")
    assert meta["layers"]["halfspace_top_m"] == 100.0  # airborne default (not 1.5 × the 8 m separation)
    assert meta["susceptibility_SI"]["max"] > 0.02
    m = client.get(f"/api/datasets/{oid}/em/model").json()
    truth = pd.read_csv(SAMPLES / "synthetic_hem_model_truth.csv").set_index("FID")
    chi = np.array(m["susceptibility"], float)
    tru = np.array([truth.loc[int(f)].susceptibility_SI for f in m["station"]])
    ok = np.isfinite(chi)
    assert np.median(np.abs(chi[ok & (tru > 0)] - 0.03)) < 0.006
    assert np.median(chi[ok & (tru == 0)]) < 0.006
    csv = client.get(f"/api/datasets/{oid}/em/model.csv").text
    assert "susceptibility_SI" in csv.splitlines()[1]
    # without susceptibility the in-phase in the susceptible segment is not fitted
    j0 = job(client, project, "em.invert_1d", {"survey": ds["id"]}, {"stride": 5, "rel_error": 0.02, "floor": 5.0})
    m0 = client.get(f"/api/datasets/{j0['output_dataset_ids'][0]}/em/model").json()
    assert m0["susceptibility"] is None
    meta0 = client.get(f"/api/datasets/{j0['output_dataset_ids'][0]}").json()["metadata"]["em_model"]
    assert meta0["n_inverted"] == meta0["n_soundings"] and len(m0["sigma"]) == len(m["sigma"])
    c0 = np.array(m0["chi2"], float)
    assert np.nanmedian(c0[tru > 0]) > 3 * np.nanmedian(np.array(m["chi2"], float)[tru > 0])
