"""Variography on drillhole intervals: 3-D interval centres, directional variograms, maps, model versions."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..geology import variography as V
from ..geology.drillholes import DesurveyError, desurvey
from ..models import BoreholeCollar, BoreholeSurvey, Dataset
from .grade_stats import StatsError, load_values

MAX_POINTS = 50_000


@dataclass
class PointData:
    xyz: np.ndarray
    value: np.ndarray
    hole: np.ndarray  # integer hole index (for pair restrictions)
    holes: list[str]
    counts: dict
    summary: dict
    length: np.ndarray | None = None  # interval length (m) of each sample
    keys: list[tuple] | None = None  # (hole, from, to) of each sample — to match two variables of the same table


def locate(db: Session, recs: list[tuple]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Desurveyed centre (x, y, z; NaN when the hole cannot be desurveyed) and effective length (clipped at total
    depth) of each record (hole, from, to, value, domain, collar_id), and the holes that failed to desurvey."""
    cids = sorted({r[5] for r in recs})
    collars = {c.id: c for c in db.scalars(select(BoreholeCollar).where(BoreholeCollar.id.in_(cids)))}
    dvs, failed = {}, []
    for cid, c in collars.items():
        sv = [(s_.depth, s_.azimuth, s_.dip) for s_ in db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id == cid).order_by(BoreholeSurvey.depth))]
        try:
            dvs[cid] = desurvey((c.x, c.y, c.z), sv, c.total_depth,
                                default_orientation=(c.azimuth, c.dip) if c.azimuth is not None and c.dip is not None else None)
        except DesurveyError:
            failed.append(c.hole_id)
    xyz = np.full((len(recs), 3), np.nan)
    ln = np.zeros(len(recs))
    for i, (_h, f, t, _v, _d, cid) in enumerate(recs):
        dv = dvs.get(cid)
        if dv is None:
            continue
        td = collars[cid].total_depth
        t_eff = min(t, td) if td is not None else t
        if t_eff <= f:
            continue
        xyz[i] = dv.at((f + t_eff) / 2)[0]
        ln[i] = t_eff - f
    return xyz, ln, failed


def load_points(db: Session, ds: Dataset, *, table: str, field: str, domain_table: str | None, domain_field: str | None,
                domain_value: str | None, bdl: str = "half", negative_is_bdl: bool = True, top_cut: float | None = None) -> PointData:
    """Interval centres (desurveyed, x/y/z in the dataset CRS) and values, for one domain value or all."""
    if (domain_value is not None) and domain_table is None:
        raise StatsError("A domain value needs a domain table and field")
    recs, counts, tables = load_values(db, ds, table=table, field=field, domain_table=domain_table,
                                       domain_field=domain_field, bdl=bdl, negative_is_bdl=negative_is_bdl)
    if domain_value is not None:
        recs = [r for r in recs if r[4] == domain_value]
    if not recs:
        raise StatsError("No values for this selection")
    if len(recs) > MAX_POINTS:
        raise StatsError(f"{len(recs)} intervals; at most {MAX_POINTS} — composite first or select a domain")
    xyz_all, ln_all, failed = locate(db, recs)
    names = sorted({r[0] for r in recs})
    index = {h: i for i, h in enumerate(names)}
    pts, vals, hid, lens, keys = [], [], [], [], []
    capped = 0
    for k, (h, _f, _t, v, _d, _cid) in enumerate(recs):
        if not np.isfinite(xyz_all[k, 0]):
            continue
        pts.append(xyz_all[k])
        if top_cut is not None and v > top_cut:
            v, capped = top_cut, capped + 1
        vals.append(v)
        hid.append(index[h])
        lens.append(ln_all[k])
        keys.append((h, round(float(_f), 6), round(float(_t), 6)))
    if len(pts) < 3:
        raise StatsError("Fewer than 3 located values")
    z = np.array(vals, float)
    xyz = np.array(pts, float)
    counts = {**counts, "located": len(pts), "holes_not_desurveyed": failed, "capped": capped}
    summary = {"n": len(z), "mean": float(z.mean()), "variance": float(z.var()), "holes": len(set(hid)),
               "extent": {"min": xyz.min(axis=0).tolist(), "max": xyz.max(axis=0).tolist()},
               "unit": next((f_.get("unit") for f_ in tables[table].get("fields", []) if f_["name"] == field), None)}
    return PointData(xyz, z, np.array(hid), names, counts, summary, np.array(lens, float), keys)


