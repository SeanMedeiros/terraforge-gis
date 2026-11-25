"""Exploratory grade statistics: weighted moments/quantiles, lognormal recovery, Parrish deciles and top-cut rule,
downhole variograms against analytic models, and the API on the synthetic drillholes."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from terraforge.geology import grade_stats as G

from .conftest import SAMPLES, wait_job
from .test_bhedit import bh  # noqa: F401  (fixture)


def test_weighted_moments_and_quantiles_by_hand():
    g, l = np.array([1.0, 2.0, 10.0]), np.array([1.0, 1.0, 2.0])
    d = G.describe(g, l)
    assert d["mean"] == pytest.approx(23 / 4)
    assert d["variance"] == pytest.approx((1 * (1 - 5.75) ** 2 + 1 * (2 - 5.75) ** 2 + 2 * (10 - 5.75) ** 2) / 4)
    assert d["cv"] == pytest.approx(math.sqrt(d["variance"]) / 5.75)
    # midpoint plotting positions 0.125, 0.375, 0.75 -> median interpolated between 2 and 10
    assert d["p50"] == pytest.approx(2 + 8 * (0.125 / 0.375))
    assert d["accumulation"] == pytest.approx(23)
    u = G.describe(g, np.ones(3))
    assert u["mean"] == pytest.approx(13 / 3) and u["p50"] == pytest.approx(2.0)


def test_lognormal_population_is_recovered():
    rng = np.random.default_rng(5)
    s = 0.8
    g = rng.lognormal(0.0, s, 40000)
    w = np.ones_like(g)
    d = G.describe(g, w)
    assert d["cv"] == pytest.approx(math.sqrt(math.exp(s**2) - 1), rel=0.04)
    assert d["log_sd"] == pytest.approx(s, rel=0.01) and d["log_mean"] == pytest.approx(0, abs=0.01)
    pp = G.probability_plot(g, w)
    assert pp["lognormal_fit"]["sigma_ln"] == pytest.approx(s, rel=0.02)
    assert len(pp["grade"]) <= 2000 and pp["grade"] == sorted(pp["grade"])
    assert pp["p"][0] > 0 and pp["p"][-1] < 1
    h = G.histogram(g, w, bins=40, log=True)
    assert sum(h["counts"]) == len(g) and sum(h["weights"]) == pytest.approx(1)
    assert h["edges"][0] == pytest.approx(g.min()) and h["edges"][-1] == pytest.approx(g.max())


def test_parrish_deciles_by_hand():
    g = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], float)
    d = G.decile_analysis(g, np.ones(10))
    assert d["deciles"][9]["metal_share"] == pytest.approx(10 / 55)
    assert sum(c["metal_share"] for c in d["deciles"]) == pytest.approx(1)
    assert not d["capping_indicated"]
    g[-1] = 100
    d = G.decile_analysis(g, np.ones(10))
    assert d["deciles"][9]["metal_share"] == pytest.approx(100 / 145)
    assert d["flags"]["top_decile_over_40pct"] and d["flags"]["top_decile_over_2x_ninth"]
    # metal is Σ grade × length: a long low-grade sample carries more metal than its count suggests
    d = G.decile_analysis(np.arange(1.0, 11.0), np.array([1] * 9 + [0.1], float))
    assert d["deciles"][9]["metal"] == pytest.approx(1.0)


def test_top_cut_rule():
    rng = np.random.default_rng(2)
    g = rng.lognormal(0, 1.6, 2000)
    ln = np.full_like(g, 2.0)
    p = G.propose_top_cut(g, ln)
    assert p["proposed"] is not None and p["top_percentile_share"] > 0.10
    # by construction the top percentile of the capped data holds 10 % of the capped metal
    assert G._top_pct_share_after_cap(g, ln, p["proposed"]) == pytest.approx(0.10, abs=0.002)
    assert p["samples_capped"] == int((g > p["proposed"]).sum()) and 0 < p["metal_removed_share"] < 1
    assert p["capped_cv"] < G.describe(g, ln)["cv"]
    # a well-behaved population needs no cap by this rule
    q = G.propose_top_cut(rng.uniform(1, 2, 2000), ln)
    assert q["proposed"] is None and q["top_percentile_share"] <= 0.10
    assert G.propose_top_cut(g[:50], ln[:50])["proposed"] is None  # too few samples
    caps = G.cap_table(g, ln)
    assert [c["quantile"] for c in caps] == [0.95, 0.975, 0.99, 0.995, 0.999]
    assert all(a["metal_removed_share"] >= b["metal_removed_share"] for a, b in zip(caps, caps[1:]))


def _ar1(rng, n, rho):
    x = np.empty(n)
    x[0] = rng.normal()
    e = rng.normal(size=n) * math.sqrt(1 - rho**2)
    for i in range(1, n):
        x[i] = rho * x[i - 1] + e[i]
    return x


def test_variogram_matches_analytic_models():
    rng = np.random.default_rng(8)
    depth = np.arange(200) + 0.5
    # pure nugget: gamma = 1 at every lag
    s = [G.Series(f"H{i}", depth, rng.normal(size=200)) for i in range(150)]
    v = G.downhole_variogram(s, 1.0, 10)
    assert all(l["gamma"] == pytest.approx(1.0, rel=0.03) for l in v["lags"])
    assert v["lags"][0]["pairs"] == 150 * 199 and v["lags"][2]["h"] == pytest.approx(3.0)
    # exponential (AR(1), rho = 0.8 per metre): gamma(h) = 1 - 0.8**h
    s = [G.Series(f"H{i}", depth, _ar1(rng, 200, 0.8)) for i in range(300)]
    v = G.downhole_variogram(s, 1.0, 12)
    for l in v["lags"]:
        assert l["gamma"] == pytest.approx(1 - 0.8 ** l["h"], abs=0.03)
    # nugget 0.3 + exponential 0.7 (rho = 0.9): linear extrapolation of the first two lags is 0.307 analytically
    s = [G.Series(f"H{i}", depth, math.sqrt(0.3) * rng.normal(size=200) + math.sqrt(0.7) * _ar1(rng, 200, 0.9)) for i in range(300)]
    v = G.downhole_variogram(s, 1.0, 10)
    g1, g2 = 0.3 + 0.7 * (1 - 0.9), 0.3 + 0.7 * (1 - 0.81)
    assert v["nugget_estimate"] == pytest.approx(2 * g1 - g2, abs=0.03)
    # lag classes are centred: 1.4 m belongs to lag 1, 1.6 m to lag 2
    v = G.downhole_variogram([G.Series("A", np.array([0.0, 1.4]), np.array([0.0, 2.0])),
                              G.Series("B", np.array([0.0, 1.6]), np.array([0.0, 4.0]))], 1.0, 3)
    assert v["lags"][0]["pairs"] == 1 and v["lags"][0]["gamma"] == pytest.approx(2.0)
    assert v["lags"][1]["pairs"] == 1 and v["lags"][1]["gamma"] == pytest.approx(8.0)
    assert v["lags"][2]["gamma"] is None


def test_stats_api(client, project, bh):  # noqa: F811
    ds = bh["id"]
    r = client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "assay", "field": "Au_ppm",
                                                                  "domain_table": "lithology", "domain_field": "UNIT"})
    assert r.status_code == 200, r.text
    s = r.json()
    a = pd.read_csv(SAMPLES / "synthetic_dh_assay.csv")
    ln = a.TO - a.FROM
    allg = s["groups"]["All"]["describe"]
    assert allg["n"] == len(a) and allg["mean"] == pytest.approx(float((a.Au_ppm * ln).sum() / ln.sum()))
    assert s["unit"] == "ppm" and s["parameters"]["lag"] == pytest.approx(2.0) and s["parameters"]["lag_default"]
    assert "Pms" in s["groups"] and sum(g["describe"]["n"] for k, g in s["groups"].items() if k != "All") == len(a) - s["counts"]["no_domain"]
    assert s["groups"]["All"]["variogram"]["lags"][0]["pairs"] > 500
    assert s["groups"]["All"]["deciles"]["available"]
    assert client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "assay", "field": "nope"}).status_code == 422
    assert client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "assay", "field": "Au_ppm", "weighting": "x"}).status_code == 422
    # statistics of composites, by the domain stored in the composite table
    job = client.post(f"/api/projects/{project['id']}/jobs", json={
        "operation": "borehole.composite", "inputs": {"boreholes": ds}, "parameters": {
            "table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4,
            "domain_table": "lithology", "domain_field": "UNIT"}}).json()
    assert wait_job(client, job["id"])["status"] == "succeeded"
    c = client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "comp_4m", "field": "Au_ppm", "domain_table": "comp_4m",
                                                                  "domain_field": "domain"}).json()
    assert c["derived_table"] and c["parameters"]["lag"] == pytest.approx(4.0, abs=0.5)
    # compositing reduces variance (support effect) but keeps the length-weighted mean of the composited samples
    assert c["groups"]["All"]["describe"]["cv"] < allg["cv"]
    # ... the composite mean equals the job's own length-weighted composite mean, and (no loss at full coverage) the
    # mean of the composited samples (SYN-DH-03 is skipped by compositing because of its overlapping samples)
    summ = client.get(f"/api/datasets/{ds}").json()["metadata"]["composites"]["comp_4m"]["summary"]["Au_ppm"]
    assert c["groups"]["All"]["describe"]["mean"] == pytest.approx(summ["composite_weighted_mean"], rel=1e-9)
    if summ["composites_low_coverage"] == 0:
        assert summ["composite_weighted_mean"] == pytest.approx(summ["sample_weighted_mean"], rel=1e-9)
