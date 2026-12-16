"""Minimum-curvature gridding, with optional tension.

The grid u minimises

    E(u) = (1 - T) * sum(u_xx^2 + 2 u_xy^2 + u_yy^2)  +  T * sum(u_x^2 + u_y^2)

(second and first differences on the grid, in grid units) subject to passing exactly through the data. With T = 0 this is
the minimum-curvature surface of Briggs (1974); with 0 < T < 1 it is the continuous-curvature spline in tension of
Smith & Wessel (1990); T = 1 gives harmonic (Laplace) interpolation, which practically does not overshoot (constraints
act between nodes, so the discrete maximum principle is not exact; measured excess < 0.1 % of the data range). In the
interior of the grid the stationarity condition is the same finite-difference equation as in those papers,
(1 - T) del^4 u - T del^2 u = 0.
At the grid edges this formulation uses the natural ("free plate") conditions of the energy, which differ from the
edge conditions of Briggs and of GMT `surface`; results agree away from the edges.

Data handling:
- samples falling in the same interpolation square (between four nodes) are averaged first, position and value (the
  "block mean" step recommended before minimum-curvature gridding), so each square carries at most one constraint;
- each averaged sample is an exact constraint on the bilinear interpolation of the four nodes around it;
- up to MAX_DIRECT_NODES the equality-constrained least-squares problem is solved directly (sparse LU of the KKT
  system), so the result does not depend on an iteration count or a convergence threshold;
- larger grids (up to MAX_NODES) solve the same KKT system iteratively: MINRES on the augmented-Lagrangian form
  [[A + rho B'B, B'], [B, 0]] [u; lambda] = [rho B'd; d] (same solution, since B u = d), preconditioned by
  the inverse of blockdiag(A + rho B'B, I / rho), applied approximately with one AMG V-cycle for the first block
  (augmented-Lagrangian preconditioning of saddle-point systems: Golub & Greif 2003; Benzi, Golub & Liesen 2005). The AMG is pyamg's smoothed aggregation with the planes (1, x, y), the null space of the
  energy, as near-null-space candidates and symmetric Gauss-Seidel smoothing. Convergence is to a relative residual
  of 1e-12; the result is checked against the direct solution in the tests (difference below 1e-6 of the data range)
  and its constraint misfit is reported;
- above MAX_NODES (memory: the iterative solver needs about 1.4 KB per node) the grid is solved in overlapping tiles
  (_solve_tiled), each exactly, and blended across the overlap. This approximates the global solution; per node, the
  largest difference between the tiles covering it is returned as a self-check. Measured against the exact solution
  on a 1100 x 1000 line survey with a 40 x 40-node gap: largest difference 6e-6 of the data range, tile spread
  4e-6; with smaller tiles over gaps much wider than the overlap the difference reaches a few % (tests).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import splu

from .survey import GridSpec, SurveyError

REFERENCES = [
    "Golub, G.H., Greif, C. (2003). On solving block-structured indefinite linear systems. SIAM J. Sci. Comput. 24(6), 2076-2092.",
    "Benzi, M., Golub, G.H., Liesen, J. (2005). Numerical solution of saddle point problems. Acta Numerica 14, 1-137.",
    "Vanek, P., Mandel, J., Brezina, M. (1996). Algebraic multigrid by smoothed aggregation for second and fourth order "
    "elliptic problems. Computing 56, 179-196.",
]

# Largest number of grid nodes solved directly. The memory of the LU factorisation grows faster than the number of nodes
# and depends on the data layout (measured on line surveys: 160 000 nodes 1.1-1.5 GB, 360 000 nodes 4.6 GB).
MAX_DIRECT_NODES = 250_000
# Largest grid solved at all (iteratively above MAX_DIRECT_NODES). Measured on a line survey with a data gap, 2 CPU
# cores: 360 000 nodes 3.6 min / 0.7 GB, 490 000 nodes 6 min / 0.8 GB; without the gap, 1 000 000 nodes 8 min / 1.6 GB.
# Time grows faster than the number of nodes (about n^1.6).
MAX_NODES = 1_000_000
# Above MAX_NODES the grid is solved in overlapping tiles, each exactly (see _solve_tiled), up to MAX_TILED_NODES.
TILE_CORE = 200  # nodes per tile side before the overlap (a 296 x 296 window solves in about 5-6 s, under 0.8 GB)
TILE_OVERLAP = 48  # nodes added on each side that borders another tile
MAX_TILED_NODES = 16_000_000
RHO = 1000.0  # augmented-Lagrangian weight (A and B have entries of order one)
RTOL = 1e-12
MAXITER = 6000


@dataclass
class MinCurvResult:
    z: np.ndarray  # (ny, nx), north row first, as GridSpec
    n_constraints: int  # squares holding data after block averaging
    n_samples: int
    max_misfit: float  # largest |bilinear(z) - block mean| at the constraints
    solver: str = "direct"  # "direct" (sparse LU), "iterative" (AMG-preconditioned MINRES) or "tiled"
    iterations: int = 0
    spread: np.ndarray | None = None  # tiled only: per node, largest difference between overlapping tiles
    tiling: dict | None = None


def _diff_ops(nx: int, ny: int):
    """Sparse finite-difference operators on an (ny, nx) grid, nodes numbered row by row (index = j * nx + i)."""
    def d1(n):  # forward first difference, (n-1) x n
        return sp.diags([-np.ones(n - 1), np.ones(n - 1)], [0, 1], shape=(n - 1, n), format="csr")

    def d2(n):  # second difference, (n-2) x n
        return sp.diags([np.ones(n - 2), -2 * np.ones(n - 2), np.ones(n - 2)], [0, 1, 2], shape=(n - 2, n), format="csr")

    ix, iy = sp.identity(nx, format="csr"), sp.identity(ny, format="csr")
    ops = {}
    if nx >= 3:
        ops["xx"] = sp.kron(iy, d2(nx))
    if ny >= 3:
        ops["yy"] = sp.kron(d2(ny), ix)
    if nx >= 2 and ny >= 2:
        ops["xy"] = sp.kron(d1(ny), d1(nx))  # mixed difference at cell centres
    if nx >= 2:
        ops["x"] = sp.kron(iy, d1(nx))
    if ny >= 2:
        ops["y"] = sp.kron(d1(ny), ix)
    return ops


def block_mean(x: np.ndarray, y: np.ndarray, v: np.ndarray, spec: GridSpec):
    """Average samples per interpolation square, the square between four nodes (position and value), so that each
    square carries at most one constraint. Averaging per cell centred on a node instead lets two nearly coincident
    samples with different values constrain the same square, which forces spurious gradients (for example along a
    flight line running halfway between two node rows). Samples in the outer half cell join the nearest square.
    Returns fractional node coordinates (column, row from the first node, row 0 = north) of the mean positions, the mean
    values, and the number of squares holding data."""
    col = (x - spec.x0) / spec.dx - 0.5  # node i sits at x0 + (i + 0.5) dx
    row = (spec.y1 - y) / spec.dx - 0.5
    si = np.clip(np.floor(col), 0, max(spec.nx - 2, 0)).astype(np.int64)
    sj = np.clip(np.floor(row), 0, max(spec.ny - 2, 0)).astype(np.int64)
    sq = sj * max(spec.nx - 1, 1) + si
    uniq, inv = np.unique(sq, return_inverse=True)
    cnt = np.bincount(inv)
    return (np.bincount(inv, weights=col) / cnt, np.bincount(inv, weights=row) / cnt, np.bincount(inv, weights=v) / cnt,
            len(uniq))


def _bilinear(col: np.ndarray, row: np.ndarray, nx: int, ny: int) -> sp.csr_matrix:
    """Rows: bilinear interpolation weights of each (col, row) position on the node grid. Samples in the outer half
    cell, beyond the first or last node, are extrapolated from the nearest square (weights outside [0, 1]) rather than
    moved: moving them would change the data."""
    i0 = np.clip(np.floor(col).astype(np.int64), 0, max(nx - 2, 0))
    j0 = np.clip(np.floor(row).astype(np.int64), 0, max(ny - 2, 0))
    fx, fy = col - i0, row - j0
    i1, j1 = np.minimum(i0 + 1, nx - 1), np.minimum(j0 + 1, ny - 1)
    m = len(col)
    rows = np.repeat(np.arange(m), 4)
    cols = np.column_stack([j0 * nx + i0, j0 * nx + i1, j1 * nx + i0, j1 * nx + i1]).ravel()
    w = np.column_stack([(1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy]).ravel()
    return sp.csr_matrix((w, (rows, cols)), shape=(m, nx * ny))


def _solve_iterative(a, b, vm, nx: int, progress=None) -> tuple[np.ndarray, int]:
    """Augmented-Lagrangian KKT system by MINRES, preconditioned with AMG on the (1,1) block."""
    import pyamg
    from scipy.sparse.linalg import LinearOperator, minres

    n, m = a.shape[0], b.shape[0]
    ar = (a + RHO * (b.T @ b)).tocsr()
    idx = np.arange(n)
    cand = np.column_stack([np.ones(n), (idx % nx) / nx, (idx // nx) / nx])  # planes: 1, column, row
    ml = pyamg.smoothed_aggregation_solver(ar, symmetry="symmetric", max_coarse=1000, B=cand,
                                           presmoother=("gauss_seidel", {"sweep": "symmetric"}),
                                           postsmoother=("gauss_seidel", {"sweep": "symmetric"}))
    pre = ml.aspreconditioner(cycle="V")
    kkt = sp.bmat([[ar, b.T], [b, None]], format="csr")
    rhs = np.concatenate([RHO * (b.T @ vm), vm])
    m_op = LinearOperator(kkt.shape, matvec=lambda z: np.concatenate([pre @ z[:n], RHO * z[n:]]), dtype=float)
    count = [0]

    def cb(_):
        count[0] += 1
        if progress and count[0] % 50 == 0:
            progress(count[0])
    sol, info = minres(kkt, rhs, M=m_op, rtol=RTOL, maxiter=MAXITER, callback=cb)
    if info != 0:
        raise SurveyError(f"The iterative minimum-curvature solver did not converge in {MAXITER} iterations; "
                          "use a larger cell size")
    return sol[:n], count[0]


def _energy(nx: int, ny: int, tension: float) -> sp.csr_matrix:
    ops = _diff_ops(nx, ny)
    n = nx * ny
    a = sp.csr_matrix((n, n))
    w_curv, w_grad = 1.0 - tension, tension
    if w_curv > 0:
        for key, k in (("xx", 1.0), ("yy", 1.0), ("xy", 2.0)):
            if key in ops:
                a = a + (w_curv * k) * (ops[key].T @ ops[key])
    if w_grad > 0:
        for key in ("x", "y"):
            if key in ops:
                a = a + w_grad * (ops[key].T @ ops[key])
    return a.tocsr()


def _check_constraints(col: np.ndarray, row: np.ndarray) -> None:
    if len(col) < 3:
        raise SurveyError("At least 3 grid squares must contain data")
    pts = np.column_stack([col, row])
    if np.linalg.matrix_rank(pts - pts.mean(axis=0), tol=1e-9) < 2:
        raise SurveyError("The data lie on a single line: a surface cannot be determined")


def _solve_direct(col, row, vm, nx: int, ny: int, tension: float) -> tuple[np.ndarray, float]:
    """Exact solution (sparse LU of the KKT system) on an nx x ny node grid; returns (u flattened, max misfit)."""
    n = nx * ny
    a = _energy(nx, ny, tension)
    b = _bilinear(col, row, nx, ny)
    # KKT system of: minimise u' A u subject to B u = d. A is scaled so its entries are of order one, as B's.
    kkt = sp.bmat([[a, b.T], [b, None]], format="csc")
    rhs = np.concatenate([np.zeros(n), vm])
    try:
        lu = splu(kkt, permc_spec="COLAMD", options={"SymmetricMode": False})
    except RuntimeError as exc:  # exactly singular: e.g. two block means sharing every interpolation node
        raise SurveyError(f"The minimum-curvature system is singular ({exc}); use a smaller cell size") from exc
    u = lu.solve(rhs)[:n]
    if not np.all(np.isfinite(u)):
        raise SurveyError("The minimum-curvature solution is not finite; check the data and the cell size")
    return u, (float(np.max(np.abs(b @ u - vm))) if len(vm) else 0.0)


def _tile_weights(length: int, lo_open: bool, hi_open: bool, ramp: int) -> np.ndarray:
    """1-D blending weight along one axis of a tile window. Where the window borders another tile (open side) the
    outer half of the overlap, the part of a tile solution least like the global one, gets weight 0; the weight then
    rises linearly to 1 over `ramp` nodes, reaching 1/2 at the core boundary, so that the weights of two neighbouring
    tiles add up to 1. Up to an edge of the whole grid the weight is 1."""
    i = np.arange(length, dtype=float)
    w = np.ones(length)
    half = ramp / 2.0
    if lo_open:
        w = np.minimum(w, np.clip((i - half + 0.5) / ramp + 0.0, 0.0, 1.0))
    if hi_open:
        w = np.minimum(w, np.clip((length - 1 - i - half + 0.5) / ramp, 0.0, 1.0))
    return w


def _solve_tiled(col, row, vm, nx: int, ny: int, tension: float, core: int, overlap: int,
                 progress=None) -> tuple[np.ndarray, np.ndarray, float, dict]:
    """Minimum curvature in overlapping tiles. Each tile window (core plus `overlap` nodes on every side that borders
    another tile) is solved exactly with the block means whose interpolation square lies inside the window; tiles are
    blended with weights that ramp linearly across the overlap (partition of unity after normalisation). A tile without
    enough data is retried with twice, then four times the overlap. Returns (z, spread, max misfit, info), where
    spread is, per node, the largest difference between the tiles covering it: the self-check of the approximation."""
    si = np.clip(np.floor(col), 0, nx - 2).astype(np.int64)
    sj = np.clip(np.floor(row), 0, ny - 2).astype(np.int64)
    acc = np.zeros((ny, nx))
    wsum = np.zeros((ny, nx))
    zmin = np.full((ny, nx), np.inf)
    zmax = np.full((ny, nx), -np.inf)
    starts_x = list(range(0, nx, core))
    starts_y = list(range(0, ny, core))
    total = len(starts_x) * len(starts_y)
    misfit, done, widened, empty = 0.0, 0, 0, 0
    for c0 in starts_y:
        for r0 in starts_x:
            for factor in (1, 2, 4):
                ov = overlap * factor
                a, b = max(r0 - ov, 0), min(r0 + core + ov, nx)  # columns [a, b)
                c, d = max(c0 - ov, 0), min(c0 + core + ov, ny)  # rows [c, d)
                sel = (si >= a) & (si <= b - 2) & (sj >= c) & (sj <= d - 2)
                tc, tr, tv = col[sel] - a, row[sel] - c, vm[sel]
                try:
                    _check_constraints(tc, tr)
                except SurveyError:
                    continue
                if factor > 1:
                    widened += 1
                u, mf = _solve_direct(tc, tr, tv, b - a, d - c, tension)
                misfit = max(misfit, mf)
                zt = u.reshape(d - c, b - a)
                w = np.outer(_tile_weights(d - c, c > 0, d < ny, ov), _tile_weights(b - a, a > 0, b < nx, ov))
                acc[c:d, a:b] += w * zt
                wsum[c:d, a:b] += w
                used = w > 0  # spread only where the tile contributes
                np.minimum(zmin[c:d, a:b], np.where(used, zt, np.inf), out=zmin[c:d, a:b])
                np.maximum(zmax[c:d, a:b], np.where(used, zt, -np.inf), out=zmax[c:d, a:b])
                break
            else:
                empty += 1
            done += 1
            if progress:
                progress(done, total)
    with np.errstate(invalid="ignore", divide="ignore"):
        z = np.where(wsum > 0, acc / wsum, np.nan)
    spread = np.where(np.isfinite(zmin), zmax - zmin, np.nan)
    return z, spread, misfit, {"tiles": total, "core": core, "overlap": overlap, "widened": widened, "empty": empty}


def min_curvature(x, y, v, spec: GridSpec, tension: float = 0.25, progress=None, tile_progress=None) -> MinCurvResult:
    """Grid scattered samples (x, y, v) onto `spec` by minimum curvature with tension `tension` in [0, 1].
    Grids above MAX_DIRECT_NODES are solved iteratively (`progress(iterations)` is called during that solve) and grids
    above MAX_NODES in overlapping tiles (`tile_progress(done, total)`)."""
    if not 0.0 <= tension <= 1.0:
        raise SurveyError("Tension must be between 0 and 1")
    x, y, v = (np.asarray(a, dtype=float) for a in (x, y, v))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    nx, ny = spec.nx, spec.ny
    n = nx * ny
    if n > MAX_TILED_NODES:
        raise SurveyError(f"Minimum-curvature grid of {nx} x {ny} = {n:,} nodes exceeds the limit of {MAX_TILED_NODES:,}; "
                          "use a larger cell size or grid the area in parts")
    if nx < 2 or ny < 2:
        raise SurveyError("The grid needs at least 2 x 2 nodes")
    col, row, vm, m = block_mean(x, y, v, spec)
    _check_constraints(col, row)
    if n > MAX_NODES:
        z, spread, misfit, info = _solve_tiled(col, row, vm, nx, ny, tension, TILE_CORE, TILE_OVERLAP, tile_progress)
        return MinCurvResult(z, m, len(v), misfit, "tiled", 0, spread, info)
    if n > MAX_DIRECT_NODES:
        a = _energy(nx, ny, tension)
        b = _bilinear(col, row, nx, ny)
        u, its = _solve_iterative(a, b.tocsr(), vm, nx, progress)
        if not np.all(np.isfinite(u)):
            raise SurveyError("The minimum-curvature solution is not finite; check the data and the cell size")
        misfit = float(np.max(np.abs(b @ u - vm)))
        if misfit > 1e-6 * max(float(np.ptp(vm)), 1e-30):
            raise SurveyError(f"The iterative minimum-curvature solution misses the data by {misfit:.3g}; use a larger "
                              "cell size")
        return MinCurvResult(u.reshape(ny, nx), m, len(v), misfit, "iterative", its)
    u, misfit = _solve_direct(col, row, vm, nx, ny, tension)
    return MinCurvResult(u.reshape(ny, nx), m, len(v), misfit)


__all__ = ["MAX_DIRECT_NODES", "MAX_NODES", "MAX_TILED_NODES", "MinCurvResult", "block_mean", "min_curvature"]
