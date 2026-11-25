"""Airborne/terrestrial lidar point clouds: pure algorithms (NumPy/SciPy), no I/O.

* Low-noise outliers: a point is flagged when it lies more than ``threshold`` metres below the lowest of its k
  nearest neighbours (excluding itself). Isolated low returns (multipath, birds below the canopy are high noise
  and are not handled) are removed before ground filtering, which relies on local minima.
* Ground: progressive morphological filter (Zhang et al. 2003). A minimum-elevation grid is opened (erosion then
  dilation) with square windows of increasing size w_k = 2·b^k + 1 cells (exponential growth, b = 2) up to the
  largest non-ground object; a point is non-ground when it rises above the opened surface by more than
  dh_k = min(dh_0 + s·(w_k − w_{k−1})·c, dh_max) (s = terrain slope, c = cell size). Windows must exceed the
  largest building to remove it; dh_max must exceed the largest natural step of the terrain.
* Rasters: DTM by linear interpolation on the Delaunay triangulation of ground points (TIN) or inverse-distance
  weighting of the k nearest points; cells farther than ``max_gap`` from any point are NoData (no extrapolation).
  DSM = highest point per cell; density = points per square metre per cell.

References
----------
Zhang, K., Chen, S.-C., Whitman, D., Shyu, M.-L., Yan, J., Zhang, C. (2003). A progressive morphological filter
    for removing nonground measurements from airborne LIDAR data. IEEE TGRS 41(4), 872-882.
ASPRS (2019). LAS Specification 1.4 - R15 (classification codes: 1 unclassified, 2 ground, 7 low noise).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

CLASS_NAMES = {0: "never classified", 1: "unclassified", 2: "ground", 3: "low vegetation", 4: "medium vegetation", 5: "high vegetation",
               6: "building", 7: "low noise", 8: "model key point", 9: "water", 10: "rail", 11: "road surface", 13: "wire guard",
               14: "wire conductor", 15: "transmission tower", 17: "bridge deck", 18: "high noise"}


class LidarError(ValueError):
    pass


@dataclass
class GridSpec:
    x0: float  # west edge
    y0: float  # south edge
    nx: int
    ny: int
    res: float

    @classmethod
    def covering(cls, x, y, res: float) -> "GridSpec":
        if res <= 0:
            raise LidarError("Resolution must be positive")
        x0 = math.floor(float(np.min(x)) / res) * res
        y0 = math.floor(float(np.min(y)) / res) * res
        nx = int(math.floor((float(np.max(x)) - x0) / res)) + 1
        ny = int(math.floor((float(np.max(y)) - y0) / res)) + 1
        if nx * ny > 60_000_000:
            raise LidarError(f"Grid of {nx} × {ny} cells is too large; use a coarser resolution")
        return cls(x0, y0, nx, ny, res)

    def index(self, x, y):
        i = np.clip(((np.asarray(x) - self.x0) / self.res).astype(np.int64), 0, self.nx - 1)
        j = np.clip(((np.asarray(y) - self.y0) / self.res).astype(np.int64), 0, self.ny - 1)
        return i, j

    def centres(self):
        return self.x0 + (np.arange(self.nx) + 0.5) * self.res, self.y0 + (np.arange(self.ny) + 0.5) * self.res


def low_outliers(x, y, z, k: int = 32, threshold: float = 1.0) -> np.ndarray:
    """Boolean mask of isolated low points (more than ``threshold`` m below every one of their k neighbours)."""
    pts = np.column_stack([x, y])
    tree = cKDTree(pts)
    _, idx = tree.query(pts, k=k + 1)
    neigh_min = np.min(np.asarray(z)[idx[:, 1:]], axis=1)
    return np.asarray(z) < neigh_min - threshold


def _min_grid(x, y, z, g: GridSpec) -> np.ndarray:
    i, j = g.index(x, y)
    grid = np.full((g.ny, g.nx), np.inf)
    np.minimum.at(grid, (j, i), z)
    empty = ~np.isfinite(grid)
    if empty.all():
        raise LidarError("No points")
    if empty.any():  # fill holes with the nearest filled cell (Zhang et al. 2003, §II)
        _, (jj, ii) = ndimage.distance_transform_edt(empty, return_indices=True)
        grid = grid[jj, ii]
    return grid


def pmf_ground(x, y, z, cell: float = 1.0, max_window_m: float = 33.0, slope: float = 0.15, dh0: float = 0.3, dh_max: float = 3.0,
               base: float = 2.0) -> tuple[np.ndarray, list[dict]]:
    """Progressive morphological filter. Returns (ground mask, list of iterations with window and threshold)."""
    if cell <= 0 or max_window_m <= cell or slope < 0 or dh0 < 0 or dh_max < dh0:
        raise LidarError("Invalid PMF parameters")
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    g = GridSpec.covering(x, y, cell)
    surf = _min_grid(x, y, z, g)
    pi, pj = g.index(x, y)
    ground = np.ones(len(z), bool)
    steps = []
    k, w_prev = 0, 1
    while True:
        w = int(2 * base ** k + 1)
        if w * cell > max_window_m:
            break
        dh = dh0 if k == 0 else min(dh0 + slope * (w - w_prev) * cell, dh_max)
        opened = ndimage.grey_opening(surf, size=(w, w))
        nonground = z - opened[pj, pi] > dh
        ground &= ~nonground
        steps.append({"window_cells": w, "window_m": w * cell, "dh_m": round(dh, 4), "n_ground": int(ground.sum())})
        surf = opened
        w_prev = w
        k += 1
    if not steps:
        raise LidarError("max_window_m must allow at least one window (≥ 3 cells)")
    return ground, steps


def grid_count(x, y, g: GridSpec) -> np.ndarray:
    i, j = g.index(x, y)
    c = np.zeros((g.ny, g.nx), np.int64)
    np.add.at(c, (j, i), 1)
    return c


def grid_stat(x, y, v, g: GridSpec, stat: str) -> np.ndarray:
    """Per-cell max / min / mean of v (NaN where empty). Rows go south→north."""
    i, j = g.index(x, y)
    v = np.asarray(v, float)
    if stat == "max":
        out = np.full((g.ny, g.nx), -np.inf)
        np.maximum.at(out, (j, i), v)
        out[~np.isfinite(out)] = np.nan
    elif stat == "min":
        out = np.full((g.ny, g.nx), np.inf)
        np.minimum.at(out, (j, i), v)
        out[~np.isfinite(out)] = np.nan
    elif stat == "mean":
        s = np.zeros((g.ny, g.nx))
        np.add.at(s, (j, i), v)
        c = grid_count(x, y, g)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = np.where(c > 0, s / c, np.nan)
    else:
        raise LidarError(f"Unknown statistic {stat}")
    return out


def interpolate_surface(x, y, z, g: GridSpec, method: str = "tin", max_gap: float | None = None, k: int = 8, power: float = 2.0) -> np.ndarray:
    """Surface at the cell centres from scattered points (TIN linear or IDW), NoData beyond ``max_gap``."""
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    if len(z) < 3:
        raise LidarError("At least 3 points are needed")
    cx, cy = g.centres()
    XX, YY = np.meshgrid(cx, cy)
    q = np.column_stack([XX.ravel(), YY.ravel()])
    pts = np.column_stack([x, y])
    if method == "tin":
        from scipy.interpolate import LinearNDInterpolator

        out = LinearNDInterpolator(pts, z)(q)
    elif method == "idw":
        tree = cKDTree(pts)
        d, idx = tree.query(q, k=min(k, len(z)))
        d = np.atleast_2d(d)
        idx = np.atleast_2d(idx)
        exact = d[:, 0] < 1e-9
        w = 1.0 / np.maximum(d, 1e-12) ** power
        out = np.sum(w * z[idx], axis=1) / np.sum(w, axis=1)
        out[exact] = z[idx[exact, 0]]
    else:
        raise LidarError(f"Unknown method {method}")
    out = out.reshape(g.ny, g.nx)
    if max_gap is not None:
        dist, _ = cKDTree(pts).query(q, k=1)
        out[(dist > max_gap).reshape(g.ny, g.nx)] = np.nan
    return out


def decimate_indices(n: int, max_points: int, seed: int = 0) -> np.ndarray:
    """Reproducible uniform random subset (sorted) of at most ``max_points`` indices."""
    if n <= max_points:
        return np.arange(n)
    return np.sort(np.random.default_rng(seed).choice(n, size=max_points, replace=False))
