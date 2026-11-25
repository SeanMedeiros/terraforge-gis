"""Monte Carlo uncertainty of an implicit geological model.

The model's own constraints are perturbed n times and the model is recomputed each time (Wellmann & Regenauer-Lieb
2012; de la Varga et al. 2019). Perturbations (independent, Gaussian, zero mean):

* interface points: z += N(0, σ_z), x and y += N(0, σ_xy), with σ chosen per source class (drillholes, sections, each
  map/point dataset) because their precision differs;
* orientations: the unit normal is tilted by an isotropic Gaussian in its tangent plane, each tangent component
  N(0, σ) (radians). The angle between the true and perturbed pole then follows a Rayleigh distribution with mode σ;
  dip and dip direction (scaled by sin dip) each have standard deviation ≈ σ.

Per cell: the probability of every unit (frequency over the realisations) and the Shannon information entropy
H = −Σ p log2 p (bits; 0 = all realisations agree). Topography, extent, stratigraphic pile and fault relations are not
perturbed. The realisations are equally likely draws of the input model, not a posterior: no data are conditioned
beyond the stated uncertainties.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import model3d as m3


def source_class(label: str) -> str:
    """Group constraint sources: all drillholes, all sections, and each other source by its name."""
    if label.startswith("drillhole "):
        return "drillholes"
    if label.startswith("section "):
        return "sections"
    return label.split(": contact")[0]


@dataclass
class UncertaintySpec:
    n_realizations: int
    seed: int
    point_sigma: dict[str, tuple[float, float]]  # source class (or "*") -> (σ_z, σ_xy) in metres
    orientation_sigma: dict[str, float]  # source class (or "*") -> σ in degrees


@dataclass
class UncertaintyResult:
    probability: np.ndarray  # (K, nx, ny, nz) float32, K = number of units (ids 1..K); air cells 0
    entropy: np.ndarray  # (nx, ny, nz) float32 bits, NaN in air
    most_probable: np.ndarray  # (nx, ny, nz) int16, 0 = air
    reference: np.ndarray  # lith of the unperturbed model
    unit_ids: dict[int, str]
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    stats: dict
    warnings: list[str] = field(default_factory=list)


def _sig(table: dict, label: str, default):
    c = source_class(label)
    return table.get(c, table.get("*", default))


def perturb(mi: m3.ModelInput, spec: UncertaintySpec, rng: np.random.Generator, p_src: list[str], o_src: list[str]) -> m3.ModelInput:
    p = mi.points
    n = len(p["x"])
    sz = np.array([_sig(spec.point_sigma, s, (0.0, 0.0))[0] for s in p_src], float)
    sxy = np.array([_sig(spec.point_sigma, s, (0.0, 0.0))[1] for s in p_src], float)
    pts = {"x": np.asarray(p["x"], float) + rng.normal(0, 1, n) * sxy, "y": np.asarray(p["y"], float) + rng.normal(0, 1, n) * sxy,
           "z": np.asarray(p["z"], float) + rng.normal(0, 1, n) * sz, "surface": list(p["surface"])}
    o = mi.orientations
    G = np.column_stack([o["gx"], o["gy"], o["gz"]]).astype(float)
    G /= np.linalg.norm(G, axis=1)[:, None]
    sig = np.radians([_sig(spec.orientation_sigma, s, 0.0) for s in o_src])
    a = np.where(np.abs(G[:, 2:3]) < 0.9, np.array([[0.0, 0, 1]]), np.array([[1.0, 0, 0]]))
    e1 = np.cross(G, a)
    e1 /= np.linalg.norm(e1, axis=1)[:, None]
    e2 = np.cross(G, e1)
    g1, g2 = rng.normal(0, 1, len(G)), rng.normal(0, 1, len(G))
    Gp = G + (sig * g1)[:, None] * e1 + (sig * g2)[:, None] * e2
    Gp /= np.linalg.norm(Gp, axis=1)[:, None]
    ori = {"x": np.asarray(o["x"], float), "y": np.asarray(o["y"], float), "z": np.asarray(o["z"], float),
           "gx": Gp[:, 0], "gy": Gp[:, 1], "gz": Gp[:, 2], "surface": list(o["surface"])}
    return m3.ModelInput(extent=mi.extent, resolution=mi.resolution, series=mi.series, basement=mi.basement, points=pts,
                         orientations=ori, topography=mi.topography, nugget_points=mi.nugget_points)


def entropy_bits(prob: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(prob > 0, prob * np.log2(np.where(prob > 0, prob, 1)), 0.0)
    return -t.sum(axis=0)


def run(mi: m3.ModelInput, spec: UncertaintySpec, p_src: list[str], o_src: list[str], progress=lambda f, m: None) -> UncertaintyResult:
    if not 2 <= spec.n_realizations <= 500:
        raise m3.ModelError("Number of realisations must be between 2 and 500")
    m3.check_input(mi)
    progress(0.02, "Reference model")
    ref = m3.solve(mi, check=False)
    K = len(ref.unit_ids)
    nx, ny, nz = ref.lith.shape
    counts = np.zeros((K, nx, ny, nz), np.uint16)
    rng = np.random.default_rng(spec.seed)
    cell = float((ref.x[1] - ref.x[0]) * (ref.y[1] - ref.y[0]) * (ref.z[1] - ref.z[0]))
    volumes: dict[str, list[float]] = {ref.unit_ids[i]: [] for i in range(1, K + 1)}
    failed = 0
    done = 0
    for r in range(spec.n_realizations):
        pm = perturb(mi, spec, rng, p_src, o_src)
        try:
            s = m3.solve(pm, check=False)
        except Exception:  # noqa: BLE001 — an engine failure on one draw is counted, not fatal
            failed += 1
            continue
        if s.lith.shape != ref.lith.shape or s.unit_ids != ref.unit_ids:
            failed += 1
            continue
        for k in range(1, K + 1):
            sel = s.lith == k
            counts[k - 1] += sel
            volumes[ref.unit_ids[k]].append(float(sel.sum()) * cell)
        done += 1
        progress(0.05 + 0.9 * (r + 1) / spec.n_realizations, f"Realisation {r + 1}/{spec.n_realizations}")
    if done < max(2, 0.8 * spec.n_realizations):
        raise m3.ModelError(f"{failed} of {spec.n_realizations} realisations failed to compute; reduce the uncertainties")
    prob = (counts / done).astype(np.float32)
    solid = ref.lith > 0
    H = entropy_bits(prob).astype(np.float32)
    H[~solid] = np.nan
    mp = (np.argmax(counts, axis=0) + 1).astype(np.int16)
    mp[~solid] = 0
    pmax = prob.max(axis=0)
    hs = H[solid]
    stats = {
        "realizations": done, "failed": failed, "seed": spec.seed, "units": K,
        "max_entropy_bits": math.log2(K) if K > 1 else 0.0,
        "mean_entropy_bits": float(hs.mean()) if hs.size else 0.0,
        "fraction_uncertain": float((hs > 1e-9).mean()) if hs.size else 0.0,  # at least one realisation disagrees
        "fraction_below_90pct": float((pmax[solid] < 0.9).mean()) if hs.size else 0.0,
        "reference_agreement": float((mp[solid] == ref.lith[solid]).mean()) if hs.size else 1.0,
        "volumes_m3": {u: {"reference": float((ref.lith == k).sum()) * cell, "mean": float(np.mean(v)), "sd": float(np.std(v, ddof=1)) if len(v) > 1 else 0.0,
                           "p05": float(np.percentile(v, 5)), "p95": float(np.percentile(v, 95))}
                       for k, (u, v) in enumerate(volumes.items(), start=1)},
        "cell_volume_m3": cell,
        # Monte Carlo error of a cell probability p estimated from n draws: sqrt(p(1-p)/n) ≤ 0.5/sqrt(n)
        "probability_standard_error_max": 0.5 / math.sqrt(done),
    }
    warnings = []
    if failed:
        warnings.append(f"{failed} realisation(s) failed to compute and were skipped.")
    if done < 30:
        warnings.append(f"Only {done} realisations: cell probabilities have a Monte Carlo error up to ±{0.5 / math.sqrt(done):.2f}.")
    return UncertaintyResult(prob, H, mp, ref.lith, ref.unit_ids, ref.x, ref.y, ref.z, stats, warnings)
