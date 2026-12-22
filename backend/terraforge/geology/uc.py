"""Uniform conditioning: recoverable resources of selective mining units within kriged panels — pure functions.

A panel V (a large block) is estimated by ordinary kriging, Z*_V. Mining selects much smaller units v (SMUs), whose
grades inside the panel are unknown. Uniform conditioning (UC) gives, for each panel, the expected proportion of its
SMUs above a cut-off and their metal, *conditional on the panel estimate*, within the discrete Gaussian model (DGM) of
:mod:`terraforge.geology.support`:

* point anamorphosis Z = φ(Y) = Σ φ_n η_n(Y) (Hermite expansion of the declustered data);
* SMU grades Z_v = φ_r(Y_v) = Σ φ_n r^n η_n(Y_v), with the support coefficient r from Var(Z_v) = Var(Z) − γ̄(v, v);
* kriged panel grades Z*_V = φ_s(Y*_V) = Σ φ_n s^n η_n(Y*_V), with s from Var(Z*_V);
* (Y_v, Y*_V) bivariate standard normal with correlation ρ = s / r.

The correlation follows from two assumptions (Rivoirard 1994; Neufeld & Deutsch 2005): v is uniformly
located within V (so Cov(Z_v, Z_V) = Var(Z_V), hence corr(Y_v, Y_V) = r_V / r), and the panel estimate is conditionally
unbiased, E[Z_V | Z*_V] = Z*_V (so corr(Y_V, Y*_V) = s / r_V). Then, for a panel with Y*_V = y* = φ_s⁻¹(Z*_V) and a
cut-off z_c = φ_r(y_c),

    T(z_c) = P(Y_v ≥ y_c | y*) = Φ((ρ y* − y_c) / √(1 − ρ²)),
    Q(z_c) = E[φ_r(Y_v) 1{Y_v ≥ y_c} | y*] = ∫_{u_c}^{∞} φ_r(ρ y* + √(1 − ρ²) u) g(u) du,
    m(z_c) = Q / T,

T and Q being fractions of the panel's tonnage (constant density). Q is the upper tail, from u_c = (y_c − ρ y*)/√(1 − ρ²)
to 8, of a trapezoid integral on 3 201 nodes of u ∈ [−8, 8] (shared by all cut-offs, so Q never increases with the
cut-off). φ_r and φ_s are tabulated from the step anamorphosis exactly,
φ_r(y) = E[φ(r y + √(1 − r²) U)] (:func:`block_table`): the truncated Hermite sum is only used for r, s and the
variances, because it diverges in the tails when r is close to 1.

Two identities check the computation and are tested: at a cut-off below all grades Q = Σ φ_n (rρ)^n η_n(y*) = φ_s(y*)
= Z*_V (the panel estimate is returned: conditional unbiasedness), and averaging T and Q over Y*_V ~ N(0, 1) gives
the global DGM grade–tonnage curve of the SMUs.

Var(Z*_V) is taken from the panel estimates themselves (their experimental variance) or from the kriging:
Var(Z*_V) = Var(Z_V) − mean σ²_K, which holds when Cov(Z_V, Z*_V) = Var(Z*_V) (no Lagrange term). The consistency
s ≤ r_V ≤ r is checked.

Limitations: ideal selection on true SMU grades (no information effect); the panel estimate must be close to
conditionally unbiased (slopes of regression near 1) for the result to hold; the DGM is a model (one anamorphosis,
bi-Gaussian SMU/panel relation, one support coefficient for the whole domain).

References: Rivoirard, J. (1994). *Introduction to Disjunctive Kriging and Non-Linear Geostatistics*. Oxford. —
Remacre, A.Z. (1989). Uniform conditioning versus indicator kriging. In Armstrong, M. (ed.), *Geostatistics*,
vol. 4. Kluwer. — Neufeld, C., Deutsch, C.V. (2005). Calculating recoverable reserves with uniform
conditioning. *Proc. IAMG'05*, vol. 2, 1065–1070. — Chilès, J.-P., Delfiner, P. (2012). *Geostatistics: Modeling
Spatial Uncertainty*, 2nd ed., ch. 6. Wiley. (The method goes back to Matheron, 1974.)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.special import ndtr

from .support import Y_GRID, Anamorphosis, SupportError, block_phi

U_MAX = 8.0
CORE = np.abs(Y_GRID) <= 6.0  # where inversion happens: Φ(±6) leaves 1e-9 of the mass outside


@dataclass
class UCResult:
    tonnage: np.ndarray  # (n_panels, n_cutoffs) fraction of each panel's tonnage above the cut-off
    metal: np.ndarray  # (n_panels, n_cutoffs) metal per unit of panel tonnage
    grade: np.ndarray  # (n_panels, n_cutoffs) mean grade above the cut-off (NaN where T ≈ 0)
    y_star: np.ndarray  # Gaussian value of each panel estimate
    clipped_low: int  # panel estimates below the range of φ_s (set to its minimum)
    clipped_high: int
    rho: float
    y_cut: list[float] = field(default_factory=list)


def _monotone(f: np.ndarray) -> np.ndarray:
    """Non-decreasing version of a tabulated anamorphosis (a truncated expansion can wiggle at the extremes)."""
    return np.maximum.accumulate(f)


def block_table(an: Anamorphosis, r: float, chunk: int = 2000) -> np.ndarray:
    """φ_r on Y_GRID.

    For an empirical anamorphosis (a step function φ(x) = z_0 + Σ_j Δ_j 1{x ≥ b_j}) the block transform is computed
    exactly, φ_r(y) = E[φ(r y + √(1 − r²) U)] = z_0 + Σ_j Δ_j Φ((r y − b_j)/√(1 − r²)) — the integral form of
    Σ_n φ_n rⁿ ηₙ(y) (Mehler's formula). It is monotone and stays within the data range for every y, whereas a
    truncated Hermite sum diverges in the tails when r is close to 1. Without the step function (an anamorphosis
    given by its coefficients), the Hermite sum is used on |y| ≤ 6, made monotone there and held constant beyond.
    """
    if an.bounds is not None and an.jumps is not None:
        if r >= 1.0 - 1e-12:  # the step function itself
            levels = an.zmin + np.concatenate([[0.0], np.cumsum(an.jumps)])
            return levels[np.searchsorted(an.bounds, Y_GRID, side="right")]
        sig = math.sqrt(1.0 - r * r)
        out = np.empty_like(Y_GRID)
        for a in range(0, len(Y_GRID), chunk):
            y = Y_GRID[a:a + chunk, None]
            out[a:a + chunk] = an.zmin + (an.jumps[None, :] * ndtr((r * y - an.bounds[None, :]) / sig)).sum(axis=1)
        return out
    f = block_phi(an, r)
    core = np.flatnonzero(CORE)
    g = f.copy()
    g[core] = _monotone(f[core])
    g[: core[0]] = g[core[0]]
    g[core[-1] + 1:] = g[core[-1]]
    return g


def gaussian_of(values: np.ndarray, phi_grid: np.ndarray) -> tuple[np.ndarray, int, int]:
    """y = φ⁻¹(value) for a tabulated non-decreasing φ on Y_GRID (core region); values outside are clamped."""
    y, f = Y_GRID[CORE], _monotone(phi_grid[CORE])
    # np.interp needs increasing abscissae: drop flat steps, keeping the middle of each
    keep = np.concatenate([[True], np.diff(f) > 1e-12 * max(1.0, float(np.abs(f).max()))])
    fx, yx = f[keep], y[keep]
    v = np.asarray(values, float)
    lo, hi = v < fx[0], v > fx[-1]
    return np.interp(v, fx, yx), int(lo.sum()), int(hi.sum())


def cutoff_gaussian(cutoffs: list[float], phi_grid: np.ndarray) -> np.ndarray:
    """y_c with φ(y_c) = z_c; −inf below the anamorphosis' range (everything above), +inf beyond it."""
    y, f = Y_GRID[CORE], _monotone(phi_grid[CORE])
    out = []
    for c in cutoffs:
        if c <= f[0]:
            out.append(-math.inf)
        elif c > f[-1]:
            out.append(math.inf)
        else:
            out.append(float(y[np.searchsorted(f, c, side="left")]) if np.any(f == c) else float(np.interp(c, f, y)))
    return np.array(out)


def uniform_conditioning(an: Anamorphosis, r: float, s: float, estimates: np.ndarray, cutoffs: list[float],
                         n_u: int = 3201, chunk: int = 500) -> UCResult:
    """UC of panel estimates (finite values only) at the given cut-offs."""
    if not (0 < s <= r <= 1.0):
        raise SupportError(f"the support coefficients must satisfy 0 < s ≤ r ≤ 1 (r = {r:.4g}, s = {s:.4g}): the "
                           "kriged panels vary more than the SMUs")
    est = np.asarray(estimates, float)
    if not np.all(np.isfinite(est)):
        raise SupportError("panel estimates must be finite")
    rho = s / r
    sig = math.sqrt(max(1.0 - rho * rho, 1e-12))
    phi_r = block_table(an, r)
    phi_s = block_table(an, s)
    ystar, nlo, nhi = gaussian_of(est, phi_s)
    yc = cutoff_gaussian(list(cutoffs), phi_r)
    U = np.linspace(-U_MAX, U_MAX, n_u)
    du = U[1] - U[0]
    gU = np.exp(-0.5 * U * U) / math.sqrt(2 * math.pi)
    n, nc = len(est), len(yc)
    T = np.empty((n, nc))
    Q = np.empty((n, nc))
    for a in range(0, n, chunk):
        mu = rho * ystar[a:a + chunk][:, None]
        h = np.interp(mu + sig * U[None, :], Y_GRID, phi_r) * gU[None, :]
        seg = (h[:, :-1] + h[:, 1:]) * (du / 2)
        tail = np.zeros_like(h)  # tail[:, k] = ∫_{U_k}^{U_MAX} h (trapezoid), non-increasing in k for grades ≥ 0
        tail[:, :-1] = np.cumsum(seg[:, ::-1], axis=1)[:, ::-1]
        rows = np.arange(h.shape[0])
        for j, c in enumerate(yc):
            if c == -math.inf:
                T[a:a + chunk, j] = 1.0
                Q[a:a + chunk, j] = tail[:, 0]
                continue
            if c == math.inf:
                T[a:a + chunk, j] = 0.0
                Q[a:a + chunk, j] = 0.0
                continue
            T[a:a + chunk, j] = ndtr((mu[:, 0] - c) / sig)
            pos = (np.clip((c - mu[:, 0]) / sig, -U_MAX, U_MAX) + U_MAX) / du
            k = np.minimum(pos.astype(int), n_u - 2)
            f = pos - k
            Q[a:a + chunk, j] = tail[rows, k] * (1 - f) + tail[rows, k + 1] * f
    with np.errstate(invalid="ignore", divide="ignore"):
        M = np.where(T > 1e-9, Q / np.where(T > 1e-9, T, 1.0), np.nan)
    return UCResult(T, Q, M, ystar, nlo, nhi, rho, [float(v) for v in yc])


def global_curve(res: UCResult, cutoffs: list[float]) -> list[dict]:
    """Mean over panels (equal panel tonnage) of T and Q, with the grade Q/T."""
    out = []
    for j, c in enumerate(cutoffs):
        t = float(res.tonnage[:, j].mean()) if len(res.tonnage) else 0.0
        q = float(res.metal[:, j].mean()) if len(res.metal) else 0.0
        out.append({"cutoff": float(c), "tonnage": t, "metal": q, "grade": q / t if t > 1e-12 else None})
    return out


__all__ = ["UCResult", "cutoff_gaussian", "gaussian_of", "global_curve", "uniform_conditioning"]
