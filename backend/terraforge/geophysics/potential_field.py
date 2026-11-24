"""Potential-field (magnetic) grid operators in the wavenumber domain, and analytic reference fields.

Conventions
-----------
* Grids are north-up arrays: column index increases to the EAST, row index increases to the SOUTH.
  ``dx``, ``dy`` are positive cell sizes in metres.
* Coordinates: x = east, y = north; **z is positive DOWN** for derivatives (the usual geophysical
  convention: the first vertical derivative of a positive anomaly over a source is positive).
  Heights (continuation distances) are positive UP.
* Directions are given by inclination I (degrees, positive below the horizontal) and declination
  D (degrees clockwise from north). Unit vector (east, north, down) = (cos I sin D, cos I cos D, sin I).
* Wavenumbers k = 2*pi/wavelength (rad/m); |k| = sqrt(kx^2 + ky^2).

Wavenumber-domain filters (Blakely, 1995, ch. 12)
------------------------------------------------
* Upward continuation by h > 0:          exp(-|k| h)
* Downward continuation by h > 0:        exp(+|k| h)   (unstable; requires a low-pass, see below)
* n-th vertical derivative (z down):     |k|^n
* Horizontal derivatives:                i kx, i ky   (applied in the same padded domain)
* Phase/direction change (RTP, RTE):     (Theta_m' Theta_f') / (Theta_m Theta_f)
      Theta = n + i (l kx + m ky) / |k|    for the unit vector (l, m, n) = (east, north, down)
  RTP: target field and magnetisation vertical (Theta' = 1).  At low magnetic latitudes the
  denominator approaches zero for wavenumbers perpendicular to the declination and the filter
  amplifies noise strongly (a well-known instability; see e.g. MacLeod et al., 1993). The
  operator reports the maximum filter amplitude so the instability is visible.
* Analytic signal amplitude (3-D, Roest et al., 1992): sqrt(Tx^2 + Ty^2 + Tz^2).

Grid preparation for the FFT
----------------------------
1. NaN (blanked) cells are filled with the value of the nearest valid cell (temporary, for the
   transform only — they are set back to NaN in the output).
2. A least-squares plane is removed (and restored for operators that preserve the mean).
3. The grid is padded by even reflection (``pad_fraction`` of each dimension, at least 16 cells)
   to an FFT-friendly size, and a cosine taper brings the padded zone smoothly to zero.
Edge effects remain within roughly one source depth of the data edge; this is documented and
tested (interior comparisons only).

References
----------
Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications. Cambridge University Press.
Roest, W.R., Verhoef, J., Pilkington, M. (1992). Magnetic interpretation using the 3-D analytic signal.
  Geophysics 57(1), 116-125.
Baranov, V. (1957). A new method for interpretation of aeromagnetic maps: pseudo-gravimetric anomalies.
  Geophysics 22(2), 359-383.
MacLeod, I.N., Jones, K., Dai, T.F. (1993). 3-D analytic signal in the interpretation of total magnetic
  field data at low magnetic latitudes. Exploration Geophysics 24, 679-688.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import fft as sfft
from scipy import ndimage

MU0_4PI = 1e-7  # mu0 / (4 pi), T m / A


class PotentialFieldError(ValueError):
    pass


def unit_vector(inclination: float, declination: float) -> np.ndarray:
    """(east, north, down) unit vector of a direction (I positive down, D clockwise from north)."""
    i, d = math.radians(inclination), math.radians(declination)
    return np.array([math.cos(i) * math.sin(d), math.cos(i) * math.cos(d), math.sin(i)])


# ------------------------------------------------------------------ analytic references


def dipole_total_field_anomaly(x, y, z_obs, src: tuple[float, float, float], moment: float,
                               mag_dir: tuple[float, float], field_dir: tuple[float, float]) -> np.ndarray:
    """Total-field anomaly (nT) of a point dipole = uniformly magnetised sphere outside the sphere.

    ``x, y`` observation easting/northing (m), ``z_obs`` observation ELEVATION (m, up);
    ``src`` (x, y, elevation) of the centre; ``moment`` in A m^2; directions (I, D) in degrees.
    dT = B . F_hat (first-order approximation valid when |B| << |F|).
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    z_obs = np.broadcast_to(np.asarray(z_obs, dtype=float), x.shape)
    mh = unit_vector(*mag_dir)
    fh = unit_vector(*field_dir)
    m = moment * np.array([mh[0], mh[1], mh[2]])  # (e, n, down)
    # r from source to observation in (east, north, down)
    rx = x - src[0]
    ry = y - src[1]
    rz = -(z_obs - src[2])
    r = np.sqrt(rx * rx + ry * ry + rz * rz)
    if np.any(r == 0):
        raise PotentialFieldError("Observation at the dipole position")
    mdotr = (m[0] * rx + m[1] * ry + m[2] * rz) / r
    bx = MU0_4PI * (3 * mdotr * rx / r - m[0]) / r**3
    by = MU0_4PI * (3 * mdotr * ry / r - m[1]) / r**3
    bz = MU0_4PI * (3 * mdotr * rz / r - m[2]) / r**3
    return (bx * fh[0] + by * fh[1] + bz * fh[2]) * 1e9


