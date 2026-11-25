"""Downhole compositing of sample intervals (assays) — pure functions, no database.

Method
------
Composites are intervals along the hole; for every numeric field the composite value is the weighted mean of the
sampled parts of the samples that overlap it::

    g_c = Σ g_i w_i / Σ w_i        w_i = l_i            (length weighting)
                                   w_i = l_i ρ_i        (length × density weighting, i.e. mass weighting)

where l_i is the length of sample i *inside* the composite (samples are split at composite boundaries).
Composite boundaries:

* ``method="length"``: fixed length L from the top of each run (a run is a maximal stretch of one domain or, without
  domains, the sampled extent of the hole or the hole from the collar). The last, shorter piece (the residual) is

  - ``keep``: kept as a short composite;
  - ``merge_short``: added to the previous composite when shorter than ``min_residual_fraction``·L, else kept;
  - ``discard_short``: dropped when shorter than ``min_residual_fraction``·L, else kept;
  - ``best_fit``: the run is divided into n = max(1, round(R/L)) equal composites of length R/n (no residual).

* ``method="domain"``: one composite per run (e.g. per lithological unit intersection).

Runs are clipped to the sampled extent of the hole (top of the first to the base of the last sample), so no empty
composites are produced above or below the samples; unsampled gaps *between* samples remain inside the runs.

Composites never cross domain boundaries.

Missing data and detection limits
---------------------------------
* Unsampled lengths are *missing* by default (they do not dilute the grade). ``unsampled="zero"`` treats them as zero
  grade instead — appropriate only where unsampled core is known to be barren; this is an explicit choice.
* A composite value is reported only when the sampled (non-missing) length of the field covers at least
  ``min_coverage`` of the composite length; otherwise it is null and counted.
* Values below detection (``"<0.01"``, or negative numbers when ``negative_is_bdl``) are replaced by DL/2 (default),
  DL, zero, or treated as missing; ``">"`` values keep the stated limit and are counted (they are lower bounds).
* Top-cut (capping): sample values above the cap are set to the cap *before* compositing.

Conservation (the validation identity)
--------------------------------------
For every hole and field, Σ g_c·W_c over composites equals Σ g_i·w_i over the (processed) samples inside the runs, where
W_c = Σ w_i of the composite. It holds exactly unless something is discarded (short residuals or composites below the
coverage threshold); the per-field totals and the part not carried into composites are reported on every run.

References: Sinclair & Blackwell (2002) *Applied Mineral Inventory Estimation*, ch. 5; Rossi & Deutsch (2014)
*Mineral Resource Estimation*, §2.5 (compositing) and §4 (capping).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

EPS = 1e-9


class CompositeError(ValueError):
    pass


@dataclass
class Options:
    fields: list[str]
    method: str = "length"  # length | domain
    length: float = 2.0
    residual: str = "merge_short"  # keep | merge_short | discard_short | best_fit
    min_residual_fraction: float = 0.5
    start: str = "first_sample"  # first_sample | collar (only without domains)
    min_coverage: float = 0.5
    unsampled: str = "missing"  # missing | zero
    bdl: str = "half"  # half | dl | zero | missing
    negative_is_bdl: bool = True
    top_cut: dict[str, float] = field(default_factory=dict)
    weighting: str = "length"  # length | length_density
    density_field: str | None = None
    default_density: float | None = None
    domain_values: list[str] | None = None  # restrict to these domain values


@dataclass
class Parsed:
    value: float | None  # processed value (BDL substituted, capped); None = missing
    raw_flag: str  # "", "bdl", "above", "invalid", "missing"
    capped: bool = False


def parse_value(v, opt: Options, cap: float | None) -> Parsed:
    """Interpret one stored sample value (number or string)."""
    flag = ""
    if v is None:
        return Parsed(None, "missing")
    if isinstance(v, bool):
        return Parsed(None, "invalid")
    if isinstance(v, (int, float)):
        x = float(v)
        if not math.isfinite(x):
            return Parsed(None, "missing")
        if x < 0 and opt.negative_is_bdl:
            dl, flag = -x, "bdl"
    else:
        s = str(v).strip()
        if s.count(",") == 1 and "." not in s:  # decimal comma
            s = s.replace(",", ".")
        if s == "" or s.lower() in ("nan", "na", "n/a", "-", "ns", "null", "none"):
            return Parsed(None, "missing")
        if s[0] == "<":
            try:
                dl, flag = abs(float(s[1:].strip())), "bdl"
            except ValueError:
                return Parsed(None, "invalid")
        elif s[0] == ">":
            try:
                x, flag = float(s[1:].strip()), "above"
            except ValueError:
                return Parsed(None, "invalid")
        else:
            try:
                x = float(s)
            except ValueError:
                return Parsed(None, "invalid")
            if not math.isfinite(x):
                return Parsed(None, "missing")
            if x < 0 and opt.negative_is_bdl:
                dl, flag = -x, "bdl"
    if flag == "bdl":
        if opt.bdl == "missing":
            return Parsed(None, "bdl")
        x = {"half": dl / 2.0, "dl": dl, "zero": 0.0}[opt.bdl]
    capped = False
    if cap is not None and x > cap:
        x, capped = cap, True
    return Parsed(x, flag, capped)


@dataclass
class Sample:
    depth_from: float
    depth_to: float
    values: dict[str, Parsed]
    density: float | None = None


def runs_for_hole(samples: list[Sample], domains: list[tuple[float, float, str]] | None, opt: Options,
                  total_depth: float | None) -> list[tuple[float, float, str | None]]:
    """Stretches of the hole that are composited independently: (from, to, domain)."""
    if domains is not None:
        ds = sorted((f, t, str(v)) for f, t, v in domains if v is not None and str(v) != "" and t > f)
        if opt.domain_values is not None:
            keep = {str(v) for v in opt.domain_values}
            ds = [d for d in ds if d[2] in keep]
        runs: list[list] = []
        for f, t, v in ds:
            if runs and runs[-1][2] == v and abs(runs[-1][1] - f) < 1e-6:
                runs[-1][1] = max(runs[-1][1], t)
            else:
                runs.append([f, t, v])
        if total_depth is not None:
            runs = [[f, min(t, total_depth), v] for f, t, v in runs if f < total_depth - EPS]
        if samples:  # composites only where the hole was sampled (no empty composites above/below the samples)
            lo, hi = min(s.depth_from for s in samples), max(s.depth_to for s in samples)
            runs = [[max(f, lo), min(t, hi), v] for f, t, v in runs]
        return [(float(f), float(t), v) for f, t, v in runs if t - f > EPS]
    if not samples:
        return []
    top = 0.0 if opt.start == "collar" else min(s.depth_from for s in samples)
    bot = max(s.depth_to for s in samples)
    if total_depth is not None:
        bot = min(bot, total_depth)
    return [(top, bot, None)] if bot - top > EPS else []


def split_run(a: float, b: float, opt: Options) -> tuple[list[tuple[float, float]], float]:
    """Composite boundaries inside one run; returns (intervals, discarded length)."""
    R = b - a
    if opt.method == "domain":
        return [(a, b)], 0.0
    L = opt.length
    if opt.residual == "best_fit":
        n = max(1, int(math.floor(R / L + 0.5)))
        step = R / n
        return [(a + i * step, b if i == n - 1 else a + (i + 1) * step) for i in range(n)], 0.0
    n_full = int(math.floor(R / L + 1e-9))
    out = [(a + i * L, a + (i + 1) * L) for i in range(n_full)]
    start = a + n_full * L
    r = b - start
    if r <= 1e-6:
        if out:
            out[-1] = (out[-1][0], b)
        return out, 0.0
    short = r < opt.min_residual_fraction * L - 1e-9
    if opt.residual == "keep" or not short:
        out.append((start, b))
    elif opt.residual == "merge_short":
        if out:
            out[-1] = (out[-1][0], b)
        else:
            out.append((start, b))
    elif opt.residual == "discard_short":
        return out, r
    return out, 0.0


@dataclass
class FieldStats:
    samples_used: int = 0
    bdl: int = 0
    above: int = 0
    invalid: int = 0
    capped: int = 0
    capped_metal: float = 0.0  # Σ (original - cap)·w removed by capping (inside runs)
    sample_accumulation: float = 0.0  # Σ g·w over sampled parts inside runs (processed values)
    sample_weight: float = 0.0
    composite_accumulation: float = 0.0  # Σ g_c·W_c over reported composites
    composite_weight: float = 0.0
    composites: int = 0
    low_coverage: int = 0


@dataclass
class HoleResult:
    composites: list[dict]
    discarded_length: float
    warnings: list[str]


def composite_hole(hole: str, samples: list[Sample], raw: list[dict], domains, opt: Options, total_depth: float | None,
                   stats: dict[str, FieldStats]) -> HoleResult:
    """Composite one hole. ``raw`` holds the original property dicts (for capping accounting)."""
    warnings: list[str] = []
    order = sorted(range(len(samples)), key=lambda i: samples[i].depth_from)
    samples = [samples[i] for i in order]
    raw = [raw[i] for i in order]
    for p, q in zip(samples, samples[1:]):
        if q.depth_from < p.depth_to - 1e-6:
            raise CompositeError(f"{hole}: overlapping samples {p.depth_from:g}–{p.depth_to:g} and {q.depth_from:g}–{q.depth_to:g} m")
    runs = runs_for_hole(samples, domains, opt, total_depth)
    comps: list[dict] = []
    discarded = 0.0
    use_density = opt.weighting == "length_density"
    seen_in_run: set[int] = set()
    for a, b, dom in runs:
        bounds, lost = split_run(a, b, opt)
        discarded += lost
        # sample accounting over the whole run, so discarded residuals show up in the balance
        ra, rb = a, b
        for k, s in enumerate(samples):
            ov = min(rb, s.depth_to) - max(ra, s.depth_from)
            if ov <= EPS:
                continue
            rho = s.density if use_density else 1.0
            for f in opt.fields:
                pv, st = s.values[f], stats[f]
                if k not in seen_in_run:
                    st.samples_used += 1
                    st.bdl += pv.raw_flag == "bdl"
                    st.above += pv.raw_flag == "above"
                    st.invalid += pv.raw_flag == "invalid"
                    st.capped += pv.capped
                if pv.value is not None and rho is not None:
                    st.sample_accumulation += pv.value * ov * rho
                    st.sample_weight += ov * rho
                    if pv.capped:
                        orig = parse_value(raw[k].get(f), opt, None).value
                        if orig is not None:
                            st.capped_metal += (orig - pv.value) * ov * rho
            seen_in_run.add(k)
        for c0, c1 in bounds:
            clen = c1 - c0
            rec: dict = {"hole_id": hole, "from": round(c0, 6), "to": round(c1, 6), "length": round(clen, 6)}
            if dom is not None:
                rec["domain"] = dom
            n_samp = 0
            for f in opt.fields:
                acc = wsum = covered = 0.0
                for s in samples:
                    ov = min(c1, s.depth_to) - max(c0, s.depth_from)
                    if ov <= EPS:
                        continue
                    pv = s.values[f]
                    rho = s.density if use_density else 1.0
                    if pv.value is None or rho is None:
                        continue
                    acc += pv.value * ov * rho
                    wsum += ov * rho
                    covered += ov
                if opt.unsampled == "zero" and covered < clen - EPS:
                    # unsampled length enters with zero grade; for density weighting it needs a density
                    gap = clen - covered
                    rho_gap = opt.default_density if use_density else 1.0
                    if rho_gap is not None:
                        wsum += gap * rho_gap
                        covered_eff = clen
                    else:
                        covered_eff = covered
                else:
                    covered_eff = covered
                cov = covered_eff / clen if clen > 0 else 0.0
                st = stats[f]
                if wsum > 0 and cov >= opt.min_coverage - 1e-9:
                    g = acc / wsum
                    rec[f] = g
                    st.composites += 1
                    st.composite_accumulation += g * wsum
                    st.composite_weight += wsum
                else:
                    rec[f] = None
                    st.low_coverage += 1
                rec[f"{f}_cov"] = round(cov, 4)
            n_samp = sum(1 for s in samples if min(c1, s.depth_to) - max(c0, s.depth_from) > EPS)
            rec["n_samples"] = n_samp
            comps.append(rec)
    if discarded > 0:
        warnings.append(f"{hole}: {discarded:.3g} m of short residuals discarded")
    return HoleResult(comps, discarded, warnings)


def summarize(stats: dict[str, FieldStats]) -> dict:
    out = {}
    for f, s in stats.items():
        mean_s = s.sample_accumulation / s.sample_weight if s.sample_weight > 0 else None
        mean_c = s.composite_accumulation / s.composite_weight if s.composite_weight > 0 else None
        lost = s.sample_accumulation - s.composite_accumulation
        out[f] = {
            "samples": s.samples_used, "below_detection": s.bdl, "above_limit": s.above, "invalid": s.invalid,
            "capped": s.capped, "capped_accumulation": s.capped_metal,
            "composites": s.composites, "composites_low_coverage": s.low_coverage,
            "sample_accumulation": s.sample_accumulation, "composite_accumulation": s.composite_accumulation,
            "accumulation_not_in_composites": lost,
            "accumulation_balance_relative": (lost / s.sample_accumulation) if s.sample_accumulation else 0.0,
            "sample_weighted_mean": mean_s, "composite_weighted_mean": mean_c,
        }
    return out


__all__ = ["Options", "Sample", "Parsed", "parse_value", "composite_hole", "split_run", "runs_for_hole", "summarize",
           "FieldStats", "CompositeError"]
