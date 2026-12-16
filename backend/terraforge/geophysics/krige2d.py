"""Ordinary kriging of survey data onto a regular grid (2-D, point support), with the kriging standard deviation.

Model
-----
The variogram model is :class:`terraforge.geology.variography.Model` restricted to the horizontal plane (dip = rake = 0):
azimuth of the major axis clockwise from north, practical ranges along the major axis and across it, nugget and one
or more spherical / exponential / Gaussian structures. Covariance C(h) = C(0) - gamma(h), C(0) = total sill (the
nugget enters only at zero separation, GSLIB convention), as in :mod:`terraforge.geology.kriging`.

System
------
For each grid node x0 with neighbours x_1..x_n (ordinary kriging, unknown constant local mean):

    [C 1; 1' 0] [lambda; mu] = [c0; 1],   estimate = sum lambda_i z_i,   variance = C(0) - lambda' c0 - mu

(Journel & Huijbregts 1978, ch. V; Isaaks & Srivastava 1989, ch. 12). Nodes are kriged in batches with
numpy's batched LAPACK solver; a node with fewer than ``n_neighbours`` usable neighbours gets decoupled dummy
rows (weight 0), so the system of every node in a batch has the same size. The result equals the node-by-node
kriging of :func:`terraforge.geology.kriging.krige` (checked in the tests to 1e-9).

Neighbourhood
-------------
The ``n_neighbours`` nearest samples by anisotropic distance (distance scaled across the major axis by the range
ratio), optionally within ``search_radius`` (along the major axis; across it scaled by the same ratio), and
optionally at most ceil(n / 4) per quadrant of the anisotropy axes ("quadrant search"), so that on line surveys a
node does not take all its neighbours from the nearest line.

Data reduction
--------------
Line surveys sample much more densely along the lines than across them. By default the samples falling in the same
grid square (between four nodes) are averaged first, position and value, as before minimum-curvature gridding.
This bounds the number of samples, avoids coincident samples (a singular kriging matrix without a nugget), and
changes the support only below the cell size.

Variogram
---------
:func:`fit_survey_variogram` computes an omnidirectional experimental variogram (on a reproducible random subset of
at most ``max_points`` block-mean samples, to bound the number of pairs) and fits each structure type by weighted
least squares (:func:`terraforge.geology.variography.fit`, weights = number of pairs), keeping the type with the
smallest weighted residual. The fit is isotropic; anisotropy must be set explicitly. Kriging weights depend on the
variogram within the neighbourhood (a few line spacings), so the lag should be short (the gridding operation uses the
cell size by default); a variogram fitted over the whole survey describes the regional variance instead.

Numerical safeguards: a node whose kriging weights add up, in absolute value, to more than UNSTABLE_WEIGHT_SUM is
left empty and counted (nearly singular system); a fitted Gaussian model gets a nugget of at least GAUSSIAN_MIN_NUGGET
of the sill (a Gaussian variogram without nugget makes the kriging matrix nearly singular).

Limitations: the moving-neighbourhood ordinary kriging assumes a locally constant mean (no drift model); the kriging
standard deviation measures the data configuration under the stated model, not the adequacy of the model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from ..geology.variography import TYPES, Direction, FitSpec, Model, Structure, experimental, fit
from .survey import GridSpec, SurveyError

REFERENCES = [
    "Journel, A.G., Huijbregts, C.J. (1978). Mining Geostatistics. Academic Press, ch. V.",
    "Isaaks, E.H., Srivastava, R.M. (1989). An Introduction to Applied Geostatistics. Oxford University Press, ch. 12-13.",
    "Deutsch, C.V., Journel, A.G. (1998). GSLIB: Geostatistical Software Library and User's Guide, 2nd ed. Oxford "
    "University Press (kt3d).",
]

MAX_NEIGHBOURS = 64
MAX_NODES = 16_000_000
BATCH = 8000
# A node whose weights add up in absolute value to more than this is numerically unstable (nearly singular system, e.g.
# a Gaussian variogram without nugget: on a synthetic line survey the median sum was 8 400 and errors reached 4 600 nT,
# against 1.1-1.9 for stable models); it is left empty and counted.
UNSTABLE_WEIGHT_SUM = 10.0
# Smallest nugget, as a fraction of the total sill, given to a fitted Gaussian model (same survey: 1e-4 removed the
# instability, largest weight sum 2.8, without changing the estimate elsewhere).
GAUSSIAN_MIN_NUGGET = 1e-4
MAX_CANDIDATES = 4096  # largest candidate pool examined per node by the quadrant search


def model_2d(nugget: float, structures: list[tuple[str, float, float, float]], azimuth: float = 0.0) -> Model:
    """Horizontal model from (type, sill, range along the major axis, range across it) tuples."""
    return Model(nugget=float(nugget), structures=[Structure(t, float(s), (float(a1), float(a2), float(a2)))
                                                   for t, s, a1, a2 in structures], azimuth=float(azimuth))


def _cov(model: Model, dx: np.ndarray, dy: np.ndarray) -> np.ndarray:
    h = np.stack([dx, dy, np.zeros_like(dx)], axis=-1)
    return model.sill - model.gamma(h)


def _search_frame(model: Model) -> tuple[np.ndarray, float]:
    """(2 x 2 matrix mapping (dx, dy) to (along major, across scaled to major units), anisotropy ratio)."""
    r = model.R
    s0 = model.structures[0] if model.structures else None
    ratio = (s0.ranges[0] / s0.ranges[1]) if s0 else 1.0
    m = np.array([r[0, :2], r[1, :2] * ratio])
    return m, ratio


@dataclass
class KrigeGridResult:
    estimate: np.ndarray  # (ny, nx), north row first
    std: np.ndarray  # kriging standard deviation (same units as the data)
    n_used: np.ndarray  # neighbours used per node
    n_samples: int  # samples after block averaging
    failed: int  # nodes whose system was singular or numerically unstable (left NaN)


def _select(dist: np.ndarray, idx: np.ndarray, rel: np.ndarray | None, n: int, sectors: bool) -> np.ndarray:
    """Columns of `idx` to keep per row: the n nearest (already sorted), at most ceil(n/4) per quadrant if `sectors`.
    Returns a boolean mask (rows, k)."""
    valid = np.isfinite(dist)
    if not sectors:
        rank = np.cumsum(valid, axis=1)
        return valid & (rank <= n)
    q = (rel[..., 0] >= 0).astype(np.int8) * 2 + (rel[..., 1] >= 0).astype(np.int8)  # quadrant 0..3
    per = math.ceil(n / 4)
    keep = valid.copy()
    for s in range(4):
        in_s = valid & (q == s)
        keep &= ~in_s | (np.cumsum(in_s, axis=1) <= per)
    rank = np.cumsum(keep, axis=1)
    return keep & (rank <= n)


def _neighbours(tree, pts, q, k, ub, n, sectors):
    """Neighbour indices (rows, n), validity mask and counts for query points q (search frame)."""
    ns = len(pts)
    dist, idx = tree.query(q, k=k, distance_upper_bound=ub)
    if k == 1:
        dist, idx = dist[:, None], idx[:, None]
    safe = np.where(idx < ns, idx, 0)
    rel = pts[safe] - q[:, None, :]
    keep = _select(dist, idx, rel, n, sectors)
    cnt = keep.sum(axis=1)
    order = np.argsort(~keep, axis=1, kind="stable")[:, :n]
    nb = np.take_along_axis(safe, order, axis=1)
    live = np.take_along_axis(keep, order, axis=1)
    if nb.shape[1] < n:  # fewer candidates than n
        pad = n - nb.shape[1]
        nb = np.pad(nb, ((0, 0), (0, pad)))
        live = np.pad(live, ((0, 0), (0, pad)))
    return nb, live, cnt


def _short(live, cnt, nb, pts, q, n) -> np.ndarray:
    """Rows where some quadrant holds fewer than ceil(n/4) of the selected neighbours."""
    rel = pts[nb] - q[:, None, :]
    quad = (rel[..., 0] >= 0).astype(np.int8) * 2 + (rel[..., 1] >= 0).astype(np.int8)
    per = math.ceil(n / 4)
    return np.any(np.stack([((quad == s_) & live).sum(axis=1) < per for s_ in range(4)]), axis=0)


def krige_points(xs: np.ndarray, ys: np.ndarray, vs: np.ndarray, tx: np.ndarray, ty: np.ndarray, model: Model,
                 n_neighbours: int = 16, min_neighbours: int = 4, search_radius: float | None = None,
                 sectors: bool = True, progress=None) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Ordinary point kriging of samples (xs, ys, vs) at targets (tx, ty). Returns (estimate, variance, n_used, failed),
    where `failed` counts nodes whose system was singular or numerically unstable (sum of |weights| above
    UNSTABLE_WEIGHT_SUM); those nodes are NaN."""
    if not 1 <= min_neighbours <= n_neighbours <= MAX_NEIGHBOURS:
        raise SurveyError(f"Need 1 <= minimum neighbours <= neighbours <= {MAX_NEIGHBOURS}")
    if search_radius is not None and not search_radius > 0:
        raise SurveyError("The search radius must be positive")
    if model.sill <= 0:
        raise SurveyError("The variogram model has zero sill")
    xs, ys, vs = (np.asarray(a, float) for a in (xs, ys, vs))
    tx, ty = np.asarray(tx, float), np.asarray(ty, float)
    ns, nt = len(vs), len(tx)
    if ns < min_neighbours:
        raise SurveyError(f"Only {ns} samples: fewer than the minimum number of neighbours ({min_neighbours})")
    frame, _ = _search_frame(model)
    pts = np.column_stack([xs, ys]) @ frame.T
    tree = cKDTree(pts)
    k = min(ns, n_neighbours * (3 if sectors else 1))
    ub = search_radius if search_radius is not None else np.inf
    c00 = model.sill
    est = np.full(nt, np.nan)
    var = np.full(nt, np.nan)
    used = np.zeros(nt, dtype=np.int32)
    failed = 0
    n = n_neighbours
    for b0 in range(0, nt, BATCH):
        b1 = min(b0 + BATCH, nt)
        q = np.column_stack([tx[b0:b1], ty[b0:b1]]) @ frame.T
        nb, live, cnt = _neighbours(tree, pts, q, k, ub, n, sectors)
        if sectors:  # a quadrant still short of neighbours while the candidate pool was full: look further
            kk = k
            need = _short(live, cnt, nb, pts, q, n) & (cnt < n)
            while need.any() and kk < min(ns, MAX_CANDIDATES):
                kk = min(kk * 4, ns, MAX_CANDIDATES)
                r_ = np.nonzero(need)[0]
                nb2, live2, cnt2 = _neighbours(tree, pts, q[r_], kk, ub, n, sectors)
                nb[r_], live[r_], cnt[r_] = nb2, live2, cnt2
                need[r_] = _short(live2, cnt2, nb2, pts, q[r_], n) & (cnt2 < n) & (kk < min(ns, MAX_CANDIDATES))
        ok = cnt >= min_neighbours
        rows = np.nonzero(ok)[0]
        if len(rows):
            nb_, lv = nb[rows], live[rows]
            px, py = xs[nb_], ys[nb_]
            cmat = _cov(model, px[:, :, None] - px[:, None, :], py[:, :, None] - py[:, None, :])
            c0 = _cov(model, tx[b0:b1][rows][:, None] - px, ty[b0:b1][rows][:, None] - py)
            m = len(rows)
            a = np.zeros((m, n + 1, n + 1))
            a[:, :n, :n] = cmat
            a[:, :n, n] = 1.0
            a[:, n, :n] = 1.0
            dead = ~lv
            # decouple padding entries: identity row/column, no unbiasedness term, zero right-hand side -> weight 0
            a[:, :n, :n] *= (lv[:, :, None] & lv[:, None, :])
            di = np.arange(n)
            a[:, di, di] = np.where(dead, 1.0, a[:, di, di])
            a[:, :n, n] *= lv
            a[:, n, :n] *= lv
            rhs = np.concatenate([np.where(lv, c0, 0.0), np.ones((m, 1))], axis=1)
            try:
                sol = np.linalg.solve(a, rhs[..., None])[..., 0]
                good = np.ones(m, dtype=bool)
            except np.linalg.LinAlgError:
                sol = np.full((m, n + 1), np.nan)
                good = np.zeros(m, dtype=bool)
                for i in range(m):
                    try:
                        sol[i] = np.linalg.solve(a[i], rhs[i])
                        good[i] = True
                    except np.linalg.LinAlgError:
                        pass
            lam, mu = sol[:, :n], sol[:, n]
            e = np.einsum("ij,ij->i", lam, np.where(lv, vs[nb_], 0.0))
            v = c00 - np.einsum("ij,ij->i", lam, np.where(lv, c0, 0.0)) - mu
            good &= np.isfinite(e) & np.isfinite(v) & (np.abs(lam).sum(axis=1) <= UNSTABLE_WEIGHT_SUM)
            failed += int((~good).sum())
            r = rows[good] + b0
            est[r] = e[good]
            var[r] = np.maximum(v[good], 0.0)
            used[r] = cnt[rows[good]]
        if progress:
            progress(b1 / nt)
    return est, var, used, failed


