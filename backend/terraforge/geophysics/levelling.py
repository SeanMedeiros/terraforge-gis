"""Airborne / line-survey levelling: diurnal correction from a base station, and tie-line levelling (pure functions).

Diurnal correction (magnetics)
    corrected(t) = observed(t) - (base(t) - datum)
The base-station record is interpolated linearly in time. Survey samples outside the base record, or inside a base gap
longer than the allowed maximum, get no correction and are left blank: nothing is extrapolated. The datum is a constant
(the mean or median of the base record over the survey period, or a value chosen by the user, e.g. a regional base
level), so the correction removes the time variation without changing the level of the survey arbitrarily.

Tie-line levelling
    1. Crossings: each traverse line is intersected with each tie line (polylines in along-line order). The channel is
       interpolated linearly along both lines at the crossing; crossings whose nearest samples are further than
       `max_gap` from the crossing are discarded (data gaps).
    2. Network adjustment: one constant c per line (traverse and tie lines alike) minimising
       sum over crossings of rho(v_L + c_L - v_T - c_T) with the Huber function rho (iteratively reweighted least squares,
       threshold 1.5 x the robust spread of the residuals), subject to sum of c over the tie lines = 0 in each connected
       part of the network (the levelling cannot fix the absolute level; this choice keeps the mean level of the ties).
    3. Optional trend, estimated jointly with the constants: on each traverse line with at least `min_trend_crossings`
       crossings, a slope in along-line distance (drift along the line). Fitted in a second step instead, the
       constants absorb part of the traverse-line drift into the tie lines.
       With slopes, a linear gradient along the traverse direction is unobservable: added to the tie lines (as
       constants depending on their position) and to the traverse lines (as slopes) it changes no crossing difference,
       whatever the flight directions. A second gauge condition removes it: the tie-line constants have no gradient
       along the traverse direction. The levelled survey therefore keeps the level and the along-line regional
       gradient of the tie lines; it is exact up to a constant (DC model) or up to a constant and that gradient
       (trend model).
Lines with no usable crossing are left unchanged and reported.

References: Luyendyk, A.P.J. (1997). Processing of airborne magnetic data. AGSO Journal of Australian Geology &
Geophysics 17(2), 31-38. Huang, H. (2008). Airborne geophysical data leveling based on line-to-line correlations.
Geophysics 73(3), F83-F89 (review of the conventional tie-line method). Huber, P.J. (1964). Robust estimation of a
location parameter. Ann. Math. Statist. 35(1), 73-101.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import scipy.sparse as sp
from scipy.sparse.linalg import lsqr


class LevellingError(ValueError):
    pass


# --- times -----------------------------------------------------------------------------------------------------------

def parse_times(values) -> tuple[np.ndarray, str]:
    """Seconds (float) and the kind of time found: "numeric" (as given, any unit), "datetime" (seconds since 1970, UTC)
    or "time_of_day" (seconds since midnight, for HH:MM:SS strings). Unparseable entries become NaN."""
    s = pd.Series(values)
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().mean() > 0.9:
        return np.array(num.to_numpy(dtype=float), copy=True), "numeric"
    txt = s.astype(str).str.strip()
    if txt.str.fullmatch(r"\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?").mean() > 0.9:
        td = pd.to_timedelta(txt.where(txt.str.count(":") == 2, txt + ":00"), errors="coerce")
        return np.array(td.dt.total_seconds().to_numpy(dtype=float), copy=True), "time_of_day"
    dt = pd.to_datetime(txt, errors="coerce", utc=True, format="mixed")
    if dt.notna().mean() > 0.9:
        # copies: with some pandas versions to_numpy() returns read-only views, and callers fill gaps in place
        return np.array((dt - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().to_numpy(dtype=float), copy=True), "datetime"
    raise LevellingError("Times could not be read: use numbers, date-times (ISO 8601) or HH:MM:SS")


# --- diurnal ---------------------------------------------------------------------------------------------------------

@dataclass
class DiurnalResult:
    corrected: np.ndarray
    correction: np.ndarray  # base(t) - datum, subtracted from the observation; NaN where not available
    datum: float
    n_outside: int  # survey samples outside the base record
    n_in_gaps: int  # survey samples inside a base gap longer than the maximum
    base_span: tuple[float, float]
    base_range: float  # max - min of the base record within the survey period
    time_shift: float = 0.0
    scale: float = 1.0


def diurnal_correct(t: np.ndarray, v: np.ndarray, t_base: np.ndarray, b_base: np.ndarray, *, datum: str | float = "mean",
                    max_gap: float | None = None, time_shift: float = 0.0, scale: float = 1.0) -> DiurnalResult:
    """corrected = v - scale * (base(t - time_shift) - datum).

    time_shift is how much later the survey sees a variation than the base station records it (same unit as the
    times; negative when the survey sees it first). It is applied to the base times before interpolation, so the
    base record is read at t - time_shift. scale multiplies the variation about the datum (amplitude ratio survey /
    base). Both are given by the user: they are not estimated here."""
    if not np.isfinite(time_shift):
        raise LevellingError("time_shift must be a finite number")
    if not np.isfinite(scale) or scale <= 0:
        raise LevellingError("scale must be a positive number")
    t, v = np.asarray(t, dtype=float), np.asarray(v, dtype=float)
    tb, bb = np.asarray(t_base, dtype=float) + float(time_shift), np.asarray(b_base, dtype=float)
    ok = np.isfinite(tb) & np.isfinite(bb)
    tb, bb = tb[ok], bb[ok]
    if len(tb) < 2:
        raise LevellingError("The base-station record needs at least 2 valid readings")
    order = np.argsort(tb, kind="stable")
    tb, bb = tb[order], bb[order]
    dup = np.r_[False, np.diff(tb) == 0]
    if dup.any():  # repeated times: average them
        u, inv = np.unique(tb, return_inverse=True)
        bb = np.bincount(inv, weights=bb) / np.bincount(inv)
        tb = u
    t_ok = np.isfinite(t)
    inside = t_ok & (t >= tb[0]) & (t <= tb[-1])
    if not inside.any():
        raise LevellingError("No survey time falls inside the base-station record: check that both use the same time "
                             "reference (date, time zone, units)")
    base_at = np.full(t.shape, np.nan)
    base_at[inside] = np.interp(t[inside], tb, bb)
    in_gap = np.zeros(t.shape, dtype=bool)
    if max_gap is not None:
        k = np.searchsorted(tb, t[inside], side="right")
        k = np.clip(k, 1, len(tb) - 1)
        gap = tb[k] - tb[k - 1]
        g = np.zeros(t.shape, dtype=bool)
        g[np.flatnonzero(inside)] = gap > max_gap
        in_gap = g
        base_at[in_gap] = np.nan
    period = (tb >= np.nanmin(t[inside])) & (tb <= np.nanmax(t[inside]))
    ref = bb[period] if period.sum() >= 2 else bb
    if datum == "mean":
        d = float(np.mean(ref))
    elif datum == "median":
        d = float(np.median(ref))
    else:
        d = float(datum)
    corr = scale * (base_at - d)
    return DiurnalResult(v - corr, corr, d, int((t_ok & ~inside).sum() + (~t_ok).sum()), int(in_gap.sum()),
                         (float(tb[0]), float(tb[-1])), float(np.ptp(ref)), float(time_shift), float(scale))


# --- base-record filtering ------------------------------------------------------------------------------------------

@dataclass
class BaseFilterResult:
    t: np.ndarray
    b: np.ndarray  # filtered base readings (spikes removed)
    spikes: np.ndarray  # times of the readings removed as spikes
    n_spikes: int
    max_change: float  # largest |filtered - raw| among the kept readings (nT)


def filter_base(t_base, b_base, *, despike_window: float | None = None, despike_k: float = 4.0,
                lowpass_window: float | None = None) -> BaseFilterResult:
    """Clean a base-station record before the diurnal correction.

    Despiking (Hampel filter): a reading is a spike when it differs from the median of the readings within
    +-despike_window/2 by more than despike_k x 1.4826 x their median absolute deviation (a robust standard deviation);
    spikes are removed, so the correction interpolates across them. Low-pass: running mean of the remaining readings
    within +-lowpass_window/2 (time units of the record; irregular sampling allowed). At the ends of the record the
    windows are one-sided, which biases a trend there by up to half a window."""
    t = np.asarray(t_base, dtype=float)
    b = np.asarray(b_base, dtype=float)
    ok = np.isfinite(t) & np.isfinite(b)
    t, b = t[ok], b[ok]
    order = np.argsort(t, kind="stable")
    t, b = t[order], b[order]
    raw = b.copy()
    spike = np.zeros(len(t), dtype=bool)
    if despike_window:
        lo = np.searchsorted(t, t - despike_window / 2, side="left")
        hi = np.searchsorted(t, t + despike_window / 2, side="right")
        for i in range(len(t)):
            w = b[lo[i]:hi[i]]
            if len(w) < 3:
                continue
            m = np.median(w)
            mad = 1.4826 * np.median(np.abs(w - m))
            if mad > 0 and abs(b[i] - m) > despike_k * mad:
                spike[i] = True
    keep = ~spike
    tk, bk = t[keep], b[keep]
    if lowpass_window and len(tk):
        c = np.r_[0.0, np.cumsum(bk)]
        lo = np.searchsorted(tk, tk - lowpass_window / 2, side="left")
        hi = np.searchsorted(tk, tk + lowpass_window / 2, side="right")
        bk = (c[hi] - c[lo]) / (hi - lo)
    change = float(np.max(np.abs(bk - raw[keep]))) if len(bk) else 0.0
    return BaseFilterResult(tk, bk, t[spike], int(spike.sum()), change)


# --- crossings -------------------------------------------------------------------------------------------------------

@dataclass
class Line:
    name: str
    idx: np.ndarray  # indices into the survey arrays, in along-line order
    x: np.ndarray
    y: np.ndarray
    v: np.ndarray
    s: np.ndarray  # cumulative along-line distance


def build_lines(line: np.ndarray, order: np.ndarray, x: np.ndarray, y: np.ndarray, v: np.ndarray,
                usable: np.ndarray) -> dict[str, Line]:
    out = {}
    for name in pd.unique(line):
        sel = np.flatnonzero((line == name) & usable & np.isfinite(x) & np.isfinite(y))
        if len(sel) < 2:
            continue
        sel = sel[np.argsort(order[sel], kind="stable")]
        xx, yy = x[sel], y[sel]
        s = np.r_[0.0, np.cumsum(np.hypot(np.diff(xx), np.diff(yy)))]
        out[str(name)] = Line(str(name), sel, xx, yy, v[sel], s)
    return out


def line_azimuth(ln: Line) -> float:
    """Direction of a line in degrees from north, folded to [0, 180): principal axis of its points."""
    p = np.column_stack([ln.x - ln.x.mean(), ln.y - ln.y.mean()])
    _, _, vt = np.linalg.svd(p, full_matrices=False)
    ex, ny_ = vt[0]
    return float(np.degrees(np.arctan2(ex, ny_)) % 180.0)


def classify_ties(lines: dict[str, Line], line_direction: float | None, tolerance: float = 30.0) -> set[str]:
    """Tie lines: lines whose direction differs from the traverse direction by more than 90 - tolerance degrees. The
    traverse direction is the registered one or, if unknown, the direction of the longest line."""
    az = {k: line_azimuth(ln) for k, ln in lines.items()}
    if line_direction is None:
        line_direction = az[max(lines, key=lambda k: lines[k].s[-1])]
    ties = set()
    for k, a in az.items():
        d = abs((a - line_direction % 180.0 + 90.0) % 180.0 - 90.0)  # 0..90
        if d > 90.0 - tolerance:
            ties.add(k)
    return ties


def _value_at(ln: Line, s: float, max_gap: float) -> float | None:
    k = int(np.searchsorted(ln.s, s))
    k = min(max(k, 1), len(ln.s) - 1)
    s0, s1 = ln.s[k - 1], ln.s[k]
    if min(abs(s - s0), abs(s1 - s)) > max_gap or not (np.isfinite(ln.v[k - 1]) and np.isfinite(ln.v[k])):
        return None
    w = 0.0 if s1 == s0 else (s - s0) / (s1 - s0)
    return float(ln.v[k - 1] * (1 - w) + ln.v[k] * w)


@dataclass
class Crossing:
    traverse: str
    tie: str
    x: float
    y: float
    s_traverse: float
    s_tie: float
    v_traverse: float
    v_tie: float

    @property
    def misfit(self) -> float:
        return self.v_traverse - self.v_tie


def _segment_crossings(a: Line, b: Line) -> list[tuple[float, float, float, float]]:
    """(x, y, s_a, s_b) of every intersection of polylines a and b (vectorised over segment pairs after a bbox filter)."""
    ax0, ay0, ax1, ay1 = a.x[:-1], a.y[:-1], a.x[1:], a.y[1:]
    bx0, by0, bx1, by1 = b.x[:-1], b.y[:-1], b.x[1:], b.y[1:]
    # candidate segments of a inside b's bounding box and vice versa
    bxmin, bxmax, bymin, bymax = b.x.min(), b.x.max(), b.y.min(), b.y.max()
    ia = np.flatnonzero((np.maximum(ax0, ax1) >= bxmin) & (np.minimum(ax0, ax1) <= bxmax)
                        & (np.maximum(ay0, ay1) >= bymin) & (np.minimum(ay0, ay1) <= bymax))
    axmin, axmax, aymin, aymax = a.x.min(), a.x.max(), a.y.min(), a.y.max()
    ib = np.flatnonzero((np.maximum(bx0, bx1) >= axmin) & (np.minimum(bx0, bx1) <= axmax)
                        & (np.maximum(by0, by1) >= aymin) & (np.minimum(by0, by1) <= aymax))
    out = []
    if not len(ia) or not len(ib):
        return out
    for chunk in np.array_split(ia, max(1, len(ia) // 2000 + 1)):
        p = np.column_stack([ax0[chunk], ay0[chunk]])[:, None, :]
        r = np.column_stack([ax1[chunk] - ax0[chunk], ay1[chunk] - ay0[chunk]])[:, None, :]
        q = np.column_stack([bx0[ib], by0[ib]])[None, :, :]
        sv = np.column_stack([bx1[ib] - bx0[ib], by1[ib] - by0[ib]])[None, :, :]
        rxs = r[..., 0] * sv[..., 1] - r[..., 1] * sv[..., 0]
        qp = q - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (qp[..., 0] * sv[..., 1] - qp[..., 1] * sv[..., 0]) / rxs
            u = (qp[..., 0] * r[..., 1] - qp[..., 1] * r[..., 0]) / rxs
        hit = (np.abs(rxs) > 0) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
        for i, j in zip(*np.nonzero(hit), strict=True):
            sa_i, sb_j = chunk[i], ib[j]
            tt, uu = t[i, j], u[i, j]
            out.append((float(ax0[sa_i] + tt * (ax1[sa_i] - ax0[sa_i])), float(ay0[sa_i] + tt * (ay1[sa_i] - ay0[sa_i])),
                        float(a.s[sa_i] + tt * (a.s[sa_i + 1] - a.s[sa_i])), float(b.s[sb_j] + uu * (b.s[sb_j + 1] - b.s[sb_j]))))
    # a crossing exactly on a shared vertex is found twice (adjacent segments): keep one
    out.sort()
    dedup = []
    for c in out:
        if not dedup or abs(c[0] - dedup[-1][0]) > 1e-6 or abs(c[1] - dedup[-1][1]) > 1e-6:
            dedup.append(c)
    return dedup


def find_crossings(lines: dict[str, Line], ties: set[str], max_gap: float,
                   merge_distance: float | None = None) -> tuple[list[Crossing], int]:
    """Crossings of every traverse line with every tie line. A noisy track can cross another line several times within
    a few metres; crossings of the same pair closer than `merge_distance` (default: `max_gap`) along the traverse line
    are merged into one (positions and values averaged), so that one physical crossing gets one vote."""
    merge = max_gap if merge_distance is None else merge_distance
    trav = [k for k in lines if k not in ties]
    out, skipped = [], 0
    for tn in sorted(ties):
        t = lines[tn]
        for ln_name in trav:
            ln = lines[ln_name]
            pts = []
            for x, y, s_l, s_t in _segment_crossings(ln, t):
                vl, vt = _value_at(ln, s_l, max_gap), _value_at(t, s_t, max_gap)
                if vl is None or vt is None:
                    skipped += 1
                    continue
                pts.append((s_l, s_t, x, y, vl, vt))
            pts.sort()
            group: list[tuple] = []
            for p in pts + [None]:
                if p is not None and (not group or p[0] - group[-1][0] <= merge):
                    group.append(p)
                    continue
                if group:
                    g = np.array(group).mean(axis=0)
                    out.append(Crossing(ln_name, tn, float(g[2]), float(g[3]), float(g[0]), float(g[1]), float(g[4]),
                                        float(g[5])))
                group = [p] if p is not None else []
    return out, skipped


# --- adjustment ------------------------------------------------------------------------------------------------------

def _robust_scale(r: np.ndarray) -> float:
    mad = float(np.median(np.abs(r - np.median(r)))) * 1.4826
    return mad if mad > 0 else float(np.std(r)) or 1.0


def _components(names: list[str], edges: list[tuple[int, int]]) -> list[int]:
    parent = list(range(len(names)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in edges:
        parent[find(a)] = find(b)
    return [find(i) for i in range(len(names))]


@dataclass
class LevellingResult:
    dc: dict[str, float]  # constant added to each line
    trend: dict[str, tuple[float, float]] = field(default_factory=dict)  # traverse line -> (a, b) of a + b * s, added
    unconnected: list[str] = field(default_factory=list)
    dc_only: list[str] = field(default_factory=list)  # traverse lines where a trend was asked but crossings were too few
    iterations: int = 0

    def correction(self, ln: Line) -> np.ndarray:
        c = np.full(len(ln.s), self.dc.get(ln.name, 0.0))
        if ln.name in self.trend:
            a, b = self.trend[ln.name]
            c = c + a + b * ln.s
        return c


def adjust(lines: dict[str, Line], ties: set[str], crossings: list[Crossing], *, trend: bool = False,
           min_trend_crossings: int = 3, robust: bool = True, max_iter: int = 50) -> LevellingResult:
    """Joint robust least squares for one constant per line and, with `trend`, one slope (along-line distance) per
    traverse line with at least `min_trend_crossings` crossings spanning some distance. Estimating constants and slopes
    together matters: fitted in two steps, the constants absorb part of the drift of the traverse lines into the tie
    lines. The gauge (sum of tie-line constants = 0 per connected part) fixes the level the data cannot."""
    names = sorted(lines)
    idx = {k: i for i, k in enumerate(names)}
    if not crossings:
        raise LevellingError("No usable crossings between traverse and tie lines")
    m = np.array([c.misfit for c in crossings])
    a_i = np.array([idx[c.traverse] for c in crossings])
    b_i = np.array([idx[c.tie] for c in crossings])
    s_tr = np.array([c.s_traverse for c in crossings])
    comp = _components(names, list(zip(a_i.tolist(), b_i.tolist(), strict=True)))
    involved = sorted(set(a_i.tolist()) | set(b_i.tolist()))
    n_lines = len(names)
    # slope unknowns: traverse lines with enough crossings over a non-zero distance; s centred on the crossings' mean
    slope_col, s_mean = {}, {}
    if trend:
        for li in sorted(set(a_i.tolist())):
            sel = a_i == li
            if sel.sum() >= min_trend_crossings and np.ptp(s_tr[sel]) > 0:
                slope_col[li] = n_lines + len(slope_col)
                s_mean[li] = float(np.mean(s_tr[sel]))
    n_unk = n_lines + len(slope_col)
    n_obs = len(m)
    r_idx, c_idx, v_val = [np.arange(n_obs), np.arange(n_obs)], [a_i, b_i], [np.ones(n_obs), -np.ones(n_obs)]
    has_slope = np.array([li in slope_col for li in a_i])
    if has_slope.any():
        rows_s = np.flatnonzero(has_slope)
        r_idx.append(rows_s)
        c_idx.append(np.array([slope_col[a_i[k]] for k in rows_s]))
        # slope in units of value per km, to keep the columns of similar magnitude
        v_val.append(np.array([(s_tr[k] - s_mean[a_i[k]]) / 1000.0 for k in rows_s]))
    rows = np.concatenate(r_idx)
    cols = np.concatenate(c_idx)
    vals = np.concatenate(v_val)
    obs_of = rows.copy()
    gauges: dict[int, list[int]] = {}
    for i in involved:
        gauges.setdefault(comp[i], []).append(i)
    # Gauge. Constants alone: adding the same constant to every line changes no crossing difference, so the tie-line
    # constants of each connected part sum to zero. With slopes there is a second invisible direction: a gradient along
    # the traverse direction added to the tie lines (as constants depending on their position) and to the traverse
    # lines (as slopes) also leaves every crossing unchanged, whatever the flight directions. The tie-line constants
    # are then also given no gradient along the traverse direction: the ties keep their level and regional gradient.
    trav_az = np.median([line_azimuth(lines[names[i]]) for i in set(a_i.tolist())])
    ux, uy = np.sin(np.radians(trav_az)), np.cos(np.radians(trav_az))
    g_rows, g_cols, g_vals = [], [], []
    n_g = 0
    for members in gauges.values():
        tie_m = [i for i in members if names[i] in ties] or members
        for i in tie_m:
            g_rows.append(n_obs + n_g)
            g_cols.append(i)
            g_vals.append(1.0)
        n_g += 1
        if slope_col and len(tie_m) >= 2:
            u = np.array([np.mean(lines[names[i]].x) * ux + np.mean(lines[names[i]].y) * uy for i in tie_m])
            u = (u - u.mean()) / 1000.0
            if np.ptp(u) > 0:
                for i, ui in zip(tie_m, u, strict=True):
                    g_rows.append(n_obs + n_g)
                    g_cols.append(i)
                    g_vals.append(float(ui))
                n_g += 1
    w = np.ones(n_obs)
    x = np.zeros(n_unk)
    it = 0
    for it in range(1, max_iter + 1):
        sw = np.sqrt(w)
        a = sp.csr_matrix((np.r_[vals * sw[obs_of], g_vals], (np.r_[rows, g_rows], np.r_[cols, g_cols])),
                          shape=(n_obs + n_g, n_unk))
        x_new = lsqr(a, np.r_[-m * sw, np.zeros(n_g)], atol=1e-14, btol=1e-14, iter_lim=20000)[0]
        r = m + (a[:n_obs] @ x_new) / np.where(sw > 0, sw, 1.0)
        done = np.max(np.abs(x_new - x)) < 1e-7 * max(1.0, float(np.max(np.abs(m))))
        x = x_new
        if not robust or done:
            break
        k = 1.5 * _robust_scale(r)
        w = np.where(np.abs(r) <= k, 1.0, k / np.maximum(np.abs(r), 1e-300))
    res = LevellingResult({names[i]: float(x[i]) for i in involved}, iterations=it,
                          unconnected=sorted(k for k in names if idx[k] not in set(involved)))
    if trend:
        res.dc_only = sorted(names[li] for li in set(a_i.tolist()) if li not in slope_col)
    for li, col in slope_col.items():
        b_per_m = float(x[col]) / 1000.0
        res.trend[names[li]] = (-b_per_m * s_mean[li], b_per_m)  # a + b * s with s in metres
    return res


def _robust_line(s: np.ndarray, y: np.ndarray, robust: bool) -> np.ndarray:
    a = np.column_stack([np.ones_like(s), s])
    w = np.ones_like(s)
    coef = np.zeros(2)
    for _ in range(30):
        sw = np.sqrt(w)
        coef_new = np.linalg.lstsq(a * sw[:, None], y * sw, rcond=None)[0]
        if not robust or np.allclose(coef_new, coef, rtol=1e-9, atol=1e-12):
            coef = coef_new
            break
        coef = coef_new
        r = y - a @ coef
        k = 1.5 * _robust_scale(r)
        w = np.where(np.abs(r) <= k, 1.0, k / np.maximum(np.abs(r), 1e-300))
    return coef


def crossing_stats(crossings: list[Crossing], result: LevellingResult | None, lines: dict[str, Line]) -> dict:
    """Misfit statistics at the crossings, before and (if `result`) after the correction."""
    before = np.array([c.misfit for c in crossings])
    out = {"n": len(crossings), "before": _stats(before)}
    if result is not None:
        after = np.array([after_misfit(c, result) for c in crossings])
        out["after"] = _stats(after)
    return out


def after_misfit(c: Crossing, result: LevellingResult) -> float:
    ct = result.dc.get(c.traverse, 0.0)
    if c.traverse in result.trend:
        a, b = result.trend[c.traverse]
        ct += a + b * c.s_traverse
    return c.misfit + ct - result.dc.get(c.tie, 0.0)


def _stats(x: np.ndarray) -> dict:
    if not len(x):
        return {"mean": None, "rms": None, "max_abs": None, "p95_abs": None}
    return {"mean": float(np.mean(x)), "rms": float(np.sqrt(np.mean(x**2))), "max_abs": float(np.max(np.abs(x))),
            "p95_abs": float(np.percentile(np.abs(x), 95))}


__all__ = [
    "Crossing",
    "DiurnalResult",
    "LevellingError",
    "LevellingResult",
    "Line",
    "adjust",
    "after_misfit",
    "build_lines",
    "classify_ties",
    "crossing_stats",
    "diurnal_correct",
    "find_crossings",
    "line_azimuth",
    "parse_times",
]
