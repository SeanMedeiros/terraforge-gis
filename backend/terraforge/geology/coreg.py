"""Coregionalisation and ordinary co-kriging — pure functions.

Linear model of coregionalisation (LMC)
---------------------------------------
For n variables, the matrix of direct and cross variograms is

    Γ(h) = N · 1[h ≠ 0] + Σ_s B_s g_s(h)

with g_s the unit basic structures (shared types, ranges and rotation) and N, B_s symmetric positive semi-definite
(n × n) "sill" matrices. The model is valid (every co-kriging variance ≥ 0) exactly when every N and B_s is positive
semi-definite (Wackernagel 2003, ch. 25; Goovaerts 1997 §4.2.3).

Fitting (Goulard & Voltz 1992)
------------------------------
With the structures fixed, the sills minimise Σ_k w_k ‖Γ̂(h_k) − Γ(h_k)‖²_F over the lags h_k at which every direct
and cross variogram has a value. The algorithm updates one matrix at a time: with R_k the residual without structure
s, the unconstrained minimiser Σ_k w_k g_s(h_k) R_k / Σ_k w_k g_s(h_k)² is projected onto the positive semi-definite
cone (negative eigenvalues set to 0) — the exact minimiser for that matrix, because the weights are common to all
entries. The sweeps are repeated until the sills stop changing.

Ordinary co-kriging
-------------------
Primary Z1 at its samples, secondary Z2 at its own (heterotopic or isotopic) samples.
- ``ock`` (traditional): Σλ1 = 1, Σλ2 = 0. The ordinary-kriging solution (λ2 = 0) is feasible, so the co-kriging
  variance never exceeds the kriging variance with the same direct model; the secondary weights are often small.
- ``sock`` (standardised; Isaaks & Srivastava 1989 ch. 17; Goovaerts 1997 §6.2.2): the secondary is shifted to the
  primary mean, Z2 − m2 + m1, and a single constraint Σλ1 + Σλ2 = 1 replaces the two. Needs the global means m1, m2.

References: Goulard, M., Voltz, M. (1992) Linear coregionalization model: tools for estimation and choice of
cross-variogram matrix. *Math. Geol.* 24(3), 269–286. Wackernagel, H. (2003) *Multivariate Geostatistics*, 3rd ed.
Goovaerts, P. (1997) *Geostatistics for Natural Resources Evaluation*, ch. 4 and 6. Isaaks, E.H., Srivastava, R.M.
(1989) *An Introduction to Applied Geostatistics*, ch. 17.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import kriging as K
from .variography import Model, Structure, axes, direction_vector, unit_structure


class CoregError(ValueError):
    pass


def psd_project(B: np.ndarray) -> np.ndarray:
    """Nearest (Frobenius) symmetric positive semi-definite matrix."""
    S = 0.5 * (B + B.T)
    w, V = np.linalg.eigh(S)
    return (V * np.maximum(w, 0.0)) @ V.T


def is_psd(B: np.ndarray, tol: float = 1e-9) -> bool:
    B = np.asarray(B, float)
    if not np.allclose(B, B.T, atol=tol * max(1.0, np.abs(B).max())):
        return False
    return bool(np.linalg.eigvalsh(B).min() >= -tol * max(1.0, np.abs(np.trace(B))))


@dataclass
class LMC:
    variables: list[str]
    nugget: np.ndarray                       # (n, n)
    types: list[str]
    ranges: list[tuple[float, float, float]]
    sills: list[np.ndarray]                  # one (n, n) per structure
    azimuth: float = 0.0
    dip: float = 0.0
    rake: float = 0.0
    _R: np.ndarray | None = field(default=None, repr=False)

    @property
    def n(self) -> int:
        return len(self.variables)

    @property
    def R(self) -> np.ndarray:
        if self._R is None:
            self._R = axes(self.azimuth, self.dip, self.rake)
        return self._R

    def validate(self) -> list[str]:
        """Errors (empty when the model is valid)."""
        n = self.n
        errs = []
        if n < 2:
            errs.append("A coregionalisation needs at least two variables")
        if not self.types:
            errs.append("At least one structure")
        for name, B in [("nugget", self.nugget)] + [(f"structure {i + 1}", B) for i, B in enumerate(self.sills)]:
            if np.shape(B) != (n, n):
                errs.append(f"The {name} matrix must be {n} × {n}")
            elif not is_psd(B):
                errs.append(f"The {name} matrix is not positive semi-definite")
        for r in self.ranges:
            if len(r) != 3 or min(r) <= 0:
                errs.append("Ranges must be three positive numbers")
        return errs

    def unit_gamma(self, s: int, h: np.ndarray) -> np.ndarray:
        loc = np.asarray(h, float) @ self.R.T
        r = np.sqrt(((loc / np.asarray(self.ranges[s])) ** 2).sum(axis=-1))
        return unit_structure(self.types[s], r)

    def gamma(self, i: int, j: int, h: np.ndarray) -> np.ndarray:
        h = np.asarray(h, float)
        g = np.where(np.linalg.norm(h, axis=-1) > 1e-12, self.nugget[i, j], 0.0)
        for s in range(len(self.types)):
            g = g + self.sills[s][i, j] * self.unit_gamma(s, h)
        return g

    def sill(self, i: int, j: int) -> float:
        return float(self.nugget[i, j] + sum(B[i, j] for B in self.sills))

    def cov(self, i: int, j: int, h: np.ndarray) -> np.ndarray:
        """C_ij(h); C_ij(0) is the total sill (nugget included), as for single-variable kriging."""
        return self.sill(i, j) - self.gamma(i, j, h)

    def direct(self, i: int) -> Model:
        """The direct variogram of variable i as a single-variable model."""
        return Model(nugget=float(self.nugget[i, i]),
                     structures=[Structure(t, float(B[i, i]), tuple(r)) for t, r, B in zip(self.types, self.ranges, self.sills)],
                     azimuth=self.azimuth, dip=self.dip, rake=self.rake)

    def correlation(self) -> list[dict]:
        """Correlation coefficient of each component (nugget and structures): b_ij / √(b_ii b_jj)."""
        out = []
        for name, B in [("nugget", self.nugget)] + [(f"{t} {i + 1}", B) for i, (t, B) in enumerate(zip(self.types, self.sills))]:
            d = np.sqrt(np.clip(np.diag(B), 0, None))
            with np.errstate(invalid="ignore", divide="ignore"):
                rho = np.where(np.outer(d, d) > 0, B / np.outer(d, d), np.nan)
            out.append({"component": name, "rho": [[None if not np.isfinite(x) else float(x) for x in row] for row in rho]})
        return out

    def to_dict(self) -> dict:
        return {"kind": "lmc", "variables": list(self.variables), "nugget": np.asarray(self.nugget).tolist(),
                "structures": [{"type": t, "ranges": list(r), "sill": np.asarray(B).tolist()}
                               for t, r, B in zip(self.types, self.ranges, self.sills)],
                "azimuth": self.azimuth, "dip": self.dip, "rake": self.rake}

    @classmethod
    def from_dict(cls, d: dict) -> LMC:
        if d.get("kind") != "lmc":
            raise CoregError("Not a coregionalisation model")
        return cls(variables=list(d["variables"]), nugget=np.asarray(d["nugget"], float),
                   types=[s["type"] for s in d["structures"]],
                   ranges=[tuple(float(x) for x in s["ranges"]) for s in d["structures"]],
                   sills=[np.asarray(s["sill"], float) for s in d["structures"]],
                   azimuth=float(d.get("azimuth", 0)), dip=float(d.get("dip", 0)), rake=float(d.get("rake", 0)))


# ------------------------------------------------------------------------------------------- fitting


def _lag_table(exp: dict[tuple[int, int], list[dict]], n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Lag vectors (K, 3), experimental matrices (K, n, n) and pair counts (K) at the lags where every direct and
    cross variogram has a value. ``exp[(i, j)]`` (i ≤ j) are directional experimental variograms with the same
    directions and lag classes."""
    keys = [(i, j) for i in range(n) for j in range(i, n)]
    missing = [k for k in keys if k not in exp]
    if missing:
        raise CoregError(f"Missing experimental variograms for {missing}")
    nd = len(exp[keys[0]])
    if any(len(exp[k]) != nd for k in keys):
        raise CoregError("Every experimental variogram needs the same directions")
    H, G, P = [], [], []
    for di in range(nd):
        d0 = exp[keys[0]][di]
        u = direction_vector(d0["azimuth"], d0["dip"])
        nl = len(d0["lags"])
        for li in range(nl):
            ent = [exp[k][di]["lags"][li] if li < len(exp[k][di]["lags"]) else None for k in keys]
            if any(e is None or e.get("gamma") is None or not e.get("pairs") for e in ent):
                continue
            M = np.zeros((n, n))
            for (i, j), e in zip(keys, ent):
                M[i, j] = M[j, i] = e["gamma"]
            hs = [e["h"] for e in ent if e.get("h")]
            H.append(float(np.mean(hs)) * u)
            G.append(M)
            P.append(min(e["pairs"] for e in ent))
    if len(G) < 2:
        raise CoregError("Fewer than two lags with every direct and cross variogram")
    return np.array(H), np.array(G), np.array(P, float)


