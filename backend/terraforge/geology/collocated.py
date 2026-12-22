"""Collocated co-kriging under the Markov model 1 (MM1) — pure functions.

A secondary variable Y known everywhere (a geophysical grid, or a field of another block model) helps estimate a
primary variable Z sampled in drillholes. Collocated co-kriging uses, besides the primary samples of the
neighbourhood, only the secondary value *at the target* (Xu et al. 1992). The cross-covariance follows the Markov
model 1 (Almeida & Journel 1994):

    C_ZY(h) = b · C_Z(h),   b = ρ σ_Y / σ_Z,

ρ being the correlation of Z and Y at the same location, σ_Z² = C_Z(0) the sill of the primary model and σ_Y² the
variance of Y. Only the primary variogram is modelled; no variogram of Y and no LMC are needed.

For a block V (discretised) and primary samples x_i, with c̄_i = C̄_Z(x_i, V) and C̄_VV = C̄_Z(V, V):

* the secondary value is of *block support* (a field of a block model on the same grid): Cov(Z_i, Y_V) = b c̄_i,
  Cov(Z_V, Y_V) = b C̄_VV;
* or of *point support at the block centre x_0* (a raster sampled there): Cov(Z_i, Y_0) = b C_Z(x_i − x_0),
  Cov(Z_V, Y_0) = b C̄_Z(V, x_0).

Simple collocated co-kriging (known means m_Z, m_Y):

    Z*_V = m_Z + Σ λ_i (z_i − m_Z) + ν (y_0 − m_Y),
    [C  c_Y][λ]   [c̄   ]
    [c_Yᵀ σ_Y²][ν] = [c_VY],   σ²_CK = C̄_VV − λ·c̄ − ν c_VY.

Ordinary collocated co-kriging with the secondary rescaled to the primary mean (Isaaks & Srivastava 1989, ch. 17;
Goovaerts 1997, §6.2): Z*_V = Σ λ_i z_i + ν (y_0 − m_Y + m_Z) with Σλ_i + ν = 1; σ²_CK = C̄_VV − λ·c̄ − ν c_VY − μ.
(The traditional constraint Σν = 0 would force the single secondary weight to zero.) With the rescaling the
secondary also carries information on the mean, so ν is not exactly 0 when ρ = 0.

Limitations: MM1 assumes that the secondary value at the target screens the secondary values further away
(the cross-covariance has the shape of the primary covariance), which over-states the secondary's influence when Y
is much smoother than Z; one global ρ; the means and σ_Y come from the data–secondary pairs.

References: Xu, W., Tran, T.T., Srivastava, R.M., Journel, A.G. (1992). Integrating seismic data in reservoir
modeling: the collocated cokriging alternative. SPE 24742. — Almeida, A.S., Journel, A.G. (1994). Joint simulation
of multiple variables with a Markov-type coregionalization model. Mathematical Geology 26(5), 565–588. — Goovaerts,
P. (1997). *Geostatistics for Natural Resources Evaluation*, ch. 6. Oxford. — Isaaks, E.H., Srivastava, R.M. (1989).
*An Introduction to Applied Geostatistics*, ch. 17. Oxford.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import kriging as K
from .variography import Model


@dataclass
class CollocatedResult:
    estimate: np.ndarray
    variance: np.ndarray
    secondary_weight: np.ndarray
    weight_sum: np.ndarray  # Σλ of the primary samples
    n_samples: np.ndarray
    n_holes: np.ndarray
    mean_dist: np.ndarray
    block_variance: float
    failed: int
    no_secondary: int
    too_few_octants: int


def markov_b(rho: float, var_y: float, model: Model) -> float:
    """b = ρ σ_Y / σ_Z with σ_Z² the total sill of the primary model."""
    if not (-1.0 < rho < 1.0):
        raise ValueError("The correlation must lie strictly between −1 and 1")
    if var_y <= 0 or model.sill <= 0:
        raise ValueError("The secondary variance and the primary sill must be positive")
    return rho * float(np.sqrt(var_y / model.sill))


def collocated_krige(xyz, z, hole, targets, y0, model: Model, search: K.Search, rho: float, var_y: float,
                     mean_z: float, mean_y: float, method: str = "ock", support: str = "block",
                     block_size=None, nd=(1, 1, 1), progress=None) -> CollocatedResult:
    """Collocated co-kriging of every target; targets whose secondary value is not finite are skipped."""
    if method not in ("ock", "sck"):
        raise ValueError("method must be 'ock' or 'sck'")
    if support not in ("block", "point"):
        raise ValueError("support must be 'block' or 'point'")
    search.validate()
    xyz, z, targets, y0 = (np.asarray(a, float) for a in (xyz, z, targets, y0))
    hole = np.arange(len(z)) if hole is None else hole
    b = markov_b(rho, var_y, model)
    disc = K.discretisation(block_size, nd) if block_size is not None and int(np.prod(nd)) > 1 else np.zeros((1, 3))
    bvar = K.block_variance(model, disc)
    c_v0 = float(K.covariance(model, disc).mean())  # C̄(V, x_0)
    nb = K.Neighbourhood(xyz, hole, targets, search)
    nt = len(targets)
    out = {k: np.full(nt, np.nan) for k in ("estimate", "variance", "nu", "wsum", "md")}
    n_s = np.zeros(nt, dtype=np.int32)
    n_h = np.zeros(nt, dtype=np.int32)
    failed = no_y = few_oct = 0
    step = max(1, nt // 100)
    for t in range(nt):
        if progress and t % step == 0:
            progress(t / nt)
        if not np.isfinite(y0[t]):
            no_y += 1
            continue
        cand, _dd, status = nb.select(t)
        if status == "octants":
            few_oct += 1
        if status != "ok":
            continue
        n = len(cand)
        P = xyz[cand]
        C = K.covariance(model, P[:, None, :] - P[None, :, :])
        c = K.covariance(model, (targets[t] + disc)[None, :, :] - P[:, None, :]).mean(axis=1)
        if support == "block":
            cy, cvy = b * c, b * bvar
        else:
            cy, cvy = b * K.covariance(model, targets[t] - P), b * c_v0
        try:
            if method == "sck":
                A = np.empty((n + 1, n + 1))
                A[:n, :n], A[:n, n], A[n, :n], A[n, n] = C, cy, cy, var_y
                sol = np.linalg.solve(A, np.append(c, cvy))
                lam, nu = sol[:n], sol[n]
                est = mean_z + float(lam @ (z[cand] - mean_z)) + nu * (y0[t] - mean_y)
                var = bvar - float(lam @ c) - nu * cvy
            else:
                A = np.zeros((n + 2, n + 2))
                A[:n, :n], A[:n, n], A[n, :n], A[n, n] = C, cy, cy, var_y
                A[: n + 1, n + 1] = A[n + 1, : n + 1] = 1.0
                sol = np.linalg.solve(A, np.concatenate([c, [cvy, 1.0]]))
                lam, nu, mu = sol[:n], sol[n], sol[n + 1]
                est = float(lam @ z[cand]) + nu * (y0[t] - mean_y + mean_z)
                var = bvar - float(lam @ c) - nu * cvy - mu
        except np.linalg.LinAlgError:
            failed += 1
            continue
        out["estimate"][t], out["variance"][t], out["nu"][t], out["wsum"][t] = est, max(var, 0.0), nu, float(lam.sum())
        out["md"][t] = float(np.linalg.norm(P - targets[t], axis=1).mean())
        n_s[t], n_h[t] = n, len(np.unique(hole[cand]))
    if progress:
        progress(1.0)
    return CollocatedResult(out["estimate"], out["variance"], out["nu"], out["wsum"], n_s, n_h, out["md"], bvar,
                            failed, no_y, few_oct)


def pair_statistics(z: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> dict:
    """Weighted means, variances and correlation of the collocated (Z, Y) pairs (finite Y only)."""
    ok = np.isfinite(y) & np.isfinite(z)
    z, y = np.asarray(z, float)[ok], np.asarray(y, float)[ok]
    w = np.ones(len(z)) if w is None else np.asarray(w, float)[ok]
    if len(z) < 3:
        raise ValueError(f"{len(z)} samples have a secondary value; at least 3 are needed")
    w = w / w.sum()
    mz, my = float(w @ z), float(w @ y)
    vz, vy = float(w @ (z - mz) ** 2), float(w @ (y - my) ** 2)
    if vz <= 0 or vy <= 0:
        raise ValueError("The primary or the secondary values are constant at the samples")
    rho = float(w @ ((z - mz) * (y - my)) / np.sqrt(vz * vy))
    return {"n": len(z), "mean_z": mz, "mean_y": my, "var_z": vz, "var_y": vy, "rho": rho}


__all__ = ["CollocatedResult", "collocated_krige", "markov_b", "pair_statistics"]
