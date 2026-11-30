"""Kriging: exactness, independent solver, block variance, unbiasedness, search rules and cross-validation on
simulated Gaussian fields (the kriging variance must predict the actual errors)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from terraforge.geology import kriging as K
from terraforge.geology import variography as V

SPH = V.Model(0.0, [V.Structure("spherical", 1.0, (60.0, 30.0, 15.0))], azimuth=20, dip=10, rake=0)


def _pts(n, seed=0, scale=100.0):
    rng = np.random.default_rng(seed)
    return rng.uniform(0, scale, (n, 3)), rng.normal(size=n)


def test_exact_at_data_and_zero_variance():
    xyz, z = _pts(30)
    s = K.Search((200, 200, 200), min_samples=1, max_samples=30)
    r = K.krige(xyz, z, None, xyz[:5], SPH, s)
    assert r.estimate == pytest.approx(z[:5], abs=1e-9)
    assert r.variance == pytest.approx(np.zeros(5), abs=1e-9)
    assert r.slope == pytest.approx(np.ones(5), abs=1e-9) and r.weight_sum == pytest.approx(np.ones(5))
    # with a nugget, point kriging at a datum is still exact (nugget at zero separation) — GSLIB convention
    nug = V.Model(0.3, [V.Structure("spherical", 0.7, (60.0, 60.0, 60.0))])
    assert K.krige(xyz, z, None, xyz[:3], nug, s).estimate == pytest.approx(z[:3], abs=1e-9)


def _independent_ok(P, z, x0, model):
    """Ordinary kriging written in variogram form (Isaaks & Srivastava eq. 12.13) — a different system from the
    covariance form used in the module; both must give the same weights, estimate and variance."""
    n = len(z)
    G = np.zeros((n + 1, n + 1))
    for i in range(n):
        for j in range(n):
            G[i, j] = model.gamma(P[i] - P[j])
    G[:n, n] = G[n, :n] = 1.0
    g = np.array([model.gamma(P[i] - x0) for i in range(n)] + [1.0])
    sol = np.linalg.solve(G, g)
    lam, mu = sol[:n], sol[n]
    return float(lam @ z), float(lam @ g[:n] + mu)  # σ² = Σλγ(x_i,x0) + μ (variogram form)


def test_matches_independent_variogram_form_solver():
    xyz, z = _pts(12, seed=4, scale=60)
    x0 = np.array([[30.0, 30.0, 30.0]])
    s = K.Search((500, 500, 500), min_samples=1, max_samples=12)
    for m in (SPH, V.Model(0.2, [V.Structure("exponential", 0.8, (40.0, 20.0, 20.0))], azimuth=70, dip=30, rake=20)):
        r = K.krige(xyz, z, None, x0, m, s)
        e, v = _independent_ok(xyz, z, x0[0], m)
        assert r.estimate[0] == pytest.approx(e, rel=1e-9, abs=1e-12)
        assert r.variance[0] == pytest.approx(v, rel=1e-9)


def test_simple_kriging_and_unbiasedness():
    xyz, _ = _pts(20, seed=2)
    s = K.Search((500, 500, 500), min_samples=1, max_samples=20)
    const = np.full(20, 3.7)
    t = np.random.default_rng(9).uniform(0, 100, (10, 3))
    assert K.krige(xyz, const, None, t, SPH, s).estimate == pytest.approx(np.full(10, 3.7))  # OK reproduces a constant
    r = K.krige(xyz, const, None, t, SPH, s, method="sk", sk_mean=1.0)
    assert np.all(r.estimate < 3.7 + 1e-9)  # SK pulls towards the given mean away from data
    far = K.krige(xyz, const, None, np.array([[1e4, 1e4, 1e4]]), SPH, K.Search((1e5,) * 3, min_samples=1, max_samples=20), method="sk", sk_mean=1.0)
    assert far.estimate[0] == pytest.approx(1.0) and far.variance[0] == pytest.approx(SPH.sill)  # beyond the range: mean, full variance
    with pytest.raises(ValueError):
        K.krige(xyz, const, None, t, SPH, s, method="sk")


def test_block_variance_and_support_effect():
    # block variance by discretisation converges to the numerical double integral of C over the block
    m = V.Model(0.0, [V.Structure("exponential", 1.0, (50.0, 50.0, 50.0))])
    size = (20.0, 20.0, 10.0)
    coarse = K.block_variance(m, K.discretisation(size, (4, 4, 2)))
    fine = K.block_variance(m, K.discretisation(size, (12, 12, 6)))
    rng = np.random.default_rng(1)
    a = rng.uniform(-0.5, 0.5, (200000, 3)) * size
    b = rng.uniform(-0.5, 0.5, (200000, 3)) * size
    mc = float(K.covariance(m, a - b).mean())
    # the diagonal (k = l) terms bias coarse discretisations upwards (GSLIB convention); the bias vanishes as nd grows
    assert fine == pytest.approx(mc, rel=0.01) and coarse == pytest.approx(mc, rel=0.05) and coarse > fine
    assert 0 < fine < 1
    # block kriging variance is smaller than point kriging variance at the same centre (support effect, no nugget)
    xyz, z = _pts(40, seed=5)
    s = K.Search((300, 300, 300), min_samples=1, max_samples=24)
    t = np.array([[50.0, 50.0, 50.0]])
    pt = K.krige(xyz, z, None, t, m, s)
    bl = K.krige(xyz, z, None, t, m, s, block_size=size, nd=(4, 4, 2))
    assert bl.variance[0] < pt.variance[0] and bl.block_variance == pytest.approx(coarse)
    assert bl.efficiency[0] == pytest.approx((coarse - bl.variance[0]) / coarse)


def test_search_rules():
    hole = np.repeat(np.arange(5), 10)
    xyz = np.column_stack([np.repeat(np.arange(5) * 10.0, 10), np.zeros(50), np.tile(np.arange(10) * 2.0, 5)])
    z = np.arange(50, dtype=float)
    t = np.array([[20.0, 0.0, 9.0]])
    r = K.krige(xyz, z, hole, t, SPH, K.Search((100, 100, 100), min_samples=4, max_samples=12, max_per_hole=3))
    assert r.n_samples[0] == 12 and r.n_holes[0] >= 4  # at most 3 per hole → at least 4 holes for 12 samples
    r = K.krige(xyz, z, hole, t, SPH, K.Search((100, 100, 100), min_samples=4, max_samples=12))
    assert r.n_holes[0] <= 3  # nearest 12 come from the closest holes
    r = K.krige(xyz, z, hole, np.array([[500.0, 0, 0]]), SPH, K.Search((50, 50, 50), min_samples=4, max_samples=12))
    assert np.isnan(r.estimate[0]) and r.n_samples[0] == 0  # nothing within the ellipsoid
    # anisotropic search: a sample 40 m away along the 60 m axis is found, the same distance across (15 m) is not
    p = np.array([[0.0, 0, 0]])
    s = K.Search((60, 30, 15), azimuth=0, dip=0, rake=0, min_samples=1, max_samples=4)  # major north, semi east, minor up
    assert K.krige(np.array([[0.0, 40.0, 0.0]]), np.array([1.0]), None, p, SPH, s).n_samples[0] == 1
    assert K.krige(np.array([[0.0, 0.0, 40.0]]), np.array([1.0]), None, p, SPH, s).n_samples[0] == 0
    with pytest.raises(ValueError):
        K.Search((10, 10, 10), min_samples=5, max_samples=4).validate()


def test_cross_validation_on_simulated_field_predicts_errors():
    """On a Gaussian field with the true model, LOO standardised errors have mean ≈ 0 and mean square ≈ 1."""
    truth = V.Model(0.1, [V.Structure("spherical", 0.9, (50.0, 50.0, 25.0))])
    rng = np.random.default_rng(12)
    xyz = rng.uniform(0, 100, (600, 3)) * np.array([1, 1, 0.5])
    C = K.covariance(truth, xyz[:, None, :] - xyz[None, :, :])
    L = np.linalg.cholesky(C + 1e-9 * np.eye(len(xyz)))
    s = K.Search((80, 80, 40), min_samples=4, max_samples=24)
    mse, mstd = [], []
    for k in range(6):
        z = 5.0 + L @ rng.standard_normal(len(xyz))
        cv = K.cross_validate(xyz, z, np.arange(len(z)), truth, s)["summary"]
        mse.append(cv["mean_squared_standardised_error"])
        mstd.append(cv["mean_standardised_error"])
    assert np.mean(mse) == pytest.approx(1.0, abs=0.1)
    assert np.mean(mstd) == pytest.approx(0.0, abs=0.06)
    # a wrong (too short, nugget-free) model makes the kriging variance misrepresent the errors
    wrong = V.Model(0.0, [V.Structure("spherical", 1.0, (5.0, 5.0, 5.0))])
    cvw = K.cross_validate(xyz, z, np.arange(len(z)), wrong, s)["summary"]
    assert abs(cvw["mean_squared_standardised_error"] - 1) > 0.2 or cvw["rmse"] > cv["rmse"] * 1.05
