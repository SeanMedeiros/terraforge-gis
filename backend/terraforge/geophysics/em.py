"""Electromagnetics: half-space responses and apparent conductivity / resistivity (pure functions).

Quasi-static fields, SI units, time dependence e^{+iωt}, μ = μ0 everywhere (no magnetic susceptibility),
γ² = iωμ0σ. Responses are dimensionless secondary/primary ratios (FDEM) or the magnetic-moment-normalised
step-off impulse response |∂Bz/∂t| / m in T/(s·A·m²) = V/(A·m⁴) per unit receiver area (TDEM).

FDEM, horizontal coplanar loops (HCP; vertical dipoles), separation r, both coils at height h:
    Hs/Hp = −r³ ∫₀^∞ r_TE(λ) λ² e^{−2λh} J0(λr) dλ,   r_TE = (λ − u)/(λ + u),  u = √(λ² + γ²)
(Ward & Hohmann 1988, eq. 4.46 with the free-space field Hp = −m/(4πr³) in the plane of the dipole).
At h = 0 the closed form is Hz/Hp = 2/(γr)² [9 − (9 + 9γr + 4γ²r² + γ³r³) e^{−γr}] (W&H eq. 4.69), so
Hs/Hp = Hz/Hp − 1. The integral is evaluated with Key's (2009) 201-point digital filter (libdlf).

Low induction number (McNeill 1980, TN-6): for B = r/δ ≪ 1, Hs/Hp ≈ iωμ0σr²/4, so
    σa = 4 Q / (ωμ0 r²)          (Q = quadrature part of Hs/Hp, as a fraction)
valid for HCP and VCP at the surface. B is reported; above ~0.3 the LIN value underestimates σ.

TDEM, central loop of radius a on a half-space, step-off current (W&H eq. 4.98):
    ∂Bz/∂t = −(I/(σ a³)) [3 erf(θa) − (2/√π) θa (3 + 2θ²a²) e^{−θ²a²}],   θ = √(μ0σ/(4t))
Late-time limit (θa → 0): |∂Bz/∂t|/m = μ0^{5/2} σ^{3/2} / (20 π^{3/2} t^{5/2}), m = Iπa², hence
    ρa(late) = μ0/(4πt) · [2μ0 / (5 t η)]^{2/3},   η = |∂Bz/∂t|/m    (Spies & Frischknecht 1991, eq. 4.45)
The exact response is not monotonic in σ at fixed t (early- and late-time branches). The "half-space" option
solves the exact formula on the late-time branch only (θa below the maximum of the response) and returns NaN
where no late-branch solution exists (Spies & Eggers 1986).

References
----------
Ward, S.H. & Hohmann, G.W. (1988). Electromagnetic theory for geophysical applications. In Nabighian (ed.),
    Electromagnetic Methods in Applied Geophysics, Vol. 1, SEG, 131-311.
McNeill, J.D. (1980). Electromagnetic terrain conductivity measurement at low induction numbers. Geonics TN-6.
Spies, B.R. & Frischknecht, F.C. (1991). Electromagnetic sounding. In Nabighian (ed.), Vol. 2, 285-425.
Spies, B.R. & Eggers, D.E. (1986). The use and misuse of apparent resistivity in electromagnetic methods.
    Geophysics 51(7), 1462-1471.
Key, K. (2009). 1D inversion of multicomponent, multifrequency marine CSEM data. Geophysics 74(2), F9-F20.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import optimize, special

MU0 = 4e-7 * math.pi

FDEM_UNITS = {"ppm": 1e-6, "ppt": 1e-3, "percent": 1e-2, "fraction": 1.0}
TDEM_UNITS = {"V/(A·m⁴)": 1.0, "µV/(A·m⁴)": 1e-6, "nV/(A·m⁴)": 1e-9, "pV/(A·m⁴)": 1e-12}


class EMError(ValueError):
    pass


# ------------------------------------------------------------------ FDEM

def _filter():
    import libdlf

    base, j0, _j1 = libdlf.hankel.key_201_2009()
    return np.asarray(base, float), np.asarray(j0, float)


def hcp_halfspace(sigma: float, f: float, r: float, h: float = 0.0) -> complex:
    """Hs/Hp for horizontal coplanar coils at height h over a homogeneous half-space (digital filter)."""
    if sigma < 0 or f <= 0 or r <= 0 or h < 0:
        raise EMError("Need σ ≥ 0, f > 0, r > 0, h ≥ 0")
    base, j0 = _filter()
    lam = base / r
    u = np.sqrt(lam ** 2 + 1j * 2 * math.pi * f * MU0 * sigma)
    rte = (lam - u) / (lam + u)
    integral = np.sum(rte * lam ** 2 * np.exp(-2 * lam * h) * j0) / r
    return complex(-r ** 3 * integral)


def _filter_j1():
    import libdlf

    base, _j0, j1 = libdlf.hankel.key_201_2009()
    return np.asarray(base, float), np.asarray(j1, float)


def r_te(lam, f: float, sigma, thick=(), chi=None):
    """TE reflection coefficient of a layered earth at the surface (Ward & Hohmann 1988, eqs. 4.120-4.122),
    with layer magnetic permeabilities μ_k = μ0 (1 + χ_k). ``sigma`` (S/m) and ``chi`` have one value per layer, the
    last being the basal half-space; ``thick`` the thicknesses of the upper layers (m)."""
    sigma = np.atleast_1d(np.asarray(sigma, float))
    thick = np.atleast_1d(np.asarray(thick, float))
    chi = np.zeros_like(sigma) if chi is None else np.atleast_1d(np.asarray(chi, float))
    if len(thick) != len(sigma) - 1 or len(chi) != len(sigma):
        raise EMError("Need len(thick) = len(sigma) − 1 and len(chi) = len(sigma)")
    w = 2 * math.pi * f
    mu = MU0 * (1 + chi)
    u = [np.sqrt(lam ** 2 + 1j * w * mu[k] * sigma[k]) for k in range(len(sigma))]
    y = u[-1] / mu[-1]  # admittance of the basal half-space, then up through the layers
    for k in range(len(sigma) - 2, -1, -1):
        yk = u[k] / mu[k]
        t = np.tanh(u[k] * thick[k])
        y = yk * (y + yk * t) / (yk + y * t)
    y0 = lam / MU0
    return (y0 - y) / (y0 + y)


def fdem_layered(f: float, r: float, h: float, sigma, thick=(), chi=None, coil: str = "HCP") -> complex:
    """Hs/Hp of a coil pair at height h over a layered earth (digital filter, Key 2009).

    HCP (vertical dipoles):  Hs/Hp = −r³ ∫ r_TE λ² e^{−2λh} J0(λr) dλ
    VCP (horizontal dipoles, broadside): Hs/Hp = −r² ∫ r_TE λ e^{−2λh} J1(λr) dλ
    (Ward & Hohmann 1988, eqs. 4.46-4.47; the primary fields are −m/(4πr³) for both geometries)."""
    if f <= 0 or r <= 0 or h < 0:
        raise EMError("Need f > 0, r > 0, h ≥ 0")
    if coil == "HCP":
        base, j = _filter()
        lam = base / r
        return complex(-r ** 3 * np.sum(r_te(lam, f, sigma, thick, chi) * lam ** 2 * np.exp(-2 * lam * h) * j) / r)
    if coil == "VCP":
        base, j = _filter_j1()
        lam = base / r
        return complex(-r ** 2 * np.sum(r_te(lam, f, sigma, thick, chi) * lam * np.exp(-2 * lam * h) * j) / r)
    raise EMError(f"Unknown coil orientation {coil}")


_HCP_SERIES = [(2, 1 / 4), (3, -4 / 15), (4, 1 / 8), (5, -4 / 105), (6, 5 / 576), (7, -1 / 630), (8, 7 / 28800), (9, -1 / 31185),
               (10, 1 / 268800), (11, -1 / 2594592), (12, 11 / 304819200), (13, -1 / 324324000)]


def hcp_halfspace_closed(sigma: float, f: float, r: float) -> complex:
    """Closed-form Hs/Hp for HCP coils on the surface of a half-space (Ward & Hohmann 1988, eq. 4.69)."""
    g = np.sqrt(1j * 2 * math.pi * f * MU0 * sigma) * r
    if abs(g) < 0.5:  # exact Taylor series (avoids cancellation): g²/4 − 4g³/15 + g⁴/8 − 4g⁵/105 + …
        return complex(sum(c * g ** n for n, c in _HCP_SERIES))
    return complex(2 / g ** 2 * (9 - (9 + 9 * g + 4 * g ** 2 + g ** 3) * np.exp(-g)) - 1)


def induction_number(sigma, f, r):
    """B = r/δ with δ = √(2/(ωμ0σ))."""
    sigma = np.asarray(sigma, float)
    with np.errstate(invalid="ignore"):
        return r * np.sqrt(2 * math.pi * f * MU0 * np.clip(sigma, 0, None) / 2)


def fdem_lin_sigma(q, f: float, r: float):
    """McNeill low-induction-number apparent conductivity (S/m) from the quadrature ratio (fraction)."""
    return 4 * np.asarray(q, float) / (2 * math.pi * f * MU0 * r ** 2)


def halfspace_q(sigma: float, f: float, r: float, h: float, coil: str = "HCP") -> float:
    """Quadrature of Hs/Hp over a homogeneous half-space for HCP or VCP coils at height h."""
    return hcp_halfspace(sigma, f, r, h).imag if coil == "HCP" else fdem_layered(f, r, h, [sigma], (), None, coil).imag


def _q_peak(f: float, r: float, h: float, coil: str = "HCP") -> float:
    s = np.logspace(-5, 3, 161)
    q = np.array([halfspace_q(v, f, r, h, coil) for v in s])
    return float(s[int(np.argmax(q))])


def fdem_halfspace_sigma(q, f: float, r: float, h: float = 0.0, h_values=None, coil: str = "HCP"):
    """Half-space apparent conductivity (S/m) from the quadrature ratio of HCP or VCP coils, on the rising branch of
    Q(σ).

    ``h_values`` (per sample heights) overrides ``h``. Returns NaN where Q ≤ 0 or above the branch maximum."""
    q = np.atleast_1d(np.asarray(q, float))
    hs = np.full(q.shape, float(h)) if h_values is None else np.asarray(h_values, float)
    out = np.full(q.shape, np.nan)
    cache: dict[float, tuple[float, float]] = {}
    for i, (qi, hi) in enumerate(zip(q, hs)):
        if not (np.isfinite(qi) and np.isfinite(hi)) or qi <= 0 or hi < 0:
            continue
        key = round(float(hi), 2)
        if key not in cache:
            sp = _q_peak(f, r, key, coil)
            cache[key] = (sp, halfspace_q(sp, f, r, key, coil))
        sp, qmax = cache[key]
        if qi >= qmax:
            continue
        lo = 1e-7
        fun = lambda s: halfspace_q(s, f, r, key, coil) - qi  # noqa: E731
        if fun(lo) > 0:
            continue
        out[i] = optimize.brentq(fun, lo, sp, xtol=1e-12, rtol=1e-10)
    return out


# ------------------------------------------------------------------ TDEM

def _central_shape(x):
    """F(x) = 3 erf(x) − (2/√π) x (3 + 2x²) e^{−x²}.

    Since F'(x) = (8/√π) x⁴ e^{−x²}, F(x) = 3 P(5/2, x²) (regularised lower incomplete gamma), which is evaluated
    without the catastrophic cancellation of the erf form at small x (late times)."""
    x = np.asarray(x, float)
    return 3 * special.gammainc(2.5, x * x)


def central_loop_dbdt(sigma, t, a: float):
    """|∂Bz/∂t| / m (V/(A·m⁴)) at the centre of a loop of radius a on a half-space, step-off."""
    sigma = np.asarray(sigma, float)
    t = np.asarray(t, float)
    x = np.sqrt(MU0 * sigma / (4 * t)) * a
    return _central_shape(x) / (sigma * a ** 3) / (math.pi * a ** 2)


def tdem_late_time_rho(eta, t):
    """Late-time apparent resistivity (Ω·m) from η = |∂Bz/∂t|/m (V/(A·m⁴)) at time t (s)."""
    eta = np.asarray(eta, float)
    t = np.asarray(t, float)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = MU0 / (4 * math.pi * t) * (2 * MU0 / (5 * t * eta)) ** (2 / 3)
    return np.where(eta > 0, r, np.nan)


_X_PEAK = None


def _x_peak() -> float:
    """θa maximising the response at fixed t and a (as a function of σ): F(x)/x² with σ ∝ x²."""
    global _X_PEAK
    if _X_PEAK is None:
        res = optimize.minimize_scalar(lambda x: -float(_central_shape(np.array([x]))[0]) / x ** 2, bounds=(0.05, 5), method="bounded",
                                       options={"xatol": 1e-10})
        _X_PEAK = float(res.x)
    return _X_PEAK


def tdem_halfspace_rho(eta, t, a: float):
    """Exact half-space apparent resistivity (Ω·m) on the late-time branch; NaN where no late-branch solution exists."""
    eta = np.atleast_1d(np.asarray(eta, float))
    t = np.broadcast_to(np.asarray(t, float), eta.shape)
    xp = _x_peak()
    out = np.full(eta.shape, np.nan)
    for i, (e, ti) in enumerate(zip(eta, t)):
        if not (np.isfinite(e) and e > 0 and ti > 0):
            continue
        # σ = 4 t x² / (μ0 a²); η(x) = F(x) μ0 / (4 t x² π a³)
        k = MU0 / (4 * ti * math.pi * a ** 3)
        fun = lambda x: k * float(_central_shape(np.array([x]))[0]) / x ** 2 - e  # noqa: E731
        lo = 1e-4
        if fun(xp) < 0 or fun(lo) > 0:
            continue
        x = optimize.brentq(fun, lo, xp, xtol=1e-14, rtol=1e-12)
        out[i] = MU0 * a ** 2 / (4 * ti * x ** 2)
    return out


def loop_radius(side_m: float | None = None, area_m2: float | None = None, radius_m: float | None = None) -> float:
    """Radius of the circular loop with the same area (square loops: a = side/√π)."""
    if radius_m:
        return float(radius_m)
    if area_m2:
        return math.sqrt(area_m2 / math.pi)
    if side_m:
        return side_m / math.sqrt(math.pi)
    raise EMError("Give the transmitter loop radius, side or area")


__all__ = ["MU0", "FDEM_UNITS", "TDEM_UNITS", "EMError", "hcp_halfspace", "hcp_halfspace_closed", "induction_number",
           "fdem_lin_sigma", "fdem_halfspace_sigma", "central_loop_dbdt", "tdem_late_time_rho", "tdem_halfspace_rho", "loop_radius"]