def sphere_moment(radius: float, susceptibility: float, field_nt: float) -> float:
    """Induced moment (A m^2) of a sphere of small susceptibility in a field of ``field_nt``."""
    H = field_nt * 1e-9 / (4 * math.pi * 1e-7)
    return susceptibility * H * (4.0 / 3.0) * math.pi * radius**3


# ------------------------------------------------------------------ grid preparation


@dataclass
class Prepared:
    spec: np.ndarray  # FFT of the padded, detrended grid
    kx: np.ndarray  # (east) rad/m, broadcast shape (1, nx)
    ky: np.ndarray  # (north) rad/m, broadcast shape (ny, 1)
    k: np.ndarray
    shape: tuple[int, int]
    pad: tuple[int, int]
    trend: np.ndarray  # removed plane on the original grid
    mask: np.ndarray  # True where the input was NaN


def _fill_nearest(z: np.ndarray, mask: np.ndarray) -> np.ndarray:
    if not mask.any():
        return z
    if mask.all():
        raise PotentialFieldError("Grid has no valid values")
    idx = ndimage.distance_transform_edt(mask, return_distances=False, return_indices=True)
    return z[tuple(idx)]


def _plane(z: np.ndarray, valid: np.ndarray) -> np.ndarray:
    ny, nx = z.shape
    yy, xx = np.mgrid[0:ny, 0:nx].astype(float)
    A = np.column_stack([np.ones(valid.sum()), xx[valid], yy[valid]])
    c, *_ = np.linalg.lstsq(A, z[valid], rcond=None)
    return c[0] + c[1] * xx + c[2] * yy


