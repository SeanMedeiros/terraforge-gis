"""Ocean tide loading: time series from BLQ coefficients (displacement or gravity).

Users obtain, for each site, the amplitudes and Greenwich phase lags of the 11 main constituents (M2 S2 N2 K2 K1 O1 P1
Q1 Mf Mm Ssa) in BLQ format, e.g. from the free ocean-loading service of Onsala Space Observatory (Bos & Scherneck),
which offers displacement and "gravity + tilt" output. From them, the loading signal at any time is synthesised as in
the IERS program HARDISP (D. C. Agnew; IERS Conventions 2010, ch. 7):

1. each main constituent's complex admittance is its BLQ amplitude and phase (lags made leads) divided by the
   absolute Cartwright–Tayler–Edden amplitude of that constituent;
2. within each species (long-period, diurnal, semi-diurnal) the admittance is interpolated in frequency with a natural
   cubic spline (held constant beyond the end constituents) to 342 tides;
3. the signal is the sum over the 342 tides of amplitude × |admittance| × cos(Doodson argument + species shift +
   admittance phase), with species shifts π (long-period), π/2 (diurnal) and 0 (semi-diurnal).

Doodson arguments are formed from the IERS 2003 fundamental arguments and GMST (IAU 2006) of ERFA (pyerfa), with
UT1 taken as UTC (|UT1 − UTC| < 0.9 s changes a semi-diurnal phase by less than 0.008°).

**Sign of gravity.** The loading community (SPOTL, Agnew 2012; the Onsala service) gives gravity "positive upwards":
a positive value is an upward acceleration, i.e. a *decrease* of the gravity a gravimeter measures. The change in
measured gravity is therefore minus the synthesised value (``gravity_change``).

Derived work notice (IERS Conventions Software License): this module is not IERS Conventions software and is neither
distributed nor endorsed by the IERS Conventions Center. It re-implements in Python the method of HARDISP.F (spline
interpolation of admittances and its table of 342 tides), with different routine names; the Doodson arguments come
from ERFA instead of HARDISP's own routines, and its spline is SciPy's natural cubic spline. The tide table
(``data/hardisp_tides.txt``) is HARDISP's, as reproduced in Orekit (Apache-2.0). The original notice reads:

    Copyright (C) 2008 IERS Conventions Center
    IERS Conventions Software License — NOTICE TO USER: BY USING THIS SOFTWARE YOU ACCEPT THE FOLLOWING TERMS AND
    CONDITIONS WHICH APPLY TO ITS USE.
    1. The Software is provided by the IERS Conventions Center ("the Center").
    2. Permission is granted to anyone to use the Software for any purpose, including commercial applications, free of
       charge, subject to the conditions and restrictions listed below.
    3. You (the user) may adapt the Software and its algorithms for your own purposes and you may distribute the
       resulting "derived work" to others, provided that the derived work complies with the following requirements:
       a) Your work shall be clearly identified so that it cannot be mistaken for IERS Conventions software and that it
          has been neither distributed by nor endorsed by the Center.
       b) Your work (including source code) must contain descriptions of how the derived work is based upon and/or
          differs from the original Software.
       c) The name(s) of all modified routine(s) that you distribute shall be changed.
       d) The origin of the IERS Conventions components of your derived work must not be misrepresented; you must not
          claim that you wrote the original Software.
       e) The source code must be included for all routine(s) that you distribute. This notice must be reproduced
          intact in any source distribution.
    4. In any published work produced by the user and which includes results achieved by using the Software, you
       shall acknowledge that the Software was used in obtaining those results.
    5. The Software is provided to the user "as is" and the Center makes no warranty as to its use or performance.
       The Center does not and cannot warrant the performance or results which the user may obtain by using the
       Software. The Center makes no warranties, express or implied, as to non-infringement of third party rights,
       merchantability, or fitness for any particular purpose. In no event will the Center be liable to the user for
       any consequential, incidental, or special damages, including any lost profits or lost savings, even if a
       Center representative has been advised of such damages, or for any claim by any third party.
    Correspondence concerning IERS Conventions software should be addressed to the IERS Conventions Center
    (Gerard Petit, BIPM, Sevres, France; Brian Luzum, USNO, Washington DC, USA).

References: Agnew, D.C. (2012), SPOTL: Some Programs for Ocean-Tide Loading, SIO Technical Report; Petit, G. & Luzum,
B. (eds.) (2010), IERS Conventions (2010), IERS Technical Note 36, ch. 7; Cartwright, D.E. & Tayler, R.J. (1971),
Geophys. J. R. astr. Soc. 23, 45-74; Cartwright, D.E. & Edden, A.C. (1973), Geophys. J. R. astr. Soc. 33, 253-264.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

TIDES_FILE = Path(__file__).resolve().parent / "data" / "hardisp_tides.txt"
CONSTITUENTS = ("M2", "S2", "N2", "K2", "K1", "O1", "P1", "Q1", "Mf", "Mm", "Ssa")
MAIN_DOODSON = {"M2": (2, 0, 0, 0, 0, 0), "S2": (2, 2, -2, 0, 0, 0), "N2": (2, -1, 0, 1, 0, 0), "K2": (2, 2, 0, 0, 0, 0),
                "K1": (1, 1, 0, 0, 0, 0), "O1": (1, -1, 0, 0, 0, 0), "P1": (1, 1, -2, 0, 0, 0), "Q1": (1, -2, 0, 1, 0, 0),
                "Mf": (0, 2, 0, 0, 0, 0), "Mm": (0, 1, 0, -1, 0, 0), "Ssa": (0, 0, 2, 0, 0, 0)}
SPECIES_SHIFT = {0: math.pi, 1: math.pi / 2, 2: 0.0}
NM_S2_PER_MGAL = 1e4


class OceanLoadingError(ValueError):
    pass


@lru_cache(maxsize=1)
def tide_table() -> tuple[np.ndarray, np.ndarray]:
    rows = [ln.split() for ln in TIDES_FILE.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    n = np.array([[int(v) for v in r[:6]] for r in rows], dtype=int)
    a = np.array([float(r[6]) for r in rows])
    if len(a) != 342:
        raise OceanLoadingError("Tide table damaged (expected 342 tides)")
    return n, a


# ------------------------------------------------------------------ astronomical arguments


def _julian_dates(times_utc) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(utc1, utc2, tt1, tt2) two-part Julian dates for numpy datetime64 UTC times."""
    import erfa

    t = np.asarray(times_utc, dtype="datetime64[ns]")
    days = (t - np.datetime64("2000-01-01T12:00:00", "ns")) / np.timedelta64(1, "D")
    u1 = np.full(t.shape, 2451545.0)
    u2 = days.astype(float)
    # UTC -> TAI -> TT through ERFA's leap-second table (UTC in ERFA's quasi-JD form for days with leap seconds)
    a1, a2 = erfa.utctai(u1, u2)
    t1, t2 = erfa.taitt(a1, a2)
    return u1, u2, t1, t2