def krige_grid(x, y, v, spec: GridSpec, model: Model, n_neighbours: int = 16, min_neighbours: int = 4,
               search_radius: float | None = None, sectors: bool = True, block_average: bool = True,
               progress=None) -> KrigeGridResult:
    """Ordinary kriging of survey samples onto every node of `spec` (see module docstring)."""
    from .mincurv import block_mean

    x, y, v = (np.asarray(a, dtype=float) for a in (x, y, v))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    if spec.nx * spec.ny > MAX_NODES:
        raise SurveyError(f"Kriging grid of {spec.nx * spec.ny:,} nodes exceeds the limit of {MAX_NODES:,}; use a larger cell size")
    if block_average:
        col, row, vm, _ = block_mean(x, y, v, spec)
        x = spec.x0 + (col + 0.5) * spec.dx
        y = spec.y1 - (row + 0.5) * spec.dx
        v = vm
    gx, gy = np.meshgrid(spec.xs, spec.ys)
    est, var, used, failed = krige_points(x, y, v, gx.ravel(), gy.ravel(), model, n_neighbours, min_neighbours,
                                          search_radius, sectors, progress)
    shape = (spec.ny, spec.nx)
    return KrigeGridResult(est.reshape(shape), np.sqrt(var).reshape(shape), used.reshape(shape), len(v), failed)


