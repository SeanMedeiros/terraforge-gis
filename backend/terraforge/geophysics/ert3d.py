"""3-D DC resistivity inversion of several survey lines (SimPEG ``Simulation3DNodal`` on a tensor mesh).

Electrodes are given in projected coordinates (easting, northing, elevation); each datum is a four-electrode
quadripole of one line (no cross-line arrays are needed, but any electrode indices are accepted). The model is
ln ρ on the active cells (below the surface interpolated from the electrode elevations), with the same
Tikhonov regularisation, error model and stopping rules as the 2.5-D inversion (:mod:`.ert_inversion`).

The mesh is local: x, y relative to the south-west corner of the electrode bounding box. Core cells have the
electrode spacing horizontally and half of it vertically by default; seven padding cells (×1.4) surround the core
and lie below it.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field

import numpy as np

from .ert_inversion import InversionError, _imports

MAX_ACTIVE_CELLS = 80_000
N_PAD = 7
PAD_RATE = 1.4


@dataclass
class Mesh3DSpec:
    dx: float
    dz: float
    depth: float
    margin: float


@dataclass
class Inversion3DResult:
    origin: np.ndarray  # world (E, N, z) of the core grid's lower south-west corner
    h: tuple[np.ndarray, np.ndarray, np.ndarray]  # core cell sizes along E, N, z (z ascending)
    rho: np.ndarray  # (nz, ny, nx), NaN above the surface
    coverage: np.ndarray  # (nz, ny, nx) log10 normalised cumulative sensitivity
    predicted: np.ndarray  # R (Ω), input order
    chi2_history: list[float]
    beta_history: list[float]
    settings: dict
    warnings: list[str] = field(default_factory=list)


def default_spec(electrodes: np.ndarray, a, b, m, n) -> Mesh3DSpec:
    """Electrode spacing (median nearest-neighbour distance) for dx; depth from the longest array."""
    xy = electrodes[:, :2]
    d = np.sqrt(((xy[:, None] - xy[None]) ** 2).sum(-1))
    np.fill_diagonal(d, np.inf)
    dx = float(np.median(d.min(1)))
    pts = [electrodes[a], electrodes[b], electrodes[m], electrodes[n]]
    span = max(float(np.max(np.linalg.norm(p - q, axis=1))) for p in pts for q in pts)
    depth = max(4 * dx, round(0.3 * span / dx) * dx)  # ~ the median depth of the longest array, with a margin
    return Mesh3DSpec(dx=dx, dz=dx / 2, depth=depth, margin=2 * dx)


def build_mesh(electrodes: np.ndarray, spec: Mesh3DSpec):
    """Tensor mesh (local coordinates) and the local offset (E0, N0)."""
    L = _imports()
    e0, n0 = electrodes[:, 0].min() - spec.margin, electrodes[:, 1].min() - spec.margin
    lx = electrodes[:, 0].max() + spec.margin - e0
    ly = electrodes[:, 1].max() + spec.margin - n0
    nx, ny = math.ceil(lx / spec.dx), math.ceil(ly / spec.dx)
    ztop = float(electrodes[:, 2].max())
    zbot = float(electrodes[:, 2].min()) - spec.depth
    nz = math.ceil((ztop - zbot) / spec.dz) + 1
    hx = [(spec.dx, N_PAD, -PAD_RATE), (spec.dx, nx), (spec.dx, N_PAD, PAD_RATE)]
    hy = [(spec.dx, N_PAD, -PAD_RATE), (spec.dx, ny), (spec.dx, N_PAD, PAD_RATE)]
    hz = [(spec.dz, N_PAD, -PAD_RATE), (spec.dz, nz)]
    mesh = L["discretize"].TensorMesh([hx, hy, hz])
    mesh.origin = np.array([-mesh.h[0][:N_PAD].sum(), -mesh.h[1][:N_PAD].sum(), ztop + spec.dz - mesh.h[2].sum()])
    core = (slice(N_PAD, N_PAD + nx), slice(N_PAD, N_PAD + ny), slice(N_PAD, N_PAD + nz))
    return mesh, np.array([e0, n0]), core


def surface_points(electrodes: np.ndarray, local0: np.ndarray, mesh) -> np.ndarray:
    """Topography points over the whole mesh: the electrode elevations, linearly interpolated inside their hull and
    extended with the nearest electrode outside it."""
    from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator

    xy = electrodes[:, :2] - local0
    gx = np.r_[mesh.nodes_x[0], mesh.cell_centers_x, mesh.nodes_x[-1]]
    gy = np.r_[mesh.nodes_y[0], mesh.cell_centers_y, mesh.nodes_y[-1]]
    X, Y = np.meshgrid(gx, gy, indexing="ij")
    q = np.column_stack([X.ravel(), Y.ravel()])
    if np.ptp(electrodes[:, 2]) == 0:
        z = np.full(len(q), electrodes[0, 2])
    else:
        from scipy.spatial import QhullError

        try:
            z = LinearNDInterpolator(xy, electrodes[:, 2])(q)
        except QhullError:  # collinear electrodes (a single line): no hull
            z = np.full(len(q), np.nan)
        bad = ~np.isfinite(z)
        z[bad] = NearestNDInterpolator(xy, electrodes[:, 2])(q[bad])
    return np.column_stack([q, z])


def _survey(L, electrodes_local, a, b, m, n):
    """One SimPEG source per current dipole, its receivers in input order; returns the survey and the permutation
    from SimPEG data order to input order."""
    dc = L["dc"]
    groups: dict[tuple[int, int], list[int]] = {}
    for i, (ai, bi) in enumerate(zip(a, b)):
        groups.setdefault((int(ai), int(bi)), []).append(i)
    srcs, order = [], []
    for (ai, bi), idx in groups.items():
        idx = np.array(idx)
        rx = dc.receivers.Dipole(electrodes_local[m[idx]], electrodes_local[n[idx]])
        srcs.append(dc.sources.Dipole([rx], electrodes_local[ai], electrodes_local[bi]))
        order.extend(idx.tolist())
    return dc.Survey(srcs), np.array(order)


def forward(electrodes, a, b, m, n, rho_fn, spec: Mesh3DSpec | None = None) -> np.ndarray:
    """Transfer resistances R (Ω), input order, of a model ρ(E, N, z) — for synthetic tests and sample data."""
    L = _imports()
    electrodes = np.asarray(electrodes, float)
    a, b, m, n = (np.asarray(v, int) for v in (a, b, m, n))
    spec = spec or default_spec(electrodes, a, b, m, n)
    mesh, local0, _ = build_mesh(electrodes, spec)
    active = L["active_from_xyz"](mesh, surface_points(electrodes, local0, mesh))
    el = electrodes.copy()
    el[:, :2] -= local0
    survey, order = _survey(L, el, a, b, m, n)
    survey.drape_electrodes_on_topography(mesh, active, option="top")
    cc = mesh.cell_centers
    rho = np.where(active, rho_fn(cc[:, 0] + local0[0], cc[:, 1] + local0[1], cc[:, 2]), 1e8)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from simpeg.utils import get_default_solver

        sim = L["dc"].Simulation3DNodal(mesh, survey=survey, rhoMap=L["maps"].IdentityMap(mesh), solver=get_default_solver())
        d = sim.dpred(rho)
    out = np.empty(len(a))
    out[order] = d
    return out


def invert(electrodes, a, b, m, n, r, *, rel_error: float = 0.03, floor: float | None = None, spec: Mesh3DSpec | None = None,
           max_iter: int = 10, chifact: float = 1.0, beta0_ratio: float = 1.0, alpha_s: float | None = None,
           progress=None) -> Inversion3DResult:
    """Invert transfer resistances R (Ω) measured with electrodes (E, N, z)."""
    L = _imports()
    electrodes = np.asarray(electrodes, float)
    a, b, m, n = (np.asarray(v, int) for v in (a, b, m, n))
    r = np.asarray(r, float)
    if len(r) < 20:
        raise InversionError("Too few data for a 3-D inversion")
    if not np.all(np.isfinite(r)) or np.any(r == 0):
        raise InversionError("Non-finite or zero transfer resistances must be excluded first")
    xy = electrodes[:, :2] - electrodes[:, :2].mean(0)
    if np.linalg.svd(xy, compute_uv=False)[-1] < 1e-6 * np.linalg.svd(xy, compute_uv=False)[0]:
        raise InversionError("All electrodes lie on one straight line: use the 2.5-D inversion")
    spec = spec or default_spec(electrodes, a, b, m, n)
    mesh, local0, core = build_mesh(electrodes, spec)
    active = L["active_from_xyz"](mesh, surface_points(electrodes, local0, mesh))
    nact = int(active.sum())
    if nact > MAX_ACTIVE_CELLS:
        raise InversionError(f"{nact:,} active cells; at most {MAX_ACTIVE_CELLS:,} — use larger cells or a shallower model")
    el = electrodes.copy()
    el[:, :2] -= local0
    survey, order = _survey(L, el, a, b, m, n)
    survey.drape_electrodes_on_topography(mesh, active, option="top")
    dobs = r[order]
    from .resistivity import geometric_factor

    k = geometric_factor(electrodes[:, :2], a, b, m, n)  # flat half-space, for ρa and ρ0 only
    rhoa = k * r
    if np.any(rhoa <= 0):
        raise InversionError("Negative apparent resistivities must be excluded first")
    rho0 = float(np.exp(np.median(np.log(rhoa))))
    fl = floor if floor is not None else 1e-3 * float(np.median(np.abs(r)))
    std = rel_error * np.abs(dobs) + fl
    a_s = alpha_s if alpha_s is not None else 1.0 / spec.dx ** 2
    warn: list[str] = []
    hist = {"chi2": [], "beta": []}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from simpeg.utils import get_default_solver

        emap = L["maps"].ExpMap(mesh) * L["maps"].InjectActiveCells(mesh, active, np.log(1e8))
        sim = L["dc"].Simulation3DNodal(mesh, survey=survey, rhoMap=emap, solver=get_default_solver(), storeJ=True)
        data = L["sdata"].Data(survey, dobs=dobs, standard_deviation=std)
        dmis = L["data_misfit"].L2DataMisfit(data=data, simulation=sim)
        reg = L["regularization"].WeightedLeastSquares(mesh, active_cells=active, reference_model=np.full(nact, np.log(rho0)),
                                                        alpha_s=a_s, alpha_x=1.0, alpha_y=1.0, alpha_z=1.0)
        opt = L["optimization"].InexactGaussNewton(maxIter=max_iter, cg_maxiter=20, cg_rtol=1e-3)
        opt.tolF, opt.tolX = 1e-6, 1e-6  # stop on the target misfit or max_iter, not on a small relative decrease
        prob = L["inverse_problem"].BaseInvProblem(dmis, reg, opt)

        class _Track(L["directives"].InversionDirective):
            def endIter(self):
                hist["chi2"].append(float(self.invProb.phi_d) / len(dobs))  # SimPEG phi_d = Σ((d − d_obs)/σ)²
                hist["beta"].append(float(self.invProb.beta))
                if progress:
                    progress(min(0.95, len(hist["chi2"]) / max_iter), f"iteration {len(hist['chi2'])}: χ² = {hist['chi2'][-1]:.3g}")

        dirs = [L["directives"].BetaEstimate_ByEig(beta0_ratio=beta0_ratio, random_seed=1), L["directives"].BetaSchedule(coolingFactor=2, coolingRate=1),
                L["directives"].TargetMisfit(chifact=chifact), L["directives"].UpdatePreconditioner(), _Track()]
        mrec = L["inversion"].BaseInversion(prob, directiveList=dirs).run(np.full(nact, np.log(rho0)))
        pred = sim.dpred(mrec)
        J = sim.getJ(mrec)
    sens = np.sqrt(((np.asarray(J) / std[:, None]) ** 2).sum(0))
    cov_full = np.full(mesh.n_cells, np.nan)
    cov_full[active] = np.log10(sens / sens.max() + 1e-12)
    rho_full = np.full(mesh.n_cells, np.nan)
    rho_full[active] = np.exp(mrec)
    shape = (mesh.shape_cells[0], mesh.shape_cells[1], mesh.shape_cells[2])

    def core3(v):
        g = v.reshape(shape, order="F")[core]  # (nx, ny, nz)
        return np.transpose(g, (2, 1, 0)).copy()  # (nz, ny, nx)

    h = (mesh.h[0][core[0]], mesh.h[1][core[1]], mesh.h[2][core[2]])
    origin = np.array([mesh.nodes_x[core[0].start] + local0[0], mesh.nodes_y[core[1].start] + local0[1], mesh.nodes_z[core[2].start]])
    pred_out = np.empty(len(r))
    pred_out[order] = pred
    chi2 = hist["chi2"][-1] if hist["chi2"] else float("nan")
    if chi2 > 1.5 * chifact:
        warn.append(f"The inversion stopped at χ² = {chi2:.2f} (target {chifact:g}); errors may be underestimated or more iterations needed.")
    settings = {"engine": "SimPEG Simulation3DNodal", "simpeg": L["simpeg"].__version__, "discretize": L["discretize"].__version__,
                "solver": "SolverLU (SuperLU)", "mesh": {"dx": spec.dx, "dz": spec.dz, "depth": spec.depth, "margin": spec.margin,
                                                       "n_pad": N_PAD, "pad_rate": PAD_RATE, "n_cells": int(mesh.n_cells), "n_active": nact,
                                                       "core_shape": [len(h[0]), len(h[1]), len(h[2])]},
                "model": "ln(rho), active cells", "regularisation": {"type": "smooth", "alpha_s": a_s, "alpha_x": 1.0, "alpha_y": 1.0,
                                                                      "alpha_z": 1.0, "reference_rho": rho0},
                "errors": {"relative": rel_error, "floor_ohm": fl}, "chifact": chifact, "beta0_ratio": beta0_ratio, "max_iter": max_iter,
                "iterations": len(hist["chi2"]), "final_chi2": chi2, "n_data": len(r), "n_sources": len(survey.source_list),
                "local_origin": local0.tolist()}
    return Inversion3DResult(origin, h, core3(rho_full), core3(cov_full), pred_out, hist["chi2"], hist["beta"], settings, warn)


__all__ = ["MAX_ACTIVE_CELLS", "Inversion3DResult", "Mesh3DSpec", "build_mesh", "default_spec", "forward", "invert"]
