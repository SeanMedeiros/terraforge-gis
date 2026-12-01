"""International Geomagnetic Reference Field, 14th generation (IGRF-14): synthesis of the main field and its secular
variation (pure functions).

Model
    V(r, theta, phi, t) = a * sum_{n=1..N} sum_{m=0..n} (a/r)^(n+1) [g_n^m(t) cos(m phi) + h_n^m(t) sin(m phi)] P_n^m(cos theta)
with a = 6371.2 km (the reference radius of the model, not the mean Earth radius), Schmidt semi-normalised associated
Legendre functions P_n^m, and B = -grad V. The coefficients are the IAGA file `data/igrf14coeffs.txt`, shipped
unmodified (CC BY 4.0, see data/README.md).

Time dependence (as in the IAGA reference program igrf14.f):
    1900.0 <= t < 2025.0: linear interpolation between the two enclosing 5-year models. Models before 1995.0 stop at
        degree 10, from 2000.0 at degree 13 (the degree 11-13 coefficients of the 1995.0 model are zero).
    2025.0 <= t <= 2035.0: g(2025.0) + SV * (t - 2025.0), SV being the predictive secular variation (degree 8). The
        model is intended for use up to 2030.0; later dates are computed with a warning.
    Secular variation: (g(next) - g(previous)) / 5 between models, the predictive SV after 2025.0.
Models 1945.0-2020.0 are definitive (DGRF); the others are not.

Coordinates
    Geodetic latitude / longitude and height in km above the WGS84 ellipsoid (the conversion to geocentric spherical
    coordinates uses the constants a^2 = 40680631.6 km^2, b^2 = 40408296.0 km^2 of the IAGA reference program), or
    geocentric spherical coordinates (radius in km). Components are returned in the frame of the input coordinates:
    X north, Y east, Z down (nT; nT/yr for the secular variation).

Elements: H = sqrt(X^2 + Y^2), F = sqrt(H^2 + Z^2), D = atan2(Y, X) (declination, east positive), I = atan2(Z, H)
(inclination, down positive).

Validation: tests/test_igrf.py compares this implementation with the IAGA/BGS reference Fortran program igrf14.f
(subroutine IGRF14SYN, compiled with gfortran) at 81 points spread over 1900-2030, all latitudes including the poles,
and heights from -1 to 600 km.

Limitations: IGRF describes the core field only, to spherical-harmonic degree 13 (wavelengths of thousands of
kilometres). Crustal anomalies (the target of a magnetic survey), the external field and its induced counterpart
(diurnal variation, storms) are not modelled. Its stated uncertainty is of the order of 10 nT for recent definitive
models and larger for older ones and for the 5-year predictive part (see the references). Heights are above the
ellipsoid: entering heights above sea level (geoid) instead shifts F by up to about 3 nT (geoid undulation up to
about 100 m times a vertical gradient of about 0.03 nT/m).

References: Beggan, C.D. et al. (2026). International geomagnetic reference field: the fourteenth generation. Earth,
Planets and Space 78, 127. https://doi.org/10.1186/s40623-025-02360-0. IAGA Division V, Working Group V-MOD (2024).
IGRF-14 coefficients, Zenodo, https://doi.org/10.5281/zenodo.14012302. Winch, D.E. et al. (2005). Geomagnetism and
Schmidt quasi-normalization. Geophys. J. Int. 160(2), 487-504 (normalisation).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

DATA_FILE = Path(__file__).resolve().parent / "data" / "igrf14coeffs.txt"
REFERENCE_RADIUS_KM = 6371.2
A2_KM2 = 40680631.6  # WGS84 equatorial radius squared, as in the IAGA reference program
B2_KM2 = 40408296.0  # WGS84 polar radius squared, as in the IAGA reference program
MIN_DATE = 1900.0
MAX_DATE = 2035.0
INTENDED_MAX_DATE = 2030.0
DEFINITIVE = (1945.0, 2020.0)
MODEL_NAME = "IGRF-14"
CHUNK = 20_000  # points per synthesis block (bounds the memory of the per-point coefficient arrays)


@dataclass(frozen=True)
class Coefficients:
    epochs: np.ndarray  # (E,) model epochs, 1900.0 ... 2025.0
    g: np.ndarray  # (E, N+1, N+1) g[e, n, m] nT
    h: np.ndarray  # (E, N+1, N+1)
    sv_g: np.ndarray  # (N+1, N+1) nT/yr, valid from the last epoch
    sv_h: np.ndarray
    nmax: int


@lru_cache(maxsize=1)
def load_coefficients(path: str | None = None) -> Coefficients:
    """Parse the IAGA coefficient file (columns: g/h n m, one column per epoch, last column SV)."""
    lines = Path(path or DATA_FILE).read_text(encoding="ascii").splitlines()
    header = next(ln for ln in lines if ln.startswith("g/h"))
    cols = header.split()
    epochs = np.array([float(c) for c in cols[3:-1]])
    rows = [ln.split() for ln in lines if ln[:2] in ("g ", "h ")]
    nmax = max(int(r[1]) for r in rows)
    e = len(epochs)
    g = np.zeros((e, nmax + 1, nmax + 1))
    h = np.zeros_like(g)
    sv_g = np.zeros((nmax + 1, nmax + 1))
    sv_h = np.zeros_like(sv_g)
    for r in rows:
        n, m = int(r[1]), int(r[2])
        vals = np.array([float(v) for v in r[3:]])
        if len(vals) != e + 1:
            raise ValueError(f"IGRF coefficient row {r[:3]} has {len(vals)} values, expected {e + 1}")
        (g if r[0] == "g" else h)[:, n, m] = vals[:e]
        (sv_g if r[0] == "g" else sv_h)[n, m] = vals[e]
    if np.any(np.diff(epochs) != 5.0):
        raise ValueError("IGRF epochs are expected every 5 years")
    return Coefficients(epochs, g, h, sv_g, sv_h, nmax)


def check_dates(dates) -> list[str]:
    """Raise for dates outside the model, return warnings for dates past its intended range."""
    d = np.atleast_1d(np.asarray(dates, dtype=float))
    if d.size == 0:
        return []
    if not np.all(np.isfinite(d)):
        raise ValueError("IGRF dates must be finite decimal years")
    if d.min() < MIN_DATE or d.max() > MAX_DATE:
        raise ValueError(f"IGRF-14 is defined from {MIN_DATE:.1f} to {MAX_DATE:.1f}; got {d.min():.3f} to {d.max():.3f}")
    warnings = []
    if d.max() > INTENDED_MAX_DATE:
        warnings.append(f"IGRF-14 is intended for use up to {INTENDED_MAX_DATE:.1f}; values for later dates are "
                        "extrapolated with the predictive secular variation and may be less accurate")
    return warnings


def coefficients_at(dates, coeffs: Coefficients | None = None, sv: bool = False):
    """Coefficient arrays (P, N+1, N+1) at each decimal-year date: the main field, or its secular variation."""
    c = coeffs or load_coefficients()
    d = np.atleast_1d(np.asarray(dates, dtype=float))
    check_dates(d)
    last = c.epochs[-1]
    idx = np.clip(np.floor((d - c.epochs[0]) / 5.0).astype(int), 0, len(c.epochs) - 2)
    frac = ((d - c.epochs[idx]) / 5.0)[:, None, None]
    after = (d >= last)[:, None, None]
    if sv:
        g = np.where(after, c.sv_g[None], (c.g[idx + 1] - c.g[idx]) / 5.0)
        h = np.where(after, c.sv_h[None], (c.h[idx + 1] - c.h[idx]) / 5.0)
    else:
        dt = (d - last)[:, None, None]
        g = np.where(after, c.g[-1][None] + c.sv_g[None] * dt, c.g[idx] + frac * (c.g[idx + 1] - c.g[idx]))
        h = np.where(after, c.h[-1][None] + c.sv_h[None] * dt, c.h[idx] + frac * (c.h[idx + 1] - c.h[idx]))
    return g, h


def geodetic_to_geocentric(lat_deg, height_km):
    """Geodetic latitude and height above the ellipsoid -> geocentric radius (km), colatitude (rad), and the
    cosine / sine of the angle between the geodetic and geocentric verticals (to rotate X and Z back)."""
    colat = np.radians(90.0 - np.asarray(lat_deg, dtype=float))
    alt = np.asarray(height_km, dtype=float)
    ct, st = np.cos(colat), np.sin(colat)
    one = A2_KM2 * st * st
    two = B2_KM2 * ct * ct
    three = one + two
    rho = np.sqrt(three)
    r = np.sqrt(alt * (alt + 2.0 * rho) + (A2_KM2 * one + B2_KM2 * two) / three)
    cd = (alt + rho) / r
    sd = (A2_KM2 - B2_KM2) / rho * ct * st / r
    ct_gc = ct * cd - st * sd
    st_gc = st * cd + ct * sd
    return r, np.arctan2(st_gc, ct_gc), cd, sd


def _synth(g, h, r, theta, phi, nmax):
    """Geocentric X (north), Y (east), Z (down) from per-point coefficient arrays (P, N+1, N+1)."""
    ct, st = np.cos(theta), np.sin(theta)
    npts = r.shape[0]
    P = np.zeros((nmax + 1, nmax + 1, npts))
    dP = np.zeros_like(P)
    P[0, 0] = 1.0
    if nmax >= 1:
        P[1, 1], dP[1, 1] = st, ct
    for m in range(2, nmax + 1):
        k = np.sqrt(1.0 - 0.5 / m)
        P[m, m] = k * st * P[m - 1, m - 1]
        dP[m, m] = k * (st * dP[m - 1, m - 1] + ct * P[m - 1, m - 1])
    for m in range(0, nmax + 1):
        for n in range(max(m + 1, 1), nmax + 1):
            one = np.sqrt(n * n - m * m)
            two = np.sqrt((n - 1) ** 2 - m * m) / one
            three = (2 * n - 1) / one
            P[n, m] = three * ct * P[n - 1, m] - (two * P[n - 2, m] if n >= 2 else 0.0)
            dP[n, m] = three * (ct * dP[n - 1, m] - st * P[n - 1, m]) - (two * dP[n - 2, m] if n >= 2 else 0.0)
    ratio = REFERENCE_RADIUS_KM / r
    pole = np.abs(st) < 1e-12
    st_safe = np.where(pole, 1.0, st)
    x = np.zeros(npts)
    y = np.zeros(npts)
    z = np.zeros(npts)
    for m in range(0, nmax + 1):
        cm, sm = np.cos(m * phi), np.sin(m * phi)
        for n in range(max(m, 1), nmax + 1):
            rr = ratio ** (n + 2)
            gnm, hnm = g[:, n, m] * rr, h[:, n, m] * rr
            t = gnm * cm + hnm * sm
            x += t * dP[n, m]
            z -= (n + 1) * t * P[n, m]
            if m:
                over_st = np.where(pole, dP[n, m] * ct, m * P[n, m] / st_safe)
                y += (gnm * sm - hnm * cm) * over_st
    return x, y, z


@dataclass
class FieldResult:
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    f: np.ndarray
    h: np.ndarray
    d: np.ndarray  # degrees, east positive
    i: np.ndarray  # degrees, down positive
    warnings: list[str]

    def as_dict(self, index: int = 0) -> dict:
        return {k: float(getattr(self, k)[index]) for k in ("x", "y", "z", "f", "h", "d", "i")}


def _elements(x, y, z, warnings):
    hh = np.hypot(x, y)
    return FieldResult(x, y, z, np.sqrt(hh * hh + z * z), hh, np.degrees(np.arctan2(y, x)),
                       np.degrees(np.arctan2(z, hh)), warnings)


def components(lat_deg, lon_deg, height_km, dates, geodetic: bool = True, sv: bool = False,
               coeffs: Coefficients | None = None):
    """X, Y, Z (nT, or nT/yr with sv=True) at each point. With geodetic=False, `lat_deg` is the geocentric latitude
    and `height_km` the geocentric radius in km. Inputs broadcast together."""
    c = coeffs or load_coefficients()
    lat, lon, hgt, dts = np.broadcast_arrays(*(np.atleast_1d(np.asarray(v, dtype=float))
                                               for v in (lat_deg, lon_deg, height_km, dates)))
    lat, lon, hgt, dts = (a.ravel() for a in (lat, lon, hgt, dts))
    if np.any(~np.isfinite(lat) | ~np.isfinite(lon) | ~np.isfinite(hgt)):
        raise ValueError("IGRF positions must be finite")
    if np.any(np.abs(lat) > 90.0):
        raise ValueError("latitude must be within [-90, 90] degrees")
    warnings = check_dates(dts)
    if geodetic:
        r, theta, cd, sd = geodetic_to_geocentric(lat, hgt)
    else:
        if np.any(hgt < 3485.0):
            raise ValueError("geocentric radius must exceed 3485 km (the core-mantle boundary)")
        r, theta, cd, sd = hgt, np.radians(90.0 - lat), np.ones_like(lat), np.zeros_like(lat)
    udates, inv = np.unique(dts, return_inverse=True)
    gu, hu = coefficients_at(udates, c, sv=sv)
    phi = np.radians(lon)
    x, y, z = np.empty_like(r), np.empty_like(r), np.empty_like(r)
    for s0 in range(0, r.size, CHUNK):
        sl = slice(s0, s0 + CHUNK)
        x[sl], y[sl], z[sl] = _synth(gu[inv[sl]], hu[inv[sl]], r[sl], theta[sl], phi[sl], c.nmax)
    return x * cd + z * sd, y, z * cd - x * sd, warnings


def field(lat_deg, lon_deg, height_km, dates, geodetic: bool = True) -> FieldResult:
    """Main-field components and elements (D, I, H, F) at each point."""
    x, y, z, warnings = components(lat_deg, lon_deg, height_km, dates, geodetic)
    return _elements(x, y, z, warnings)


def secular_variation(lat_deg, lon_deg, height_km, dates, geodetic: bool = True) -> dict:
    """Rates of change: dX, dY, dZ, dH, dF in nT/yr; dD, dI in arc-minutes per year."""
    x, y, z, _ = components(lat_deg, lon_deg, height_km, dates, geodetic)
    dx, dy, dz, _ = components(lat_deg, lon_deg, height_km, dates, geodetic, sv=True)
    hh = np.hypot(x, y)
    f = np.sqrt(hh * hh + z * z)
    dh = (x * dx + y * dy) / hh
    rad_to_min = 60.0 * 180.0 / np.pi
    return {"x": dx, "y": dy, "z": dz, "h": dh, "f": (x * dx + y * dy + z * dz) / f,
            "d": (x * dy - y * dx) / (hh * hh) * rad_to_min, "i": (hh * dz - z * dh) / (f * f) * rad_to_min}


def is_definitive(date: float) -> bool:
    return DEFINITIVE[0] <= date <= DEFINITIVE[1]


def decimal_year(value) -> float:
    """Decimal year from a datetime/date/ISO string (fraction of the year elapsed, leap years respected)."""
    import pandas as pd

    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    start = pd.Timestamp(year=ts.year, month=1, day=1)
    end = pd.Timestamp(year=ts.year + 1, month=1, day=1)
    return ts.year + (ts - start) / (end - start)


def parse_date(value) -> float:
    """Decimal year from a number, a numeric string ('2024.62') or an ISO date / date-time string."""
    if isinstance(value, (int, float, np.floating, np.integer)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return decimal_year(text)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Not a date: {value!r} (use a decimal year such as 2024.62 or an ISO date such as 2024-08-14)") from exc
