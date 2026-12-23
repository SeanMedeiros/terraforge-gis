"""2-D DC resistivity and IP inversion through SimPEG (adapter).

The adapter keeps SimPEG behind a small, documented interface so that the engine can be replaced
(e.g. by pyGIMLi) without touching the API. All choices are returned in ``settings`` for provenance.

Forward modelling: ``simpeg.electromagnetics.static.resistivity.Simulation2DNodal`` (2.5-D: 3-D point
sources over a 2-D conductivity, solved for a set of wavenumbers ky and transformed back), on a tensor
mesh with padding; topography through active cells, electrodes draped on the surface.

Inversion (Gauss-Newton, Tikhonov regularisation), model m = ln(ρ) on active cells::

    φ(m) = ||W_d (F(m) − d)||² + β [α_s ||m − m_ref||² + α_x ||∂m/∂x||² + α_z ||∂m/∂z||²]

with W_d = diag(1/σ_i), σ_i = rel·|d_i| + floor; β from the largest eigenvalue ratio, cooled by a
factor 2 each iteration; stops at χ² = φ_d / N ≤ 1 (target misfit) or the iteration limit.

IP (linear, Seigel 1959 / Oldenburg & Li 1994): apparent chargeability = J_η η, with J computed in the
recovered DC model; η ≥ 0 by projected Gauss-Newton.

Coverage: cumulative sensitivity S_j = sqrt(Σ_i (W_ii J_ij)²) / V_j of the final model, normalised to
its maximum and given as log10 — cells with low coverage are poorly constrained by the data.

References
----------
Cockett, R. et al. (2015). SimPEG: an open source framework for simulation and gradient based parameter
  estimation in geophysical applications. Computers & Geosciences 85, 142-154.
Oldenburg, D.W., Li, Y. (1994). Inversion of induced polarization data. Geophysics 59(9), 1327-1341.
Oldenburg, D.W., Li, Y. (1999). Estimating depth of investigation in DC resistivity and IP surveys.
  Geophysics 64(2), 403-416.
Seigel, H.O. (1959). Mathematical formulation and type curves for induced polarization. Geophysics 24(3), 547-565.
"""

from __future__ import annotations

import time
import warnings
from dataclasses import dataclass, field

import numpy as np


class InversionError(ValueError):
    pass


@dataclass
class MeshSpec:
    dx: float
    dz: float
    depth: float
    n_pad: int = 15
    pad_rate: float = 1.3


@dataclass
class InversionResult:
    x_nodes: np.ndarray  # core-region cell edges along the line
    z_nodes: np.ndarray  # core-region cell edges in elevation (ascending)
    values: np.ndarray  # (nz, nx) model in the core region, NaN above topography
    coverage: np.ndarray  # (nz, nx) log10 normalised cumulative sensitivity
    predicted: np.ndarray
    chi2_history: list[float]
    beta_history: list[float]
    settings: dict
    warnings: list[str] = field(default_factory=list)


def _imports():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import discretize
        import simpeg
        from discretize.utils import active_from_xyz
        from simpeg import data as sdata
        from simpeg import data_misfit, directives, inverse_problem, inversion, maps, optimization, regularization
        from simpeg.electromagnetics.static import induced_polarization as ip
        from simpeg.electromagnetics.static import resistivity as dc
    return {"discretize": discretize, "simpeg": simpeg, "active_from_xyz": active_from_xyz, "sdata": sdata, "data_misfit": data_misfit,
            "directives": directives, "inverse_problem": inverse_problem, "inversion": inversion, "maps": maps,
            "optimization": optimization, "regularization": regularization, "ip": ip, "dc": dc}


def default_mesh(x: np.ndarray, max_median_depth: float) -> MeshSpec:
    x = np.sort(np.asarray(x, dtype=float))
    spacing = float(np.median(np.diff(x))) if len(x) > 1 else 1.0
    dx = spacing / 2
    return MeshSpec(dx=dx, dz=dx / 2, depth=max(1.5 * max_median_depth, 4 * spacing))


