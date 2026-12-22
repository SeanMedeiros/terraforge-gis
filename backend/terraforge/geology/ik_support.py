"""Change of support of indicator-kriged local distributions (affine correction) — pure functions.

Indicator kriging at block support estimates, for each block (panel) V, the proportion of *point* values within V
below each threshold (:mod:`terraforge.geology.indicator`). Mining selects smaller units v (SMUs), whose grades vary
less than points. The local distribution of each panel is therefore corrected to SMU support before reading
recoverable proportions from it.

Local distribution
------------------
As for the E-type: between thresholds the local distribution is the (declustered) distribution of the data in that
class, so the panel's distribution of point values is the mixture

    F_V(z) = Σ_j p_j F_j(z),

p_j being the panel's class probabilities and F_j the within-class distribution of the data (classes (−∞, t_1],
(t_1, t_2], …, (t_K, ∞)). Its mean is the E-type m_V.

Affine correction
-----------------
Within the panel, SMU grades are taken to have the distribution of m_V + √f (Z − m_V), Z ~ F_V, with the variance
adjustment factor

    f = D²(v | V) / D²(· | V) = (γ̄(V, V) − γ̄(v, v)) / γ̄(V, V),

the ratio of the dispersion variance of SMUs within the panel to that of points within the panel (Krige's
relation), from a variogram of the grades. The correction keeps the local mean, multiplies the local variance by f
and keeps the shape of the distribution (Journel & Huijbregts 1978, §VI.B; Isaaks & Srivastava 1989, ch. 19;
Deutsch & Journel 1998, program postik). For a cut-off z_c, with a = √f and z* = m_V + (z_c − m_V)/a:

    T(z_c) = Σ_j p_j P_j(Z > z*),
    Q(z_c) = Σ_j p_j E_j[(m_V + a (Z − m_V)) 1{Z > z*}] = (1 − a) m_V T(z_c) + a Σ_j p_j E_j[Z 1{Z > z*}],

computed exactly from the weighted data of each class (sorted, with cumulative weights and weighted sums). “Above”
is strict, as for the indicators (a value equal to a threshold is in the class below it).

Properties (tested): with f = 1 the proportions at the thresholds are the kriged ones; Q below every grade is m_V;
the corrected local variance is f times the uncorrected one; for z_c above m_V the SMU proportion is smaller than the
point proportion, below m_V larger.

Limitations: the affine correction keeps the shape of the point distribution — for strongly skewed local
distributions and small f it under-states the proportion of low grades and keeps a point-like upper tail (the
indirect lognormal correction of postik is not implemented); no information effect; f is one factor for every panel.

References: Journel, A.G., Huijbregts, C.J. (1978). *Mining Geostatistics*. Academic Press. — Isaaks, E.H.,
Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 19. Oxford University Press. — Deutsch,
C.V., Journel, A.G. (1998). *GSLIB: Geostatistical Software Library and User's Guide*, 2nd ed. Oxford University Press.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .indicator import class_probabilities


@dataclass
class ClassTables:
    """Per class: sorted values, and suffix sums of the normalised weights and weight × value."""
    values: list[np.ndarray]
    tail_w: list[np.ndarray]  # tail_w[j][i] = P_j(Z ≥ values[j][i]) (sorted values); one extra trailing 0
    tail_wz: list[np.ndarray]  # E_j[Z 1{Z ≥ values[j][i]}]; one extra trailing 0
    means: np.ndarray
    variances: np.ndarray


def class_tables(z: np.ndarray, thresholds, w: np.ndarray | None = None) -> ClassTables:
    """Within-class distributions of the data for classes (−∞, t_1], (t_1, t_2], …, (t_K, ∞) (z ≤ t goes below t).

    An inner class without data is a point mass at its midpoint (as in :func:`indicator.class_stats`)."""
    z = np.asarray(z, float)
    w = np.ones(len(z)) if w is None else np.asarray(w, float)
    t = np.asarray(thresholds, float)
    cls = np.searchsorted(t, z, side="left")
    vals, tw, twz, m, v = [], [], [], [], []
    for j in range(len(t) + 1):
        s = cls == j
        if s.any():
            o = np.argsort(z[s], kind="stable")
            zz, ww = z[s][o], w[s][o] / w[s].sum()
        elif 0 < j < len(t):
            zz, ww = np.array([(t[j - 1] + t[j]) / 2]), np.array([1.0])
        else:
            raise ValueError("No data below the first threshold or above the last one")
        vals.append(zz)
        tw.append(np.concatenate([np.cumsum(ww[::-1])[::-1], [0.0]]))
        twz.append(np.concatenate([np.cumsum((ww * zz)[::-1])[::-1], [0.0]]))
        mj = float((ww * zz).sum())
        m.append(mj)
        v.append(float((ww * (zz - mj) ** 2).sum()))
    return ClassTables(vals, tw, twz, np.array(m), np.array(v))


def variance_factor(gbar_panel: float, gbar_smu: float) -> float:
    """f = D²(v|V)/D²(·|V) = (γ̄(V,V) − γ̄(v,v)) / γ̄(V,V)."""
    if gbar_panel <= 0:
        raise ValueError("γ̄(V,V) must be positive: the panel is smaller than the variogram's resolution")
    if gbar_smu < 0 or gbar_smu > gbar_panel:
        raise ValueError("γ̄(v,v) must lie between 0 and γ̄(V,V): the SMU must be smaller than the panel")
    return (gbar_panel - gbar_smu) / gbar_panel


@dataclass
class SupportResult:
    tonnage: np.ndarray  # (n, C) proportion of the panel in SMUs ≥ cut-off
    metal: np.ndarray  # (n, C) metal per unit of panel tonnage
    grade: np.ndarray  # (n, C) mean grade of those SMUs (NaN where none)
    mean: np.ndarray  # (n,) local mean (E-type)
    variance_point: np.ndarray  # (n,) local variance at point support
    variance_smu: np.ndarray  # (n,) after correction (f × point)


def affine_support(F: np.ndarray, tables: ClassTables, f: float, cutoffs) -> SupportResult:
    """Affine change of support of the local distributions given by cdf values F (n, K) at the thresholds."""
    if not (0 < f <= 1):
        raise ValueError(f"The variance adjustment factor must be in (0, 1], got {f:.4g}")
    p = class_probabilities(np.asarray(F, float))  # (n, K+1)
    m = p @ tables.means
    vp = np.maximum(p @ (tables.variances + tables.means**2) - m**2, 0.0)
    a = float(np.sqrt(f))
    cut = np.asarray(cutoffs, float)
    n, C = len(m), len(cut)
    T = np.zeros((n, C))
    S = np.zeros((n, C))  # Σ_j p_j E_j[Z 1{Z > z*}]
    for c_i, c in enumerate(cut):
        zs = np.full_like(m, c) if a == 1.0 else m + (c - m) / a  # exact at f = 1 (values tied with a threshold)
        for j, vals in enumerate(tables.values):
            idx = np.searchsorted(vals, zs, side="right")  # first value > z*
            T[:, c_i] += p[:, j] * tables.tail_w[j][idx]
            S[:, c_i] += p[:, j] * tables.tail_wz[j][idx]
    Q = (1 - a) * m[:, None] * T + a * S
    with np.errstate(invalid="ignore", divide="ignore"):
        G = np.where(T > 1e-12, Q / np.where(T > 1e-12, T, 1.0), np.nan)
    return SupportResult(T, Q, G, m, vp, f * vp)


__all__ = ["ClassTables", "SupportResult", "affine_support", "class_tables", "variance_factor"]
