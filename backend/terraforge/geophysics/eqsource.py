"""Equivalent sources for potential-field data observed on an uneven surface ("drape to level").

A field that is harmonic above its sources (gravity anomaly, total-field magnetic anomaly of small amplitude, which is
a directional derivative of a potential) can be represented above a surface by a layer of point sources below it
(Dampney 1969). The source strengths are fitted to the observations, wherever they were measured, and the layer then
gives the field anywhere above it, e.g. on a level surface (Dampney 1969; Cordell 1992; Hansen & Miyazaki 1984 for
the use with draped aeromagnetic surveys).

Here: one point source (kernel 1/r) under each observation (block-averaged first), at a constant depth below it
(relative depth, as in Cordell 1992); strengths by damped least squares (LSQR, Paige & Saunders 1982) on the
observations minus their mean; the mean is added back.

References:
- Dampney, C.N.G. (1969). The equivalent source technique. Geophysics 34(1), 39-53.
- Cordell, L. (1992). A scattered equivalent-source method for interpolation and gridding of potential-field data in
  three dimensions. Geophysics 57(4), 629-636.
- Hansen, R.O., Miyazaki, Y. (1984). Continuation of potential fields between arbitrary surfaces. Geophysics 49(6),
  787-795.
- Paige, C.C., Saunders, M.A. (1982). LSQR: an algorithm for sparse linear equations and sparse least squares.
  ACM TOMS 8(1), 43-71.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.sparse.linalg import LinearOperator, lsqr

MAX_SOURCES = 12_000  # dense float32 matrix: 12 000^2 x 4 bytes = 576 MB
CHUNK = 2_000


class EqSourceError(ValueError):
    pass


def block_mean(x, y, z, v, size: float):
    """Mean position, height and value of the observations in each `size` x `size` block (empty blocks dropped)."""
    x, y, z, v = (np.asarray(a, float) for a in (x, y, z, v))
    ix = np.floor((x - x.min()) / size).astype(np.int64)
    iy = np.floor((y - y.min()) / size).astype(np.int64)
    key = ix * (int(iy.max()) + 1) + iy
    uniq, inv, counts = np.unique(key, return_inverse=True, return_counts=True)
    out = [np.bincount(inv, weights=a) / counts for a in (x, y, z, v)]
    return (*out, counts)


def _kernel(px, py, pz, sx, sy, sz):
    return 1.0 / np.sqrt((px[:, None] - sx[None, :]) ** 2 + (py[:, None] - sy[None, :]) ** 2 + (pz[:, None] - sz[None, :]) ** 2)


@dataclass
class EqSourceModel:
    sx: np.ndarray
    sy: np.ndarray
    sz: np.ndarray
    coef: np.ndarray
    mean: float
    depth: float
    damping: float
    iterations: int
    rms_misfit: float
    max_misfit: float

    def predict(self, x, y, z, progress=None) -> np.ndarray:
        x, y, z = (np.broadcast_to(np.asarray(a, float), np.shape(x)).ravel() for a in (x, y, z))
        out = np.empty(len(x))
        for i in range(0, len(x), CHUNK):
            out[i:i + CHUNK] = _kernel(x[i:i + CHUNK], y[i:i + CHUNK], z[i:i + CHUNK], self.sx, self.sy, self.sz) @ self.coef
            if progress:
                progress(min(1.0, (i + CHUNK) / len(x)))
        return out + self.mean

    @property
    def top_of_sources(self) -> float:
        return float(np.max(self.sz))


def fit(x, y, z, v, depth: float, damping: float = 1e-3, max_iter: int = 2000, progress=None) -> EqSourceModel:
    """Point sources `depth` below each observation, strengths by damped least squares.

    `damping` is relative: the Tikhonov parameter is `damping` times the root-mean-square column norm of the kernel
    matrix, so it does not depend on units or on the number of observations."""
    x, y, z, v = (np.asarray(a, float) for a in (x, y, z, v))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(z) & np.isfinite(v)
    x, y, z, v = x[ok], y[ok], z[ok], v[ok]
    n = len(x)
    if n < 10:
        raise EqSourceError("At least 10 observations are needed")
    if n > MAX_SOURCES:
        raise EqSourceError(f"{n} observations: at most {MAX_SOURCES} (use a larger block size)")
    if not depth > 0:
        raise EqSourceError("The source depth must be positive")
    sx, sy, sz = x, y, z - depth
    a = np.empty((n, n), dtype=np.float32)
    for i in range(0, n, CHUNK):
        a[i:i + CHUNK] = _kernel(x[i:i + CHUNK], y[i:i + CHUNK], z[i:i + CHUNK], sx, sy, sz)
    mean = float(np.mean(v))
    r = v - mean
    col = float(np.sqrt(np.mean(np.einsum("ij,ij->j", a, a, dtype=np.float64))))
    op = LinearOperator((n, n), matvec=lambda c: a @ c.astype(np.float32), rmatvec=lambda c: a.T @ c.astype(np.float32),
                        dtype=np.float64)
    sol = lsqr(op, r, damp=damping * col, atol=1e-10, btol=1e-10, iter_lim=max_iter)
    coef, itn = sol[0], sol[2]
    if progress:
        progress(1.0)
    res = r - (a @ coef.astype(np.float32)).astype(float)
    return EqSourceModel(sx, sy, sz, coef, mean, depth, damping, int(itn), float(np.sqrt(np.mean(res ** 2))),
                         float(np.max(np.abs(res))))
