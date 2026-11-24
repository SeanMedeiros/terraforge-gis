"""Gravity reductions (pure functions). Units: mGal (1 mGal = 1e-5 m/s^2), metres, g/cm^3.

Formulas
--------
* Normal gravity on the WGS 84 ellipsoid, Somigliana closed form (NIMA TR8350.2, eq. 4-1)::

      gamma(phi) = gamma_e (1 + k sin^2 phi) / sqrt(1 - e^2 sin^2 phi)
      gamma_e = 9.7803253359 m/s^2, k = 0.00193185265241, e^2 = 0.00669437999013

  phi is the GEODETIC latitude.
* Normal gravity at ellipsoidal height h, second-order (Hinze et al., 2005, eq. 5)::

      gamma_h = gamma - (0.3087691 - 0.0004398 sin^2 phi) h + 7.2125e-8 h^2   [mGal, h in m]

  The free-air anomaly is g_obs - gamma_h. With ORTHOMETRIC heights (above the geoid) and no geoid
  undulation, the result is the classical (geoidal) free-air anomaly; the difference (indirect effect,
  ~0.3086 mGal per metre of undulation) is reported as an assumption, never applied silently.
* Atmospheric correction (Hinze et al., 2005, eq. 4; Wenzel 1985): the normal field includes the
  atmosphere's mass, so ``delta_atm = 0.874 - 9.9e-5 h + 3.56e-9 h^2`` mGal is ADDED to the anomaly.
* Bouguer slab: 2 pi G rho h = 0.041936 rho h mGal (rho in g/cm^3, h in m; G = 6.67430e-11, CODATA 2018). The spherical-cap
  (Bullard B) curvature term is NOT applied (documented limitation).
* Terrain correction: sum of the vertical attraction of right rectangular prisms between the station
  elevation and the DEM surface (Nagy, 1966; Plouff, 1976 closed form), always positive: mass above
  the station pulls up, and the slab assumed mass in valleys below it. Complete Bouguer = simple
  Bouguer + TC.
* Instrument drift (relative meters): readings are scaled by the calibration factor and tied to a base
  station of known gravity by linear interpolation of the base readings in time:
  ``g(t) = g_base + c r(t) - c R_base(t)``. Readings outside the time span of the base occupations are
  NOT extrapolated (reported). Earth tides are not modelled (most modern meters apply them).

References
----------
NIMA (2000). TR8350.2: Department of Defense World Geodetic System 1984, 3rd ed.
Hinze, W.J. et al. (2005). New standards for reducing gravity data: the North American gravity
  database. Geophysics 70(4), J25-J32.
Nagy, D. (1966). The gravitational attraction of a right rectangular prism. Geophysics 31(2), 362-371.
Plouff, D. (1976). Gravity and magnetic fields of polygonal prisms and application to magnetic terrain
  corrections. Geophysics 41(4), 727-741.
Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications, §9.
"""

from __future__ import annotations

import math

import numpy as np

G = 6.67430e-11  # m^3 kg^-1 s^-2 (CODATA 2018)
SI_TO_MGAL = 1e5
GAMMA_E = 9.7803253359
K_SOMIGLIANA = 0.00193185265241
E2 = 0.00669437999013
BOUGUER_FACTOR = 2 * math.pi * G * 1000.0 * SI_TO_MGAL  # mGal per (g/cm^3 * m) = 0.0419...


class GravityError(ValueError):
    pass


def normal_gravity(lat_deg) -> np.ndarray:
    """WGS 84 normal gravity on the ellipsoid (mGal) at geodetic latitude."""
    s2 = np.sin(np.radians(np.asarray(lat_deg, dtype=float))) ** 2
    return GAMMA_E * (1 + K_SOMIGLIANA * s2) / np.sqrt(1 - E2 * s2) * SI_TO_MGAL


def height_correction(lat_deg, h) -> np.ndarray:
    """gamma_h - gamma (mGal, negative upward), second order in h (Hinze et al. 2005)."""
    s2 = np.sin(np.radians(np.asarray(lat_deg, dtype=float))) ** 2
    h = np.asarray(h, dtype=float)
    return -(0.3087691 - 0.0004398 * s2) * h + 7.2125e-8 * h**2


def atmospheric_correction(h) -> np.ndarray:
    h = np.asarray(h, dtype=float)
    return 0.874 - 9.9e-5 * h + 3.56e-9 * h**2


def bouguer_slab(h, density: float) -> np.ndarray:
    return BOUGUER_FACTOR * density * np.asarray(h, dtype=float)


# ------------------------------------------------------------------ prisms


def _kernel(x, y, z):
    r = np.sqrt(x * x + y * y + z * z)
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = np.where(x == 0, 0.0, x * np.log(np.maximum(y + r, 1e-300)))
        t2 = np.where(y == 0, 0.0, y * np.log(np.maximum(x + r, 1e-300)))
        t3 = np.where(z == 0, 0.0, z * np.arctan(x * y / np.where(z == 0, 1.0, z * r)))
    return t1 + t2 - t3


def prism_gz(x1, x2, y1, y2, z1, z2, density: float) -> np.ndarray:
    """Vertical attraction (mGal, positive DOWN) at the origin of a right prism with uniform density (g/cm^3).

    Coordinates relative to the station: x east, y north, z DOWN (z1 < z2). Vectorised over prisms.
    """
    x1, x2, y1, y2, z1, z2 = (np.asarray(a, dtype=float) for a in (x1, x2, y1, y2, z1, z2))
    tot = np.zeros(np.broadcast(x1, x2, y1, y2, z1, z2).shape)
    for i, x in enumerate((x1, x2)):
        for j, y in enumerate((y1, y2)):
            for k, z in enumerate((z1, z2)):
                sign = (-1) ** (i + j + k)
                tot = tot + sign * _kernel(x, y, z)
    # orientation: (-1)^(i+j+k) with index 0 = lower bound gives the attraction of mass below (+z) as positive
    return G * density * 1000.0 * tot * SI_TO_MGAL