def prepare(z: np.ndarray, dx: float, dy: float, pad_fraction: float = 0.5, detrend: bool = True) -> Prepared:
    if z.ndim != 2 or min(z.shape) < 4:
        raise PotentialFieldError("Grid must be 2-D and at least 4 x 4 cells")
    if not (dx > 0 and dy > 0):
        raise PotentialFieldError("Cell sizes must be positive")
    z = np.asarray(z, dtype=float)
    mask = ~np.isfinite(z)
    valid = ~mask
    if valid.sum() < 10:
        raise PotentialFieldError("Too few valid cells")
    trend = _plane(z, valid) if detrend else np.full(z.shape, float(np.nanmean(z)))
    zz = _fill_nearest(np.where(valid, z - trend, 0.0), mask)
    ny, nx = zz.shape
    py = max(16, int(math.ceil(ny * pad_fraction / 2)))
    px = max(16, int(math.ceil(nx * pad_fraction / 2)))
    Ny = sfft.next_fast_len(ny + 2 * py)
    Nx = sfft.next_fast_len(nx + 2 * px)
    py2, px2 = Ny - ny - py, Nx - nx - px
    padded = np.pad(zz, ((py, py2), (px, px2)), mode="reflect" if min(ny, nx) > max(py, py2, px, px2) else "symmetric")
    # cosine taper over the padded zone
    wy = np.ones(Ny)
    wy[:py] = 0.5 * (1 - np.cos(np.pi * np.arange(py) / py))
    wy[Ny - py2:] = 0.5 * (1 + np.cos(np.pi * (np.arange(py2) + 1) / py2))
    wx = np.ones(Nx)
    wx[:px] = 0.5 * (1 - np.cos(np.pi * np.arange(px) / px))
    wx[Nx - px2:] = 0.5 * (1 + np.cos(np.pi * (np.arange(px2) + 1) / px2))
    padded = padded * wy[:, None] * wx[None, :]
    spec = sfft.fft2(padded)
    kx = (2 * np.pi * sfft.fftfreq(Nx, dx))[None, :]
    # rows increase southward: the north wavenumber has the opposite sign of the row frequency
    ky = (-2 * np.pi * sfft.fftfreq(Ny, dy))[:, None]
    k = np.sqrt(kx**2 + ky**2)
    return Prepared(spec, kx, ky, k, (ny, nx), (py, px), trend, mask)


def _back(p: Prepared, filt: np.ndarray, keep_trend: bool) -> np.ndarray:
    out = np.real(sfft.ifft2(p.spec * filt))
    py, px = p.pad
    ny, nx = p.shape
    out = out[py:py + ny, px:px + nx]
    if keep_trend:
        out = out + p.trend
    out[p.mask] = np.nan
    return out


# ------------------------------------------------------------------ operators


def upward_continuation(z, dx, dy, height: float, **kw) -> np.ndarray:
    if height <= 0:
        raise PotentialFieldError("Upward continuation height must be > 0")
    p = prepare(z, dx, dy, **kw)
    # The removed plane is a harmonic (linear) function; it is not attenuated by continuation.
    return _back(p, np.exp(-p.k * height), keep_trend=True)


def downward_continuation(z, dx, dy, depth: float, cutoff_wavelength: float, **kw) -> tuple[np.ndarray, float]:
    """Downward continuation with a cosine low-pass rolling off from 1.5x to 1x ``cutoff_wavelength``.

    Returns (grid, maximum amplification applied). The amplification grows as exp(k h): noise at the
    shortest retained wavelength is multiplied by that factor.
    """
    if depth <= 0:
        raise PotentialFieldError("Downward continuation depth must be > 0")
    if cutoff_wavelength < 2 * max(dx, dy):
        raise PotentialFieldError("Cut-off wavelength must be at least two cells (Nyquist)")
    p = prepare(z, dx, dy, **kw)
    kc = 2 * np.pi / cutoff_wavelength
    k0 = kc / 1.5
    lp = np.where(p.k <= k0, 1.0, np.where(p.k >= kc, 0.0, 0.5 * (1 + np.cos(np.pi * (p.k - k0) / (kc - k0)))))
    filt = np.exp(p.k * depth) * lp
    return _back(p, filt, keep_trend=True), float(np.max(filt))


def vertical_derivative(z, dx, dy, order: int = 1, **kw) -> np.ndarray:
    """n-th vertical derivative, z positive down (units: input units / m^n)."""
    if order < 1 or order > 3:
        raise PotentialFieldError("Order must be 1, 2 or 3")
    p = prepare(z, dx, dy, **kw)
    out = _back(p, p.k**order, keep_trend=False)
    if order == 1:
        # the removed plane T = a + b x + c y has zero vertical derivative only if it is harmonic;
        # a plane is harmonic, so nothing to restore.
        pass
    return out