def build_mesh(x: np.ndarray, z: np.ndarray, spec: MeshSpec):
    L = _imports()
    discretize = L["discretize"]
    x = np.asarray(x, dtype=float)
    z = np.asarray(z, dtype=float)
    x0, x1 = x.min() - 2 * spec.dx * 2, x.max() + 2 * spec.dx * 2
    ncx = int(np.ceil((x1 - x0) / spec.dx))
    relief = float(z.max() - z.min())
    ncz = int(np.ceil((spec.depth + relief) / spec.dz))
    hx = [(spec.dx, spec.n_pad, -spec.pad_rate), (spec.dx, ncx), (spec.dx, spec.n_pad, spec.pad_rate)]
    hz = [(spec.dz, spec.n_pad, -spec.pad_rate), (spec.dz, ncz)]
    mesh = discretize.TensorMesh([hx, hz])
    padx = mesh.h[0][: spec.n_pad].sum()
    mesh.origin = np.r_[x0 - padx, z.max() - mesh.h[1].sum()]
    # topography line: electrodes, extended flat to the mesh edges
    topo = np.c_[np.r_[mesh.nodes_x[0], x, mesh.nodes_x[-1]], np.r_[z[np.argmin(x)], z, z[np.argmax(x)]]]
    active = L["active_from_xyz"](mesh, topo)
    core = (slice(spec.n_pad, spec.n_pad + ncx), slice(spec.n_pad, spec.n_pad + ncz))
    return mesh, active, topo, core


def _survey(L, ex, ez, a, b, m, n, data_type="volt"):
    dc = L["dc"]
    src = []
    order = []
    loc = np.c_[ex, ez]
    groups: dict[tuple[int, int], list[int]] = {}
    for i, (A, B) in enumerate(zip(a, b)):
        groups.setdefault((int(A), int(B)), []).append(i)
    for (A, B), idx in groups.items():
        Ms = loc[[m[i] for i in idx]]
        Ns = loc[[n[i] for i in idx]] if all(n[i] >= 0 for i in idx) else None
        if Ns is None:
            if any(n[i] >= 0 for i in idx):
                raise InversionError("Mixed pole/dipole receivers for one source are not supported")
            rx = dc.receivers.Pole(Ms, data_type=data_type)
        else:
            rx = dc.receivers.Dipole(Ms, Ns, data_type=data_type)
        s = dc.sources.Pole([rx], loc[A]) if B < 0 else dc.sources.Dipole([rx], loc[A], loc[B])
        src.append(s)
        order += idx
    return dc.Survey(src), np.array(order)


