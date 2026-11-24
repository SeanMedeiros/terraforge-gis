"""Magnetic grid operators validated against analytic dipole (sphere) fields.

All fields are computed analytically for a SYNTHETIC uniformly magnetised sphere; operators are compared
on the interior of the grid (edge effects of the FFT are documented and excluded).
"""

import numpy as np
import pytest

from terraforge.geophysics import potential_field as pf

DX = 50.0
N = 256
X0, Y0 = 500000.0, 7800000.0  # north-up grid: top-left corner
FIELD = (-35.0, -22.0)  # inclination, declination (southern Brazil-like, SYNTHETIC)
SRC = (X0 + N * DX / 2, Y0 - N * DX / 2, -600.0)
MOM = pf.sphere_moment(300.0, 0.05, 23000.0)


def coords():
    xs = X0 + (np.arange(N) + 0.5) * DX
    ys = Y0 - (np.arange(N) + 0.5) * DX
    return np.meshgrid(xs, ys)


def field(z_obs=0.0, mag=FIELD, fdir=FIELD, dxo=0.0, dyo=0.0):
    X, Y = coords()
    return pf.dipole_total_field_anomaly(X + dxo, Y + dyo, z_obs, SRC, MOM, mag, fdir)


INNER = (slice(N // 4, 3 * N // 4), slice(N // 4, 3 * N // 4))


def rel_err(a, b):
    a, b = a[INNER], b[INNER]
    return float(np.sqrt(np.mean((a - b) ** 2)) / np.sqrt(np.mean(b**2)))


def test_dipole_reference_sanity():
    # vertical field, vertical magnetisation: maximum straight above the source, value 2 m mu0/4pi / r^3
    t = field(0.0, (90, 0), (90, 0))
    i, j = np.unravel_index(np.argmax(t), t.shape)
    X, Y = coords()
    assert abs(X[i, j] - SRC[0]) <= DX and abs(Y[i, j] - SRC[1]) <= DX
    peak = pf.dipole_total_field_anomaly(SRC[0], SRC[1], 0.0, SRC, MOM, (90, 0), (90, 0))
    assert float(peak) == pytest.approx(2 * 1e-7 * MOM / 600.0**3 * 1e9, rel=1e-12)
    # moment of a 300 m sphere, k = 0.05 in 23000 nT
    assert MOM == pytest.approx(0.05 * 23000e-9 / (4e-7 * np.pi) * 4 / 3 * np.pi * 300**3, rel=1e-12)


def test_upward_continuation():
    out = pf.upward_continuation(field(0.0), DX, DX, 200.0)
    assert rel_err(out, field(200.0)) < 0.01


def test_downward_continuation_with_lowpass():
    obs = field(200.0)
    out, amp = pf.downward_continuation(obs, DX, DX, 200.0, cutoff_wavelength=4 * DX)
    assert rel_err(out, field(0.0)) < 0.03
    assert amp > 1.0
    with pytest.raises(pf.PotentialFieldError):
        pf.downward_continuation(obs, DX, DX, 200.0, cutoff_wavelength=DX)


def test_vertical_derivative_z_down():
    eps = 1.0
    ref = (field(-eps) - field(eps)) / (2 * eps)  # z down: elevation decreases
    out = pf.vertical_derivative(field(0.0), DX, DX, 1)
    assert rel_err(out, ref) < 0.02
    ref2 = (field(-eps) - 2 * field(0.0) + field(eps)) / eps**2
    assert rel_err(pf.vertical_derivative(field(0.0), DX, DX, 2), ref2) < 0.05


def test_horizontal_derivatives_orientation():
    eps = 1.0
    gx_ref = (field(dxo=eps) - field(dxo=-eps)) / (2 * eps)
    gy_ref = (field(dyo=eps) - field(dyo=-eps)) / (2 * eps)
    gx, gy = pf.horizontal_derivatives(field(0.0), DX, DX)
    assert rel_err(gx, gx_ref) < 0.02
    assert rel_err(gy, gy_ref) < 0.02  # north-positive despite rows increasing southward
    # an exact plane T = 2 E + 3 N
    X, Y = coords()
    gx, gy = pf.horizontal_derivatives(2 * (X - X0) + 3 * (Y - Y0), DX, DX)
    assert np.allclose(gx, 2, atol=1e-6) and np.allclose(gy, 3, atol=1e-6)


def test_analytic_signal():
    eps = 1.0
    gx = (field(dxo=eps) - field(dxo=-eps)) / (2 * eps)
    gy = (field(dyo=eps) - field(dyo=-eps)) / (2 * eps)
    gz = (field(-eps) - field(eps)) / (2 * eps)
    assert rel_err(pf.analytic_signal(field(0.0), DX, DX), np.sqrt(gx**2 + gy**2 + gz**2)) < 0.02


def test_reduction_to_pole_and_equator():
    obs = field(0.0)
    rtp, amp = pf.reduce_direction(obs, DX, DX, FIELD, None, (90.0, 0.0))
    assert rel_err(rtp, field(0.0, (90, 0), (90, 0))) < 0.02
    assert amp < 10  # |I| = 35 deg: moderate amplification
    rte, _ = pf.reduce_direction(obs, DX, DX, FIELD, None, (0.0, FIELD[1]))
    assert rel_err(rte, field(0.0, (0, FIELD[1]), (0, FIELD[1]))) < 0.02
    # remanent magnetisation with a different direction is handled when it is known
    obs_r = field(0.0, mag=(20.0, 150.0))
    rtp_r, _ = pf.reduce_direction(obs_r, DX, DX, FIELD, (20.0, 150.0), (90.0, 0.0))
    assert rel_err(rtp_r, field(0.0, (90, 0), (90, 0))) < 0.02


def test_rtp_low_latitude_amplification_is_reported():
    obs = field(0.0, (5.0, -22.0), (5.0, -22.0))
    _, amp = pf.reduce_direction(obs, DX, DX, (5.0, -22.0), None, (90.0, 0.0))
    assert amp > 100


def test_mask_preserved_and_trend_restored():
    t = field(0.0) + 30000.0
    X, Y = coords()
    t = t + 0.01 * (X - X0)  # linear regional
    t[100:110, 50:60] = np.nan
    up = pf.upward_continuation(t, DX, DX, 200.0)
    assert np.isnan(up[100:110, 50:60]).all() and np.isfinite(up[INNER][:10]).all()
    ref = field(200.0) + 30000.0 + 0.01 * (X - X0)
    assert np.nanmax(np.abs(up - ref)[INNER]) < 0.5  # nT
    reg = pf.polynomial_trend(t, 1)
    assert np.isnan(reg[105, 55])
    with pytest.raises(pf.PotentialFieldError):
        pf.upward_continuation(t, DX, DX, -1)