def doodson_arguments(times_utc) -> np.ndarray:
    """Doodson arguments (tau, s, h, p, N', ps) in radians, shape (n, 6), from IERS 2003 fundamental arguments (ERFA)
    and GMST (IAU 2006), with UT1 = UTC."""
    import erfa

    u1, u2, t1, t2 = _julian_dates(times_utc)
    T = ((t1 - 2451545.0) + t2) / 36525.0
    lm, ls, F, D, Om = erfa.fal03(T), erfa.falp03(T), erfa.faf03(T), erfa.fad03(T), erfa.faom03(T)
    gmst = erfa.gmst06(u1, u2, t1, t2)
    s = F + Om
    tau = gmst + math.pi - s
    h = s - D
    p = s - lm
    Np = -Om
    ps = s - D - ls
    return np.column_stack([tau, s, h, p, Np, ps])


def _rates() -> np.ndarray:
    """Angular rates of the Doodson arguments (rad/day), from their change over one day around J2000."""
    t = np.array(["2000-01-01T00:00:00", "2000-01-02T00:00:00"], dtype="datetime64[ns]")
    a = doodson_arguments(t)
    d = np.mod(a[1] - a[0] + math.pi, 2 * math.pi) - math.pi
    # tau advances almost one turn per day: add it back
    d[0] += 2 * math.pi
    return d


# ------------------------------------------------------------------ BLQ


@dataclass
class BlqSite:
    name: str
    lon: float | None = None
    lat: float | None = None
    kind: str = "displacement"  # "displacement" (up, west, south; metres) or "gravity" (gravity, tilt E, tilt N)
    scale: list[float] = field(default_factory=list)  # SCF factors when given
    amp: np.ndarray = field(default_factory=lambda: np.zeros((3, 11)))
    phase_lag_deg: np.ndarray = field(default_factory=lambda: np.zeros((3, 11)))


_NUM = re.compile(r"[-+]?\d*\.\d+(?:[eE][-+]?\d+)?|[-+]?\d+(?:[eE][-+]?\d+)?")


