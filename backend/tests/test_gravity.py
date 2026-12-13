"""Gravity reductions against published constants and closed-form references."""

import math

import numpy as np
import pytest

from terraforge.geophysics import gravity as gr


def test_normal_gravity_wgs84_reference_values():
    # NIMA TR8350.2, Table 3.4: gamma_e = 9.7803253359, gamma_p = 9.8321849378 m/s^2
    assert gr.normal_gravity(0.0) == pytest.approx(978032.53359, abs=1e-5)
    assert gr.normal_gravity(90.0) == pytest.approx(983218.49378, abs=1e-4)
    assert gr.normal_gravity(-30.0) == pytest.approx(gr.normal_gravity(30.0))
    # Somigliana's original form with the WGS 84 axes and polar gravity (independent of k and e^2 constants)
    a, b, ge, gp = 6378137.0, 6356752.314245, 9.7803253359, 9.8321849378
    for lat in (12.0, 45.0, -67.0):
        c2, s2 = math.cos(math.radians(lat)) ** 2, math.sin(math.radians(lat)) ** 2
        ref = (a * ge * c2 + b * gp * s2) / math.sqrt(a * a * c2 + b * b * s2) * 1e5
        assert gr.normal_gravity(lat) == pytest.approx(ref, abs=1e-4)


def test_height_correction_second_order():
    # Hinze et al. (2005): first-order term ~0.3086 mGal/m; at 45 deg, 1000 m:
    v = gr.height_correction(45.0, 1000.0)
    assert v == pytest.approx(-(0.3087691 - 0.0004398 * 0.5) * 1000 + 7.2125e-8 * 1e6, abs=1e-9)
    assert v == pytest.approx(-308.6, rel=1e-3)
    assert gr.height_correction(0.0, 0.0) == 0
    assert gr.atmospheric_correction(0.0) == pytest.approx(0.874)
    assert gr.atmospheric_correction(1000.0) == pytest.approx(0.874 - 0.099 + 0.00356)


def test_bouguer_slab_constant():
    assert gr.BOUGUER_FACTOR == pytest.approx(0.04193, rel=1e-3)  # textbook 0.04193 mGal per (g/cm3 m)
    assert gr.bouguer_slab(100.0, 2.67) == pytest.approx(11.196, abs=0.01)


def test_prism_sign_slab_limit_and_point_mass():
    # mass directly below the station attracts downward: positive
    assert gr.prism_gz(-10, 10, -10, 10, 5, 15, 2.67) > 0
    assert gr.prism_gz(-10, 10, -10, 10, -15, -5, 2.67) < 0
    # a very wide thin prism tends to the infinite slab 2 pi G rho t
    t = 10.0
    big = gr.prism_gz(-1e6, 1e6, -1e6, 1e6, 100, 100 + t, 2.67)
    assert float(big) == pytest.approx(gr.bouguer_slab(t, 2.67), rel=1e-3)
    # far away a 10 m cube behaves like a point mass G M z / r^3
    x0, z0 = 300.0, 400.0
    g = gr.prism_gz(x0 - 5, x0 + 5, -5, 5, z0 - 5, z0 + 5, 2.0)
    m = 2000.0 * 1000.0
    r = math.hypot(x0, z0)
    assert float(g) == pytest.approx(gr.G * m * z0 / r**3 * 1e5, rel=1e-4)
    # station on the prism edge/top face (singular terms) stays finite and equals half of the symmetric pair
    a = gr.prism_gz(-10, 0, -10, 10, 0, 20, 2.67)
    b = gr.prism_gz(-10, 10, -10, 10, 0, 20, 2.67)
    assert np.isfinite(a) and float(a) == pytest.approx(float(b) / 2, rel=1e-9)


def test_terrain_correction():
    cell = 25.0
    n = 161
    flat = np.full((n, n), 500.0)
    x0, y1 = 0.0, n * cell
    cx = cy = n * cell / 2
    tc, info = gr.terrain_correction(flat, x0, y1, cell, np.array([cx]), np.array([cy]), np.array([500.0]), 2.67, 500.0, 1500.0,
                                     curvature=False)
    assert tc[0] == 0 and info["skipped_nodata_cells"] == 0
    # one raised block (4 x 4 cells, +50 m) at 200 m east: TC = |attraction of that block| exactly
    dem = flat.copy()
    i0 = n // 2 - 2
    j0 = n // 2 + 8 - 2  # block centre 8 cells (200 m) east
    dem[i0:i0 + 4, j0:j0 + 4] += 50.0
    tc, _ = gr.terrain_correction(dem, x0, y1, cell, np.array([cx]), np.array([cy]), np.array([500.0]), 2.67, 1000.0, 1500.0,
                                 curvature=False)
    xs = x0 + (np.arange(n) + 0.5) * cell - cx
    ys = y1 - (np.arange(n) + 0.5) * cell - cy
    ref = gr.prism_gz(xs[j0] - cell / 2, xs[j0 + 3] + cell / 2, ys[i0 + 3] - cell / 2, ys[i0] + cell / 2, -50.0, 0.0, 2.67)
    assert tc[0] == pytest.approx(abs(float(ref)), rel=1e-9)
    # a valley (missing mass below the station) also gives a positive correction
    dem2 = flat.copy()
    dem2[i0:i0 + 4, j0:j0 + 4] -= 50.0
    tc2, _ = gr.terrain_correction(dem2, x0, y1, cell, np.array([cx]), np.array([cy]), np.array([500.0]), 2.67, 1000.0, 1500.0,
                                   curvature=False)
    assert tc2[0] > 0 and tc2[0] == pytest.approx(tc[0], rel=1e-9)  # symmetric about the station level
    # outer zone uses block-averaged cells; NaN cells are skipped and counted
    dem3 = flat.copy()
    dem3[:5, :5] = np.nan
    _, info = gr.terrain_correction(dem3, x0, y1, cell, np.array([cell * 3]), np.array([y1 - cell * 3]), np.array([500.0]), 2.67, 100.0, 300.0)
    assert info["skipped_nodata_cells"] > 0


def test_drift_correction_recovers_gravity():
    rng = np.random.default_rng(3)
    t = np.sort(rng.uniform(0, 8, 40))
    t = np.concatenate([[0.0], t, [8.0]])
    is_base = np.zeros(t.size, bool)
    is_base[[0, -1]] = True
    g_true = 978500.0 + rng.normal(0, 5, t.size)
    base_g = 978512.345
    g_true[is_base] = base_g
    drift = 0.04 * t  # mGal / h
    reading = (g_true - 978000.0 + drift) / 1.0002  # meter units with a calibration factor
    g, info = gr.drift_correct(t, reading, is_base, base_g, calibration=1.0002)
    assert np.allclose(g, g_true, atol=1e-6)
    assert info["drift_rates_per_time_unit"][0] == pytest.approx(0.04)
    g2, info2 = gr.drift_correct(np.append(t, 9.0), np.append(reading, 600.0), np.append(is_base, False), base_g, 1.0002)
    assert np.isnan(g2[-1]) and info2["outside_base_span"] == 1
    with pytest.raises(gr.GravityError):
        gr.drift_correct(t, reading, np.zeros(t.size, bool), base_g)