def horizontal_derivatives(z, dx, dy, **kw) -> tuple[np.ndarray, np.ndarray]:
    """(dT/dx east, dT/dy north), wavenumber domain, plane gradient restored."""
    p = prepare(z, dx, dy, **kw)
    gx = _back(p, 1j * p.kx, keep_trend=False)
    gy = _back(p, 1j * p.ky, keep_trend=False)
    # add the gradient of the removed plane (trend = c0 + c1*col + c2*row)
    ny, nx = p.shape
    if nx > 1:
        tgx = (p.trend[:, -1] - p.trend[:, 0]).mean() / ((nx - 1) * dx)
        gx = gx + tgx
    if ny > 1:
        tgy = -(p.trend[-1, :] - p.trend[0, :]).mean() / ((ny - 1) * dy)
        gy = gy + tgy
    return gx, gy


def analytic_signal(z, dx, dy, **kw) -> np.ndarray:
    gx, gy = horizontal_derivatives(z, dx, dy, **kw)
    gz = vertical_derivative(z, dx, dy, 1, **kw)
    return np.sqrt(gx**2 + gy**2 + gz**2)


def total_horizontal_gradient(z, dx, dy, **kw) -> np.ndarray:
    gx, gy = horizontal_derivatives(z, dx, dy, **kw)
    return np.hypot(gx, gy)


def _theta(p: Prepared, u: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        th = u[2] + 1j * (u[0] * p.kx + u[1] * p.ky) / p.k
    th[0, 0] = u[2] + 0j
    return th


def reduce_direction(z, dx, dy, field: tuple[float, float], magnetisation: tuple[float, float] | None,
                     target_field: tuple[float, float], target_magnetisation: tuple[float, float] | None = None,
                     **kw) -> tuple[np.ndarray, float]:
    """General phase transformation (Blakely 1995, eq. 12.31). Returns (grid, max |filter|).

    ``magnetisation`` None = induced (parallel to the field). RTP: target (90, 0).
    """
    m = magnetisation or field
    tm = target_magnetisation or target_field
    # Only the mean is removed: a planar regional has no defined magnetisation direction, and
    # removing it would discard part of the anomaly.
    kw.setdefault("detrend", False)
    p = prepare(z, dx, dy, **kw)
    th_f, th_m = _theta(p, unit_vector(*field)), _theta(p, unit_vector(*m))
    th_tf, th_tm = _theta(p, unit_vector(*target_field)), _theta(p, unit_vector(*tm))
    den = th_f * th_m
    with np.errstate(divide="ignore", invalid="ignore"):
        filt = np.where(np.abs(den) > 1e-12, th_tf * th_tm / den, 0.0)
    # the mean (k = 0) has no defined direction: keep it unchanged
    filt[0, 0] = 1.0
    amp = float(np.max(np.abs(filt)))
    return _back(p, filt, keep_trend=False) + np.nanmean(p.trend), amp


def polynomial_trend(z, order: int) -> np.ndarray:
    """Least-squares polynomial surface (order 0-3) in cell coordinates (regional field)."""
    if order < 0 or order > 3:
        raise PotentialFieldError("Order must be 0..3")
    z = np.asarray(z, dtype=float)
    valid = np.isfinite(z)
    ny, nx = z.shape
    yy, xx = np.mgrid[0:ny, 0:nx].astype(float)
    xs, ys = (xx - nx / 2) / max(nx, 1), (yy - ny / 2) / max(ny, 1)
    terms = [xs**i * ys**j for i in range(order + 1) for j in range(order + 1 - i)]
    A = np.column_stack([t[valid] for t in terms])
    c, *_ = np.linalg.lstsq(A, z[valid], rcond=None)
    out = sum(ci * t for ci, t in zip(c, terms))
    return np.where(valid, out, np.nan)


__all__ = [
    "PotentialFieldError", "unit_vector", "dipole_total_field_anomaly", "sphere_moment", "prepare",
    "upward_continuation", "downward_continuation", "vertical_derivative", "horizontal_derivatives",
    "analytic_signal", "total_horizontal_gradient", "reduce_direction", "polynomial_trend",
]
