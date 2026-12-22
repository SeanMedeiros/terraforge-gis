"""Uniform conditioning: exact lognormal cases, the two identities of the method (conditional unbiasedness and the
global grade–tonnage curve), a Monte-Carlo check of the bi-Gaussian conditional, and the job on the synthetic drillholes."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.special import ndtr

from terraforge.geology import support as S
from terraforge.geology import uc as UC

from .conftest import wait_job
from .test_bhedit import bh  # noqa: F401  (fixture)


def _lognormal(m=1.5, sg=0.9, n=60) -> S.Anamorphosis:
    """Exact Hermite expansion of a lognormal: φ(y) = m exp(σy − σ²/2) = Σ m σⁿ/√n! ηₙ(y)."""
    co = np.array([m * sg**k / math.sqrt(math.factorial(k)) for k in range(n)])
    var = m * m * (math.exp(sg * sg) - 1)
    return S.Anamorphosis(co, m, var, float((co[1:] ** 2).sum() / var), 0.0, 100.0)


def test_lognormal_closed_form():
    """Permanence of lognormality: Z_v | Y*_V = y* is lognormal with log-mean ln m − r²σ²/2 + rσρy* and log-sd
    rσ√(1−ρ²); T and Q then have closed forms."""
    m, sg, r, s = 1.5, 0.9, 0.8, 0.6
    an = _lognormal(m, sg)
    cut = [0.5, 1.0, 2.0, 4.0]
    ests = np.array([0.7, 1.2, 2.5, 5.0])
    res = UC.uniform_conditioning(an, r, s, ests, cut)
    rho = s / r
    assert res.rho == pytest.approx(0.75)
    for i, e in enumerate(ests):
        ys = (math.log(e / m) + s * s * sg * sg / 2) / (s * sg)
        assert res.y_star[i] == pytest.approx(ys, abs=1e-6)
        mu = math.log(m) - r * r * sg * sg / 2 + r * sg * rho * ys
        tau = r * sg * math.sqrt(1 - rho * rho)
        for j, c in enumerate(cut):
            T = ndtr((mu - math.log(c)) / tau)
            Q = math.exp(mu + tau * tau / 2) * ndtr((mu + tau * tau - math.log(c)) / tau)
            assert res.tonnage[i, j] == pytest.approx(T, abs=1e-6)
            assert res.metal[i, j] == pytest.approx(Q, rel=1e-4, abs=1e-8)


def test_identities_on_an_empirical_anamorphosis():
    rng = np.random.default_rng(7)
    z = np.exp(rng.normal(0, 0.8, 3000)) * (rng.random(3000) < 0.9)  # skewed with a mass of zeros
    an = S.anamorphosis(z, None, 100)
    r = S.support_coefficient(an, 0.55 * an.variance)
    s = S.support_coefficient(an, 0.35 * an.variance)
    cut = [0.0, 0.3, 1.0, 2.0]
    # 1) below every grade, the expected metal is the panel estimate itself: E[Z_v | Z*_V] = Z*_V
    ys = np.linspace(-2.5, 2.5, 11)
    ests = np.interp(ys, S.Y_GRID, UC.block_table(an, s))
    res = UC.uniform_conditioning(an, r, s, ests, [-1.0])
    assert np.allclose(res.metal[:, 0], ests, rtol=1e-4, atol=1e-5) and np.allclose(res.tonnage[:, 0], 1.0)
    # 2) averaging over Y*_V ~ N(0,1) gives the global DGM grade–tonnage curve of the SMUs
    yy = np.linspace(-6, 6, 2401)
    wy = np.exp(-yy**2 / 2) / math.sqrt(2 * math.pi) * (yy[1] - yy[0])
    rg = UC.uniform_conditioning(an, r, s, np.interp(yy, S.Y_GRID, UC.block_table(an, s)), cut)
    glob = S.tonnage_curve(UC.block_table(an, r), cut)
    for j in range(len(cut)):
        assert (rg.tonnage[:, j] * wy).sum() == pytest.approx(glob[j]["tonnage"], abs=2e-3)
        assert (rg.metal[:, j] * wy).sum() == pytest.approx(glob[j]["metal"], rel=2e-3, abs=1e-4)
    # monotonic in the cut-off, grades above the cut-off
    assert np.all(np.diff(rg.tonnage, axis=1) <= 1e-12) and np.all(np.diff(rg.metal, axis=1) <= 1e-7 * rg.metal.max())
    g = rg.grade[:, 1:]
    assert np.all((g >= np.array(cut[1:]) - 1e-6) | np.isnan(g))


def test_exact_block_transform_when_r_is_close_to_one():
    """Regression (v0.50.0, found verifying the installed app): with r ≈ 1 the truncated Hermite sum diverges in the
    tails (−1.5e6 at y = −10 for skewed data) and the monotone envelope spread that to every panel (tonnage 1 and
    grades of 2e5 for data below 1). The exact transform of the step anamorphosis stays within the data range."""
    rng = np.random.default_rng(1)
    z = np.round(np.exp(rng.normal(-3, 1.2, 400)), 3)
    an = S.anamorphosis(z, None, 100)
    assert np.abs(S.block_phi(an, 0.96)).max() > 1e4  # the Hermite sum misbehaves here …
    for r in (1.0, 0.96, 0.6):
        f = UC.block_table(an, r)
        assert f.min() >= z.min() - 1e-12 and f.max() <= z.max() + 1e-12 and np.all(np.diff(f) >= -1e-12)
        g = S.Y_GRID
        assert float(np.trapezoid(f * np.exp(-g**2 / 2) / math.sqrt(2 * math.pi), g)) == pytest.approx(an.mean, rel=1e-4)
    r, s = 0.96, 0.78
    ests = np.quantile(z, [0.2, 0.5, 0.8])
    cut = [0.05, 0.1, 0.3]
    res = UC.uniform_conditioning(an, r, s, ests, cut)  # … UC does not
    assert np.all(res.tonnage < 1) and np.all(res.tonnage[:, -1] < res.tonnage[:, 0])
    g = res.grade[np.isfinite(res.grade)]
    assert g.max() <= z.max() + 1e-9
    assert np.allclose(UC.uniform_conditioning(an, r, s, ests, [-1.0]).metal[:, 0], ests, rtol=1e-3)


def test_monte_carlo_conditional():
    """Simulate (Y_v, Y*_V) with correlation ρ = s/r and compare with the computed T and Q for one panel."""
    an = _lognormal(1.0, 1.1)
    r, s = 0.85, 0.5
    ys = 0.7
    est = float(np.interp(ys, S.Y_GRID, S.block_phi(an, s)))
    res = UC.uniform_conditioning(an, r, s, np.array([est]), [0.8, 2.0])
    rng = np.random.default_rng(3)
    rho = s / r
    yv = rho * ys + math.sqrt(1 - rho * rho) * rng.standard_normal(400_000)
    zv = np.interp(yv, S.Y_GRID, S.block_phi(an, r))
    for j, c in enumerate([0.8, 2.0]):
        sel = zv >= c
        assert res.tonnage[0, j] == pytest.approx(sel.mean(), abs=3e-3)
        assert res.metal[0, j] == pytest.approx((zv * sel).mean(), rel=1e-2)


def test_refuses_inconsistent_supports():
    an = _lognormal()
    with pytest.raises(S.SupportError, match="s ≤ r"):
        UC.uniform_conditioning(an, 0.5, 0.7, np.array([1.0]), [1.0])
    res = UC.uniform_conditioning(an, 0.8, 0.6, np.array([1e-9, 1e9]), [1.0])
    assert res.clipped_low == 1 and res.clipped_high == 1


def _job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code == 202, r.text
    return wait_job(client, r.json()["id"])


def test_uc_job(client, project, bh):  # noqa: F811
    ds = bh["id"]
    job = _job(client, project, "borehole.composite", {"boreholes": ds},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    model = {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}],
             "azimuth": 0, "dip": 0, "rake": 0}
    v = client.post(f"/api/projects/{project['id']}/variograms", json={
        "name": "Au all", "dataset_id": ds, "source": {"table": "comp_4m", "field": "Au_ppm"}, "model": model,
        "experimental": {}, "fit": None}).json()
    job = _job(client, project, "blockmodel.krige", {"boreholes": ds}, {
        "name": "Au panels", "variogram_id": v["id"], "block_size": [100, 100, 20], "padding": 0,
        "search": {"min_samples": 3, "max_samples": 24, "max_per_hole": 6}, "discretisation": [3, 3, 2],
        "cross_validation": False})
    assert job["status"] == "succeeded", job
    pid = job["output_dataset_ids"][0]
    panels = client.get(f"/api/datasets/{pid}").json()
    params = {"name": "Au UC", "smu_size": [10, 10, 5], "cutoffs": [0.01, 0.03, 0.05], "decluster": False}

    url = f"/api/projects/{project['id']}/jobs/validate"
    bad = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": pid},
                                 "parameters": {**params, "smu_size": [200, 10, 5]}}).json()
    assert not bad["valid"] and "larger" in bad["errors"][0]
    bad = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": pid},
                                 "parameters": {**params, "cutoffs": [0.05, 0.01]}}).json()
    assert not bad["valid"]
    ok = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": pid}, "parameters": params}).json()
    assert ok["valid"], ok

    job = _job(client, project, "blockmodel.uc", {"panels": pid}, params)
    assert job["status"] == "succeeded", job
    out = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    meta = out["metadata"]["block_model"]
    u = meta["uc"]
    assert 0 < u["s"] <= u["r"] <= 1 and u["rho"] == pytest.approx(u["s"] / u["r"])
    assert u["smu_per_panel"] == pytest.approx(100 * 100 * 20 / (10 * 10 * 5))
    assert u["panel_model"]["id"] == pid and meta["variogram"]["id"] == v["id"]
    n = meta["stats"]["blocks_estimated"]
    assert n == panels["metadata"]["block_model"]["stats"]["blocks_estimated"]

    def field(name):
        return np.frombuffer(client.get(f"/api/datasets/{out['id']}/blockmodel/field.bin", params={"field": name}).content, dtype="<f4")

    est = field("estimate")
    pest = np.frombuffer(client.get(f"/api/datasets/{pid}/blockmodel/field.bin", params={"field": "estimate"}).content, dtype="<f4")
    fin = np.isfinite(est)
    assert np.array_equal(fin, np.isfinite(pest)) and np.allclose(est[fin], pest[fin])
    t = [field(f"tonnage_{j}")[fin] for j in (1, 2, 3)]
    q = [field(f"metal_{j}")[fin] for j in (1, 2, 3)]
    g = [field(f"grade_{j}")[fin] for j in (1, 2, 3)]
    assert all(np.all((a >= 0) & (a <= 1)) for a in t)
    assert np.all(t[0] >= t[1] - 1e-6) and np.all(t[1] >= t[2] - 1e-6) and np.all(q[0] >= q[1] - 1e-6)
    for a, c in zip(g, params["cutoffs"]):
        assert np.all((a >= c - 1e-6) | np.isnan(a))
    zmax = max(client.get(f"/api/datasets/{pid}/blockmodel/samples").json()["value"])
    assert all(np.nanmax(a) <= zmax + 1e-6 for a in g)  # SMU grades stay within the data range
    assert all(np.all(a < 1) for a in t[1:])
    # the stored curve is the mean over the panels
    for j, row in enumerate(u["curve"]):
        assert row["tonnage"] == pytest.approx(float(t[j].astype(float).mean()), rel=1e-4)
        assert row["volume"] == pytest.approx(row["tonnage"] * n * 100 * 100 * 20, rel=1e-6)
    cut = client.get(f"/api/datasets/{out['id']}/blockmodel/cutoff").json()
    assert cut["uc"] and len(cut["rows"]) == 3 and cut["rows"][0]["fraction"] == pytest.approx(u["curve"][0]["tonnage"])
    # a UC model is not a valid panel input; nor is the borehole dataset
    bad = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": out["id"]}, "parameters": params}).json()
    assert not bad["valid"] and "already" in bad["errors"][0]
    bad = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": ds}, "parameters": params}).json()
    assert not bad["valid"]