def fit_lmc(variables: list[str], types: list[str], ranges: list, exp: dict[tuple[int, int], list[dict]],
            azimuth: float = 0.0, dip: float = 0.0, rake: float = 0.0, nugget: bool = True, weights: str = "pairs",
            max_iter: int = 2000, tol: float = 1e-10) -> tuple[LMC, dict]:
    """Goulard–Voltz fit of the sill matrices, the structures (types, ranges, rotation) being fixed."""
    n = len(variables)
    lmc = LMC(variables, np.zeros((n, n)), list(types), [tuple(float(x) for x in r) for r in ranges],
              [np.zeros((n, n)) for _ in types], azimuth, dip, rake)
    errs = lmc.validate()  # the zero sill matrices are valid; this checks the variables, structures and ranges
    if errs:
        raise CoregError("; ".join(errs))
    H, G, P = _lag_table(exp, n)
    dist = np.linalg.norm(H, axis=1)
    if weights == "pairs":
        w = P
    elif weights == "pairs_h2":
        w = P / np.maximum(dist, 1e-9) ** 2
    elif weights == "equal":
        w = np.ones(len(P))
    else:
        raise CoregError("weights must be pairs, pairs_h2 or equal")
    w = w / w.sum()
    basis = [lmc.unit_gamma(s, H) for s in range(len(types))]  # (K,) each
    if nugget:
        basis = [np.ones(len(H))] + basis
    mats = [np.zeros((n, n)) for _ in basis]
    # start: share each experimental sill equally between the components
    tot = (w[:, None, None] * G).sum(axis=0) / max(w.sum(), 1e-12)
    mats = [psd_project(tot / len(basis)) for _ in basis]
    prev = None
    it = 0
    for it in range(1, max_iter + 1):
        for s, g in enumerate(basis):
            model_wo = sum(m[None] * b[:, None, None] for t, (m, b) in enumerate(zip(mats, basis)) if t != s)
            Rk = G - model_wo
            den = float((w * g * g).sum())
            if den <= 1e-15:
                mats[s] = np.zeros((n, n))
                continue
            mats[s] = psd_project((w[:, None, None] * g[:, None, None] * Rk).sum(axis=0) / den)
        flat = np.concatenate([m.ravel() for m in mats])
        if prev is not None and np.abs(flat - prev).max() <= tol * max(1.0, np.abs(flat).max()):
            break
        prev = flat
    if nugget:
        lmc.nugget, lmc.sills = mats[0], mats[1:]
    else:
        lmc.sills = mats
    fitted = sum(m[None] * b[:, None, None] for m, b in zip(mats, basis))
    res = G - fitted
    rmse = {f"{variables[i]}·{variables[j]}": float(np.sqrt((w * res[:, i, j] ** 2).sum()))
            for i in range(n) for j in range(i, n)}
    warnings = []
    if it >= max_iter:
        warnings.append(f"The fit did not converge in {max_iter} sweeps")
    for name, B in [("nugget", lmc.nugget)] + [(f"structure {i + 1}", B) for i, B in enumerate(lmc.sills)]:
        ev = np.linalg.eigvalsh(B)
        if ev.max() > 0 and ev.min() <= 1e-12 * ev.max() and n > 1:
            warnings.append(f"The {name} matrix is on the edge of validity (an eigenvalue is 0): the cross sill was "
                            "limited by the direct sills")
    stats = {"iterations": it, "lags_used": int(len(H)), "weighted_rmse": rmse, "weights": weights,
             "warnings": warnings}
    return lmc, stats


