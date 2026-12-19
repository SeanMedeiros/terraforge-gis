"""Indicator kriging (multiple-indicator and median-indicator) — pure functions.

Indicators
----------
For thresholds t_1 < … < t_K, the indicator of a sample at threshold k is i_k = 1 when z ≤ t_k, else 0 (the
cumulative-distribution convention of GSLIB). Kriging the indicators estimates, at each target, the conditional
cumulative distribution F*(t_k) = Prob{Z ≤ t_k | data}. At block support (indicator covariances averaged over the
block discretisation) F*(t_k) estimates the *proportion of point-support values within the block* that are ≤ t_k —
not the probability that the block grade is ≤ t_k (that needs a change of support; Goovaerts 1997 §7.2.2).

Multiple-indicator kriging (MIK) uses one indicator variogram per threshold. Median-indicator kriging uses one
variogram (usually that of the median indicator) for every threshold: the weights are then the same for all
thresholds, and order relations can fail only through negative weights (Journel 1983; Goovaerts 1997 §7.2.1).

Ordinary kriging (weights sum to 1) or simple kriging with the global — optionally declustered — proportions
F(t_k) as means.

Order relations
---------------
Estimated cdf values are first clipped to [0, 1]; non-decreasing order is then restored by averaging an upward
correction (running maximum from the lowest threshold) and a downward correction (running minimum from the highest
threshold) — the GSLIB ``ik3d`` procedure (Deutsch & Journel 1998, §V.1.6). The size of the correction is reported
per block.

Local distribution and E-type
-----------------------------
Between thresholds the local distribution is taken to be the global distribution of the data in that class: class
probabilities p_0 = F*(t_1), p_j = F*(t_{j+1}) − F*(t_j), p_K = 1 − F*(t_K), class means m_j and variances s²_j from
the (declustered) data in each class, including the two tails. Then

  E-type estimate   Σ p_j m_j
  local variance    Σ p_j (s²_j + m²_j) − (E-type)²
  above cut-off t_k proportion 1 − F*(t_k), mean grade Σ_{j≥k} p_j m_j / Σ_{j≥k} p_j  (classes j above t_k)

Using the within-class means of the data is one of the interpolation options of GSLIB ``postik``; it reproduces the
data mean when every block has the global cdf.

References: Journel (1983) Nonparametric estimation of spatial distributions, *Math. Geol.* 15(3); Deutsch & Journel
(1998) *GSLIB* 2nd ed., §IV.1.9, §V.1.6, programs ik3d/postik; Goovaerts (1997) *Geostatistics for Natural Resources
Evaluation* ch. 7.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import kriging as K
from .variography import Model


class IndicatorError(ValueError):
    pass


def indicators(z: np.ndarray, thresholds) -> np.ndarray:
    """(n, K) array: 1.0 where z ≤ t_k."""
    z = np.asarray(z, float)
    t = np.asarray(thresholds, float)
    return (z[:, None] <= t[None, :]).astype(float)


def check_thresholds(z: np.ndarray, thresholds, w: np.ndarray | None = None) -> np.ndarray:
    t = np.asarray(thresholds, float)
    if t.ndim != 1 or len(t) < 1:
        raise IndicatorError("At least one threshold is needed")
    if len(t) > 30:
        raise IndicatorError("At most 30 thresholds")
    if not np.all(np.isfinite(t)) or np.any(np.diff(t) <= 0):
        raise IndicatorError("Thresholds must be finite and strictly increasing")
    z = np.asarray(z, float)
    for tk in t:
        if not (z <= tk).any():
            raise IndicatorError(f"Threshold {tk:g} is below every sample")
        if not (z > tk).any():
            raise IndicatorError(f"Threshold {tk:g} is at or above every sample")
    return t


def global_cdf(z: np.ndarray, thresholds, w: np.ndarray | None = None) -> np.ndarray:
    w = np.ones(len(z)) if w is None else np.asarray(w, float)
    return (indicators(z, thresholds) * w[:, None]).sum(axis=0) / w.sum()


def class_stats(z: np.ndarray, thresholds, w: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Weighted mean, variance and count of the data in the K + 1 classes (≤ t_1], (t_1, t_2], …, (t_K, ∞)."""
    z = np.asarray(z, float)
    w = np.ones(len(z)) if w is None else np.asarray(w, float)
    t = np.asarray(thresholds, float)
    cls = np.searchsorted(t, z, side="left")  # z ≤ t_0 → 0; t_{j-1} < z ≤ t_j → j; z > t_K → K
    m, v, n = np.zeros(len(t) + 1), np.zeros(len(t) + 1), np.zeros(len(t) + 1, dtype=int)
    for j in range(len(t) + 1):
        s = cls == j
        n[j] = int(s.sum())
        if n[j]:
            ww = w[s]
            m[j] = float((ww * z[s]).sum() / ww.sum())
            v[j] = float((ww * (z[s] - m[j]) ** 2).sum() / ww.sum())
        elif 0 < j < len(t):  # an inner class without data: midpoint, no spread
            m[j] = float((t[j - 1] + t[j]) / 2)
        else:
            raise IndicatorError("No data below the first threshold or above the last one")
    return m, v, n