def forward(ex, ez, a, b, m, n, rho_fn, spec: MeshSpec | None = None, eta_fn=None) -> dict:
    """Forward model R = V/I (and apparent chargeability) for a model given as ρ(x, z) callables on cell centres."""
    L = _imports()
    ex, ez = np.asarray(ex, float), np.asarray(ez, float)
    a, b, m, n = (np.asarray(v, int) for v in (a, b, m, n))
    spec = spec or default_mesh(ex, 0.25 * (ex.max() - ex.min()))
    mesh, active, topo, _ = build_mesh(ex, ez, spec)
    survey, order = _survey(L, ex, ez, a, b, m, n)
    survey.drape_electrodes_on_topography(mesh, active, option="top", shift_horizontal=False)
    cc = mesh.cell_centers
    rho = np.where(active, rho_fn(cc[:, 0], cc[:, 1]), 1e8)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim = L["dc"].Simulation2DNodal(mesh, survey=survey, rhoMap=L["maps"].IdentityMap(mesh), solver=L["simpeg"].utils.solver_utils.get_default_solver())
        d = sim.dpred(rho)
    out = np.empty_like(d)
    out[order] = d
    res = {"r": out}
    if eta_fn is not None:
        ipm = L["ip"]
        survey_ip, order2 = _survey(L, ex, ez, a, b, m, n, data_type="apparent_chargeability")
        survey_ip.drape_electrodes_on_topography(mesh, active, option="top")
        eta = np.where(active, eta_fn(cc[:, 0], cc[:, 1]), 0.0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            sim_ip = ipm.Simulation2DNodal(mesh, survey=survey_ip, etaMap=L["maps"].IdentityMap(mesh), rho=rho,
                                           solver=L["simpeg"].utils.solver_utils.get_default_solver())
            dip = sim_ip.dpred(eta)
        o2 = np.empty_like(dip)
        o2[order2] = dip
        res["ip"] = o2
    return res


def invert_dc(ex, ez, a, b, m, n, r, *, rel_error: float = 0.03, floor: float | None = None, spec: MeshSpec | None = None,
              max_iter: int = 12, alpha_s: float | None = None, beta0_ratio: float = 10.0, chifact: float = 1.0,
              reference_rho: float | None = None, regularisation: str = "smooth", max_irls: int = 15, start_rho: float | None = None,
              reference_model: np.ndarray | None = None, progress=None) -> tuple[InversionResult, dict]:
    """Invert transfer resistances R (Ω). Returns the result and the objects needed for IP (internal).

    ``regularisation``: "smooth" (L2 on the model and its gradients) or "blocky" (IRLS: L2 smallness, L1 on the
    gradient components — sharp boundaries, piecewise-constant models). ``reference_model`` (ln ρ on the active
    cells of the same mesh, e.g. a baseline model) replaces the homogeneous reference and starting model.
    """
    if regularisation not in ("smooth", "blocky"):
        raise InversionError(f"Unknown regularisation '{regularisation}'")
    L = _imports()
    t0 = time.time()
    ex, ez = np.asarray(ex, float), np.asarray(ez, float)
    a, b, m, n = (np.asarray(v, int) for v in (a, b, m, n))
    r = np.asarray(r, float)
    if len(r) < 10:
        raise InversionError("At least 10 data are needed")
    if not np.all(np.isfinite(r)):
        raise InversionError("Data contain non-finite values; exclude them first")
    from .resistivity import geometric_factor, median_depth

    k = geometric_factor(ex, a, b, m, n)
    rhoa = k * r
    if np.any(rhoa <= 0):
        raise InversionError("Negative or zero apparent resistivities must be excluded before inversion")
    md = median_depth(ex - ex.min(), a, b, m, n)
    spec = spec or default_mesh(ex, float(md.max()))
    mesh, active, topo, core = build_mesh(ex, ez, spec)
    survey, order = _survey(L, ex, ez, a, b, m, n)
    survey.drape_electrodes_on_topography(mesh, active, option="top", shift_horizontal=False)
    dobs = r[order]
    fl = floor if floor is not None else 1e-3 * float(np.median(np.abs(r)))
    std = rel_error * np.abs(dobs) + fl
    rho0 = reference_rho or float(np.exp(np.median(np.log(rhoa))))
    maps = L["maps"]
    nact = int(active.sum())
    if reference_model is not None and len(reference_model) != nact:
        raise InversionError("The reference model does not match the mesh")
    mref = np.asarray(reference_model, float) if reference_model is not None else np.full(nact, np.log(rho0))
    rmap = maps.ExpMap(mesh) * maps.InjectActiveCells(mesh, active, np.log(1e8))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim = L["dc"].Simulation2DNodal(mesh, survey=survey, rhoMap=rmap, storeJ=True,
                                        solver=L["simpeg"].utils.solver_utils.get_default_solver())
        data = L["sdata"].Data(survey, dobs=dobs, standard_deviation=std)
        dmis = L["data_misfit"].L2DataMisfit(data=data, simulation=sim)
        a_s = alpha_s if alpha_s is not None else 1.0 / spec.dx**2
        if regularisation == "blocky":
            reg = L["regularization"].Sparse(mesh, active_cells=active, reference_model=mref, norms=[2.0, 1.0, 1.0],
                                             gradient_type="components", alpha_s=a_s, alpha_x=1.0, alpha_y=1.0,
                                             reference_model_in_smooth=reference_model is not None)
        else:  # with a model-valued reference (time-lapse), the smoothness acts on m − m_ref too
            reg = L["regularization"].WeightedLeastSquares(mesh, active_cells=active, reference_model=mref,
                                                            alpha_s=a_s, alpha_x=1.0, alpha_y=1.0,
                                                            reference_model_in_smooth=reference_model is not None)
        n_iter = max_iter + (max_irls if regularisation == "blocky" else 0)
        opt = L["optimization"].InexactGaussNewton(maxIter=n_iter, cg_maxiter=30, cg_rtol=1e-3)
        prob = L["inverse_problem"].BaseInvProblem(dmis, reg, opt)
        hist: dict[str, list] = {"chi2": [], "beta": []}

        class _Track(L["directives"].InversionDirective):
            def endIter(self):
                hist["chi2"].append(float(self.invProb.phi_d) / len(dobs))
                hist["beta"].append(float(self.invProb.beta))
                if progress:
                    progress(min(0.95, len(hist["chi2"]) / n_iter), f"iteration {len(hist['chi2'])}: χ² = {hist['chi2'][-1]:.3g}")

        beta_est = L["directives"].BetaEstimate_ByEig(beta0_ratio=beta0_ratio, random_seed=1)
        if regularisation == "blocky":
            irls = L["directives"].UpdateIRLS(max_irls_iterations=max_irls, chifact_target=chifact, f_min_change=1e-4, irls_cooling_factor=1.5, verbose=False)
            dirs = [irls, beta_est, L["directives"].UpdatePreconditioner(), _Track()]
        else:
            dirs = [beta_est, L["directives"].BetaSchedule(coolingFactor=2, coolingRate=1),
                    L["directives"].TargetMisfit(chifact=chifact), L["directives"].UpdatePreconditioner(), _Track()]
        inv = L["inversion"].BaseInversion(prob, directiveList=dirs)
        m0 = mref.copy() if reference_model is not None else np.full(nact, np.log(start_rho or rho0))
        mrec = inv.run(m0)
        pred = sim.dpred(mrec)
        J = sim.getJ(mrec)
        # modelling error of this mesh: homogeneous half-space vs the analytic geometric factor (flat lines only)
        flat = float(np.ptp(ez)) < 1e-6
        model_err = None
        if flat:
            sim_h = L["dc"].Simulation2DNodal(mesh, survey=survey, rhoMap=maps.IdentityMap(mesh), solver=L["simpeg"].utils.solver_utils.get_default_solver())
            dh = sim_h.dpred(np.where(active, rho0, 1e8))
            rel = np.abs(k[order] * dh / rho0 - 1)
            model_err = {"median_pct": float(np.median(rel) * 100), "max_pct": float(np.max(rel) * 100)}
    W = 1.0 / std
    sens = np.sqrt(((W[:, None] * np.asarray(J)) ** 2).sum(axis=0))  # wrt active-cell log(rho)
    vol = mesh.cell_volumes[active]
    s = sens / vol
    cov = np.full(mesh.n_cells, np.nan)
    cov[active] = np.log10(s / s.max())
    rho_full = np.full(mesh.n_cells, np.nan)
    rho_full[active] = np.exp(mrec)
    res = _core(mesh, core, rho_full, cov)
    pred_out = np.empty_like(pred)
    pred_out[order] = pred
    chi2 = float(np.sum(((pred - dobs) / std) ** 2) / len(dobs))
    warn = []
    if model_err and model_err["max_pct"] > 100 * rel_error:
        warn.append(f"Mesh modelling error up to {model_err['max_pct']:.1f} % exceeds the assumed data error ({100 * rel_error:g} %); refine the mesh (smaller dx).")
    if not flat:
        warn.append("Topography present: apparent resistivities use the flat half-space factor for display only; the inversion fits R = V/I with topography.")
    if chi2 > 2 * chifact:
        warn.append(f"Target misfit not reached (χ² = {chi2:.2f}); the model may be under-fit — check errors or iterations.")
    if hist["chi2"] and chi2 < 0.3:
        warn.append("χ² < 0.3: data may be over-fit or errors over-estimated.")
    settings = {"engine": f"SimPEG {L['simpeg'].__version__} (discretize {L['discretize'].__version__})", "simulation": "Simulation2DNodal (2.5-D)",
                "model": "ln(rho), active cells", "regularisation": {"type": regularisation, "alpha_s": a_s, "alpha_x": 1.0, "alpha_z": 1.0, "reference_rho": rho0}
                | ({"norms": {"smallness": 2, "x_gradient": 1, "z_gradient": 1}, "gradient_type": "components", "max_irls_iterations": max_irls}
                   if regularisation == "blocky" else {}),
                "errors": {"relative": rel_error, "floor_ohm": fl}, "beta0_ratio": beta0_ratio, "cooling": "factor 2 per iteration",
                "target_chi2": chifact, "max_iter": max_iter, "mesh": spec.__dict__ | {"n_cells": int(mesh.n_cells), "n_active": nact},
                "final_chi2": chi2, "iterations": len(hist["chi2"]), "runtime_s": round(time.time() - t0, 1),
                "homogeneous_modelling_error": model_err}
    r_out = InversionResult(res[0], res[1], res[2], res[3], pred_out, hist["chi2"], hist["beta"], settings, warn)
    r_out.model_active = mrec  # ln(rho) on the active cells (for the DOI index)
    return r_out, {"mesh": mesh, "active": active, "rho_full": np.where(active, rho_full, 1e8), "survey_args": (ex, ez, a, b, m, n), "core": core}


def invert_ip(ctx: dict, ip_vv: np.ndarray, *, rel_error: float = 0.05, floor: float = 0.002, max_iter: int = 10,
              chifact: float = 1.0, progress=None) -> InversionResult:
    """Linear IP inversion for intrinsic chargeability (V/V) in the recovered DC model; η ≥ 0."""
    L = _imports()
    t0 = time.time()
    mesh, active = ctx["mesh"], ctx["active"]
    ex, ez, a, b, m, n = ctx["survey_args"]
    survey, order = _survey(L, ex, ez, a, b, m, n, data_type="apparent_chargeability")
    survey.drape_electrodes_on_topography(mesh, active, option="top", shift_horizontal=False)
    dobs = np.asarray(ip_vv, float)[order]
    if not np.all(np.isfinite(dobs)):
        raise InversionError("IP data contain non-finite values")
    std = rel_error * np.abs(dobs) + floor
    maps = L["maps"]
    nact = int(active.sum())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sim = L["ip"].Simulation2DNodal(mesh, survey=survey, etaMap=maps.InjectActiveCells(mesh, active, 0.0), rho=ctx["rho_full"],
                                        storeJ=True, solver=L["simpeg"].utils.solver_utils.get_default_solver())
        data = L["sdata"].Data(survey, dobs=dobs, standard_deviation=std)
        dmis = L["data_misfit"].L2DataMisfit(data=data, simulation=sim)
        reg = L["regularization"].WeightedLeastSquares(mesh, active_cells=active, alpha_s=1e-4, alpha_x=1.0, alpha_y=1.0)
        opt = L["optimization"].ProjectedGNCG(maxIter=max_iter, lower=0.0, upper=1.0, cg_maxiter=30, cg_rtol=1e-3)
        prob = L["inverse_problem"].BaseInvProblem(dmis, reg, opt)
        hist: dict[str, list] = {"chi2": [], "beta": []}

        class _Track(L["directives"].InversionDirective):
            def endIter(self):
                hist["chi2"].append(float(self.invProb.phi_d) / len(dobs))
                hist["beta"].append(float(self.invProb.beta))
                if progress:
                    progress(min(0.95, len(hist["chi2"]) / max_iter), f"IP iteration {len(hist['chi2'])}: χ² = {hist['chi2'][-1]:.3g}")

        dirs = [L["directives"].BetaEstimate_ByEig(beta0_ratio=1.0, random_seed=1), L["directives"].BetaSchedule(coolingFactor=2, coolingRate=1),
                L["directives"].TargetMisfit(chifact=chifact), _Track()]
        inv = L["inversion"].BaseInversion(prob, directiveList=dirs)
        mrec = inv.run(np.full(nact, 1e-3))
        pred = sim.dpred(mrec)
    eta = np.full(mesh.n_cells, np.nan)
    eta[active] = mrec
    cov = np.full(mesh.n_cells, np.nan)
    res = _core(mesh, ctx["core"], eta, cov)
    pred_out = np.empty_like(pred)
    pred_out[order] = pred
    chi2 = float(np.sum(((pred - dobs) / std) ** 2) / len(dobs))
    settings = {"engine": f"SimPEG {L['simpeg'].__version__}", "simulation": "IP Simulation2DNodal (linear, DC model fixed)", "model": "eta (V/V), bounds [0, 1]",
                "errors": {"relative": rel_error, "floor_vv": floor}, "final_chi2": chi2, "iterations": len(hist["chi2"]), "runtime_s": round(time.time() - t0, 1)}
    return InversionResult(res[0], res[1], res[2], res[3], pred_out, hist["chi2"], hist["beta"], settings, [])


def invert_timelapse(ex, ez, a, b, m, n, r0, rt, *, method: str = "difference", spec: MeshSpec | None = None, progress=None,
                     rel_error: float = 0.03, change_rel_error: float | None = None, **kw) -> dict:
    """Time-lapse inversion of a baseline (``r0``) and a monitor (``rt``) survey on the same quadripoles.

    - ``difference`` (LaBrecque & Yang 2001): invert the baseline; then invert the monitor data shifted by the
      baseline misfit, d' = r_t − r_0 + F(m_0), with the baseline model as reference and starting model. Errors that
      repeat in both surveys (electrode positions, systematic noise, modelling error) cancel, and the regularisation
      penalises m − m_0, so only the changes the data need appear.
    - ``independent``: invert the monitor on its own, on the same mesh.

    ``change_rel_error`` is the relative error of the shifted monitor data (the repeatability of the
    measurements, usually much smaller than the absolute data error); default ``rel_error``.

    Returns both models on the core grid and the change 100·(ρ_t/ρ_0 − 1) %.
    """
    if method not in ("difference", "independent"):
        raise InversionError(f"Unknown time-lapse method '{method}'")
    r0, rt = np.asarray(r0, float), np.asarray(rt, float)
    if r0.shape != rt.shape:
        raise InversionError("The two surveys must have the same quadripoles")
    from .resistivity import geometric_factor

    k = geometric_factor(np.asarray(ex, float), a, b, m, n)
    if np.any(k * rt <= 0):
        raise InversionError("Negative or zero apparent resistivities in the monitor survey must be excluded first")
    step = (lambda lo, hi: (lambda f, msg: progress(lo + (hi - lo) * f, msg))) if progress else (lambda lo, hi: None)
    base, _ = invert_dc(ex, ez, a, b, m, n, r0, spec=spec, rel_error=rel_error, progress=step(0, 0.5), **kw)
    spec = MeshSpec(**{q: base.settings["mesh"][q] for q in ("dx", "dz", "depth", "n_pad", "pad_rate")})
    warn = []
    if method == "difference":
        d = rt - r0 + base.predicted
        bad = k * d <= 0
        if bad.any():
            raise InversionError(f"{int(bad.sum())} shifted monitor data change sign; exclude them or use the independent method")
        mon, _ = invert_dc(ex, ez, a, b, m, n, d, spec=spec, reference_model=base.model_active, rel_error=change_rel_error or rel_error,
                           progress=step(0.5, 1), **kw)
    else:
        mon, _ = invert_dc(ex, ez, a, b, m, n, rt, spec=spec, rel_error=rel_error, progress=step(0.5, 1), **kw)
    change = 100.0 * (mon.values / base.values - 1.0)
    return {"baseline": base, "monitor": mon, "change": change, "method": method, "warnings": list(dict.fromkeys(warn + base.warnings + mon.warnings))}


def doi_index(ex, ez, a, b, m, n, r, *, factor: float = 10.0, rho0: float | None = None, progress=None, **kw) -> dict:
    """Depth-of-investigation index (Oldenburg & Li 1999): two inversions of the same data, each with a different
    homogeneous reference (and starting) model, ρ_ref1 = ρ0/f and ρ_ref2 = ρ0·f::

        R(x, z) = (m1 − m2) / (ln ρ_ref1 − ln ρ_ref2),    m = ln ρ

    R ≈ 0 where the data fix the model; R → 1 where the model just follows the reference. ``kw`` are passed to
    :func:`invert_dc` (same errors, mesh and regularisation as the model being interpreted).
    """
    if not factor > 1:
        raise InversionError("The DOI factor must be greater than 1")
    out = []
    for i, ref in enumerate((rho0 / factor, rho0 * factor)):
        res, ictx = invert_dc(ex, ez, a, b, m, n, r, reference_rho=ref, start_rho=ref,
                              progress=(lambda f, msg, i=i: progress((i + f) / 2, f"DOI inversion {i + 1}/2: {msg}")) if progress else None, **kw)
        out.append((res, ictx))
    (r1, c1), (r2, _) = out
    mesh, active, core = c1["mesh"], c1["active"], c1["core"]
    rfull = np.full(mesh.n_cells, np.nan)
    rfull[active] = (r1.model_active - r2.model_active) / (np.log(rho0 / factor) - np.log(rho0 * factor))
    xs, zs, R, _ = _core(mesh, core, rfull, rfull)
    return {"x_nodes": xs, "z_nodes": zs, "index": R, "reference_rho": [rho0 / factor, rho0 * factor], "factor": factor,
            "chi2": [r1.settings["final_chi2"], r2.settings["final_chi2"]], "iterations": [r1.settings["iterations"], r2.settings["iterations"]],
            "warnings": [f"DOI inversion {i + 1}: {w}" for i, rr in enumerate((r1, r2)) for w in rr.warnings]}


def doi_depth(z_nodes, index, surface, cutoff: float = 0.1) -> np.ndarray:
    """Per column (``index`` is (nz, nx) with z ascending, row 0 deepest), the depth below ``surface`` (elevation per
    column) of the top of the run of cells with |R| ≥ cutoff that reaches the model base: the model is constrained
    by the data above it. NaN when the deepest cell is already below the cut-off (DOI deeper than the model)."""
    nz, nx = index.shape
    out = np.full(nx, np.nan)
    for j in range(nx):
        col = np.abs(index[:, j])
        ok = np.isfinite(col)
        if not ok.any():
            continue
        k = 0
        while k < nz and (not ok[k] or col[k] >= cutoff):
            k += 1
        if k == 0:
            continue
        out[j] = max(0.0, float(surface[j]) - float(z_nodes[k]))
    return out


def _core(mesh, core, values_full, cov_full):
    nx, nz = mesh.shape_cells
    v = values_full.reshape((nx, nz), order="F")[core].T  # (nz, nx), z ascending
    c = cov_full.reshape((nx, nz), order="F")[core].T
    xs = mesh.nodes_x[core[0].start: core[0].stop + 1]
    zs = mesh.nodes_y[core[1].start: core[1].stop + 1]
    return xs, zs, v, c


__all__ = ["InversionError", "MeshSpec", "InversionResult", "default_mesh", "build_mesh", "forward", "invert_dc", "invert_ip", "doi_index", "doi_depth", "invert_timelapse"]
