"""Geophysical line/station data: quality control and gridding (pure functions).

Quality control (per line, in acquisition order)
------------------------------------------------
* missing: NaN or a declared dummy value (e.g. -99999, 1e30);
* range: values outside [min, max] declared for the channel (e.g. TMI 20 000 - 70 000 nT);
* spike: normalised fourth difference
      d4[i] = (x[i-2] - 4 x[i-1] + 6 x[i] - 4 x[i+1] + x[i+2]) / 16
  flagged where |d4 - median| > k * 1.4826 * MAD(d4) (robust z-score), |d4| > an absolute floor, and the
  five d4 values centred on the sample correlate (r >= 0.9) with the 1, -4, 6, -4, 1 signature of a
  single-sample spike — so sharp but properly sampled anomalies are not flagged. d4 is computed per
  continuous segment (never across gaps). The fourth difference is the usual noise
  measure of aeromagnetic QC because it removes geology up to a cubic along the line
  (e.g. Reeves, 2005, ch. 5);
* coordinates: missing/non-finite positions, repeated positions;
* spacing: along-line gaps larger than ``gap_factor`` x the median sample spacing.
No value is modified: QC returns flags and statistics.

Gridding
--------
* ``linear``: piecewise-linear interpolation on the Delaunay triangulation (Qhull via SciPy);
* ``cubic``: Clough-Tocher C1 piecewise-cubic interpolation on the same triangulation.
Cells farther than ``blank_distance`` from the nearest observation, or outside the convex hull, are
NoData. Grid nodes are cell centres. Neither method extrapolates.

References
----------
Reeves, C. (2005). Aeromagnetic Surveys: Principles, Practice & Interpretation. Geosoft.
Barber, C.B., Dobkin, D.P., Huhdanpaa, H. (1996). The Quickhull algorithm for convex hulls. ACM TOMS 22(4).
Alfeld, P. (1984). A trivariate Clough-Tocher scheme for tetrahedral data. CAGD 1(2) (2-D C-T scheme as in SciPy).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.interpolate import CloughTocher2DInterpolator, LinearNDInterpolator
from scipy.spatial import cKDTree


class SurveyError(ValueError):
    pass


SPIKE_SIGNATURE = np.array([1.0, -4.0, 6.0, -4.0, 1.0])


def fourth_difference(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    out = np.full(v.shape, np.nan)
    if len(v) >= 5:
        out[2:-2] = (v[:-4] - 4 * v[1:-3] + 6 * v[2:-2] - 4 * v[3:-1] + v[4:]) / 16.0
    return out


@dataclass
class LineQC:
    line: str
    n: int
    length_m: float
    median_spacing_m: float | None
    heading_deg: float | None
    stats: dict
    missing: list[int] = field(default_factory=list)
    out_of_range: list[int] = field(default_factory=list)
    spikes: list[int] = field(default_factory=list)
    gaps: list[dict] = field(default_factory=list)
    noise_d4_mad: float | None = None


def qc_lines(ids: np.ndarray, x: np.ndarray, y: np.ndarray, v: np.ndarray, line: np.ndarray, order: np.ndarray,
             *, dummies: tuple[float, ...] = (), vmin: float | None = None, vmax: float | None = None,
             spike_k: float = 6.0, spike_floor: float = 0.0, gap_factor: float = 3.0, spike_corr: float = 0.9) -> dict:
    """QC of one channel. Arrays are aligned; ``ids`` are record identifiers returned in the flags."""
    ids = np.asarray(ids)
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    v = np.asarray(v, dtype=float).copy()
    line = np.asarray(line).astype(str)
    order = np.asarray(order, dtype=float)
    n = len(ids)
    if not (len(x) == len(y) == len(v) == len(line) == len(order) == n):
        raise SurveyError("QC arrays must have the same length")
    missing = ~np.isfinite(v)
    for d in dummies:
        missing |= np.isclose(v, d, rtol=0, atol=abs(d) * 1e-9 + 1e-12)
    v[missing] = np.nan
    bad_xy = ~(np.isfinite(x) & np.isfinite(y))
    rng = np.zeros(n, dtype=bool)
    if vmin is not None:
        rng |= v < vmin
    if vmax is not None:
        rng |= v > vmax
    # repeated positions (exact duplicates of x, y)
    xy = np.round(np.column_stack([np.where(bad_xy, 0, x), np.where(bad_xy, 0, y)]), 6)
    _, inv, counts = np.unique(xy, axis=0, return_inverse=True, return_counts=True)
    dup = (counts[inv.ravel()] > 1) & ~bad_xy
    lines: list[LineQC] = []
    spikes_all: list = []
    for ln in sorted(set(line.tolist()), key=lambda s: (len(s), s)):
        sel = np.where(line == ln)[0]
        sel = sel[np.argsort(order[sel], kind="stable")]
        lx, ly, lv = x[sel], y[sel], v[sel]
        ok = np.isfinite(lx) & np.isfinite(ly)
        seg = np.hypot(np.diff(lx[ok]), np.diff(ly[ok]))
        med = float(np.median(seg[seg > 0])) if np.any(seg > 0) else None
        gaps = []
        if med:
            okidx = sel[ok]
            for k in np.where(seg > gap_factor * med)[0]:
                gaps.append({"after": ids[okidx[k]].item(), "before": ids[okidx[k + 1]].item(), "length_m": round(float(seg[k]), 3)})
        heading = None
        if ok.sum() >= 2:
            dxl, dyl = lx[ok][-1] - lx[ok][0], ly[ok][-1] - ly[ok][0]
            heading = round(math.degrees(math.atan2(dxl, dyl)) % 360.0, 2)
        valid_v = lv[np.isfinite(lv)]
        # spikes on the valid, ordered values; the 4th difference is computed per continuous segment
        # (never across a data gap)
        vi = np.where(np.isfinite(lv) & ok)[0]
        d4 = np.full(len(vi), np.nan)
        if med and len(vi) > 1:
            step = np.hypot(np.diff(lx[vi]), np.diff(ly[vi]))
            cuts = np.concatenate([[0], np.where(step > gap_factor * med)[0] + 1, [len(vi)]])
        else:
            cuts = np.array([0, len(vi)])
        for a_, b_ in zip(cuts[:-1], cuts[1:]):
            d4[a_:b_] = fourth_difference(lv[vi[a_:b_]])
        sp: list = []
        mad = None
        fin = np.isfinite(d4)
        if fin.sum() >= 5:
            med4 = float(np.median(d4[fin]))
            mad = float(1.4826 * np.median(np.abs(d4[fin] - med4)))
            thr = spike_k * mad
            hit = fin & (np.abs(d4 - med4) > thr) & (np.abs(d4) > spike_floor)
            for j in np.where(hit)[0]:
                lo, hi = j - 2, j + 3
                if lo < 0 or hi > len(d4) or not np.all(np.isfinite(d4[lo:hi])):
                    continue
                w = d4[lo:hi]
                # a single-sample spike produces the 1,-4,6,-4,1 signature centred on it; a sharp but sampled
                # geological anomaly does not. Keep the centre of a well-correlated signature only.
                if np.argmax(np.abs(w)) != 2:
                    continue
                if abs(np.corrcoef(w, SPIKE_SIGNATURE)[0, 1]) < spike_corr:
                    continue
                sp.append(ids[sel[vi[j]]].item())
        spikes_all += sp
        lines.append(LineQC(
            line=ln, n=int(len(sel)), length_m=round(float(seg.sum()), 3), median_spacing_m=None if med is None else round(med, 4),
            heading_deg=heading,
            stats={"min": float(np.min(valid_v)) if valid_v.size else None, "max": float(np.max(valid_v)) if valid_v.size else None,
                   "mean": float(np.mean(valid_v)) if valid_v.size else None, "std": float(np.std(valid_v)) if valid_v.size else None},
            missing=[ids[i].item() for i in sel if missing[i]], out_of_range=[ids[i].item() for i in sel if rng[i]],
            spikes=sp, gaps=gaps, noise_d4_mad=None if mad is None else round(mad, 6),
        ))
    flagged = set(ids[missing | rng | bad_xy].tolist()) | set(spikes_all)
    return {
        "n_records": n, "n_lines": len(lines),
        "counts": {"missing": int(missing.sum()), "out_of_range": int(rng.sum()), "spikes": len(spikes_all),
                   "bad_coordinates": int(bad_xy.sum()), "repeated_positions": int(dup.sum()),
                   "gaps": sum(len(lq.gaps) for lq in lines), "flagged": len(flagged)},
        "flagged_ids": sorted(flagged),
        "bad_coordinate_ids": ids[bad_xy].tolist(), "repeated_position_ids": ids[dup].tolist()[:5000],
        "lines": [lq.__dict__ for lq in lines],
    }


@dataclass
class GridSpec:
    x0: float  # west edge
    y1: float  # north edge
    dx: float
    nx: int
    ny: int

    @property
    def xs(self) -> np.ndarray:
        return self.x0 + (np.arange(self.nx) + 0.5) * self.dx

    @property
    def ys(self) -> np.ndarray:
        return self.y1 - (np.arange(self.ny) + 0.5) * self.dx


def grid_spec(x: np.ndarray, y: np.ndarray, cell: float, max_cells: int = 25_000_000) -> GridSpec:
    if not cell > 0:
        raise SurveyError("Cell size must be positive")
    x0 = math.floor(np.min(x) / cell) * cell
    y0 = math.floor(np.min(y) / cell) * cell
    x1 = math.ceil(np.max(x) / cell) * cell
    y1 = math.ceil(np.max(y) / cell) * cell
    nx, ny = max(1, int(round((x1 - x0) / cell))), max(1, int(round((y1 - y0) / cell)))
    if nx * ny > max_cells:
        raise SurveyError(f"Grid of {nx} x {ny} cells exceeds the limit ({max_cells}); use a larger cell size")
    return GridSpec(x0, y1, cell, nx, ny)


def grid_points(x, y, v, spec: GridSpec, method: str = "linear", blank_distance: float | None = None) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    v = np.asarray(v, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    if len(v) < 3:
        raise SurveyError("At least 3 valid points are needed")
    # average exactly repeated positions (Qhull rejects duplicates)
    key = np.round(np.column_stack([x, y]), 6)
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    vv = np.bincount(inv, weights=v) / np.bincount(inv)
    pts = uniq
    GX, GY = np.meshgrid(spec.xs, spec.ys)
    if method == "linear":
        f = LinearNDInterpolator(pts, vv)
    elif method == "cubic":
        f = CloughTocher2DInterpolator(pts, vv)
    else:
        raise SurveyError(f"Unknown gridding method {method!r}")
    z = f(GX, GY)
    if blank_distance is not None:
        d, _ = cKDTree(pts).query(np.column_stack([GX.ravel(), GY.ravel()]), k=1)
        z[(d > blank_distance).reshape(z.shape)] = np.nan
    return z


def mask_grid(x, y, z: np.ndarray, spec: GridSpec, blank_distance: float | None) -> np.ndarray:
    """NoData outside the convex hull of the samples and, if given, beyond `blank_distance` from the nearest sample: the
    same mask the Delaunay methods produce, applied to a grid computed over the whole rectangle."""
    from scipy.spatial import Delaunay

    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    pts = np.unique(np.round(np.column_stack([x[ok], y[ok]]), 6), axis=0)
    GX, GY = np.meshgrid(spec.xs, spec.ys)
    q = np.column_stack([GX.ravel(), GY.ravel()])
    z = np.array(z, dtype=float, copy=True)
    try:
        outside = Delaunay(pts).find_simplex(q) < 0
    except Exception as exc:  # noqa: BLE001 - Qhull raises its own error type for degenerate input
        raise SurveyError(f"Cannot build the convex hull of the samples: {exc}") from exc
    z[outside.reshape(z.shape)] = np.nan
    if blank_distance is not None:
        d, _ = cKDTree(pts).query(q, k=1)
        z[(d > blank_distance).reshape(z.shape)] = np.nan
    return z


__all__ = ["SurveyError", "fourth_difference", "qc_lines", "GridSpec", "grid_spec", "grid_points", "mask_grid"]