def order_relations(F: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Correct estimated cdf values (..., K): clip to [0, 1], then average the upward and downward corrections.

    Returns the corrected values and the largest absolute change per row."""
    F = np.asarray(F, float)
    G = np.clip(F, 0.0, 1.0)
    up = np.maximum.accumulate(G, axis=-1)
    down = np.minimum.accumulate(G[..., ::-1], axis=-1)[..., ::-1]
    H = 0.5 * (up + down)
    return H, np.nanmax(np.abs(H - F), axis=-1)


def class_probabilities(F: np.ndarray) -> np.ndarray:
    """(..., K + 1) class probabilities from a non-decreasing cdf (..., K)."""
    F = np.asarray(F, float)
    lo = np.concatenate([np.zeros(F.shape[:-1] + (1,)), F], axis=-1)
    hi = np.concatenate([F, np.ones(F.shape[:-1] + (1,))], axis=-1)
    return hi - lo


def etype(F: np.ndarray, means: np.ndarray, variances: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """E-type estimate and local variance from corrected cdf values and class statistics."""
    p = class_probabilities(F)
    e = p @ means
    v2 = means**2 + (0 if variances is None else variances)
    return e, np.maximum(p @ v2 - e**2, 0.0)


def above(F: np.ndarray, means: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Proportion above each threshold and the mean grade of that part, (..., K) each (NaN where nothing is above)."""
    p = class_probabilities(F)
    K_ = F.shape[-1]
    prop = 1.0 - F
    metal = np.stack([(p[..., k + 1:] * means[k + 1:]).sum(axis=-1) for k in range(K_)], axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        grade = np.where(prop > 1e-12, metal / np.where(prop > 1e-12, prop, 1.0), np.nan)
    return prop, grade


@dataclass
class IKResult:
    cdf_raw: np.ndarray        # (nt, K) kriged indicator values before correction (NaN: not estimated)
    cdf: np.ndarray            # (nt, K) after order-relation correction
    correction: np.ndarray     # (nt,) largest absolute correction
    n_samples: np.ndarray
    n_holes: np.ndarray
    mean_dist: np.ndarray
    failed: int
    too_few_octants: int


def ik(xyz: np.ndarray, z: np.ndarray, hole: np.ndarray | None, targets: np.ndarray, thresholds, models: list[Model],
       search: K.Search, method: str = "ok", global_F: np.ndarray | None = None,
       block_size: tuple[float, float, float] | None = None, nd: tuple[int, int, int] = (1, 1, 1),
       exclude_self: bool = False, progress=None) -> IKResult:
    """Krige the indicators of ``z`` at every target. ``models``: one per threshold (MIK) or a single one (median IK)."""
    t = np.asarray(thresholds, float)
    Kn = len(t)
    if len(models) not in (1, Kn):
        raise IndicatorError("Give one variogram model, or one per threshold")
    if method not in ("ok", "sk"):
        raise IndicatorError("method must be 'ok' or 'sk'")
    xyz, z, targets = np.asarray(xyz, float), np.asarray(z, float), np.asarray(targets, float)
    if hole is None:
        hole = np.arange(len(z))
    Ind = indicators(z, t)
    if method == "sk":
        if global_F is None:
            global_F = Ind.mean(axis=0)
        global_F = np.asarray(global_F, float)
    disc = K.discretisation(block_size, nd) if block_size is not None and int(np.prod(nd)) > 1 else np.zeros((1, 3))
    nb = K.Neighbourhood(xyz, hole, targets, search, exclude_self)
    nt = len(targets)
    raw = np.full((nt, Kn), np.nan)
    n_s = np.zeros(nt, dtype=np.int32)
    n_h = np.zeros(nt, dtype=np.int32)
    md = np.full(nt, np.nan)
    failed = few_oct = 0
    single = len(models) == 1
    step = max(1, nt // 100)
    for i in range(nt):
        if progress and i % step == 0:
            progress(i / nt)
        cand, _dd, status = nb.select(i)
        if status == "octants":
            few_oct += 1
        if status != "ok":
            continue
        n = len(cand)
        P = xyz[cand]
        D = P[:, None, :] - P[None, :, :]
        Dt = (targets[i] + disc)[None, :, :] - P[:, None, :]
        I = Ind[cand]
        try:
            for k, m in enumerate(models):
                C = K.covariance(m, D)
                c = K.covariance(m, Dt).mean(axis=1)
                cols = slice(None) if single else slice(k, k + 1)
                if method == "ok":
                    A = np.zeros((n + 1, n + 1))
                    A[:n, :n] = C
                    A[:n, n] = A[n, :n] = 1.0
                    lam = np.linalg.solve(A, np.append(c, 1.0))[:n]
                    raw[i, cols] = lam @ I[:, cols]
                else:
                    lam = np.linalg.solve(C, c)
                    raw[i, cols] = global_F[cols] + lam @ (I[:, cols] - global_F[cols])
        except np.linalg.LinAlgError:
            raw[i] = np.nan
            failed += 1
            continue
        n_s[i] = n
        n_h[i] = len(np.unique(hole[cand]))
        md[i] = float(np.linalg.norm(P - targets[i], axis=1).mean())
    if progress:
        progress(1.0)
    ok = np.isfinite(raw).all(axis=1)
    cdf = np.full_like(raw, np.nan)
    corr = np.full(nt, np.nan)
    if ok.any():
        cdf[ok], corr[ok] = order_relations(raw[ok])
    return IKResult(raw, cdf, corr, n_s, n_h, md, failed, few_oct)


__all__ = ["IndicatorError", "indicators", "check_thresholds", "global_cdf", "class_stats", "order_relations",
           "class_probabilities", "etype", "above", "IKResult", "ik"]
