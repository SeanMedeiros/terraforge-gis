"""DC resistivity and IP data on 2-D lines (pure functions, no inversion).

Conventions
-----------
* Electrodes are indexed 0..n-1 along a line; positions are given as along-line distance ``x`` (m)
  and elevation ``z`` (m). A missing (pole) electrode is ``-1`` and is assumed at infinity.
* A quadripole is (A, B, M, N): current between A (+) and B (−), potential measured between M and N.
* Transfer resistance R = ΔV / I (Ω). Apparent resistivity ρa = k·R with the geometric factor
      k = 2π / (1/AM − 1/BM − 1/AN + 1/BN)
  for electrodes on the surface of a homogeneous half-space (Telford et al., 1990, eq. 8.27).
  The analytic factor ignores topography; with topography the inversion works on R (not ρa).
* Chargeability (IP) in mV/V.

Median depth of investigation (Edwards, 1977)
---------------------------------------------
For a pole–pole pair at separation r on a homogeneous half-space, the fraction of the signal coming
from depths shallower than z is ``1 − r / sqrt(r² + 4 z²)`` (Roy & Apparao, 1971). By superposition, a
four-electrode array with terms s_i / r_i gives

      F(z) = 1 − [Σ s_i / sqrt(r_i² + 4z²)] / [Σ s_i / r_i]

and the median depth is F(z) = 0.5 (bisection). Published values: Wenner 0.519a, dipole–dipole n = 1
0.416a, pole–pole 0.867a (Edwards, 1977). Used for pseudosection plotting only.

References
----------
Telford, W.M., Geldart, L.P., Sheriff, R.E. (1990). Applied Geophysics, 2nd ed. Cambridge University Press.
Edwards, L.S. (1977). A modified pseudosection for resistivity and IP. Geophysics 42(5), 1020-1036.
Roy, A., Apparao, A. (1971). Depth of investigation in direct current methods. Geophysics 36(5), 943-959.
LaBrecque, D.J. et al. (1996). The effects of noise on Occam's inversion of resistivity tomography data.
  Geophysics 61(2), 538-548 (reciprocal errors).
Günther, T., Rücker, C., Spitzer, K. (2006). Three-dimensional modelling and inversion of DC resistivity
  data incorporating topography – II. Inversion. GJI 166, 506-517 (unified data format, pyGIMLi/BERT).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np


class ERTError(ValueError):
    pass


def _dist(pos: np.ndarray, i: np.ndarray, j: np.ndarray) -> np.ndarray:
    """Distance between electrodes i and j; inf when either is a pole (-1)."""
    out = np.full(i.shape, np.inf)
    ok = (i >= 0) & (j >= 0)
    d = pos[i[ok]] - pos[j[ok]]
    out[ok] = np.sqrt((d * d).sum(axis=1)) if d.ndim == 2 else np.abs(d)
    return out


def _terms(pos, a, b, m, n):
    am, bm, an, bn = _dist(pos, a, m), _dist(pos, b, m), _dist(pos, a, n), _dist(pos, b, n)
    for d in (am, bm, an, bn):
        if np.any(d == 0):
            raise ERTError("Current and potential electrodes coincide")
    return am, bm, an, bn


def geometric_factor(pos, a, b, m, n) -> np.ndarray:
    """Half-space geometric factor k (m). ``pos``: (n,) along-line x or (n, d) coordinates."""
    pos = np.asarray(pos, dtype=float)
    a, b, m, n = (np.asarray(v, dtype=int) for v in (a, b, m, n))
    am, bm, an, bn = _terms(pos, a, b, m, n)
    g = 1 / am - 1 / bm - 1 / an + 1 / bn
    with np.errstate(divide="ignore"):
        return np.where(np.abs(g) < 1e-15, np.inf, 2 * np.pi / g)


def median_depth(x: np.ndarray, a, b, m, n, tol: float = 1e-6) -> np.ndarray:
    """Edwards (1977) median depth of investigation for surface electrodes (flat), vectorised."""
    x = np.asarray(x, dtype=float)
    a, b, m, n = (np.asarray(v, dtype=int) for v in (a, b, m, n))
    am, bm, an, bn = _terms(x, a, b, m, n)
    rs = np.stack([am, bm, an, bn])
    sg = np.array([1.0, -1.0, -1.0, 1.0])[:, None]
    fin = np.isfinite(rs)
    base = np.where(fin, sg / np.where(fin, rs, 1.0), 0.0).sum(axis=0)

    def F(z):
        t = np.where(fin, sg / np.sqrt(np.where(fin, rs, 1.0) ** 2 + 4 * z**2), 0.0).sum(axis=0)
        return 1 - t / base

    lo = np.zeros(a.shape)
    hi = np.nanmax(np.where(fin, rs, 0.0), axis=0) * 20 + 1.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        f = F(mid)
        lo = np.where(f < 0.5, mid, lo)
        hi = np.where(f >= 0.5, mid, hi)
        if np.max(hi - lo) < tol:
            break
    return 0.5 * (lo + hi)


def classify(x: np.ndarray, a, b, m, n) -> list[str]:
    """Array type per quadripole (for display): wenner, schlumberger, dipole-dipole, pole-dipole, pole-pole, other."""
    x = np.asarray(x, dtype=float)
    out = []
    for A, B, M, N in zip(a, b, m, n):
        if B < 0 and N < 0:
            out.append("pole-pole")
            continue
        if B < 0 or N < 0:
            out.append("pole-dipole")
            continue
        xa, xb, xm, xn = x[A], x[B], x[M], x[N]
        lo, hi = sorted((xa, xb))
        if lo < min(xm, xn) and max(xm, xn) < hi:
            ab, mn = abs(xb - xa), abs(xn - xm)
            mid_ok = abs((xa + xb) / 2 - (xm + xn) / 2) < 1e-6 * max(ab, 1)
            if mid_ok and abs(ab - 3 * mn) < 1e-6 * ab:
                out.append("wenner")
            elif mid_ok:
                out.append("schlumberger")
            else:
                out.append("other")
        elif max(xm, xn) < lo or min(xm, xn) > hi:
            out.append("dipole-dipole")
        else:
            out.append("other")
    return out


def pseudo_x(x: np.ndarray, a, b, m, n) -> np.ndarray:
    """Plotting position: mean of the non-pole electrode positions."""
    x = np.asarray(x, dtype=float)
    idx = np.stack([np.asarray(v, dtype=int) for v in (a, b, m, n)])
    vals = np.where(idx >= 0, x[np.clip(idx, 0, None)], np.nan)
    return np.nanmean(vals, axis=0)


# ------------------------------------------------------------------ QC


@dataclass
class QCResult:
    flags: list[list[str]]
    reciprocal_error: np.ndarray  # % for data with a reciprocal, NaN otherwise
    summary: dict


def qc(a, b, m, n, r, k, ip=None, *, max_k: float = 1e5, max_recip_pct: float = 5.0, rhoa_range=(0.1, 1e6)) -> QCResult:
    a, b, m, n = (np.asarray(v, dtype=int) for v in (a, b, m, n))
    r = np.asarray(r, dtype=float)
    k = np.asarray(k, dtype=float)
    nd = len(r)
    flags: list[list[str]] = [[] for _ in range(nd)]
    rhoa = k * r
    for i in range(nd):
        if not np.isfinite(r[i]):
            flags[i].append("missing")
        elif r[i] == 0:
            flags[i].append("zero_signal")
        if np.isfinite(rhoa[i]) and rhoa[i] <= 0:
            flags[i].append("negative_rhoa")
        elif np.isfinite(rhoa[i]) and not (rhoa_range[0] <= rhoa[i] <= rhoa_range[1]):
            flags[i].append("rhoa_out_of_range")
        if not np.isfinite(k[i]) or abs(k[i]) > max_k:
            flags[i].append("large_geometric_factor")
        if ip is not None and np.isfinite(ip[i]) and (ip[i] < -5 or ip[i] > 1000):
            flags[i].append("ip_out_of_range")
    # reciprocals: (A,B,M,N) <-> (M,N,A,B); polarity of both dipoles swapped gives the same R
    key = {}
    for i, q in enumerate(zip(a, b, m, n)):
        key.setdefault(q, []).append(i)
    rec = np.full(nd, np.nan)
    npairs = 0
    for i, (A, B, M, N) in enumerate(zip(a, b, m, n)):
        for cand in ((M, N, A, B), (N, M, B, A)):
            for j in key.get(cand, []):
                if j != i and np.isfinite(r[i]) and np.isfinite(r[j]):
                    rec[i] = abs(r[i] - r[j]) / (abs(r[i] + r[j]) / 2) * 100 if r[i] + r[j] != 0 else np.inf
        if np.isfinite(rec[i]):
            npairs += 1
            if rec[i] > max_recip_pct:
                flags[i].append("reciprocal_error")
    # exact repeats
    rep = sum(len(v) - 1 for v in key.values() if len(v) > 1)
    counts: dict[str, int] = {}
    for f in flags:
        for x in f:
            counts[x] = counts.get(x, 0) + 1
    finite_rec = rec[np.isfinite(rec)]
    return QCResult(flags, rec, {
        "n_data": nd, "n_flagged": sum(1 for f in flags if f), "counts": counts, "n_with_reciprocal": npairs,
        "reciprocal_error_median_pct": float(np.median(finite_rec)) if finite_rec.size else None,
        "reciprocal_error_p95_pct": float(np.percentile(finite_rec, 95)) if finite_rec.size else None,
        "n_repeats": rep, "parameters": {"max_k": max_k, "max_recip_pct": max_recip_pct, "rhoa_range": list(rhoa_range)},
    })


# ------------------------------------------------------------------ unified data format (pyGIMLi / BERT)


def parse_unified(text: str) -> dict:
    """Parse the unified data format (.dat/.ohm): electrode block then data block.

    Returns {"electrodes": (n, 2) [x, z] (or [x, y, z] reduced to x, z), "fields": [...], "data": {name: array}}.
    Electrode numbers in the file are 1-based; 0 means a pole (returned as -1).
    """
    lines = [ln.split("#", 1)[0].strip() if not ln.strip().startswith("#") else ln.strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    it = iter(lines)

    def nxt():
        for ln in it:
            return ln
        raise ERTError("Unexpected end of file")

    try:
        ne = int(nxt().split()[0])
    except ValueError as exc:
        raise ERTError("First line must be the number of electrodes") from exc
    hdr = nxt()
    if not hdr.startswith("#"):
        raise ERTError("Expected the electrode token line, e.g. '# x z'")
    etok = hdr.lstrip("#").split()
    rows = [list(map(float, nxt().split()))[: len(etok)] for _ in range(ne)]
    E = np.array(rows)
    cols = {t.lower(): i for i, t in enumerate(etok)}
    if "x" not in cols:
        raise ERTError("Electrode block needs an x column")
    ex = E[:, cols["x"]]
    ez = E[:, cols["z"]] if "z" in cols else (E[:, cols["y"]] if "y" in cols and len(etok) == 2 else np.zeros(ne))
    nd = int(nxt().split()[0])
    dh = nxt()
    if not dh.startswith("#"):
        raise ERTError("Expected the data token line, e.g. '# a b m n r'")
    dtok = [t.lower() for t in re.split(r"[\s,]+", dh.lstrip("#").strip()) if t]
    D = np.array([list(map(float, nxt().split()))[: len(dtok)] for _ in range(nd)])
    if D.shape[1] < len(dtok):
        raise ERTError("Data rows have fewer values than tokens")
    data = {t: D[:, i] for i, t in enumerate(dtok)}
    for t in ("a", "b", "m", "n"):
        if t not in data:
            raise ERTError(f"Data block lacks column '{t}'")
        v = data[t].astype(int)
        if np.any(v > ne) or np.any(v < 0):
            raise ERTError(f"Electrode number out of range in column '{t}'")
        data[t] = v - 1  # 0 (pole) -> -1
    return {"electrodes": np.column_stack([ex, ez]), "fields": dtok, "data": data}


def write_unified(path, x, z, a, b, m, n, cols: dict[str, np.ndarray]) -> None:
    with open(path, "w") as f:
        f.write(f"{len(x)}\n# x z\n")
        for xi, zi in zip(x, z):
            f.write(f"{xi:.4f} {zi:.4f}\n")
        names = list(cols)
        f.write(f"{len(a)}\n# a b m n {' '.join(names)}\n")
        for i in range(len(a)):
            vals = " ".join(f"{cols[c][i]:.8g}" for c in names)
            f.write(f"{a[i] + 1} {b[i] + 1} {m[i] + 1} {n[i] + 1} {vals}\n")


__all__ = ["ERTError", "geometric_factor", "median_depth", "classify", "pseudo_x", "qc", "QCResult", "parse_unified", "write_unified"]