def fit_survey_variogram(x, y, v, lag: float, n_lags: int, structure_types: tuple[str, ...] = TYPES,
                         max_points: int = 20_000, seed: int = 0, fit_nugget: bool = True) -> dict:
    """Omnidirectional experimental variogram and isotropic fits (see module docstring). Returns the experimental
    lags, every fit, and the chosen model (smallest pair-weighted residual)."""
    x, y, v = (np.asarray(a, dtype=float) for a in (x, y, v))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    if len(v) < 10:
        raise SurveyError("At least 10 samples are needed to estimate a variogram")
    subset = None
    if len(v) > max_points:
        sel = np.random.default_rng(seed).choice(len(v), max_points, replace=False)
        x, y, v = x[sel], y[sel], v[sel]
        subset = {"points": max_points, "seed": seed}
    xyz = np.column_stack([x, y, np.zeros_like(x)])
    try:
        exp = experimental(xyz, v, [Direction(0.0, 0.0, angle_tol=90.0, label="omnidirectional")], lag, n_lags)
    except ValueError as exc:
        raise SurveyError(str(exc)) from exc
    var = float(np.var(v))
    lags = [lg for lg in exp[0]["lags"] if lg["gamma"] is not None]
    if len(lags) < 3:
        raise SurveyError("Fewer than 3 lags hold pairs: increase the lag or the number of lags")
    fits = []
    for t in structure_types:
        start = model_2d(0.05 * var if fit_nugget else 0.0, [(t, 0.95 * var, lag * n_lags / 3, lag * n_lags / 3)])
        try:
            r = fit(start, exp, FitSpec(fix_nugget=not fit_nugget), data_variance=var)
        except ValueError as exc:
            fits.append({"type": t, "error": str(exc)})
            continue
        m = Model.from_dict(r["model"])
        s = m.structures[0]
        notes = [w for w in r.get("warnings", []) if not w.startswith("No experimental points within")]
        nugget = m.nugget
        if t == "gaussian" and nugget < GAUSSIAN_MIN_NUGGET * (nugget + s.sill):
            nugget = GAUSSIAN_MIN_NUGGET * (nugget + s.sill)
            notes.append(f"Nugget raised to {GAUSSIAN_MIN_NUGGET:g} x the sill ({nugget:.3g}): a Gaussian model without nugget "
                         "makes kriging numerically unstable")
        iso = model_2d(nugget, [(t, s.sill, s.ranges[0], s.ranges[0])])  # omnidirectional: isotropic
        h = np.array([lg["h"] for lg in lags])
        g = np.array([lg["gamma"] for lg in lags])
        w = np.array([lg["pairs"] for lg in lags], float)
        resid = float(np.sum(w * (iso.gamma_along(0.0, 0.0, h) - g) ** 2) / np.sum(w))
        fits.append({"type": t, "nugget": iso.nugget, "sill": s.sill, "range": s.ranges[0], "weighted_mse": resid,
                     "warnings": notes})
    good = [f for f in fits if "error" not in f]
    if not good:
        raise SurveyError("No variogram model could be fitted: " + "; ".join(f["error"] for f in fits))
    best = min(good, key=lambda f: f["weighted_mse"])
    return {"experimental": lags, "lag": lag, "n_lags": n_lags, "data_variance": var, "subset": subset, "fits": fits,
            "chosen": best}


__all__ = ["KrigeGridResult", "MAX_NEIGHBOURS", "REFERENCES", "fit_survey_variogram", "krige_grid", "krige_points",
           "model_2d"]
