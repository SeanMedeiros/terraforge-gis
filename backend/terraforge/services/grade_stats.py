"""Exploratory grade statistics of a drillhole interval table, by domain (read-only analysis)."""

from __future__ import annotations

import statistics
from collections import defaultdict

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..geology import compositing as C
from ..geology import grade_stats as G
from ..models import BoreholeCollar, BoreholeInterval, Dataset
from .provenance import software_version

MAX_DOMAINS = 30


class StatsError(ValueError):
    pass


def _majority_domain(f: float, t: float, doms: list[tuple[float, float, str]]) -> tuple[str | None, bool]:
    """Domain with the largest overlap; second value: the interval straddles a domain boundary."""
    acc: dict[str, float] = defaultdict(float)
    for a, b, v in doms:
        ov = min(t, b) - max(f, a)
        if ov > 1e-9:
            acc[v] += ov
    if not acc:
        return None, False
    best = max(acc.items(), key=lambda kv: kv[1])
    return best[0], len(acc) > 1


def load_values(db: Session, ds: Dataset, *, table: str, field: str, domain_table: str | None = None,
                domain_field: str | None = None, bdl: str = "half", negative_is_bdl: bool = True,
                weighting: str = "length") -> tuple[list[tuple], dict, dict]:
    """Numeric values of one interval field: ([(hole_id, from, to, value, domain, collar_id)], counts, tables)."""
    meta = ds.metadata_ or {}
    tables = meta.get("tables", {})
    if table not in tables:
        raise StatsError(f"Unknown table {table!r}")
    if field not in {f["name"] for f in tables[table].get("fields", [])}:
        raise StatsError(f"Field {field!r} not in {table}")
    if (domain_table is None) != (domain_field is None):
        raise StatsError("domain_table and domain_field go together")
    if domain_table is not None:
        if domain_table not in tables:
            raise StatsError(f"Unknown domain table {domain_table!r}")
        if domain_field not in {f["name"] for f in tables[domain_table].get("fields", [])}:
            raise StatsError(f"Field {domain_field!r} not in {domain_table}")
    if weighting not in ("length", "count"):
        raise StatsError("weighting must be 'length' or 'count'")
    opt = C.Options(fields=[field], bdl=bdl, negative_is_bdl=negative_is_bdl)

    collars = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id)).all()
    by_id = {c.id: c.hole_id for c in collars}
    rows = db.execute(select(BoreholeInterval.collar_id, BoreholeInterval.depth_from, BoreholeInterval.depth_to,
                             BoreholeInterval.properties)
                      .where(BoreholeInterval.collar_id.in_(list(by_id)), BoreholeInterval.table_name == table)
                      .order_by(BoreholeInterval.collar_id, BoreholeInterval.depth_from)).all()
    doms: dict[int, list] = defaultdict(list)
    if domain_table is not None and domain_table != table:
        for cid, f, t, p in db.execute(select(BoreholeInterval.collar_id, BoreholeInterval.depth_from, BoreholeInterval.depth_to,
                                              BoreholeInterval.properties)
                                       .where(BoreholeInterval.collar_id.in_(list(by_id)), BoreholeInterval.table_name == domain_table)):
            v = (p or {}).get(domain_field)
            if v is not None and str(v) != "":
                doms[cid].append((f, t, str(v)))

    counts = {"intervals": len(rows), "missing": 0, "below_detection": 0, "above_limit": 0, "invalid": 0,
              "no_domain": 0, "straddling_domain_boundary": 0}
    recs = []  # (hole, from, to, grade, domain)
    for cid, f, t, p in rows:
        if t <= f:
            continue
        pv = C.parse_value((p or {}).get(field), opt, None)
        counts["below_detection"] += pv.raw_flag == "bdl"
        counts["above_limit"] += pv.raw_flag == "above"
        counts["invalid"] += pv.raw_flag == "invalid"
        if pv.value is None:
            counts["missing"] += pv.raw_flag in ("missing", "bdl")
            continue
        dom = None
        if domain_table is not None:
            if domain_table == table:
                v = (p or {}).get(domain_field)
                dom = None if v is None or str(v) == "" else str(v)
            else:
                dom, straddle = _majority_domain(f, t, doms.get(cid, []))
                counts["straddling_domain_boundary"] += straddle
            if dom is None:  # still part of "All"; excluded from the per-domain groups
                counts["no_domain"] += 1
        recs.append((by_id[cid], f, t, pv.value, dom, cid))
    if not recs:
        raise StatsError("No numeric values in this field")
    return recs, counts, tables