def terrain_correction(dem: np.ndarray, x0: float, y1: float, cell: float, sx: np.ndarray, sy: np.ndarray, sz: np.ndarray,
                       density: float, r_inner: float = 1000.0, r_outer: float = 5000.0, outer_cell: float | None = None,
                       progress=None) -> tuple[np.ndarray, dict]:
    """Terrain correction (mGal, >= 0) at stations (sx, sy, elevation sz) from a north-up DEM.

    ``dem`` rows go south; (x0, y1) = west/north edge; ``cell`` = DEM cell size (m). Cells within
    ``r_inner`` use the DEM resolution; cells between ``r_inner`` and ``r_outer`` use the DEM block-averaged
    to ``outer_cell`` (default 4 cells). NaN DEM cells are skipped and counted.
    """
    if r_outer < r_inner:
        raise GravityError("Outer radius must be >= inner radius")
    dem = np.asarray(dem, dtype=float)
    ny, nx = dem.shape
    fac = max(1, int(round((outer_cell or 4 * cell) / cell)))
    # block-averaged DEM for the outer zone (NaN if any sub-cell is NaN)
    nyb, nxb = ny // fac, nx // fac
    coarse = dem[: nyb * fac, : nxb * fac].reshape(nyb, fac, nxb, fac).mean(axis=(1, 3)) if nyb and nxb else np.zeros((0, 0))
    ccell = cell * fac
    xs_f = x0 + (np.arange(nx) + 0.5) * cell
    ys_f = y1 - (np.arange(ny) + 0.5) * cell
    xs_c = x0 + (np.arange(nxb) + 0.5) * ccell
    ys_c = y1 - (np.arange(nyb) + 0.5) * ccell
    out = np.zeros(len(sx))
    skipped = 0
    for n, (px, py, pz) in enumerate(zip(sx, sy, sz)):
        total = 0.0
        for xs, ys, grid, c, rmin, rmax in ((xs_f, ys_f, dem, cell, -1.0, r_inner), (xs_c, ys_c, coarse, ccell, r_inner, r_outer)):
            if grid.size == 0 or rmax <= rmin:
                continue
            ci = np.where(np.abs(xs - px) <= rmax + c)[0]
            ri = np.where(np.abs(ys - py) <= rmax + c)[0]
            if not len(ci) or not len(ri):
                continue
            X, Y = np.meshgrid(xs[ci] - px, ys[ri] - py)
            H = grid[np.ix_(ri, ci)]
            d = np.hypot(X, Y)
            sel = (d <= rmax) & (d > rmin)
            nan = sel & ~np.isfinite(H)
            skipped += int(nan.sum())
            sel &= np.isfinite(H)
            X, Y, dh = X[sel], Y[sel], H[sel] - pz
            dh = np.where(np.abs(dh) < 1e-9, 0.0, dh)
            keep = dh != 0
            X, Y, dh = X[keep], Y[keep], dh[keep]
            if not len(dh):
                continue
            # z down: terrain above the station (dh > 0) spans z in [-dh, 0]; below spans [0, -dh]
            z1 = np.minimum(0.0, -dh)
            z2 = np.maximum(0.0, -dh)
            gz = prism_gz(X - c / 2, X + c / 2, Y - c / 2, Y + c / 2, z1, z2, density)
            total += float(np.sum(np.abs(gz)))
        out[n] = total
        if progress and n % 20 == 0:
            progress(n / max(1, len(sx)))
    return out, {"inner_radius_m": r_inner, "outer_radius_m": r_outer, "inner_cell_m": cell, "outer_cell_m": ccell, "skipped_nodata_cells": skipped}


# ------------------------------------------------------------------ drift


def drift_correct(t: np.ndarray, reading: np.ndarray, is_base: np.ndarray, base_g: float, calibration: float = 1.0) -> tuple[np.ndarray, dict]:
    """Observed gravity (mGal) from relative readings with linear drift between base occupations.

    Returns (g, info). Readings outside the [first, last] base time are NaN (no extrapolation).
    """
    t = np.asarray(t, dtype=float)
    r = np.asarray(reading, dtype=float) * calibration
    b = np.asarray(is_base, dtype=bool)
    if b.sum() < 2:
        raise GravityError("At least two base-station readings are needed for a drift correction")
    o = np.argsort(t[b], kind="stable")
    tb, rb = t[b][o], r[b][o]
    if np.any(np.diff(tb) <= 0):
        raise GravityError("Base readings must have distinct times")
    base_at = np.interp(t, tb, rb)
    g = base_g + r - base_at
    outside = (t < tb[0]) | (t > tb[-1]) | ~np.isfinite(t)
    g[outside] = np.nan
    rates = np.diff(rb) / np.diff(tb)
    return g, {"n_base_readings": int(b.sum()), "drift_rates_per_time_unit": [round(float(v), 6) for v in rates],
               "outside_base_span": int(outside.sum()), "calibration_factor": calibration}


__all__ = ["G", "GravityError", "normal_gravity", "height_correction", "atmospheric_correction", "bouguer_slab", "BOUGUER_FACTOR",
           "prism_gz", "terrain_correction", "drift_correct"]
