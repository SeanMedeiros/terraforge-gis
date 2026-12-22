"""Change of support of indicator distributions (affine correction): exact properties against brute force, and the
job on an MIK model of the SYNTHETIC drillholes."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology import ik_support as IS
from terraforge.geology import indicator as IK

from .test_bhedit import bh  # noqa: F401  (fixture)
from .test_blockmodel import _job
from .test_ik_api import setup  # noqa: F401  (fixture)


def _data(seed=2, n=500):
    rng = np.random.default_rng(seed)
    z = np.round(np.exp(rng.normal(0, 1, n)), 2)  # ties and a skewed tail
    w = rng.uniform(0.5, 2, n)
    t = np.quantile(z, [0.25, 0.5, 0.75, 0.9])
    F = np.sort(rng.uniform(0, 1, (8, 4)), axis=1)
    return z, w, t, F


def test_class_tables_match_class_stats():
    z, w, t, _ = _data()
    tab = IS.class_tables(z, t, w)
    m, v, _n = IK.class_stats(z, t, w)
    assert np.allclose(tab.means, m) and np.allclose(tab.variances, v)
    assert all(abs(tw[0] - 1) < 1e-12 and tw[-1] == 0 for tw in tab.tail_w)


def test_affine_against_brute_force():
    """Enumerate the weighted data of each panel's mixture, transform each value, and sum."""
    z, w, t, F = _data()
    tab = IS.class_tables(z, t, w)
    cls = np.searchsorted(t, z, side="left")
    p = IK.class_probabilities(F)
    f, cut = 0.37, [0.3, 0.8, 1.5, 3.0, 6.0]
    r = IS.affine_support(F, tab, f, cut)
    a = np.sqrt(f)
    for b in range(len(F)):
        om = p[b, cls] * w / np.array([w[cls == c].sum() for c in cls])
        m = (om * z).sum()
        zp = m + a * (z - m)
        assert r.mean[b] == pytest.approx(m, rel=1e-12)
        assert r.variance_smu[b] == pytest.approx((om * (zp - m) ** 2).sum(), rel=1e-9)
        for k, c in enumerate(cut):
            sel = zp > c
            assert r.tonnage[b, k] == pytest.approx(om[sel].sum(), abs=1e-12)
            assert r.metal[b, k] == pytest.approx((om * zp)[sel].sum(), abs=1e-12)


def test_properties():
    z, w, t, F = _data()
    tab = IS.class_tables(z, t, w)
    # f = 1: the kriged proportions at the thresholds are returned unchanged
    assert np.allclose(IS.affine_support(F, tab, 1.0, t).tonnage, 1 - F)
    r = IS.affine_support(F, tab, 0.4, [-1.0])
    assert np.allclose(r.tonnage[:, 0], 1) and np.allclose(r.metal[:, 0], r.mean)  # the mean is kept
    assert np.allclose(r.variance_smu, 0.4 * r.variance_point)
    # above the local mean the SMU proportion is smaller than the point proportion, below it larger
    m = r.mean
    for c in (0.5, 1.0, 2.0, 4.0):
        smu = IS.affine_support(F, tab, 0.4, [c]).tonnage[:, 0]
        pt = IS.affine_support(F, tab, 1.0, [c]).tonnage[:, 0]
        hi, lo = c > m, c < m
        assert np.all(smu[hi] <= pt[hi] + 1e-12) and np.all(smu[lo] >= pt[lo] - 1e-12)
    g = IS.affine_support(F, tab, 0.4, [0.5, 1, 2]).grade
    assert np.all((g >= np.array([0.5, 1, 2])) | np.isnan(g))


def test_variance_factor():
    assert IS.variance_factor(0.8, 0.2) == pytest.approx(0.75)
    with pytest.raises(ValueError):
        IS.variance_factor(0.5, 0.6)
    with pytest.raises(ValueError):
        IS.variance_factor(0.0, 0.0)


def test_ik_support_job(client, setup):  # noqa: F811
    bh_, project, t = setup["bh"], setup["project"], setup["t"]
    job = _job(client, project, "blockmodel.ik", {"boreholes": bh_["id"]}, {
        "name": "Au MIK", "variogram_ids": setup["vids"], "block_size": [100, 100, 20], "padding": 0, "decluster": True,
        "discretisation": [3, 3, 2], "search": {"min_samples": 3, "max_samples": 24, "max_per_hole": 6}})
    assert job["status"] == "succeeded", job
    ikid = job["output_dataset_ids"][0]
    ikm = client.get(f"/api/datasets/{ikid}").json()["metadata"]["block_model"]
    params = {"name": "Au MIK SMU", "variogram_id": setup["grade"]["id"], "smu_size": [10, 10, 5]}
    url = f"/api/projects/{project['id']}/jobs/validate"
    bad = client.post(url, json={"operation": "blockmodel.ik_support", "inputs": {"ik_model": ikid},
                                 "parameters": {**params, "smu_size": [10, 200, 5]}}).json()
    assert not bad["valid"] and "larger" in bad["errors"][0]

    job = _job(client, project, "blockmodel.ik_support", {"ik_model": ikid}, {**params, "variogram_id": setup["vids"][0]})
    assert job["status"] == "failed" and "indicators" in job["error"]
    job = _job(client, project, "blockmodel.ik_support", {"ik_model": ikid}, params)
    assert job["status"] == "succeeded", job
    out = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    meta = out["metadata"]["block_model"]
    sm = meta["smu_support"]
    assert 0 < sm["f"] < 1 and sm["cutoffs"] == ikm["indicator"]["thresholds"] and sm["ik_model"]["id"] == ikid
    get = lambda d, f: np.frombuffer(client.get(f"/api/datasets/{d}/blockmodel/field.bin", params={"field": f}).content, dtype="<f4").astype(float)
    est, ik_est = get(out["id"], "estimate"), get(ikid, "estimate")
    ok = np.isfinite(est)
    assert np.array_equal(ok, np.isfinite(ik_est)) and np.allclose(est[ok], ik_est[ok], rtol=1e-5)  # E-type kept
    # the point-support curve is the indicator model's own proportions
    for k, row in enumerate(sm["point_curve"]):
        assert row["tonnage"] == pytest.approx(ikm["indicator"]["curve"][k]["fraction"], rel=1e-5)
    # per panel, SMUs above a threshold are fewer than points where the threshold is above the panel mean, more where
    # it is below; proportions stay in [0, 1]
    for k, tk in enumerate(sm["cutoffs"], start=1):
        a, pt = get(out["id"], f"tonnage_{k}")[ok], get(ikid, f"p_above_{k}")[ok]
        m = est[ok]
        assert np.all((a >= 0) & (a <= 1 + 1e-6))
        assert np.all(a[tk > m * (1 + 1e-5)] <= pt[tk > m * (1 + 1e-5)] + 1e-5)
        assert np.all(a[tk < m * (1 - 1e-5)] >= pt[tk < m * (1 - 1e-5)] - 1e-5)
    cut = client.get(f"/api/datasets/{out['id']}/blockmodel/cutoff").json()
    assert cut["uc"] and len(cut["rows"]) == len(t)
    bad = client.post(url, json={"operation": "blockmodel.ik_support", "inputs": {"ik_model": out["id"]}, "parameters": params}).json()
    assert not bad["valid"] and "already" in bad["errors"][0]
