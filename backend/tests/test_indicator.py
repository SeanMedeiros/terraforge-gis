"""Indicator kriging: indicators, order relations, E-type, MIK / median IK (numerical checks)."""

import numpy as np
import pytest

from terraforge.geology import indicator as I
from terraforge.geology import kriging as K
from terraforge.geology.variography import Model


def sph(a=50.0, nugget=0.0, sill=1.0):
    return Model.from_dict({"nugget": nugget, "structures": [{"type": "spherical", "sill": sill, "ranges": [a, a, a]}]})


def test_indicators_and_global_cdf():
    z = np.array([0.1, 0.5, 0.5, 2.0])
    Ind = I.indicators(z, [0.5, 1.0])
    assert Ind.tolist() == [[1, 1], [1, 1], [1, 1], [0, 0]]  # z ≤ t (a value equal to the threshold is below it)
    w = np.array([1, 1, 1, 3.0])
    assert np.allclose(I.global_cdf(z, [0.5, 1.0], w), [0.5, 0.5])


def test_check_thresholds():
    z = np.arange(10.0)
    with pytest.raises(I.IndicatorError):
        I.check_thresholds(z, [3, 2])
    with pytest.raises(I.IndicatorError):
        I.check_thresholds(z, [-1, 3])  # below every sample
    with pytest.raises(I.IndicatorError):
        I.check_thresholds(z, [3, 9])   # at the maximum: nothing above
    assert I.check_thresholds(z, [3, 8]).tolist() == [3, 8]


def test_order_relations_gslib_average():
    F, corr = I.order_relations(np.array([[0.2, 0.15, 0.5], [-0.1, 0.4, 1.2], [0.1, 0.2, 0.3]]))
    assert np.allclose(F[0], [0.175, 0.175, 0.5])   # up (0.2, 0.2, 0.5), down (0.15, 0.15, 0.5)
    assert np.allclose(F[1], [0.0, 0.4, 1.0])       # clipped
    assert np.allclose(F[2], [0.1, 0.2, 0.3])       # already valid: unchanged
    assert np.allclose(corr, [0.025, 0.2, 0.0])
    assert np.all(np.diff(F, axis=1) >= 0)


def test_etype_with_global_cdf_reproduces_data_moments():
    rng = np.random.default_rng(3)
    z = rng.lognormal(0, 1, 500)
    w = rng.uniform(0.5, 2, 500)
    t = np.quantile(z, [0.2, 0.4, 0.6, 0.8, 0.9])
    F = I.global_cdf(z, t, w)
    m, v, n = I.class_stats(z, t, w)
    assert n.sum() == 500
    e, lv = I.etype(F[None, :], m, v)
    mean = (w * z).sum() / w.sum()
    assert e[0] == pytest.approx(mean, rel=1e-12)
    assert lv[0] == pytest.approx((w * (z - mean) ** 2).sum() / w.sum(), rel=1e-10)
    prop, grade = I.above(F[None, :], m)
    for k, tk in enumerate(t):
        s = z > tk
        assert prop[0, k] == pytest.approx(w[s].sum() / w.sum(), rel=1e-12)
        assert grade[0, k] == pytest.approx((w[s] * z[s]).sum() / w[s].sum(), rel=1e-12)


def _data(n_holes=12, seed=0):
    rng = np.random.default_rng(seed)
    pts, vals, hole = [], [], []
    for h in range(n_holes):
        x0, y0 = rng.uniform(0, 200, 2)
        for d in range(10):
            pts.append([x0, y0, -5.0 * d])
            vals.append(rng.lognormal(0, 1))
            hole.append(h)
    return np.array(pts), np.array(vals), np.array(hole)


def test_point_ik_is_exact_at_data_without_nugget():
    xyz, z, hole = _data()
    t = np.quantile(z, [0.25, 0.5, 0.75])
    s = K.Search((150, 150, 150), min_samples=2, max_samples=16)
    r = I.ik(xyz, z, hole, xyz[:20], t, [sph(80)], s)
    assert np.allclose(r.cdf, I.indicators(z[:20], t), atol=1e-9)
    m, v, _ = I.class_stats(z, t)
    e, _ = I.etype(r.cdf, m, v)
    cls = np.searchsorted(t, z[:20], side="left")
    assert np.allclose(e, m[cls])


def test_mik_with_equal_models_equals_median_ik():
    xyz, z, hole = _data(seed=1)
    t = np.quantile(z, [0.3, 0.5, 0.7])
    s = K.Search((120, 120, 60), min_samples=3, max_samples=12, max_per_hole=3)
    targets = np.array([[50, 60, -20], [120, 40, -10], [180, 180, -30.0]])
    a = I.ik(xyz, z, hole, targets, t, [sph(70)], s, block_size=(10, 10, 5), nd=(2, 2, 2))
    b = I.ik(xyz, z, hole, targets, t, [sph(70)] * 3, s, block_size=(10, 10, 5), nd=(2, 2, 2))
    assert np.allclose(a.cdf_raw, b.cdf_raw, equal_nan=True)
    # each column equals ordinary kriging of that indicator with the same search and block
    for k in range(3):
        ok = K.krige(xyz, I.indicators(z, t)[:, k], hole, targets, sph(70), s, block_size=(10, 10, 5), nd=(2, 2, 2))
        assert np.allclose(a.cdf_raw[:, k], ok.estimate, equal_nan=True)


def test_sk_beyond_the_range_returns_the_global_cdf():
    xyz, z, hole = _data(seed=2)
    t = np.quantile(z, [0.2, 0.5, 0.8])
    w = np.random.default_rng(4).uniform(0.5, 1.5, len(z))
    gF = I.global_cdf(z, t, w)
    s = K.Search((1000, 1000, 1000), min_samples=1, max_samples=8)
    far = np.array([[600.0, 600.0, 0.0]])  # inside the search, beyond the 50 m range: all covariances 0
    r = I.ik(xyz, z, hole, far, t, [sph(50)], s, method="sk", global_F=gF)
    assert np.allclose(r.cdf[0], gF)
    m, v, _ = I.class_stats(z, t, w)
    e, _ = I.etype(r.cdf, m, v)
    assert e[0] == pytest.approx((w * z).sum() / w.sum(), rel=1e-12)


def test_mik_order_relation_corrections_are_reported():
    xyz, z, hole = _data(seed=5)
    t = np.quantile(z, [0.3, 0.35, 0.4])  # close thresholds, very different models → crossings
    models = [sph(10, nugget=0.9, sill=0.1), sph(200), sph(10, nugget=0.9, sill=0.1)]
    s = K.Search((200, 200, 200), min_samples=4, max_samples=20)
    tg = np.column_stack([np.random.default_rng(6).uniform(0, 200, (60, 2)), np.full(60, -20.0)])
    r = I.ik(xyz, z, hole, tg, t, models, s)
    ok = np.isfinite(r.correction)
    assert ok.any()
    assert np.all(np.diff(r.cdf[ok], axis=1) >= -1e-12)
    assert np.all((r.cdf[ok] >= 0) & (r.cdf[ok] <= 1))
    bad = (np.diff(np.clip(r.cdf_raw[ok], 0, 1), axis=1) < -1e-12).any(axis=1)
    assert np.all(r.correction[ok][bad] > 0)


def test_wrong_number_of_models():
    xyz, z, hole = _data()
    with pytest.raises(I.IndicatorError):
        I.ik(xyz, z, hole, xyz[:2], [0.5, 1.0, 2.0], [sph(), sph()], K.Search((100, 100, 100)))
