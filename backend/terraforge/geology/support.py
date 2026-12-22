"""Global change of support: grade–tonnage of blocks from point (sample) data — pure functions.

Mining selects blocks, not samples. Block grades vary less than sample grades, so the proportion of material above
a cut-off — and its grade — differ between point and block support. The block variance follows Krige's relation

    Var(Z_v) = Var(Z) − γ̄(v, v)

with γ̄(v, v) the mean variogram within the block (from the variogram model; = C(0) − C̄(V,V), the block
discretisation of the kriging module). Two models give the block distribution:

**Affine correction** (Journel & Huijbregts 1978, §VI.B): block grades have the shape of the point distribution,
shrunk towards the mean: z_v = m + √f (z − m), f = Var(Z_v)/Var(Z). Simple; it can give negative grades and keeps
the point distribution's shape, which is too skewed for blocks.

**Discrete Gaussian model** (Matheron 1976; Rivoirard 1994): Z = φ(Y), Y standard normal, with φ expanded in
normalised Hermite polynomials, φ(y) = Σ_k φ_k η_k(y) (η_0 = 1, η_1 = y, η_{k+1} = (y η_k − √k η_{k−1})/√(k+1);
E[η_j η_k] = δ_jk). For blocks, Z_v = φ_v(Y_v) with φ_v(y) = Σ_k φ_k r^k η_k(y), the support coefficient r ∈ (0, 1]
solving Σ_{k≥1} φ_k² r^{2k} = Var(Z_v). The mean is preserved (φ_0) and the block distribution becomes less skewed
as r decreases (a lognormal stays lognormal with log-standard deviation rσ — permanence of lognormality).

Here φ is the declustered empirical anamorphosis, a step function: sorted values z_0 ≤ … ≤ z_{n−1}, the value
z_i holding between the Gaussian scores b_i = Φ⁻¹(W_i) and b_{i+1} (W_i = cumulative weight of the samples below
z_i, as a fraction). Its Hermite coefficients are exact (Rivoirard 1994, §4.3), since ∫_b^∞ η_k g = η_{k−1}(b) g(b)/√k:

    φ_0 = weighted mean,   φ_k = Σ_i (z_i − z_{i−1}) η_{k−1}(b_i) g(b_i) / √k   (k ≥ 1).

The share of the point variance captured by the expansion (Σ_{k≥1}φ_k² / Var) is reported: with few terms or very
skewed data it falls below 1 and the block model then under-represents the tail.

Grade–tonnage at a cut-off z_c (fractions of the domain's volume, i.e. of tonnage at constant density):
T(z_c) = P(Z_v ≥ z_c), Q(z_c) = E[Z_v 1{Z_v ≥ z_c}] (metal per unit of total tonnage), m(z_c) = Q/T. For blocks
these are integrals of φ_v against the Gaussian density on a fine grid; φ_v is checked to be non-decreasing.

These are *global* recoverable resources for the domain (ideal selection on true block grades, perfect information)
— no information effect and no local estimate.

References: Matheron, G. (1976). Forecasting block grade distributions: the transfer functions. In *Advanced
Geostatistics in the Mining Industry*, 239–251. Reidel. — Journel, A.G., Huijbregts, C.J. (1978). *Mining
Geostatistics*, ch. VI. — Rivoirard, J. (1994). *Introduction to Disjunctive Kriging and Non-Linear Geostatistics*,
ch. 4–5. Oxford. — Chilès, J.-P., Delfiner, P. (2012). *Geostatistics*, 2nd ed., §6.8.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import ndtr, ndtri

Y_GRID = np.linspace(-10.0, 10.0, 40001)
G_GRID = np.exp(-0.5 * Y_GRID**2) / math.sqrt(2 * math.pi)


class SupportError(ValueError):
    pass


def hermite(y: np.ndarray, n: int) -> np.ndarray:
    """Normalised Hermite polynomials η_0 … η_{n-1} at y: array (n, len(y))."""
    y = np.asarray(y, float)
    H = np.zeros((n, len(y)))
    H[0] = 1.0
    if n > 1:
        H[1] = y
    for k in range(1, n - 1):
        H[k + 1] = (y * H[k] - math.sqrt(k) * H[k - 1]) / math.sqrt(k + 1)
    return H


def _trapz(f: np.ndarray) -> float:
    return float(np.trapezoid(f, Y_GRID))


@dataclass
class Anamorphosis:
    coeffs: np.ndarray  # φ_0 … φ_{n-1}
    mean: float
    variance: float  # weighted point variance of the data
    captured: float  # Σ_{k≥1} φ_k² / variance
    zmin: float
    zmax: float
    # the step function itself: φ(y) = zmin + Σ_j jumps_j 1{y ≥ bounds_j} (None when built from coefficients only)
    bounds: np.ndarray | None = None
    jumps: np.ndarray | None = None


def empirical_phi(z: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sorted values and their Gaussian scores (midpoint plotting positions of the weights)."""
    o = np.argsort(z, kind="stable")
    zs, ws = np.asarray(z, float)[o], np.asarray(w, float)[o]
    p = (np.cumsum(ws) - ws / 2) / ws.sum()
    return zs, ndtri(np.clip(p, 1e-12, 1 - 1e-12))


