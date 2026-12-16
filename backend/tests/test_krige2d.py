"""Ordinary kriging of survey data: numerical checks against independent formulations and simulated random fields
(SYNTHETIC data)."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology.kriging import Search, krige
from terraforge.geophysics.krige2d import fit_survey_variogram, krige_grid, krige_points, model_2d
from terraforge.geophysics.survey import GridSpec, SurveyError


def _cov_matrix(model, ax, ay, bx, by):
    h = np.stack([ax[:, None] - bx[None, :], ay[:, None] - by[None, :], np.zeros((len(ax), len(bx)))], axis=-1)
    return model.sill - model.gamma(h)


def _gls_kriging(model, x, y, z, tx, ty):
    """Ordinary kriging written independently: generalised-least-squares mean plus simple kriging of the residuals,
    with the variance term for the estimated mean (e.g. Chilès & Delfiner 2012, §3.4)."""
    c = _cov_matrix(model, x, y, x, y)
    ci = np.linalg.inv(c)
    one = np.ones(len(z))
    s = one @ ci @ one
    m = (one @ ci @ z) / s
    c0 = _cov_matrix(model, x, y, tx, ty)  # (n, t)
    est = m + c0.T @ ci @ (z - m)
    var = model.sill - np.einsum("it,ij,jt->t", c0, ci, c0) + (1 - one @ ci @ c0) ** 2 / s
    return est, var


@pytest.mark.parametrize("anisotropic", [False, True])
def test_global_kriging_equals_gls_formulation(anisotropic):
    rng = np.random.default_rng(1)
    x, y = rng.uniform(0, 1000, 40), rng.uniform(0, 1000, 40)
    z = np.sin(x / 200) + np.cos(y / 300) + rng.normal(0, 0.05, 40)
    model = model_2d(0.02, [("spherical", 0.8, 600.0, 300.0 if anisotropic else 600.0),
                            ("exponential", 0.3, 150.0, 150.0)], azimuth=35.0 if anisotropic else 0.0)
    tx, ty = rng.uniform(0, 1000, 200), rng.uniform(0, 1000, 200)
    est, var, used, failed = krige_points(x, y, z, tx, ty, model, n_neighbours=40, sectors=False)
    ref_e, ref_v = _gls_kriging(model, x, y, z, tx, ty)
    assert failed == 0 and np.all(used == 40)
    assert np.abs(est - ref_e).max() < 1e-9 * np.ptp(z)
    assert np.abs(var - ref_v).max() < 1e-9 * model.sill


def test_moving_neighbourhood_equals_node_by_node_kriging():
    """Batched solve with padding = the loop of terraforge.geology.kriging.krige, same neighbours and model."""
    rng = np.random.default_rng(2)
    x, y = rng.uniform(0, 2000, 500), rng.uniform(0, 2000, 500)
    z = np.sin(x / 300) * np.cos(y / 400) + rng.normal(0, 0.1, 500)
    model = model_2d(0.01, [("spherical", 0.5, 800.0, 400.0)], azimuth=60.0)
    tx, ty = rng.uniform(0, 2000, 300), rng.uniform(0, 2000, 300)
    est, var, used, _ = krige_points(x, y, z, tx, ty, model, n_neighbours=12, min_neighbours=12, sectors=False)
    # geology.krige searches in an ellipsoid with the model's axes: ranges in the same ratio give the same order
    big = 1e7
    ref = krige(np.column_stack([x, y, np.zeros(500)]), z, None, np.column_stack([tx, ty, np.zeros(300)]), model,
                Search((big, big / 2, big / 2), azimuth=60.0, min_samples=12, max_samples=12))
    assert np.abs(est - ref.estimate).max() < 1e-9
    assert np.abs(var - ref.variance).max() < 1e-9


def test_padding_with_fewer_neighbours_than_requested():
    """Nodes with fewer usable neighbours (search radius) equal kriging with only those neighbours."""
    rng = np.random.default_rng(3)
    x, y = rng.uniform(0, 1000, 60), rng.uniform(0, 1000, 60)
    z = rng.normal(size=60)
    model = model_2d(0.0, [("exponential", 1.0, 400.0, 400.0)])
    tx, ty = np.array([500.0, 10.0]), np.array([500.0, 990.0])
    est, var, used, _ = krige_points(x, y, z, tx, ty, model, n_neighbours=30, min_neighbours=1, search_radius=200.0,
                                     sectors=False)
    for t in range(2):
        d = np.hypot(x - tx[t], y - ty[t])
        sel = d <= 200.0
        assert used[t] == sel.sum() and used[t] < 30
        e, v = _gls_kriging(model, x[sel], y[sel], z[sel], tx[t:t + 1], ty[t:t + 1])
        assert est[t] == pytest.approx(e[0], abs=1e-10) and var[t] == pytest.approx(v[0], abs=1e-10)


def test_exact_at_data_without_nugget_and_nodes_without_neighbours():
    x, y = np.array([0.0, 100.0, 0.0, 100.0, 50.0]), np.array([0.0, 0.0, 100.0, 100.0, 50.0])
    z = np.array([1.0, 2.0, 3.0, 4.0, 10.0])
    model = model_2d(0.0, [("spherical", 2.0, 300.0, 300.0)])
    est, var, used, _ = krige_points(x, y, z, x, y, model, n_neighbours=5, sectors=False)
    assert np.allclose(est, z, atol=1e-9) and np.allclose(var, 0.0, atol=1e-9)
    est, var, used, _ = krige_points(x, y, z, np.array([5000.0]), np.array([5000.0]), model, n_neighbours=5,
                                     search_radius=500.0)
    assert np.isnan(est[0]) and used[0] == 0


def test_quadrant_search_takes_neighbours_from_both_sides_of_a_line():
    """Dense line survey: without sectors every neighbour of a node next to a line comes from that line."""
    xs = np.arange(0, 2000, 5.0)
    x = np.concatenate([xs, xs])
    y = np.concatenate([np.zeros_like(xs), np.full_like(xs, 200.0)])
    z = np.concatenate([np.zeros_like(xs), np.ones_like(xs)])
    model = model_2d(0.0, [("exponential", 1.0, 500.0, 500.0)])
    tx, ty = np.array([1000.0]), np.array([20.0])
    e1, *_ = krige_points(x, y, z, tx, ty, model, n_neighbours=16, sectors=False)
    e4, *_ = krige_points(x, y, z, tx, ty, model, n_neighbours=16, sectors=True)
    assert e1[0] == pytest.approx(0.0, abs=1e-9)  # the far line is never seen
    assert e4[0] > 0.02  # with quadrants the line at 200 m contributes


def _simulate(model, x, y, seed):
    c = _cov_matrix(model, x, y, x, y)
    return np.linalg.cholesky(c + 1e-10 * np.eye(len(x))) @ np.random.default_rng(seed).normal(size=len(x))


def test_kriging_variance_is_calibrated_on_simulated_fields():
    """Gaussian random fields simulated with the model: standardised errors at withheld points have mean ~0 and mean
    square ~1, and ~95 % fall within 1.96 standard deviations."""
    model = model_2d(0.05, [("exponential", 1.0, 400.0, 400.0)])
    rng = np.random.default_rng(4)
    std_err = []
    for seed in range(12):
        x, y = rng.uniform(0, 2000, 900), rng.uniform(0, 2000, 900)
        f = _simulate(model, x, y, seed)
        obs, tgt = np.arange(700), np.arange(700, 900)
        est, var, *_ = krige_points(x[obs], y[obs], f[obs], x[tgt], y[tgt], model, n_neighbours=24)
        std_err.append((est - f[tgt]) / np.sqrt(var))
    s = np.concatenate(std_err)
    assert abs(s.mean()) < 0.1
    assert 0.85 < np.mean(s**2) < 1.15
    assert 0.92 < np.mean(np.abs(s) < 1.96) < 0.98


def test_variogram_fit_recovers_the_simulated_model():
    model = model_2d(0.0, [("spherical", 1.0, 500.0, 500.0)])
    rng = np.random.default_rng(5)
    ranges, sills = [], []
    for seed in range(4):
        x, y = rng.uniform(0, 4000, 1800), rng.uniform(0, 4000, 1800)
        f = _simulate(model, x, y, 100 + seed)
        r = fit_survey_variogram(x, y, f, lag=50.0, n_lags=24, structure_types=("spherical",), fit_nugget=False)
        ranges.append(r["chosen"]["range"])
        sills.append(r["chosen"]["sill"])
    assert np.mean(ranges) == pytest.approx(500.0, rel=0.2)
    assert np.mean(sills) == pytest.approx(1.0, rel=0.25)


def test_krige_grid_block_averaging_and_errors():
    spec = GridSpec(0.0, 1000.0, 50.0, 20, 20)
    xs = np.arange(0, 1000, 5.0)
    x = np.concatenate([xs] * 5)
    y = np.repeat([100.0, 300.0, 500.0, 700.0, 900.0], len(xs))
    v = np.sin(x / 200) + y / 1000
    model = model_2d(1e-4, [("gaussian", 1.0, 400.0, 400.0)])  # a Gaussian needs a nugget (see the next test)
    r = krige_grid(x, y, v, spec, model, n_neighbours=16)
    assert r.n_samples == 5 * 19  # one block mean per square along each line (the outer half cells join the edge)
    assert r.failed == 0 and np.isfinite(r.estimate).all() and np.all(r.std >= 0)
    gx, gy = np.meshgrid(spec.xs, spec.ys)
    on_line = np.isin(np.round(gy), [125.0, 325.0, 525.0, 725.0, 925.0])
    assert np.nanmax(np.abs(r.estimate - (np.sin(gx / 200) + gy / 1000))[~on_line]) < 0.2
    with pytest.raises(SurveyError, match="neighbours"):
        krige_points(x, y, v, x[:1], y[:1], model, n_neighbours=2, min_neighbours=3)
    with pytest.raises(SurveyError, match="zero sill"):
        krige_points(x, y, v, x[:1], y[:1], model_2d(0.0, []))


def test_unstable_systems_are_left_empty_and_gaussian_fits_get_a_nugget():
    """A Gaussian variogram without nugget on dense line data gives nearly singular systems: those nodes are not
    written; the same model with a nugget of 1e-4 of the sill is stable everywhere."""
    xs = np.arange(0, 3000, 10.0)
    x = np.concatenate([xs] * 8)
    y = np.repeat(np.arange(0, 1600, 200.0), len(xs))
    v = np.sin(x / 400) * np.cos(y / 500)
    tx, ty = (a.ravel() for a in np.meshgrid(np.arange(25, 3000, 50.0), np.arange(25, 1400, 50.0)))
    bad = model_2d(0.0, [("gaussian", 0.5, 900.0, 900.0)])
    est, var, used, failed = krige_points(x, y, v, tx, ty, bad, n_neighbours=24)
    assert failed > 0 and np.isnan(est).sum() == failed
    ok = np.isfinite(est)
    if ok.any():  # whatever is kept is not absurd
        assert np.abs(est[ok] - np.sin(tx[ok] / 400) * np.cos(ty[ok] / 500)).max() < 0.5
    good = model_2d(0.5e-4, [("gaussian", 0.5, 900.0, 900.0)])
    est2, _, _, failed2 = krige_points(x, y, v, tx, ty, good, n_neighbours=24)
    assert failed2 == 0 and np.isfinite(est2).all()
    r = fit_survey_variogram(x, y, v, lag=20.0, n_lags=30, structure_types=("gaussian",), fit_nugget=False)
    c = r["chosen"]
    assert c["nugget"] >= 1e-4 * (c["nugget"] + c["sill"]) * 0.999 and any("Nugget raised" in w for w in c["warnings"])