@dataclass
class PairData:
    primary: PointData
    secondary: PointData
    iso1: np.ndarray  # indices (into primary / secondary) of the samples that have both values
    iso2: np.ndarray
    correlation: float | None


def load_pair(db: Session, ds: Dataset, *, table: str, field: str, secondary_field: str, domain_table: str | None,
              domain_field: str | None, domain_value: str | None, bdl: str = "half", negative_is_bdl: bool = True,
              top_cut: float | None = None, secondary_top_cut: float | None = None) -> PairData:
    """Two variables of one interval table: each with all its own values (heterotopic), and the intervals that have
    both (isotopic) for cross variograms. The hole indices of the two are made consistent."""
    if secondary_field == field:
        raise StatsError("The secondary variable must differ from the primary")
    kw = dict(table=table, domain_table=domain_table, domain_field=domain_field, domain_value=domain_value, bdl=bdl,
              negative_is_bdl=negative_is_bdl)
    p1 = load_points(db, ds, field=field, top_cut=top_cut, **kw)
    p2 = load_points(db, ds, field=secondary_field, top_cut=secondary_top_cut, **kw)
    names = sorted(set(p1.holes) | set(p2.holes))
    idx = {h: i for i, h in enumerate(names)}
    for p in (p1, p2):
        p.hole = np.array([idx[p.holes[i]] for i in p.hole])
        p.holes = names
    where2 = {k: i for i, k in enumerate(p2.keys)}
    iso1 = np.array([i for i, k in enumerate(p1.keys) if k in where2], dtype=int)
    iso2 = np.array([where2[p1.keys[i]] for i in iso1], dtype=int)
    corr = None
    if len(iso1) >= 3:
        a, b = p1.value[iso1], p2.value[iso2]
        if a.std() > 0 and b.std() > 0:
            corr = float(np.corrcoef(a, b)[0, 1])
    return PairData(p1, p2, iso1, iso2, corr)


def to_indicator(pd: PointData, threshold: float) -> PointData:
    """Replace the values by their indicator 1[value ≤ threshold] (in place); the summary describes the indicator."""
    raw = pd.value
    below = raw <= threshold
    if below.all() or not below.any():
        raise StatsError(f"Every value is {'at or below' if below.all() else 'above'} the threshold {threshold:g}: "
                         "the indicator is constant")
    pd.value = below.astype(float)
    p = float(pd.value.mean())
    pd.summary = {**pd.summary, "mean": p, "variance": p * (1 - p),
                  "indicator": {"threshold": threshold, "proportion_below": p, "raw_mean": float(raw.mean()),
                                "raw_variance": float(raw.var())}}
    return pd


PLANES = {
    # name: (u axis, v axis) in terms of the model axes or fixed axes
    "horizontal": "east/north",
    "vertical_ns": "north/up",
    "vertical_ew": "east/up",
    "major_semi": "model major/semi",
    "major_minor": "model major/minor",
    "semi_minor": "model semi/minor",
}


def plane_axes(plane: str, azimuth: float, dip: float, rake: float) -> tuple[np.ndarray, np.ndarray]:
    if plane == "horizontal":
        return np.array([1.0, 0, 0]), np.array([0, 1.0, 0])
    if plane == "vertical_ns":
        return np.array([0, 1.0, 0]), np.array([0, 0, 1.0])
    if plane == "vertical_ew":
        return np.array([1.0, 0, 0]), np.array([0, 0, 1.0])
    R = V.axes(azimuth, dip, rake)
    pick = {"major_semi": (1, 0), "major_minor": (0, 2), "semi_minor": (1, 2)}
    if plane not in pick:
        raise StatsError(f"Unknown plane {plane!r}")
    a, b = pick[plane]
    return R[a], R[b]


def default_lag(pd: PointData) -> float:
    """Median nearest-neighbour distance between different holes would be large; use the median spacing along holes."""
    d = []
    for h in np.unique(pd.hole):
        p = pd.xyz[pd.hole == h]
        if len(p) > 1:
            d.extend(np.linalg.norm(np.diff(p, axis=0), axis=1).tolist())
    return float(np.median(d)) if d else float(max(1.0, np.ptp(pd.xyz, axis=0).max() / 20))


def round_nice(x: float) -> float:
    if x <= 0 or not math.isfinite(x):
        return 1.0
    e = 10 ** math.floor(math.log10(x))
    return min((1, 2, 2.5, 5, 10), key=lambda m: abs(m * e - x)) * e