def lmc_curves(lmc: LMC, exp: dict[tuple[int, int], list[dict]], n_pts: int = 80) -> dict:
    out = {}
    for (i, j), dirs in exp.items():
        cur = []
        for d in dirs:
            hs = [lg["h"] or lg["lag"] for lg in d["lags"]]
            hmax = max(hs) * 1.05 if hs else 1.0
            t = np.linspace(0, hmax, n_pts)
            g = lmc.gamma(i, j, t[:, None] * direction_vector(d["azimuth"], d["dip"])[None, :])
            cur.append({"h": t.tolist(), "gamma": g.tolist()})
        out[f"{i},{j}"] = cur
    return out


# ------------------------------------------------------------------------------------------- co-kriging


@dataclass
class CoKrigeResult:
    estimate: np.ndarray
    variance: np.ndarray
    ok_variance: np.ndarray        # ordinary-kriging variance of the primary with the same samples (for comparison)
    weight_secondary: np.ndarray   # sum of |secondary weights| (influence of the secondary)
    n_primary: np.ndarray
    n_secondary: np.ndarray
    n_holes: np.ndarray
    mean_dist: np.ndarray
    block_variance: float
    failed: int
    too_few_octants: int


def cokrige(xyz1, z1, hole1, xyz2, z2, hole2, targets, lmc: LMC, search: K.Search, search2: K.Search | None = None,
            method: str = "ock", means: tuple[float, float] | None = None, block_size=None, nd=(1, 1, 1),
            exclude_self: bool = False, progress=None) -> CoKrigeResult:
    """Ordinary co-kriging of variable 0 of ``lmc`` (primary) with variable 1 (secondary)."""
    if lmc.n != 2:
        raise CoregError("Co-kriging uses a two-variable coregionalisation")
    errs = lmc.validate()
    if errs:
        raise CoregError("; ".join(errs))
    if method not in ("ock", "sock"):
        raise CoregError("method must be ock or sock")
    if method == "sock" and means is None:
        raise CoregError("standardised co-kriging needs the means of both variables")
    xyz1, z1, xyz2, z2, targets = (np.asarray(a, float) for a in (xyz1, z1, xyz2, z2, targets))
    hole1 = np.arange(len(z1)) if hole1 is None else np.asarray(hole1)
    hole2 = np.arange(len(z2)) + 10**9 if hole2 is None else np.asarray(hole2)
    search2 = search2 or search
    disc = K.discretisation(block_size, nd) if block_size is not None and int(np.prod(nd)) > 1 else np.zeros((1, 3))
    m11 = lmc.direct(0)
    bvar = K.block_variance(m11, disc)
    nb1 = K.Neighbourhood(xyz1, hole1, targets, search, exclude_self)
    nb2 = K.Neighbourhood(xyz2, hole2, targets, search2, exclude_self)  # its own count may be below min_samples
    zs2 = z2 - means[1] + means[0] if method == "sock" else z2
    nt = len(targets)
    est, var, okv, wsec, md = (np.full(nt, np.nan) for _ in range(5))
    n1 = np.zeros(nt, np.int32)
    n2 = np.zeros(nt, np.int32)
    nh = np.zeros(nt, np.int32)
    failed = few_oct = 0
    step = max(1, nt // 100)
    for t in range(nt):
        if progress and t % step == 0:
            progress(t / nt)
        c1, _d1, st1 = nb1.select(t)
        if st1 == "octants":
            few_oct += 1
        if st1 != "ok":
            continue
        c2, _d2, _st2 = nb2.select(t)
        P1, P2 = xyz1[c1], xyz2[c2]
        a, b = len(c1), len(c2)
        T = targets[t] + disc
        C11 = lmc.cov(0, 0, P1[:, None, :] - P1[None, :, :])
        C22 = lmc.cov(1, 1, P2[:, None, :] - P2[None, :, :])
        C12 = lmc.cov(0, 1, P1[:, None, :] - P2[None, :, :])
        r1 = lmc.cov(0, 0, T[None, :, :] - P1[:, None, :]).mean(axis=1)
        r2 = lmc.cov(1, 0, T[None, :, :] - P2[:, None, :]).mean(axis=1)
        m = a + b
        try:
            if method == "ock":
                A = np.zeros((m + 2, m + 2))
                A[:a, :a], A[a:m, a:m], A[:a, a:m], A[a:m, :a] = C11, C22, C12, C12.T
                A[:a, m] = A[m, :a] = 1.0
                A[a:m, m + 1] = A[m + 1, a:m] = 1.0
                if b == 0:
                    A[m + 1, m + 1] = 1.0  # no secondary: its constraint is void
                rhs = np.concatenate([r1, r2, [1.0, 0.0]])
                sol = np.linalg.solve(A, rhs)
                lam, mu1 = sol[:m], sol[m]
                v = bvar - float(lam @ rhs[:m]) - mu1
            else:
                A = np.zeros((m + 1, m + 1))
                A[:a, :a], A[a:m, a:m], A[:a, a:m], A[a:m, :a] = C11, C22, C12, C12.T
                A[:m, m] = A[m, :m] = 1.0
                rhs = np.concatenate([r1, r2, [1.0]])
                sol = np.linalg.solve(A, rhs)
                lam, mu1 = sol[:m], sol[m]
                v = bvar - float(lam @ rhs[:m]) - mu1
            # ordinary kriging of the primary with the same samples (reference variance)
            Ao = np.zeros((a + 1, a + 1))
            Ao[:a, :a] = C11
            Ao[:a, a] = Ao[a, :a] = 1.0
            so = np.linalg.solve(Ao, np.append(r1, 1.0))
            vo = bvar - float(so[:a] @ r1) - so[a]
        except np.linalg.LinAlgError:
            failed += 1
            continue
        est[t] = float(lam[:a] @ z1[c1] + lam[a:] @ zs2[c2])
        var[t] = max(v, 0.0)
        okv[t] = max(vo, 0.0)
        wsec[t] = float(np.abs(lam[a:]).sum())
        n1[t], n2[t] = a, b
        nh[t] = len(np.unique(hole1[c1]))
        md[t] = float(np.linalg.norm(P1 - targets[t], axis=1).mean())
    if progress:
        progress(1.0)
    return CoKrigeResult(est, var, okv, wsec, n1, n2, nh, md, bvar, failed, few_oct)


__all__ = ["CoregError", "psd_project", "is_psd", "LMC", "fit_lmc", "lmc_curves", "CoKrigeResult", "cokrige"]