def anamorphosis(z: np.ndarray, w: np.ndarray | None = None, n_terms: int = 100) -> Anamorphosis:
    z = np.asarray(z, float)
    w = np.ones_like(z) if w is None else np.asarray(w, float)
    if len(z) < 10:
        raise SupportError("at least 10 values are needed for a Gaussian anamorphosis")
    if np.any(w < 0) or w.sum() <= 0:
        raise SupportError("weights must be non-negative and not all zero")
    m = float((w * z).sum() / w.sum())
    var = float((w * (z - m) ** 2).sum() / w.sum())
    if var <= 0:
        raise SupportError("the values have no variance")
    o = np.argsort(z, kind="stable")
    zs, ws = z[o], w[o]
    b = ndtri(np.clip(np.cumsum(ws)[:-1] / ws.sum(), 1e-300, 1 - 1e-16))  # boundaries between successive values
    jump = np.diff(zs)
    keep = jump > 0
    b, jump = b[keep], jump[keep]
    gb = np.exp(-0.5 * b**2) / math.sqrt(2 * math.pi)
    H = hermite(b, n_terms)
    coeffs = np.empty(n_terms)
    coeffs[0] = m
    for k in range(1, n_terms):
        coeffs[k] = float((jump * H[k - 1] * gb).sum() / math.sqrt(k))
    return Anamorphosis(coeffs, m, var, float((coeffs[1:] ** 2).sum() / var), float(zs[0]), float(zs[-1]), b, jump)


def support_coefficient(an: Anamorphosis, block_variance: float) -> float:
    """r ∈ (0, 1] with Σ_{k≥1} φ_k² r^{2k} = block variance (bisection; the left side increases with r)."""
    c2 = an.coeffs[1:] ** 2
    k = np.arange(1, len(an.coeffs))
    total = float(c2.sum())
    if block_variance <= 0:
        raise SupportError("the block variance must be positive: the variogram's within-block variance exceeds the "
                           "point variance")
    if block_variance >= total:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(100):
        r = (lo + hi) / 2
        if float((c2 * r ** (2 * k)).sum()) < block_variance:
            lo = r
        else:
            hi = r
    return (lo + hi) / 2


def block_phi(an: Anamorphosis, r: float) -> np.ndarray:
    k = np.arange(len(an.coeffs))
    return (an.coeffs * r**k) @ hermite(Y_GRID, len(an.coeffs))


def tonnage_curve(values_on_grid: np.ndarray, cutoffs: list[float]) -> list[dict]:
    """T, Q, m of Z = f(Y) at cut-offs, f given on Y_GRID."""
    out = []
    for c in cutoffs:
        ind = values_on_grid >= c
        T = _trapz(ind * G_GRID)
        Q = _trapz(values_on_grid * ind * G_GRID)
        out.append({"cutoff": float(c), "tonnage": T, "metal": Q, "grade": Q / T if T > 1e-12 else None})
    return out


def empirical_curve(z: np.ndarray, w: np.ndarray, cutoffs: list[float]) -> list[dict]:
    W = float(w.sum())
    out = []
    for c in cutoffs:
        ind = z >= c
        T = float(w[ind].sum() / W)
        Q = float((w[ind] * z[ind]).sum() / W)
        out.append({"cutoff": float(c), "tonnage": T, "metal": Q, "grade": Q / T if T > 1e-12 else None})
    return out


def change_of_support(z: np.ndarray, w: np.ndarray, gamma_bar_vv: float, cutoffs: list[float], n_terms: int = 100,
                      point_variance: float | None = None) -> dict:
    """Point, DGM-block and affine-block grade–tonnage curves. ``gamma_bar_vv`` = mean variogram within the block;
    ``point_variance`` = the variance used in Krige's relation (default: the weighted data variance)."""
    z, w = np.asarray(z, float), np.asarray(w, float)
    an = anamorphosis(z, w, n_terms)
    pv = an.variance if point_variance is None else float(point_variance)
    bv = pv - gamma_bar_vv
    if bv <= 0:
        raise SupportError(f"γ̄(v,v) = {gamma_bar_vv:.4g} is not below the point variance {pv:.4g}: the blocks are "
                           "larger than the variogram's range of variation, or the model's sill does not match the data")
    r = support_coefficient(an, bv)
    fv = block_phi(an, r)
    warnings = []
    if r >= 1.0:
        warnings.append(f"The block variance ({bv:.4g}) is not below the variance the Hermite expansion represents "
                        f"({float((an.coeffs[1:] ** 2).sum()):.4g}): r is capped at 1 and blocks are treated as samples. "
                        "Check that the variogram sill matches the data variance, or use the sill as point variance.")
    if an.captured < 0.95:
        warnings.append(f"The Hermite expansion captures {an.captured:.0%} of the point variance (very skewed data): "
                        "the block distribution's upper tail is under-represented. Consider a top-cut.")
    core = np.abs(Y_GRID) <= 5.0  # where the Gaussian density matters (outside: < 3e-7 of the mass)
    if np.any(np.diff(fv[core]) < -1e-6 * max(1.0, abs(an.mean))):
        warnings.append("The block anamorphosis is not monotonic over the whole range (truncated expansion); "
                        "results near the extremes are less reliable.")
    f = math.sqrt(bv / an.variance)
    affine = an.mean + f * (z - an.mean)
    if affine.min() < 0 <= z.min():
        warnings.append("The affine correction gives some negative block grades.")
    return {
        "point_mean": an.mean, "point_variance": an.variance, "variance_used": pv, "gamma_bar_vv": gamma_bar_vv,
        "block_variance": bv, "variance_reduction": bv / pv, "r": r, "hermite_terms": len(an.coeffs),
        "variance_captured": an.captured, "affine_factor": f,
        "point": empirical_curve(z, w, cutoffs),
        "block_dgm": tonnage_curve(fv, cutoffs),
        "block_affine": empirical_curve(affine, w, cutoffs),
        "warnings": warnings,
    }


__all__ = ["Anamorphosis", "SupportError", "anamorphosis", "block_phi", "change_of_support", "empirical_curve",
           "hermite", "support_coefficient", "tonnage_curve", "ndtr"]
