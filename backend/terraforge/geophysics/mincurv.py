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
  and its constraint misfit is reported.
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
RHO = 1000.0  # augmented-Lagrangian weight (A and B have entries of order one)
RTOL = 1e-12
MAXITER = 6000


@dataclass
class MinCurvResult:
    z: np.ndarray  # (ny, nx), north row first, as GridSpec
    n_constraints: int  # squares holding data after block averaging
    n_samples: int
    max_misfit: float  # largest |bilinear(z) - block mean| at the constraints
    solver: str = "direct"  # "direct" (sparse LU) or "iterative" (AMG-preconditioned MINRES)
    iterations: int = 0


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


def min_curvature(x, y, v, spec: GridSpec, tension: float = 0.25, progress=None) -> MinCurvResult:
    """Grid scattered samples (x, y, v) onto `spec` by minimum curvature with tension `tension` in [0, 1].
    Grids above MAX_DIRECT_NODES are solved iteratively; `progress(iterations)` is called during that solve."""
    if not 0.0 <= tension <= 1.0:
        raise SurveyError("Tension must be between 0 and 1")
    x, y, v = (np.asarray(a, dtype=float) for a in (x, y, v))
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    nx, ny = spec.nx, spec.ny
    n = nx * ny
    if n > MAX_NODES:
        raise SurveyError(f"Minimum-curvature grid of {nx} x {ny} = {n:,} nodes exceeds the limit of {MAX_NODES:,}; "
                          "use a larger cell size or grid the area in parts")
    if nx < 2 or ny < 2:
        raise SurveyError("The grid needs at least 2 x 2 nodes")
    col, row, vm, m = block_mean(x, y, v, spec)
    if m < 3:
        raise SurveyError("At least 3 grid squares must contain data")
    pts = np.column_stack([col, row])
    if np.linalg.matrix_rank(pts - pts.mean(axis=0), tol=1e-9) < 2:
        raise SurveyError("The data lie on a single line: a surface cannot be determined")

    ops = _diff_ops(nx, ny)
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
    b = _bilinear(col, row, nx, ny)
    if n > MAX_DIRECT_NODES:
        u, its = _solve_iterative(a.tocsr(), b.tocsr(), vm, nx, progress)
        if not np.all(np.isfinite(u)):
            raise SurveyError("The minimum-curvature solution is not finite; check the data and the cell size")
        misfit = float(np.max(np.abs(b @ u - vm)))
        if misfit > 1e-6 * max(float(np.ptp(vm)), 1e-30):
            raise SurveyError(f"The iterative minimum-curvature solution misses the data by {misfit:.3g}; use a larger "
                              "cell size")
        return MinCurvResult(u.reshape(ny, nx), m, len(v), misfit, "iterative", its)
    # KKT system of: minimise u' A u subject to B u = d. A is scaled so its entries are of order one, as B's.
    kkt = sp.bmat([[a, b.T], [b, None]], format="csc")
    rhs = np.concatenate([np.zeros(n), vm])
    try:
        lu = splu(kkt, permc_spec="COLAMD", options={"SymmetricMode": False})
    except RuntimeError as exc:  # exactly singular: e.g. two block means sharing every interpolation node
        raise SurveyError(f"The minimum-curvature system is singular ({exc}); use a smaller cell size") from exc
    sol = lu.solve(rhs)
    u = sol[:n]
    if not np.all(np.isfinite(u)):
        raise SurveyError("The minimum-curvature solution is not finite; check the data and the cell size")
    misfit = float(np.max(np.abs(b @ u - vm))) if m else 0.0
    return MinCurvResult(u.reshape(ny, nx), m, len(v), misfit)


__all__ = ["MAX_DIRECT_NODES", "MAX_NODES", "MinCurvResult", "block_mean", "min_curvature"]
