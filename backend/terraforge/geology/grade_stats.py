"""Exploratory statistics of interval grades (samples or composites) — pure functions.

All statistics are **weighted by interval length** by default (``weights`` = lengths); unweighted statistics use
unit weights. Samples of different length must be weighted, otherwise short high-grade samples bias the mean.

* Weighted moments: mean = Σwg/Σw, variance = Σw(g-mean)²/Σw (population form, as for declustering weights),
  CV = SD/mean.
* Weighted quantiles: the value at which the cumulative weight (midpoint convention) reaches p.
* Log-probability plot: values sorted ascending with plotting positions p_i = (C_i - w_i/2)/Σw (midpoint of each
  sample's weight in the cumulative distribution), plotted as Φ⁻¹(p) against g on a log axis. A lognormal population
  plots as a straight line; the weighted least-squares slope of ln g on Φ⁻¹(p) estimates σ of ln g (reported).
  Breaks in slope suggest mixed populations; a cap is often placed where the upper tail departs from the line.
* Decile analysis (Parrish 1997): samples sorted by grade are divided into ten classes of equal *number*; the metal
  (Σ g·l) of each class is given as a share of the total; the top decile is split into percentiles.
  Parrish's indicators that capping should be considered: top decile > 40 % of the metal, top decile > 2 × the
  ninth decile, or top percentile > 10 % of the metal.
* Top-cut proposal (documented rule, not a decision): the cap c for which the top percentile of the *capped*
  population holds exactly 10 % of the capped metal (solved by bisection); none when the uncapped top percentile
  already holds ≤ 10 %.
* Experimental downhole variogram: γ(h) = 1/(2N(h)) Σ (g_i - g_j)² over pairs of intervals of the same hole (and
  domain) whose centre-to-centre distance along the hole falls in the lag class [kΔ - Δ/2, kΔ + Δ/2). Distance is
  along hole (measured depth), which equals the 3-D distance for straight holes. Nugget estimate: straight line
  through the first two lags extrapolated to h = 0, clamped to [0, γ(h1)].

References: Parrish, I.S. (1997). Geologist's Gordian knot: to cut or not to cut. *Mining Engineering* 49(4),
45–49. — Isaaks, E.H., Srivastava, R.M. (1989). *An Introduction to Applied Geostatistics*, ch. 2–7. —
Rossi, M.E., Deutsch, C.V. (2014). *Mineral Resource Estimation*, ch. 2 and 4.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import ndtri

PARRISH_TOP_DECILE = 0.40
PARRISH_DECILE_RATIO = 2.0
PARRISH_TOP_PERCENTILE = 0.10


def weighted_quantile(g: np.ndarray, w: np.ndarray, p: float) -> float:
    o = np.argsort(g, kind="stable")
    gs, ws = g[o], w[o]
    c = (np.cumsum(ws) - ws / 2) / ws.sum()
    return float(np.interp(p, c, gs))


def describe(g: np.ndarray, w: np.ndarray) -> dict:
    n = len(g)
    if n == 0:
        return {"n": 0}
    W = float(w.sum())
    mean = float((w * g).sum() / W)
    var = float((w * (g - mean) ** 2).sum() / W)
    sd = math.sqrt(var)
    out = {
        "n": n, "weight": W, "mean": mean, "variance": var, "sd": sd, "cv": sd / mean if mean > 0 else None,
        "min": float(g.min()), "max": float(g.max()),
        **{f"p{round(q * 100):02d}": weighted_quantile(g, w, q) for q in (0.05, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99)},
        "accumulation": float((w * g).sum()),
    }
    pos = g > 0
    if pos.sum() >= 2:
        lg = np.log(g[pos])
        wl = w[pos]
        ml = float((wl * lg).sum() / wl.sum())
        out["log_mean"] = ml
        out["log_sd"] = float(math.sqrt((wl * (lg - ml) ** 2).sum() / wl.sum()))
    return out


def histogram(g: np.ndarray, w: np.ndarray, bins: int = 30, log: bool = False) -> dict:
    if len(g) == 0:
        return {"edges": [], "weights": [], "counts": [], "log": log}
    if log:
        pos = g > 0
        if not pos.any():
            return {"edges": [], "weights": [], "counts": [], "log": True, "excluded_nonpositive": int(len(g))}
        lo, hi = math.log10(g[pos].min()), math.log10(g[pos].max())
        if hi - lo < 1e-12:
            hi = lo + 1
        edges = np.logspace(lo, hi, bins + 1)
        gg, ww = g[pos], w[pos]
    else:
        lo, hi = float(g.min()), float(g.max())
        if hi - lo < 1e-12:
            hi = lo + 1
        edges = np.linspace(lo, hi, bins + 1)
        gg, ww = g, w
    cnt, _ = np.histogram(gg, edges)
    wt, _ = np.histogram(gg, edges, weights=ww)
    return {"edges": edges.tolist(), "counts": cnt.tolist(), "weights": (wt / ww.sum()).tolist(), "log": log,
            "excluded_nonpositive": int(len(g) - len(gg))}


def probability_plot(g: np.ndarray, w: np.ndarray, max_points: int = 2000) -> dict:
    """Points (grade, cumulative probability, normal score); positive grades only for the log axis."""
    o = np.argsort(g, kind="stable")
    gs, ws = g[o], w[o]
    p = (np.cumsum(ws) - ws / 2) / ws.sum()
    z = ndtri(np.clip(p, 1e-9, 1 - 1e-9))
    idx = np.arange(len(gs))
    if len(gs) > max_points:  # keep the tails, thin the middle
        idx = np.unique(np.concatenate([np.arange(50), np.linspace(0, len(gs) - 1, max_points - 100).astype(int),
                                        np.arange(len(gs) - 50, len(gs))]))
    out = {"grade": gs[idx].tolist(), "p": p[idx].tolist(), "z": z[idx].tolist()}
    pos = gs > 0
    if pos.sum() >= 3:
        slope, icpt = np.polyfit(z[pos], np.log(gs[pos]), 1, w=np.sqrt(ws[pos]))
        out["lognormal_fit"] = {"sigma_ln": float(slope), "mu_ln": float(icpt)}
    return out


def decile_analysis(g: np.ndarray, length: np.ndarray) -> dict:
    """Parrish (1997) decile analysis on samples (classes of equal number), metal = Σ g·l."""
    n = len(g)
    o = np.argsort(g, kind="stable")
    gs, ls = g[o], length[o]
    metal = gs * ls
    total = float(metal.sum())
    if n < 10 or total <= 0:
        return {"available": False, "reason": "needs at least 10 samples with positive metal"}

    def cls(lo_frac, hi_frac):
        a, b = int(round(lo_frac * n)), int(round(hi_frac * n))
        m = metal[a:b]
        return {"from_pct": lo_frac * 100, "to_pct": hi_frac * 100, "n": int(b - a),
                "min": float(gs[a]) if b > a else None, "max": float(gs[b - 1]) if b > a else None,
                "mean": float(m.sum() / ls[a:b].sum()) if b > a and ls[a:b].sum() > 0 else None,
                "metal": float(m.sum()), "metal_share": float(m.sum() / total)}

    deciles = [cls(i / 10, (i + 1) / 10) for i in range(10)]
    percentiles = [cls(0.9 + i / 100, 0.9 + (i + 1) / 100) for i in range(10)]
    top, ninth, top_pct = deciles[9]["metal_share"], deciles[8]["metal_share"], percentiles[9]["metal_share"]
    flags = {
        "top_decile_over_40pct": top > PARRISH_TOP_DECILE,
        "top_decile_over_2x_ninth": ninth > 0 and top > PARRISH_DECILE_RATIO * ninth,
        "top_percentile_over_10pct": top_pct > PARRISH_TOP_PERCENTILE,
    }
    small = n < 100
    return {"available": True, "n": n, "total_metal": total, "deciles": deciles, "percentiles": percentiles,
            "flags": flags, "capping_indicated": any(flags.values()),
            "note": "fewer than 100 samples: each percentile holds less than one sample on average" if small else None}


def _top_pct_share_after_cap(g: np.ndarray, length: np.ndarray, cap: float) -> float:
    gc = np.minimum(g, cap)
    o = np.argsort(gc, kind="stable")
    m = (gc * length)[o]
    n = len(g)
    a = int(round(0.99 * n))
    return float(m[a:].sum() / m.sum())


def propose_top_cut(g: np.ndarray, length: np.ndarray) -> dict:
    """Cap at which the top percentile holds 10 % of the (capped) metal; documented rule, not a decision."""
    if len(g) < 100 or (g * length).sum() <= 0:
        return {"proposed": None, "reason": "needs at least 100 samples"}
    share0 = _top_pct_share_after_cap(g, length, float(g.max()))
    if share0 <= PARRISH_TOP_PERCENTILE:
        return {"proposed": None, "reason": f"top percentile holds {share0:.1%} of the metal (≤ 10 %): no cap indicated by this rule",
                "top_percentile_share": share0}
    lo, hi = float(np.min(g[g > 0])) if (g > 0).any() else 0.0, float(g.max())
    for _ in range(100):
        mid = (lo + hi) / 2
        if _top_pct_share_after_cap(g, length, mid) > PARRISH_TOP_PERCENTILE:
            hi = mid
        else:
            lo = mid
    cap = lo
    W = (g * length).sum()
    removed = float(((g - np.minimum(g, cap)) * length).sum())
    gc = np.minimum(g, cap)
    w = length
    mean_c = float((gc * w).sum() / w.sum())
    sd_c = float(math.sqrt((w * (gc - mean_c) ** 2).sum() / w.sum()))
    return {"proposed": cap, "rule": "top percentile holds 10 % of the capped metal (Parrish 1997)",
            "top_percentile_share": share0, "samples_capped": int((g > cap).sum()), "metal_removed": removed,
            "metal_removed_share": removed / W, "capped_mean": mean_c, "capped_cv": sd_c / mean_c if mean_c > 0 else None,
            "quantile_of_cap": float((g <= cap).mean())}


def cap_table(g: np.ndarray, length: np.ndarray, quantiles=(0.95, 0.975, 0.99, 0.995, 0.999)) -> list[dict]:
    W = float((g * length).sum())
    out = []
    for q in quantiles:
        cap = float(np.quantile(g, q))
        gc = np.minimum(g, cap)
        m = float((gc * length).sum() / length.sum())
        sd = float(math.sqrt((length * (gc - m) ** 2).sum() / length.sum()))
        out.append({"quantile": q, "cap": cap, "samples_capped": int((g > cap).sum()),
                    "metal_removed_share": float(((g - gc) * length).sum() / W) if W > 0 else 0.0,
                    "mean": m, "cv": sd / m if m > 0 else None})
    return out


@dataclass
class Series:
    """One continuous series of intervals (one hole and domain): centres along hole and grades."""
    hole: str
    centre: np.ndarray
    grade: np.ndarray


def downhole_variogram(series: list[Series], lag: float, n_lags: int) -> dict:
    if lag <= 0 or n_lags < 1:
        raise ValueError("lag and n_lags must be positive")
    sums = np.zeros(n_lags)
    cnt = np.zeros(n_lags, dtype=np.int64)
    dsum = np.zeros(n_lags)
    for s in series:
        c, g = s.centre, s.grade
        if len(c) > 5000:
            raise ValueError(f"{s.hole}: more than 5000 intervals in one series")
        if len(c) < 2:
            continue
        d = np.abs(c[:, None] - c[None, :])
        iu = np.triu_indices(len(c), 1)
        dd = d[iu]
        sq = (g[:, None] - g[None, :])[iu] ** 2
        k = np.floor(dd / lag + 0.5).astype(int)  # class k covers [kΔ-Δ/2, kΔ+Δ/2)
        ok = (k >= 1) & (k <= n_lags)
        np.add.at(sums, k[ok] - 1, sq[ok])
        np.add.at(cnt, k[ok] - 1, 1)
        np.add.at(dsum, k[ok] - 1, dd[ok])
    with np.errstate(invalid="ignore", divide="ignore"):
        gamma = np.where(cnt > 0, sums / (2 * cnt), np.nan)
        h = np.where(cnt > 0, dsum / cnt, np.nan)
    lags = [{"lag": float((i + 1) * lag), "h": None if math.isnan(h[i]) else float(h[i]), "pairs": int(cnt[i]),
             "gamma": None if math.isnan(gamma[i]) else float(gamma[i])} for i in range(n_lags)]
    nugget = None
    if cnt[0] > 0 and n_lags > 1 and cnt[1] > 0:
        h1, h2, g1, g2 = h[0], h[1], gamma[0], gamma[1]
        slope = (g2 - g1) / (h2 - h1) if h2 > h1 else 0.0
        nugget = float(min(max(g1 - slope * h1, 0.0), g1))
    elif cnt[0] > 0:
        nugget = float(gamma[0])
    return {"lags": lags, "lag": lag, "nugget_estimate": nugget}


__all__ = ["describe", "histogram", "probability_plot", "decile_analysis", "propose_top_cut", "cap_table",
           "downhole_variogram", "Series", "weighted_quantile"]
