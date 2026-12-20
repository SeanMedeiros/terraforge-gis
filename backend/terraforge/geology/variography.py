"""3-D variography: anisotropic variogram models, directional experimental variograms, variogram maps, fitting.

Coordinates are x = east, y = north, z = up (metres, projected CRS).

Directions
----------
A direction is (azimuth, dip): azimuth in degrees clockwise from north, dip in degrees *below* the horizontal
(positive down). Unit vector: (sin az·cos dip, cos az·cos dip, −sin dip).

Anisotropy (rotation) convention
--------------------------------
Three angles define the ellipsoid axes:

* ``azimuth`` (α) — azimuth of the major axis, clockwise from north;
* ``dip`` (β) — plunge of the major axis below the horizontal (positive down);
* ``rake`` (θ) — rotation of the two other axes about the major axis. With θ = 0 the semi-major axis is
  horizontal, at azimuth α + 90°; positive θ turns the semi-major axis downwards (its end at α + 90° dips).

The minor axis is perpendicular to both (minor = semi × major). With α = β = θ = 0 the axes are major = north,
semi-major = east, minor = up. The axis vectors are always reported alongside the angles so the
ellipsoid is unambiguous. Ranges a1 ≥ a2 ≥ a3 are not enforced (any order is allowed, but "major" is then a label).

Anisotropic distance: h' = sqrt((h·u1/a1)² + (h·u2/a2)² + (h·u3/a3)²); a structure is evaluated at h' with unit
range.

Models (``sill`` c, practical range a): spherical c[1.5r − 0.5r³] (r = h/a ≤ 1, then c); exponential c[1 − exp(−3r)];
Gaussian c[1 − exp(−3r²)]. The exponential and Gaussian reach 95 % of the sill at r = 1 (practical range).
γ(0) = 0; the nugget applies for h > 0.

Experimental directional variogram
----------------------------------
γ(h_k) = Σ (z_i − z_j)² / 2N(h_k) over pairs whose separation vector h satisfies: angle between h and ±d ≤ angular
tolerance, distance of the far point from the direction line (bandwidth) ≤ b, and |h| in the lag class
[kΔ − Δ·tol, kΔ + Δ·tol] (lag tolerance tol = 0.5 by default, i.e. contiguous classes). Optionally pairs may be
restricted to different holes or to the same hole.

Fitting
-------
Weighted least squares on all directional points: minimise Σ w_k (γ̂_k − γ(h_k))² with w_k = N(h_k) (number of
pairs; default) or N(h_k)/γ(h_k)² (Cressie 1985, iterated). Free parameters: nugget, the sill of each structure and
its three ranges; the rotation and structure types are chosen by the user (from variogram maps and geology) and are
not fitted. Any parameter can be fixed. A range is fitted only if some experimental point lies within 45° of that
axis; otherwise it keeps its value and a warning says so. Ranges ending at the upper bound (20 × the largest lag) and
total sills outside 0.5–1.5 × the data variance are reported.

References: Isaaks & Srivastava (1989) ch. 7, 16; Deutsch & Journel (1998) GSLIB §II.3 (gamv, vmodel, setrot);
Cressie (1985) Math. Geol. 17, 563–586; Chilès & Delfiner (2012) ch. 2.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares
from scipy.spatial import cKDTree

TYPES = ("spherical", "exponential", "gaussian")


def direction_vector(azimuth: float, dip: float) -> np.ndarray:
    a, d = math.radians(azimuth), math.radians(dip)
    return np.array([math.sin(a) * math.cos(d), math.cos(a) * math.cos(d), -math.sin(d)])


def vector_to_direction(v: np.ndarray) -> tuple[float, float]:
    v = np.asarray(v, float) / np.linalg.norm(v)
    if v[2] > 0:  # report the downward-pointing (or horizontal) sense
        v = -v
    dip = math.degrees(math.asin(max(-1.0, min(1.0, -v[2]))))
    az = math.degrees(math.atan2(v[0], v[1])) % 360.0
    return az, dip


def axes(azimuth: float, dip: float, rake: float) -> np.ndarray:
    """Rows: unit vectors of the major, semi-major and minor axes (see module docstring)."""
    u1 = direction_vector(azimuth, dip)
    s0 = direction_vector(azimuth + 90.0, 0.0)  # horizontal, perpendicular to u1's azimuth
    n0 = np.cross(u1, s0)  # perpendicular to both; points downward (for a horizontal major axis: straight down)
    t = math.radians(rake)
    u2 = math.cos(t) * s0 + math.sin(t) * n0  # positive rake: the end of the semi axis at azimuth α + 90° dips
    u3 = np.cross(u2, u1)  # minor axis; straight up when all angles are zero
    return np.vstack([u1, u2, u3])


@dataclass
class Structure:
    type: str
    sill: float
    ranges: tuple[float, float, float]

    def __post_init__(self):
        if self.type not in TYPES:
            raise ValueError(f"Unknown structure type {self.type!r}")
        if self.sill < 0 or any(r <= 0 for r in self.ranges):
            raise ValueError("Sill must be ≥ 0 and ranges > 0")


@dataclass
class Model:
    nugget: float
    structures: list[Structure]
    azimuth: float = 0.0
    dip: float = 0.0
    rake: float = 0.0
    _R: np.ndarray | None = field(default=None, repr=False)

    @property
    def R(self) -> np.ndarray:
        if self._R is None:
            self._R = axes(self.azimuth, self.dip, self.rake)
        return self._R

    @property
    def sill(self) -> float:
        return self.nugget + sum(s.sill for s in self.structures)

    def gamma(self, h: np.ndarray) -> np.ndarray:
        """γ for separation vectors h (..., 3)."""
        h = np.asarray(h, float)
        loc = h @ self.R.T  # components along the axes
        dist0 = np.linalg.norm(h, axis=-1)
        g = np.where(dist0 > 1e-12, self.nugget, 0.0)
        for s in self.structures:
            r = np.sqrt(((loc / np.asarray(s.ranges)) ** 2).sum(axis=-1))
            g = g + s.sill * unit_structure(s.type, r)
        return g

    def gamma_along(self, azimuth: float, dip: float, dist: np.ndarray) -> np.ndarray:
        d = direction_vector(azimuth, dip)
        return self.gamma(np.asarray(dist, float)[:, None] * d[None, :])

    def to_dict(self) -> dict:
        ax = self.R
        return {
            "nugget": self.nugget,
            "structures": [{"type": s.type, "sill": s.sill, "ranges": list(s.ranges)} for s in self.structures],
            "azimuth": self.azimuth, "dip": self.dip, "rake": self.rake, "sill": self.sill,
            "axes": {name: dict(zip(("azimuth", "dip"), (round(v, 4) for v in vector_to_direction(ax[i]))))
                     for i, name in enumerate(("major", "semi", "minor"))},
        }

    @classmethod
    def from_dict(cls, d: dict) -> Model:
        return cls(nugget=float(d.get("nugget", 0.0)),
                   structures=[Structure(s["type"], float(s["sill"]), tuple(float(r) for r in s["ranges"])) for s in d.get("structures", [])],
                   azimuth=float(d.get("azimuth", 0.0)), dip=float(d.get("dip", 0.0)), rake=float(d.get("rake", 0.0)))


def unit_structure(kind: str, r: np.ndarray) -> np.ndarray:
    r = np.asarray(r, float)
    if kind == "spherical":
        rr = np.minimum(r, 1.0)
        return 1.5 * rr - 0.5 * rr**3
    if kind == "exponential":
        return 1.0 - np.exp(-3.0 * r)
    if kind == "gaussian":
        return 1.0 - np.exp(-3.0 * r**2)
    raise ValueError(kind)


# ------------------------------------------------------------------------------------------- experimental


@dataclass
class Direction:
    azimuth: float
    dip: float
    angle_tol: float = 22.5
    bandwidth: float | None = None  # None = unlimited
    label: str = ""


def _pairs(xyz: np.ndarray, max_dist: float, group: np.ndarray | None, mode: str) -> tuple[np.ndarray, np.ndarray]:
    tree = cKDTree(xyz)
    pr = tree.query_pairs(max_dist, output_type="ndarray")
    if len(pr) > 30_000_000:
        raise ValueError("Too many pairs; reduce the maximum lag distance")
    i, j = pr[:, 0], pr[:, 1]
    if group is not None and mode != "all":
        same = group[i] == group[j]
        keep = ~same if mode == "between_holes" else same
        i, j = i[keep], j[keep]
    return i, j


def experimental(xyz: np.ndarray, z: np.ndarray, directions: list[Direction], lag: float, n_lags: int,
                 lag_tol: float = 0.5, hole: np.ndarray | None = None, pairs: str = "all",
                 z2: np.ndarray | None = None) -> list[dict]:
    """Directional experimental variograms (see module docstring). With ``z2`` (values of a second variable at the
    same points), the cross variogram γ12(h) = mean of (z_j − z_i)(z2_j − z2_i) / 2 over the pairs."""
    if lag <= 0 or n_lags < 1:
        raise ValueError("lag and n_lags must be positive")
    if not (0 < lag_tol <= 0.5 + 1e-12):
        raise ValueError("lag tolerance must be in (0, 0.5]")
    xyz, z = np.asarray(xyz, float), np.asarray(z, float)
    max_dist = (n_lags + lag_tol) * lag
    i, j = _pairs(xyz, max_dist, hole, pairs)
    h = xyz[j] - xyz[i]
    dist = np.linalg.norm(h, axis=1)
    sq = (z[j] - z[i]) ** 2 if z2 is None else (z[j] - z[i]) * (np.asarray(z2, float)[j] - np.asarray(z2, float)[i])
    nz = dist > 1e-9
    h, dist, sq = h[nz], dist[nz], sq[nz]
    out = []
    for d in directions:
        u = direction_vector(d.azimuth, d.dip)
        proj = h @ u
        cosang = np.abs(proj) / dist
        ok = cosang >= math.cos(math.radians(d.angle_tol)) - 1e-12
        if d.bandwidth is not None:
            perp = np.sqrt(np.maximum(dist**2 - proj**2, 0.0))
            ok &= perp <= d.bandwidth + 1e-9
        k = np.rint(dist / lag).astype(int)
        ok &= (k >= 1) & (k <= n_lags) & (np.abs(dist - k * lag) <= lag_tol * lag + 1e-9)
        kk = k[ok] - 1
        cnt = np.bincount(kk, minlength=n_lags)
        s = np.bincount(kk, weights=sq[ok], minlength=n_lags)
        hs = np.bincount(kk, weights=dist[ok], minlength=n_lags)
        lags = []
        for m in range(n_lags):
            lags.append({"lag": (m + 1) * lag, "h": float(hs[m] / cnt[m]) if cnt[m] else None, "pairs": int(cnt[m]),
                         "gamma": float(s[m] / (2 * cnt[m])) if cnt[m] else None})
        out.append({"azimuth": d.azimuth, "dip": d.dip, "angle_tol": d.angle_tol, "bandwidth": d.bandwidth,
                    "label": d.label, "lags": lags})
    return out


def variogram_map(xyz: np.ndarray, z: np.ndarray, u_axis: np.ndarray, v_axis: np.ndarray, cell: float, n_cells: int,
                  plane_tol: float, hole: np.ndarray | None = None, pairs: str = "all") -> dict:
    """γ on a (2n+1)² grid of lag vectors in the plane spanned by u_axis, v_axis (unit, orthogonal).

    A pair contributes to the cell containing (h·u, h·v) and to the symmetric cell, when its distance from the plane
    |h·w| ≤ plane_tol.
    """
    u = np.asarray(u_axis, float) / np.linalg.norm(u_axis)
    v = np.asarray(v_axis, float) / np.linalg.norm(v_axis)
    w = np.cross(u, v)
    reach = (n_cells + 0.5) * cell
    i, j = _pairs(np.asarray(xyz, float), math.sqrt(2 * reach**2 + plane_tol**2), hole, pairs)
    h = xyz[j] - xyz[i]
    sq = (z[j] - z[i]) ** 2
    hu, hv, hw = h @ u, h @ v, h @ w
    ok = (np.abs(hw) <= plane_tol) & (np.abs(hu) < reach) & (np.abs(hv) < reach)
    size = 2 * n_cells + 1
    s = np.zeros((size, size))
    c = np.zeros((size, size), dtype=np.int64)
    for sign in (1, -1):
        iu = np.rint(sign * hu[ok] / cell).astype(int) + n_cells
        iv = np.rint(sign * hv[ok] / cell).astype(int) + n_cells
        np.add.at(s, (iv, iu), sq[ok])
        np.add.at(c, (iv, iu), 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        g = np.where(c > 0, s / (2 * c), np.nan)
    g[n_cells, n_cells] = np.nan
    return {"cell": cell, "n_cells": n_cells, "gamma": [[None if math.isnan(x) else float(x) for x in row] for row in g],
            "pairs": c.tolist(), "u_axis": u.tolist(), "v_axis": v.tolist()}


# ------------------------------------------------------------------------------------------- fitting


@dataclass
class FitSpec:
    fix_nugget: bool = False
    fix_sills: bool = False
    fix_ranges: bool = False
    weighting: str = "pairs"  # pairs | cressie
    min_pairs: int = 10


SUPPORT_COS = math.cos(math.radians(45.0))


def fit(model: Model, exp_dirs: list[dict], spec: FitSpec, data_variance: float | None = None) -> dict:
    pts = []  # (vector h, gamma, pairs)
    for d in exp_dirs:
        u = direction_vector(d["azimuth"], d["dip"])
        for lg in d["lags"]:
            if lg["gamma"] is None or lg["pairs"] < spec.min_pairs:
                continue
            pts.append((lg["h"] * u, lg["gamma"], lg["pairs"]))
    if len(pts) < 2:
        raise ValueError(f"Too few experimental points with ≥ {spec.min_pairs} pairs to fit")
    H = np.array([p[0] for p in pts])
    G = np.array([p[1] for p in pts])
    N = np.array([p[2] for p in pts], float)
    var_scale = max(float(np.max(G)), 1e-12)
    max_h = float(np.max(np.linalg.norm(H, axis=1)))

    # a range can only be estimated along an axis that some experimental direction (with points) follows within 45°
    R = model.R
    unit_dirs = H / np.linalg.norm(H, axis=1)[:, None]
    supported = [bool(np.max(np.abs(unit_dirs @ R[a])) >= SUPPORT_COS - 1e-12) for a in range(3)]
    axis_names = ("major", "semi-major", "minor")
    warnings: list[str] = []
    if not spec.fix_ranges and not all(supported):
        warnings.append("No experimental points within 45° of the " + ", ".join(axis_names[a] for a in range(3) if not supported[a])
                        + " axis: those ranges are kept at their current values (not fitted)")

    names, x0, lo, hi = [], [], [], []
    if not spec.fix_nugget:
        names.append(("nugget", None, None)); x0.append(model.nugget); lo.append(0.0); hi.append(10 * var_scale)
    for k, s in enumerate(model.structures):
        if not spec.fix_sills:
            names.append(("sill", k, None)); x0.append(s.sill); lo.append(0.0); hi.append(10 * var_scale)
        if not spec.fix_ranges:
            for a in range(3):
                if supported[a]:
                    names.append(("range", k, a)); x0.append(s.ranges[a]); lo.append(max_h * 1e-3); hi.append(max_h * 20)
    if not names:
        raise ValueError("Everything is fixed: nothing to fit")
    x0 = np.clip(np.array(x0, float), np.array(lo) + 1e-12, np.array(hi) - 1e-12)

    def build(x) -> Model:
        m = Model(model.nugget, [Structure(s.type, s.sill, tuple(s.ranges)) for s in model.structures],
                  model.azimuth, model.dip, model.rake)
        for (kind, k, a), v in zip(names, x):
            if kind == "nugget":
                m.nugget = float(v)
            elif kind == "sill":
                m.structures[k].sill = float(v)
            else:
                r = list(m.structures[k].ranges)
                r[a] = float(v)
                m.structures[k].ranges = tuple(r)
        return m

    w = N.copy()
    x = x0
    iters = 3 if spec.weighting == "cressie" else 1
    for _ in range(iters):
        def resid(xx, w=w):
            return np.sqrt(w) * (build(xx).gamma(H) - G) / var_scale
        res = least_squares(resid, x, bounds=(lo, hi), x_scale="jac", max_nfev=4000)
        x = res.x
        if spec.weighting == "cressie":
            gm = np.maximum(build(x).gamma(H), 1e-12 * var_scale)
            w = N / (gm / var_scale) ** 2
    m = build(x)
    pred = m.gamma(H)
    wr = N * (pred - G) ** 2
    for (kind, k, a), v, l_, h_ in zip(names, x, lo, hi):
        if v >= h_ * 0.999:
            what = {"range": f"structure {k + 1} {axis_names[a] if a is not None else ''} range", "sill": f"structure {k + 1} sill",
                    "nugget": "nugget"}[kind]
            warnings.append(f"The {what} reached its upper bound ({h_:.4g}): the variogram does not level off within the lags, "
                            "so sill and range are not determined (consider fixing the sill to the data variance)")
    if data_variance is not None and data_variance > 0:
        ratio = m.sill / data_variance
        if ratio > 1.5 or ratio < 0.5:
            warnings.append(f"Total sill is {ratio:.2f} × the data variance; check the fit (a sill far from the variance often means "
                            "an unreached sill, a trend or too few pairs)")
    return {"model": m.to_dict(), "points": len(pts), "success": bool(res.success), "message": str(res.message),
            "warnings": warnings, "ranges_fitted": [axis_names[a] for a in range(3) if supported[a] and not spec.fix_ranges],
            "weighted_rmse": float(math.sqrt(wr.sum() / N.sum())),
            "relative_rmse": float(math.sqrt(wr.sum() / N.sum()) / var_scale)}


def model_curves(model: Model, exp_dirs: list[dict], n: int = 80) -> list[dict]:
    out = []
    for d in exp_dirs:
        hmax = max([lg["lag"] for lg in d["lags"]] + [1e-9]) * 1.05
        hh = np.linspace(0, hmax, n)
        out.append({"azimuth": d["azimuth"], "dip": d["dip"], "h": hh.tolist(),
                    "gamma": model.gamma_along(d["azimuth"], d["dip"], hh).tolist()})
    return out


__all__ = ["Model", "Structure", "Direction", "FitSpec", "axes", "direction_vector", "vector_to_direction",
           "experimental", "variogram_map", "fit", "model_curves", "unit_structure", "TYPES"]
