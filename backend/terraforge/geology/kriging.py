"""Ordinary and simple kriging of point data into blocks (or points) — pure functions.

Covariance
----------
From a variogram model with total sill C(0) = nugget + Σ c_k:  C(h) = C(0) − γ(h) for h ≠ 0 and C(0) at h = 0
(the nugget enters only at zero separation, as in GSLIB ``cova3``). The model rotation/anisotropy is the one of
:mod:`terraforge.geology.variography`.

Block support
-------------
A block is discretised by nd_x × nd_y × nd_z points at the centres of equal sub-cells. Point-to-block covariance
C̄(x_i, V) is the mean of C(x_i − d_k) over the discretisation points; the block variance C̄(V, V) is the mean of
C(d_k − d_l) over all pairs including k = l (GSLIB ``kt3d`` convention, so the nugget contributes C_0/n_d). With a
single discretisation point the system is point kriging at the block centre.

Systems
-------
Ordinary kriging (OK): [C 1; 1ᵀ 0] [λ; μ] = [c̄; 1]; estimate Σλ_i z_i; variance σ²_OK = C̄(V,V) − Σλ_i c̄_i − μ.
Simple kriging (SK) with known mean m: C λ = c̄; estimate m + Σλ_i (z_i − m); variance σ²_SK = C̄(V,V) − Σλ_i c̄_i.

Reported per block: estimate, kriging variance, slope of regression of the true block value on the estimate
(cov(Z_V, Z*) / var(Z*) = λᵀc̄ / λᵀCλ; 1 = conditionally unbiased), kriging efficiency (C̄(V,V) − σ²_K)/C̄(V,V),
sum of weights, number of samples and holes used, mean anisotropic and Euclidean distance to the samples.

Search
------
Samples are searched in an ellipsoid (ranges r1, r2, r3 along the variogram axes — or a separate rotation),
transformed to a unit sphere. The nearest samples (by anisotropic distance) are taken, at most ``max_per_hole`` per
hole, up to ``max_samples``; blocks with fewer than ``min_samples`` are not estimated.

Octant search (GSLIB kt3d ``noct``): the ellipsoid is split into eight octants by its own axes (signs of the three
coordinates in search-ellipsoid units, a sample on an axis plane counted on the positive side). At most
``max_per_octant`` samples are taken from each octant, nearest first, so a block is not estimated from one side only
when samples crowd there; with ``min_octants`` a block is estimated only if its samples occupy at least that many
octants (a block outside the drilling then stays unestimated instead of being extrapolated).

References: Journel & Huijbregts (1978) *Mining Geostatistics* ch. V; Isaaks & Srivastava (1989) ch. 12–13;
Deutsch & Journel (1998) GSLIB kt3d; Krige (1996) and Vann et al. (2003) on the slope of regression and kriging
efficiency.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.spatial import cKDTree

from .variography import Model, axes


def covariance(model: Model, h: np.ndarray) -> np.ndarray:
    """C(h) for separation vectors (..., 3); C(0) includes the nugget."""
    h = np.asarray(h, float)
    c = model.sill - model.gamma(h)
    return c  # model.gamma is 0 at exactly zero separation, so C(0) = total sill


def discretisation(size: tuple[float, float, float], nd: tuple[int, int, int]) -> np.ndarray:
    """Offsets of the discretisation points from the block centre (n_d, 3)."""
    offs = []
    for s, n in zip(size, nd):
        offs.append((np.arange(n) + 0.5) / n * s - s / 2)
    X, Y, Z = np.meshgrid(*offs, indexing="ij")
    return np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])


def block_variance(model: Model, disc: np.ndarray) -> float:
    d = disc[:, None, :] - disc[None, :, :]
    return float(covariance(model, d).mean())


@dataclass
class Search:
    ranges: tuple[float, float, float]
    azimuth: float = 0.0
    dip: float = 0.0
    rake: float = 0.0
    min_samples: int = 4
    max_samples: int = 24
    max_per_hole: int | None = None
    max_per_octant: int | None = None
    min_octants: int = 0

    def validate(self) -> None:
        if any(r <= 0 for r in self.ranges):
            raise ValueError("search ranges must be > 0")
        if not (1 <= self.min_samples <= self.max_samples <= 200):
            raise ValueError("need 1 ≤ min_samples ≤ max_samples ≤ 200")
        if self.max_per_hole is not None and self.max_per_hole < 1:
            raise ValueError("max_per_hole must be ≥ 1")
        if self.max_per_octant is not None and self.max_per_octant < 1:
            raise ValueError("max_per_octant must be ≥ 1")
        if not 0 <= self.min_octants <= 8:
            raise ValueError("min_octants must be between 0 and 8")
        if self.max_per_octant is not None and 8 * self.max_per_octant < self.min_samples:
            raise ValueError("8 × max_per_octant must be at least min_samples")

    def transform(self) -> np.ndarray:
        """Matrix mapping a vector to search-ellipsoid units (unit sphere = search boundary)."""
        R = axes(self.azimuth, self.dip, self.rake)
        return (R.T / np.asarray(self.ranges)).T  # rows: u_k / r_k


@dataclass
class KrigeResult:
    estimate: np.ndarray
    variance: np.ndarray
    slope: np.ndarray
    efficiency: np.ndarray
    weight_sum: np.ndarray
    n_samples: np.ndarray
    n_holes: np.ndarray
    mean_aniso_dist: np.ndarray
    mean_dist: np.ndarray
    block_variance: float
    failed: int
    too_few_octants: int = 0


class Neighbourhood:
    """Search of the samples around each target (shared by ordinary/simple and indicator kriging)."""

    def __init__(self, xyz: np.ndarray, hole: np.ndarray, targets: np.ndarray, search: Search, exclude_self: bool = False):
        search.validate()
        self.xyz, self.hole, self.targets, self.search, self.exclude_self = xyz, hole, targets, search, exclude_self
        self.T = T = search.transform()
        tree = cKDTree(xyz @ T.T)
        self.constrained = bool(search.max_per_hole or search.max_per_octant)
        n = len(xyz)
        k_query = min(n, search.max_samples * (8 if search.max_per_octant else 4) if self.constrained
                      else search.max_samples + (1 if exclude_self else 0))
        k_query = max(k_query, 1)
        dist, idx = tree.query(targets @ T.T, k=k_query, distance_upper_bound=1.0)
        if k_query == 1:
            dist, idx = dist[:, None], idx[:, None]
        self.dist, self.idx = dist, idx

    def select(self, t: int) -> tuple[np.ndarray, np.ndarray, str]:
        """(sample indices, anisotropic distances, status) for target t; status 'ok', 'few' or 'octants'."""
        search, xyz, hole = self.search, self.xyz, self.hole
        ok = np.isfinite(self.dist[t])
        cand, dd = self.idx[t][ok], self.dist[t][ok]
        if self.exclude_self:
            keep = np.linalg.norm(xyz[cand] - self.targets[t], axis=1) > 1e-9
            cand, dd = cand[keep], dd[keep]
        octs = octants((xyz[cand] - self.targets[t]) @ self.T.T) if (search.max_per_octant or search.min_octants) else None
        if self.constrained:
            sel, per, per_o = [], {}, {}
            for j, c_ in enumerate(cand):
                hh = hole[c_]
                if search.max_per_hole and per.get(hh, 0) >= search.max_per_hole:
                    continue
                if search.max_per_octant and per_o.get(octs[j], 0) >= search.max_per_octant:
                    continue
                per[hh] = per.get(hh, 0) + 1
                if octs is not None:
                    per_o[octs[j]] = per_o.get(octs[j], 0) + 1
                sel.append(j)
                if len(sel) == search.max_samples:
                    break
            sel_a = np.array(sel, dtype=int)
            cand, dd = cand[sel_a], dd[sel_a]
            if octs is not None:
                octs = octs[sel_a]
        else:
            cand, dd = cand[: search.max_samples], dd[: search.max_samples]
            if octs is not None:
                octs = octs[: search.max_samples]
        if len(cand) < search.min_samples:
            return cand, dd, "few"
        if search.min_octants and len(np.unique(octs)) < search.min_octants:
            return cand, dd, "octants"
        return cand, dd, "ok"


def krige(xyz: np.ndarray, z: np.ndarray, hole: np.ndarray | None, targets: np.ndarray, model: Model, search: Search,
          method: str = "ok", sk_mean: float | None = None, block_size: tuple[float, float, float] | None = None,
          nd: tuple[int, int, int] = (1, 1, 1), exclude_self: bool = False, progress=None) -> KrigeResult:
    """Krige every target (block centre). ``exclude_self`` drops samples at the target location (cross-validation)."""
    search.validate()
    if method not in ("ok", "sk"):
        raise ValueError("method must be 'ok' or 'sk'")
    if method == "sk" and sk_mean is None:
        raise ValueError("simple kriging needs a mean")
    xyz, z, targets = np.asarray(xyz, float), np.asarray(z, float), np.asarray(targets, float)
    if hole is None:
        hole = np.arange(len(z))
    disc = discretisation(block_size, nd) if block_size is not None and int(np.prod(nd)) > 1 else np.zeros((1, 3))
    bvar = block_variance(model, disc)
    nb = Neighbourhood(xyz, hole, targets, search, exclude_self)
    nt = len(targets)
    out = {k: np.full(nt, np.nan) for k in ("estimate", "variance", "slope", "efficiency", "weight_sum", "mad", "md")}
    n_s = np.zeros(nt, dtype=np.int32)
    n_h = np.zeros(nt, dtype=np.int32)
    failed = 0
    few_oct = 0
    step = max(1, nt // 100)
    for t in range(nt):
        if progress and t % step == 0:
            progress(t / nt)
        cand, dd, status = nb.select(t)
        if status == "octants":
            few_oct += 1
        if status != "ok":
            continue
        n = len(cand)
        P = xyz[cand]
        C = covariance(model, P[:, None, :] - P[None, :, :])
        c = covariance(model, (targets[t] + disc)[None, :, :] - P[:, None, :]).mean(axis=1)
        try:
            if method == "ok":
                A = np.zeros((n + 1, n + 1))
                A[:n, :n] = C
                A[:n, n] = A[n, :n] = 1.0
                sol = np.linalg.solve(A, np.append(c, 1.0))
                lam, mu = sol[:n], sol[n]
                est = float(lam @ z[cand])
                var = bvar - float(lam @ c) - mu
            else:
                lam = np.linalg.solve(C, c)
                est = float(sk_mean + lam @ (z[cand] - sk_mean))
                var = bvar - float(lam @ c)
        except np.linalg.LinAlgError:
            failed += 1
            continue
        vz = float(lam @ C @ lam)
        out["estimate"][t] = est
        out["variance"][t] = max(var, 0.0)
        out["slope"][t] = float(lam @ c) / vz if vz > 0 else np.nan
        out["efficiency"][t] = (bvar - max(var, 0.0)) / bvar if bvar > 0 else np.nan
        out["weight_sum"][t] = float(lam.sum())
        out["mad"][t] = float(dd.mean())
        out["md"][t] = float(np.linalg.norm(P - targets[t], axis=1).mean())
        n_s[t] = n
        n_h[t] = len(np.unique(hole[cand]))
    if progress:
        progress(1.0)
    return KrigeResult(out["estimate"], out["variance"], out["slope"], out["efficiency"], out["weight_sum"], n_s, n_h,
                       out["mad"], out["md"], bvar, failed, few_oct)


def octants(u: np.ndarray) -> np.ndarray:
    """Octant index 0–7 of vectors in search-ellipsoid coordinates (bit k set when coordinate k ≥ 0)."""
    u = np.atleast_2d(u)
    return ((u[:, 0] >= 0).astype(int) | ((u[:, 1] >= 0).astype(int) << 1) | ((u[:, 2] >= 0).astype(int) << 2))


def cross_validate(xyz, z, hole, model: Model, search: Search, method="ok", sk_mean=None, leave_hole_out: bool = False) -> dict:
    """Leave-one-out (or leave-one-hole-out) cross-validation at the data points (point kriging)."""
    z = np.asarray(z, float)
    est = np.full(len(z), np.nan)
    var = np.full(len(z), np.nan)
    if leave_hole_out:
        for h in np.unique(hole):
            m = hole == h
            r = krige(xyz[~m], z[~m], hole[~m], xyz[m], model, search, method, sk_mean)
            est[m], var[m] = r.estimate, r.variance
    else:
        r = krige(xyz, z, hole, xyz, model, search, method, sk_mean, exclude_self=True)
        est, var = r.estimate, r.variance
    ok = np.isfinite(est)
    err = est[ok] - z[ok]
    std = err / np.sqrt(np.maximum(var[ok], 1e-300))
    out = {"n": int(ok.sum()), "not_estimated": int((~ok).sum()),
           "mean_error": float(err.mean()) if ok.any() else None,
           "rmse": float(math.sqrt((err**2).mean())) if ok.any() else None,
           "mean_standardised_error": float(std.mean()) if ok.any() else None,
           "mean_squared_standardised_error": float((std**2).mean()) if ok.any() else None,
           "correlation": float(np.corrcoef(est[ok], z[ok])[0, 1]) if ok.sum() > 2 else None}
    # regression of true on estimated (conditional bias): slope 1 = conditionally unbiased
    if ok.sum() > 2 and np.var(est[ok]) > 0:
        out["slope_true_on_estimate"] = float(np.cov(z[ok], est[ok])[0, 1] / np.var(est[ok], ddof=1))
    return {"summary": out, "estimate": est, "variance": var}


__all__ = ["covariance", "discretisation", "block_variance", "Search", "Neighbourhood", "KrigeResult", "krige", "cross_validate"]