def parse_blq(text: str) -> list[BlqSite]:
    """Sites of a BLQ file: a name line, '$$' comment lines (with lon/lat and, for gravity, 'GRAV' and 'SCF='), then
    six rows of 11 numbers (3 amplitude rows, 3 phase-lag rows in degrees)."""
    sites: list[BlqSite] = []
    cur: BlqSite | None = None
    rows: list[list[float]] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.lstrip().startswith("$$"):
            if cur is not None:
                m = re.search(r"lon/lat:\s*([-+\d.]+)\s+([-+\d.]+)", line)
                if m:
                    cur.lon, cur.lat = float(m.group(1)), float(m.group(2))
                if re.search(r"\bGRAV\b", line, re.I):
                    cur.kind = "gravity"
                m = re.search(r"SCF\s*=\s*([^\s$]+)", line)
                if m:
                    cur.scale = [float(v) for v in m.group(1).strip(",").split(",") if v]
            continue
        nums = _NUM.findall(line)
        if cur is not None and len(nums) == 11 and len(rows) < 6 and re.fullmatch(r"[\s\d.eE+-]+", line):
            rows.append([float(v) for v in nums])
            if len(rows) == 6:
                a = np.array(rows)
                cur.amp, cur.phase_lag_deg = a[:3], a[3:]
                sites.append(cur)
                cur, rows = None, []
            continue
        # a new site name (rows of a previous unfinished site are dropped)
        name = line.strip().split(",")[0].strip()
        if name and not re.fullmatch(r"[\s\d.eE+-]+", line):
            cur, rows = BlqSite(name=name), []
    if not sites:
        raise OceanLoadingError("No complete site record (name and six rows of 11 numbers) in the BLQ text")
    return sites


# ------------------------------------------------------------------ synthesis


def synthesise(amp: np.ndarray, phase_lag_deg: np.ndarray, times_utc) -> np.ndarray:
    """Loading signal (in the units of ``amp``) for 11-constituent amplitudes and Greenwich phase lags, at the given
    UTC times; ``amp`` and ``phase_lag_deg`` may hold several components as rows (shape (k, 11) -> result (n, k))."""
    from scipy.interpolate import CubicSpline

    amp = np.atleast_2d(np.asarray(amp, dtype=float))
    lag = np.atleast_2d(np.asarray(phase_lag_deg, dtype=float))
    if amp.shape[-1] != 11 or lag.shape != amp.shape:
        raise OceanLoadingError("Give 11 amplitudes and 11 phases (M2 S2 N2 K2 K1 O1 P1 Q1 Mf Mm Ssa) per component")
    n, ce = tide_table()
    rates = n @ _rates()
    lookup = {tuple(r): i for i, r in enumerate(n)}
    main_idx = [lookup[MAIN_DOODSON[c]] for c in CONSTITUENTS]
    adm = amp * np.exp(-1j * np.radians(lag)) / np.abs(ce[main_idx])  # (k, 11) complex: lags -> leads
    # admittance at all 342 tides: spline in frequency within each species
    full = np.zeros((amp.shape[0], len(ce)), dtype=complex)
    for sp in (0, 1, 2):
        cols = [j for j, c in enumerate(CONSTITUENTS) if MAIN_DOODSON[c][0] == sp]
        r_main = rates[[main_idx[j] for j in cols]]
        order = np.argsort(r_main)
        r_sorted = r_main[order]
        sel = n[:, 0] == sp
        r_all = np.clip(rates[sel], r_sorted[0], r_sorted[-1])  # held constant beyond the end constituents
        for k in range(amp.shape[0]):
            y = adm[k, [cols[i] for i in order]]
            re_ = CubicSpline(r_sorted, y.real, bc_type="natural")(r_all)
            im_ = CubicSpline(r_sorted, y.imag, bc_type="natural")(r_all)
            full[k, sel] = re_ + 1j * im_
    args = doodson_arguments(times_utc) @ n.T  # (n_times, 342)
    shift = np.array([SPECIES_SHIFT[int(s)] for s in n[:, 0]])
    phase = args + shift
    # sum of ce * |adm| * cos(phase + arg(adm)) = Re(ce * adm * exp(i phase))
    out = np.real(np.exp(1j * phase) @ (ce[None, :] * full).T)
    return out


def gravity_change(site: BlqSite, times_utc, convention: str = "positive_up", units: str | None = None) -> np.ndarray:
    """Change of the gravity measured by a gravimeter (mGal) from a gravity BLQ record.

    ``convention``: "positive_up" (SPOTL, Onsala: positive = upward acceleration = decrease of g) or
    "positive_increase" (positive = increase of g). ``units`` of the file's gravity row: "nm/s2", "ugal" or "mgal";
    by default taken from the record's SCF (1e4 relative to mGal -> nm/s²; 1e3 -> µGal; 1 -> mGal).
    """
    if units is None:
        if not site.scale:
            raise OceanLoadingError(f"Site {site.name}: no SCF in the record; state the units of the gravity values")
        scf = site.scale[0]
        to_mgal = 1.0 / scf
    else:
        to_mgal = {"nm/s2": 1 / NM_S2_PER_MGAL, "ugal": 1e-3, "mgal": 1.0}[units]
    val = synthesise(site.amp[0], site.phase_lag_deg[0], times_utc)[:, 0] * to_mgal
    if convention == "positive_up":
        return -val
    if convention == "positive_increase":
        return val
    raise OceanLoadingError(f"Unknown sign convention {convention}")


__all__ = ["BlqSite", "CONSTITUENTS", "OceanLoadingError", "doodson_arguments", "gravity_change", "parse_blq", "synthesise",
           "tide_table"]
