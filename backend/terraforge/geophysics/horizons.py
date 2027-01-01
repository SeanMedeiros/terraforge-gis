"""Seismic horizon picking on 2-D post-stack sections: event snapping and seeded auto-tracking (pure functions).

A horizon is a two-way time per trace, on a chosen event of the wavelet:

* ``peak`` — local maximum with positive amplitude;
* ``trough`` — local minimum with negative amplitude;
* ``zero_pos`` / ``zero_neg`` — zero crossing from negative to positive (resp. positive to negative) with time.

Positions are refined below the sample interval: parabolic interpolation of the three samples around an extremum,
linear interpolation for a zero crossing.

**Tracking** (the usual amplitude-and-similarity auto-tracker, e.g. Dorn 1998): from each seed the horizon is followed
trace by trace in both directions. On the next trace, every event of the chosen type within ±``search`` of the
current time is a candidate; the candidate whose surrounding waveform (±``corr_half``) best matches the current trace
around the current time, by normalised cross-correlation, is kept if that correlation is at least ``min_corr``.
Otherwise tracking stops in that direction: across a fault, a pinch-out or noise, the interpreter adds a seed on the
other side. Tracking also stops at a trace that already holds a seed or a manual pick (those are never changed).

The tracker follows waveform continuity only. It does not know the geology: it can jump to a neighbouring event where
reflectors converge (the ``search`` window and ``min_corr`` limit that), and it does not cross a fault displacement
larger than ``search``.

Reference
---------
Dorn, G.A. (1998). Modern 3-D seismic interpretation. The Leading Edge 17(9), 1262–1272. doi:10.1190/1.1438121
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

EVENTS = ("peak", "trough", "zero_pos", "zero_neg")


class HorizonError(ValueError):
    pass


def events(trace: np.ndarray, dt: float, event: str, lo: float, hi: float) -> np.ndarray:
    """Times (s) of the events of one type in [lo, hi], refined below the sample interval."""
    if event not in EVENTS:
        raise HorizonError(f"Unknown event '{event}' (one of {', '.join(EVENTS)})")
    x = np.asarray(trace, float)
    n = x.size
    k0 = max(1, int(np.floor(lo / dt)) - 1)
    k1 = min(n - 2, int(np.ceil(hi / dt)) + 1)
    if k1 < k0:
        return np.zeros(0)
    k = np.arange(k0, k1 + 1)
    a, b, c = x[k - 1], x[k], x[k + 1]
    if event in ("peak", "trough"):
        s = 1.0 if event == "peak" else -1.0
        sel = (s * b >= s * a) & (s * b > s * c) & (s * b > 0)
        a, b, c, kk = a[sel], b[sel], c[sel], k[sel]
        den = a - 2 * b + c
        d = np.where(np.abs(den) > 0, 0.5 * (a - c) / np.where(den == 0, 1, den), 0.0)
        t = (kk + np.clip(d, -0.5, 0.5)) * dt
    else:
        sel = (b <= 0) & (c > 0) if event == "zero_pos" else (b >= 0) & (c < 0)
        b, c, kk = b[sel], c[sel], k[sel]
        t = (kk + b / (b - c)) * dt
    return t[(t >= lo) & (t <= hi)]


def snap(trace: np.ndarray, dt: float, t: float, event: str, search: float) -> float | None:
    """Nearest event of the type to ``t`` within ±``search`` (s), or None."""
    ev = events(trace, dt, event, t - search, t + search)
    return float(ev[np.argmin(np.abs(ev - t))]) if ev.size else None


def _window(trace: np.ndarray, dt: float, t: float, half: float) -> np.ndarray | None:
    n = trace.size
    tau = np.arange(-half, half + dt / 2, dt)
    pos = (t + tau) / dt
    if pos[0] < 0 or pos[-1] > n - 1:
        return None
    return np.interp(pos, np.arange(n), trace)


def ncc(a: np.ndarray, b: np.ndarray) -> float:
    den = np.sqrt(np.sum(a * a) * np.sum(b * b))
    return float(np.sum(a * b) / den) if den > 0 else 0.0


@dataclass
class Pick:
    t: float  # s
    kind: str  # "seed" | "manual" | "auto"
    corr: float | None = None  # similarity to the neighbouring trace it was tracked from (auto picks)


def _amp(trace: np.ndarray, dt: float, t: float) -> float:
    return float(np.interp(t / dt, np.arange(trace.size), trace))


def track(data: np.ndarray, dt: float, seeds: dict[int, float], *, event: str = "peak", search: float = 0.008,
          corr_half: float = 0.020, min_corr: float = 0.5, max_amp_ratio: float | None = 3.0,
          locked: dict[int, Pick] | None = None, snap_seeds: bool = True) -> tuple[dict[int, Pick], list[str]]:
    """Track a horizon from seeds (trace index → time in s) through ``data`` (traces × samples).

    Best-first growth: all seeds (and ``locked`` picks: seeds/manual picks already on the horizon, which are kept)
    grow together, and the candidate with the highest similarity anywhere on the line is accepted first. So each
    side of a discontinuity is filled from its own seeds before a weak link across it would be considered. A
    candidate is accepted if its similarity is at least ``min_corr`` and, for peaks and troughs, if its amplitude is
    within a factor ``max_amp_ratio`` of the pick it grows from. Returns all picks and notes.
    """
    import heapq

    d = np.asarray(data, float)
    if d.ndim != 2:
        raise HorizonError("Data must be traces × samples")
    ntr, ns = d.shape
    if not 0 < min_corr <= 1:
        raise HorizonError("min_corr must be in (0, 1]")
    if search <= 0 or corr_half <= 0:
        raise HorizonError("search and correlation windows must be positive")
    if max_amp_ratio is not None and max_amp_ratio < 1:
        raise HorizonError("max_amp_ratio must be at least 1")
    picks: dict[int, Pick] = dict(locked or {})
    notes: list[str] = []
    for tr, t in sorted(seeds.items()):
        if not 0 <= tr < ntr:
            raise HorizonError(f"Seed trace {tr} outside 0–{ntr - 1}")
        t2 = snap(d[tr], dt, t, event, search) if snap_seeds else t
        if t2 is None:
            notes.append(f"Seed at trace {tr}, {t * 1000:.1f} ms: no {event} within ±{search * 1000:g} ms — not used.")
            continue
        picks[tr] = Pick(t2, "seed")
    use_amp = max_amp_ratio is not None and event in ("peak", "trough")
    heap: list = []
    rejected = {"corr": 0, "amp": 0}

    def push_from(src: int) -> None:
        t_src = picks[src].t
        ref = _window(d[src], dt, t_src, corr_half)
        if ref is None:
            return
        a_src = abs(_amp(d[src], dt, t_src))
        for nxt in (src - 1, src + 1):
            if not 0 <= nxt < ntr or nxt in picks:
                continue
            best, best_c = None, -2.0
            for tc in events(d[nxt], dt, event, t_src - search, t_src + search):
                if use_amp:
                    a = abs(_amp(d[nxt], dt, tc))
                    if a_src > 0 and not (1 / max_amp_ratio <= a / a_src <= max_amp_ratio):
                        rejected["amp"] += 1
                        continue
                w = _window(d[nxt], dt, tc, corr_half)
                if w is None:
                    continue
                c = ncc(ref, w)
                if c > best_c:
                    best, best_c = tc, c
            if best is None:
                continue
            if best_c < min_corr:
                rejected["corr"] += 1
                continue
            heapq.heappush(heap, (-best_c, nxt, float(best)))

    for tr in sorted(picks):
        push_from(tr)
    while heap:
        negc, tr, t = heapq.heappop(heap)
        if tr in picks:
            continue
        picks[tr] = Pick(t, "auto", round(-negc, 4))
        push_from(tr)
    gaps = _gaps(sorted(picks), ntr)
    if gaps:
        notes.append("Not tracked: traces " + ", ".join(f"{a}–{b}" if a != b else f"{a}" for a, b in gaps[:12])
                     + (" …" if len(gaps) > 12 else "") + " (similarity or amplitude below the limits, or no event in the search window).")
    return picks, notes


def _gaps(picked: list[int], ntr: int) -> list[tuple[int, int]]:
    have = np.zeros(ntr, bool)
    have[picked] = True
    out, i = [], 0
    while i < ntr:
        if not have[i]:
            j = i
            while j + 1 < ntr and not have[j + 1]:
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out
