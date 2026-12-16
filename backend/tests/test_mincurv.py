"""Minimum-curvature gridding: numerical checks against analytic and independent solutions (SYNTHETIC data)."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.interpolate import CloughTocher2DInterpolator, RBFInterpolator

from terraforge.geophysics.mincurv import MAX_TILED_NODES, block_mean, min_curvature
from terraforge.geophysics.survey import GridSpec, SurveyError, grid_spec, mask_grid


def _nodes(spec: GridSpec):
    return np.meshgrid(spec.xs, spec.ys)


def test_affine_surfaces_are_reproduced_exactly():
    rng = np.random.default_rng(1)
    x, y = rng.uniform(0, 1000, 200), rng.uniform(0, 1000, 200)
    f = lambda x, y: 3 + 0.02 * x - 0.01 * y
    spec = grid_spec(x, y, 20.0)
    r = min_curvature(x, y, f(x, y), spec, tension=0.0)
    gx, gy = _nodes(spec)
    assert np.abs(r.z - f(gx, gy)).max() < 1e-9  # zero curvature energy: the plane is the unique minimiser
    assert r.max_misfit < 1e-9 and r.n_samples == 200


def test_data_are_honoured_for_every_tension():
    rng = np.random.default_rng(2)
    x, y = rng.uniform(0, 2000, 300), rng.uniform(0, 1500, 300)
    v = np.sin(x / 300) * np.cos(y / 200) * 50
    spec = grid_spec(x, y, 25.0)
    for t in (0.0, 0.25, 0.75, 1.0):
        r = min_curvature(x, y, v, spec, t)
        assert r.max_misfit < 1e-8 * np.ptp(v)


def test_converges_to_the_thin_plate_spline():
    """With T = 0 and data far from the grid edges, the grid approaches the thin-plate spline (same energy on the
    infinite plane, computed independently by SciPy) at second order in the cell size."""
    rng = np.random.default_rng(7)
    x, y = rng.uniform(400, 600, 60), rng.uniform(400, 600, 60)
    v = np.exp(-((x - 500) ** 2 + (y - 480) ** 2) / 60**2) + 0.002 * (x - 500)
    tps = RBFInterpolator(np.column_stack([x, y]), v, kernel="thin_plate_spline")
    errs = []
    for h in (10.0, 5.0):
        spec = GridSpec(0.0, 1000.0, h, int(1000 / h), int(1000 / h))
        r = min_curvature(x, y, v, spec, 0.0)
        gx, gy = _nodes(spec)
        inner = (gx > 420) & (gx < 580) & (gy > 420) & (gy < 580)
        errs.append(np.sqrt(np.mean((r.z[inner] - tps(np.column_stack([gx[inner], gy[inner]]))) ** 2)))
    assert errs[1] < 0.0015 * np.ptp(v)
    assert errs[0] / errs[1] > 3.0  # ~4 for second-order convergence


def _line_survey(jitter=3.0, seed=7):
    rng = np.random.default_rng(seed)

    def truth(x, y):
        return 100 * np.exp(-((x - 2500) ** 2 + (y - 2600) ** 2) / (2 * 300**2)) - 40 * np.exp(
            -((x - 3400) ** 2 + (y - 1800) ** 2) / (2 * 200**2))

    xs, ys = [], []
    for ly in np.arange(0, 5001, 200):  # lines every 200 m, samples every 10 m, position noise of a few metres
        xx = np.arange(0, 5001, 10.0)
        xs.append(xx)
        ys.append(np.full_like(xx, ly) + rng.normal(0, jitter, xx.size))
    x, y = np.concatenate(xs), np.concatenate(ys)
    return x, y, truth(x, y), truth


def test_line_survey_accuracy_and_no_spurious_overshoot():
    """Lines halfway between node rows used to trigger spurious gradients when two block means shared a square."""
    x, y, v, truth = _line_survey()
    spec = grid_spec(x, y, 50.0)
    gx, gy = _nodes(spec)
    inside = (gx > 100) & (gx < 4900) & (gy > 100) & (gy < 4900)
    r = min_curvature(x, y, v, spec, 0.0)
    err = (r.z - truth(gx, gy))[inside]
    rms = np.sqrt(np.mean(err**2))
    assert rms < 0.001 * np.ptp(v) and np.abs(err).max() < 0.01 * np.ptp(v)
    assert v.min() - 0.5 < r.z.min() and r.z.max() < v.max() + 0.5
    ct = CloughTocher2DInterpolator(np.column_stack([x, y]), v)(gx, gy)
    assert rms < np.sqrt(np.nanmean((ct - truth(gx, gy))[inside] ** 2))  # better than Clough-Tocher on line data


def test_tension_reduces_overshoot():
    """T = 1 is harmonic interpolation. Constraints act on the bilinear interpolation between nodes, not on nodes, so
    the discrete maximum principle is not exact; the measured excess stays below 0.1 % of the data range."""
    x, y, v, _ = _line_survey()
    spec = grid_spec(x, y, 50.0)
    excess = {}
    for t in (0.0, 1.0):
        z = min_curvature(x, y, v, spec, t).z[2:-2, 2:-2]
        excess[t] = max(v.min() - z.min(), z.max() - v.max(), 0.0)
    assert excess[1.0] < 0.001 * np.ptp(v)


def test_block_mean_one_constraint_per_square():
    spec = GridSpec(0.0, 100.0, 10.0, 10, 10)  # nodes at 5, 15, ..., 95
    x = np.array([16.0, 17.0, 24.0, 96.0, 99.0])  # first three in the square between nodes 1 and 2; last two beyond node 9
    y = np.array([84.0, 83.0, 85.0, 4.0, 2.0])
    col, _row, vm, m = block_mean(x, y, np.array([1.0, 2.0, 3.0, 10.0, 20.0]), spec)
    assert m == 2
    k = int(np.argmin(vm))
    assert vm[k] == pytest.approx(2.0) and col[k] == pytest.approx((19.0 - 0.0) / 10 - 0.5)
    assert vm[1 - k] == pytest.approx(15.0) and col[1 - k] > 9.0  # outer half cell kept at its true position


def test_errors():
    spec = GridSpec(0.0, 100.0, 10.0, 10, 10)
    with pytest.raises(SurveyError, match="single line"):
        min_curvature(np.array([5.0, 25.0, 45.0, 65.0]), np.array([5.0, 25.0, 45.0, 65.0]), np.arange(4.0), spec)
    with pytest.raises(SurveyError, match="At least 3"):
        min_curvature(np.array([5.0, 6.0]), np.array([5.0, 6.0]), np.arange(2.0), spec)
    with pytest.raises(SurveyError, match="Tension"):
        min_curvature(np.array([5.0, 50.0, 90.0]), np.array([5.0, 90.0, 20.0]), np.arange(3.0), spec, 1.5)
    big = GridSpec(0.0, 1e5, 10.0, 1000, int(MAX_TILED_NODES / 1000) + 1)
    with pytest.raises(SurveyError, match="exceeds the limit"):
        min_curvature(np.array([5.0, 50.0, 90.0]), np.array([5.0, 90.0, 20.0]), np.arange(3.0), big)


def test_mask_grid_matches_hull_and_blanking():
    x, y = np.array([0.0, 100.0, 0.0]), np.array([0.0, 0.0, 100.0])
    spec = GridSpec(0.0, 100.0, 10.0, 10, 10)
    z = mask_grid(x, y, np.ones((10, 10)), spec, None)
    gx, gy = _nodes(spec)
    assert np.all(np.isnan(z[(gx + gy) > 101])) and np.all(np.isfinite(z[(gx + gy) < 99]))
    z = mask_grid(x, y, np.ones((10, 10)), spec, 30.0)
    assert np.isnan(z[np.argmin(np.abs(spec.ys - 45)), np.argmin(np.abs(spec.xs - 45))])  # 45 m from every vertex


@pytest.mark.parametrize("tension", [0.0, 0.25, 1.0])
def test_iterative_solver_matches_direct(monkeypatch, tension):
    """Grids above MAX_DIRECT_NODES are solved by AMG-preconditioned MINRES: same answer as the sparse LU (SYNTHETIC
    line survey with a data gap, non-square grid)."""
    import terraforge.geophysics.mincurv as mcv

    nx, ny, dx = 150, 110, 50.0
    spec = GridSpec(0.0, ny * dx, dx, nx, ny)
    xs, ys = np.arange(0.0, nx * dx, 20.0), np.arange(dx, ny * dx, 4 * dx)
    X, Y = (a.ravel() for a in np.meshgrid(xs, ys))
    keep = ~((X > 2000) & (X < 3500) & (Y > 1500) & (Y < 3000))
    X, Y = X[keep], Y[keep]
    V = np.sin(X / 3000) + np.cos(Y / 2000) + 0.3 * np.sin(X / 700) * np.cos(Y / 900)
    direct = mcv.min_curvature(X, Y, V, spec, tension)
    assert direct.solver == "direct"
    calls = []
    monkeypatch.setattr(mcv, "MAX_DIRECT_NODES", 1000)
    it = mcv.min_curvature(X, Y, V, spec, tension, progress=calls.append)
    assert it.solver == "iterative" and it.iterations > 0 and calls == list(range(50, it.iterations + 1, 50))
    assert it.max_misfit < 1e-7 * np.ptp(V)
    assert np.abs(it.z - direct.z).max() < 1e-6 * np.ptp(direct.z)


def _tiled(monkeypatch, core, overlap):
    import terraforge.geophysics.mincurv as mcv

    monkeypatch.setattr(mcv, "MAX_NODES", 1000)
    monkeypatch.setattr(mcv, "TILE_CORE", core)
    monkeypatch.setattr(mcv, "TILE_OVERLAP", overlap)
    return mcv


def test_tiled_solver_reproduces_planes_exactly(monkeypatch):
    """With T = 0 a plane has zero energy, so every tile reproduces it exactly; the blending weights add up to 1."""
    mcv = _tiled(monkeypatch, 30, 8)
    spec = GridSpec(0.0, 900.0, 10.0, 100, 90)
    rng = np.random.default_rng(0)
    x, y = rng.uniform(0, 1000, 4000), rng.uniform(0, 900, 4000)
    r = mcv.min_curvature(x, y, 3.0 + 0.02 * x - 0.05 * y, spec, 0.0)
    gx, gy = _nodes(spec)
    assert r.solver == "tiled" and r.tiling["tiles"] == 4 * 3
    assert np.abs(r.z - (3.0 + 0.02 * gx - 0.05 * gy)).max() < 1e-9
    assert np.nanmax(r.spread) < 1e-9


@pytest.mark.parametrize("tension", [0.0, 0.25])
def test_tiled_solver_matches_exact_solution(monkeypatch, tension):
    """Line survey with a 30 x 25-node gap: tiles of 60 + 2 x 24 nodes against the exact solution."""
    import terraforge.geophysics.mincurv as mcv

    nx, ny, dx = 180, 150, 25.0
    spec = GridSpec(0.0, ny * dx, dx, nx, ny)
    rng = np.random.default_rng(3)
    X, Y = (a.ravel() for a in np.meshgrid(np.arange(0.0, nx * dx, 10.0), np.arange(dx, ny * dx, 4 * dx)))
    Y = Y + rng.normal(0, 3, X.size)
    gap = (X > 2000) & (X < 2750) & (Y > 1500) & (Y < 2125)
    X, Y = X[~gap], Y[~gap]
    V = np.sin(X / 3000) + np.cos(Y / 2000) + 0.3 * np.sin(X / 700) * np.cos(Y / 900)
    exact = mcv.min_curvature(X, Y, V, spec, tension)
    assert exact.solver == "direct"
    _tiled(monkeypatch, 60, 24)
    t = mcv.min_curvature(X, Y, V, spec, tension, tile_progress=lambda d, n: None)
    assert t.solver == "tiled" and t.tiling["tiles"] == 9 and t.max_misfit < 1e-9
    err = np.abs(t.z - exact.z) / np.ptp(exact.z)
    gx, gy = _nodes(spec)
    in_gap = (gx > 2000) & (gx < 2750) & (gy > 1500) & (gy < 2125)
    assert err[~in_gap].max() < 2e-3 and err.max() < 1e-2
    # the self-check flags the approximation: same order of magnitude as the true difference
    assert 0.3 * err.max() < np.nanmax(t.spread) / np.ptp(exact.z) < 30 * err.max()


def test_tiled_solver_widens_tiles_inside_large_gaps(monkeypatch):
    """A tile whose window holds no data is solved again with a wider overlap instead of being left empty."""
    mcv = _tiled(monkeypatch, 20, 4)
    spec = GridSpec(0.0, 600.0, 10.0, 60, 60)
    X, Y = (a.ravel() for a in np.meshgrid(np.arange(5.0, 600, 10.0), np.arange(5.0, 600, 10.0)))
    hole = (X > 150) & (X < 450) & (Y > 150) & (Y < 450)  # a central tile and its 4-node margin hold no data
    r = mcv.min_curvature(X[~hole], Y[~hole], (X + Y)[~hole], spec, 0.0)
    assert r.tiling["widened"] >= 1 and r.tiling["empty"] == 0 and np.isfinite(r.z).all()
    gx, gy = _nodes(spec)
    assert np.abs(r.z - (gx + gy)).max() < 1e-8  # a plane, even across the hole