def grade_statistics(db: Session, ds: Dataset, *, table: str, field: str, domain_table: str | None = None,
                     domain_field: str | None = None, weighting: str = "length", bdl: str = "half",
                     negative_is_bdl: bool = True, lag: float | None = None, n_lags: int = 20, bins: int = 30,
                     log_histogram: bool = True, decluster: bool = False, decluster_cell: float | None = None,
                     decluster_criterion: str = "min", decluster_ay: float = 1.0, decluster_az: float = 1.0) -> dict:
    recs, counts, tables = load_values(db, ds, table=table, field=field, domain_table=domain_table, domain_field=domain_field,
                                       bdl=bdl, negative_is_bdl=negative_is_bdl, weighting=weighting)
    lengths_all = [r[2] - r[1] for r in recs]
    lag_used = float(lag) if lag else float(statistics.median(lengths_all))

    loc = None
    if decluster:
        from ..geology.declustering import decluster as declus
        from .variography import locate
        xyz_all, _ln, failed = locate(db, recs)
        loc = {id(rec): xyz_all[i] for i, rec in enumerate(recs)}
        counts["holes_not_desurveyed"] = failed

    groups: dict[str, list] = {"All": recs}
    if domain_table is not None:
        dv = defaultdict(list)
        for r in recs:
            if r[4] is not None:
                dv[r[4]].append(r)
        ordered = sorted(dv.items(), key=lambda kv: -len(kv[1]))
        if len(ordered) > MAX_DOMAINS:
            raise StatsError(f"{len(ordered)} domain values; at most {MAX_DOMAINS} can be analysed together")
        groups.update({k: v for k, v in ordered})

    out_groups = {}
    for name, rs in groups.items():
        dec = None
        if loc is not None:
            located = [r for r in rs if np.isfinite(loc[id(r)][0])]
            if len(located) < 2:
                raise StatsError(f"Declustering needs located samples; {name}: {len(located)}")
            excluded = len(rs) - len(located)
            rs = located
        g = np.array([r[3] for r in rs], float)
        ln = np.array([r[2] - r[1] for r in rs], float)
        w = ln if weighting == "length" else np.ones_like(ln)
        if loc is not None:
            try:
                d = declus(np.array([loc[id(r)] for r in rs]), g, lengths=w, cell_size=decluster_cell,
                           criterion=decluster_criterion, ay=decluster_ay, az=decluster_az)
            except ValueError as exc:
                raise StatsError(f"{name}: {exc}") from exc
            w = w * d.weights
            dec = {"cell_size": d.cell_size, "criterion": d.criterion, "chosen": "searched" if decluster_cell is None else "given",
                   "mean": d.mean, "naive_mean": d.naive_mean, "change": d.mean / d.naive_mean - 1 if d.naive_mean else None,
                   "curve": d.curve, "weight_min": float(d.weights.min()), "weight_max": float(d.weights.max()),
                   "excluded_not_located": excluded, "anisotropy": [decluster_ay, decluster_az]}
        series = []
        by_hole: dict[tuple, list] = defaultdict(list)
        for r in rs:
            by_hole[(r[0], r[4])].append(r)
        for (h, _d), lst in by_hole.items():
            lst.sort(key=lambda r: r[1])
            series.append(G.Series(h, np.array([(r[1] + r[2]) / 2 for r in lst]), np.array([r[3] for r in lst])))
        vg = G.downhole_variogram(series, lag_used, n_lags)
        desc = G.describe(g, w)
        vg["sill_variance"] = desc["variance"]
        if vg["nugget_estimate"] is not None and desc["variance"] > 0:
            vg["nugget_fraction"] = vg["nugget_estimate"] / desc["variance"]
        out_groups[name] = {
            "describe": desc,
            "histogram": G.histogram(g, w, bins=bins, log=log_histogram),
            "probability": G.probability_plot(g, w),
            "deciles": G.decile_analysis(g, ln),
            "top_cut": G.propose_top_cut(g, ln),
            "caps": G.cap_table(g, ln) if len(g) >= 20 else [],
            "variogram": vg,
            "holes": len({r[0] for r in rs}),
            "declustering": dec,
        }
    unit = next((f.get("unit") for f in tables[table].get("fields", []) if f["name"] == field), None)
    return {
        "dataset_id": str(ds.id), "table": table, "field": field, "unit": unit,
        "derived_table": bool(tables[table].get("derived")),
        "parameters": {"domain_table": domain_table, "domain_field": domain_field, "weighting": weighting, "bdl": bdl,
                       "negative_is_bdl": negative_is_bdl, "lag": lag_used, "lag_default": lag is None, "n_lags": n_lags,
                       "bins": bins, "log_histogram": log_histogram, "decluster": decluster, "decluster_cell": decluster_cell,
                       "decluster_criterion": decluster_criterion, "decluster_ay": decluster_ay, "decluster_az": decluster_az},
        "counts": counts, "groups": out_groups, "software_version": software_version(),
        "method": "length-weighted moments and quantiles; Parrish (1997) decile analysis; downhole experimental variogram"
                  + ("; cell declustering (Deutsch 1989): moments, quantiles, histogram and probability plot weighted by "
                     "length × declustering weight; deciles, top-cut and variogram are not declustered" if decluster else ""),
    }
