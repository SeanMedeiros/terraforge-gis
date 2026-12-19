"""Cell declustering of irregularly spaced (clustered) samples — pure functions.

Drillholes are rarely on a regular grid: infill drilling concentrates samples where grades are high, so the naive
mean over-represents those areas. Cell declustering (Journel 1983; Deutsch 1989, GSLIB ``declus``) gives each
sample a weight inversely proportional to the number of samples sharing its cell:

    w_i = 1 / (n_cells · n_i)     (n_cells = occupied cells, n_i = samples in the cell of sample i)

so every occupied cell carries the same total weight. Weights depend on the grid origin, so they are averaged over
``n_offsets`` grids whose origin is shifted along the diagonal by k/n_offsets of the cell size (k = 0 … n-1), as in
``declus``. Weights are reported normalised to a mean of 1 (they sum to the number of samples).

Cells are boxes of size (s, s·ay, s·az) in the data CRS axes (``ay``, ``az`` = anisotropy ratios for elongated
grids or thin domains). The cell size is chosen by the user or searched: the declustered mean is computed for
``n_sizes`` sizes between ``min_size`` and ``max_size`` and the size giving the **minimum** mean (when infill
drilling targets high grades) or **maximum** mean (when it targets low grades) is kept. The search is a guide: a
cell size near the spacing of the regular (pre-infill) drilling is the usual choice, and the curve of declustered
mean against cell size is returned so the choice can be judged.

Sample length weighting is combined multiplicatively: a sample's final weight is length × declustering weight
(normalised), so long and short samples in the same cell are not equated.

References: Journel, A.G. (1983). Nonparametric estimation of spatial distributions. *Math. Geology* 15(3), 445–468.
— Deutsch, C.V. (1989). DECLUS: a Fortran 77 program for determining optimum spatial declustering weights.
*Computers & Geosciences* 15(3), 325–332. — Deutsch, C.V., Journel, A.G. (1998). *GSLIB*, 2nd ed., program declus.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class DeclusResult:
    weights: np.ndarray  # normalised to mean 1
    cell_size: float
    mean: float  # declustered (and length-weighted, when lengths are given) mean
    naive_mean: float
    curve: list[dict]  # [{cell_size, mean}]
    criterion: str


def cell_weights(xyz: np.ndarray, size: float, ay: float = 1.0, az: float = 1.0, n_offsets: int = 8) -> np.ndarray:
    """Declustering weights for one cell size, averaged over diagonal origin offsets; mean 1."""
    xyz = np.asarray(xyz, float)
    n = len(xyz)
    if n == 0:
        return np.zeros(0)
    if size <= 0 or ay <= 0 or az <= 0:
        raise ValueError("cell size and anisotropy ratios must be > 0")
    cell = np.array([size, size * ay, size * az])
    lo = xyz.min(axis=0)
    acc = np.zeros(n)
    for k in range(max(1, n_offsets)):
        origin = lo - cell * (k / max(1, n_offsets))
        idx = np.floor((xyz - origin) / cell).astype(np.int64)
        _, inv, counts = np.unique(idx, axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        w = 1.0 / (len(counts) * counts[inv])
        acc += w
    acc /= max(1, n_offsets)
    return acc * n / acc.sum()


def decluster(xyz: np.ndarray, z: np.ndarray, *, lengths: np.ndarray | None = None, cell_size: float | None = None,
              min_size: float | None = None, max_size: float | None = None, n_sizes: int = 24, ay: float = 1.0,
              az: float = 1.0, n_offsets: int = 8, criterion: str = "min") -> DeclusResult:
    """Declustering weights: at ``cell_size`` if given, else at the size (``min_size`` … ``max_size``) that gives the
    minimum (``criterion='min'``) or maximum (``'max'``) declustered mean."""
    xyz, z = np.asarray(xyz, float), np.asarray(z, float)
    if len(z) != len(xyz) or len(z) < 2:
        raise ValueError("need at least 2 located samples")
    if criterion not in ("min", "max"):
        raise ValueError("criterion must be 'min' or 'max'")
    ln = np.ones_like(z) if lengths is None else np.asarray(lengths, float)

    def wmean(dw: np.ndarray) -> float:
        w = dw * ln
        return float((w * z).sum() / w.sum())
    naive = float((ln * z).sum() / ln.sum())
    ext = np.ptp(xyz, axis=0)
    span = float(max(ext[0], ext[1] / ay if ay else 0, ext[2] / az if az else 0))
    if span <= 0:
        raise ValueError("the samples are all at one location")
    curve = []
    if cell_size is None:
        lo = float(min_size) if min_size else span / 50
        hi = float(max_size) if max_size else span / 2
        if not 0 < lo < hi:
            raise ValueError("need 0 < min cell size < max cell size")
        sizes = np.linspace(lo, hi, max(2, n_sizes))
        best = None
        for s in sizes:
            m = wmean(cell_weights(xyz, float(s), ay, az, n_offsets))
            curve.append({"cell_size": float(s), "mean": m})
            if best is None or (m < best[1] if criterion == "min" else m > best[1]):
                best = (float(s), m)
        cell_size = best[0]
    elif cell_size <= 0:
        raise ValueError("cell size must be > 0")
    dw = cell_weights(xyz, float(cell_size), ay, az, n_offsets)
    return DeclusResult(dw, float(cell_size), wmean(dw), naive, curve, criterion)
