"""Drillhole desurveying (minimum curvature) and downhole interval validation.

Conventions (canonical, stored)
-------------------------------
* Measured depth (MD) along the hole, metres, from the collar.
* Azimuth: degrees clockwise from the reference north of the survey, [0, 360).
* Dip: angle below the horizontal, degrees, **positive downward**, range [-90, 90]
  (negative = upward hole). Sources using "negative downward" (common in exploration
  databases, e.g. -60) are converted explicitly at import; the convention is recorded.
* Coordinates: x = easting, y = northing, z = elevation (up), in a projected CRS in metres.

Method
------
Minimum curvature: between two survey stations the hole is a circular arc tangent to both
station directions t1, t2. With dogleg angle beta = arccos(t1.t2) and ratio factor
RF = (2/beta) tan(beta/2) (RF -> 1 as beta -> 0)::

    dP = (dMD / 2) * (t1 + t2) * RF

Points inside a segment are located *on the same arc* (tangent obtained by spherical linear
interpolation and the arc formula applied to the partial dogleg), so interval positions are
exact for the minimum-curvature model, not linearly interpolated between stations.

References
----------
Sawaryn, S.J., Thorogood, J.L. (2005). A compendium of directional calculations based on the
  minimum curvature method. SPE Drilling & Completion 20(1), 24-36.
Taylor, H.L., Mason, C.M. (1972). A systematic approach to well surveying calculations.
  SPE Journal 12(6), 474-488.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


class DesurveyError(ValueError):
    pass


def direction(azimuth: float, dip: float) -> np.ndarray:
    """Unit tangent (east, north, up) for an azimuth and a dip (positive downward)."""
    a, d = math.radians(azimuth), math.radians(dip)
    return np.array([math.cos(d) * math.sin(a), math.cos(d) * math.cos(a), -math.sin(d)])


def to_azimuth_dip(t: np.ndarray) -> tuple[float, float]:
    t = t / np.linalg.norm(t)
    dip = math.degrees(math.asin(max(-1.0, min(1.0, -t[2]))))
    if abs(t[0]) < 1e-12 and abs(t[1]) < 1e-12:
        return 0.0, dip
    az = math.degrees(math.atan2(t[0], t[1])) % 360.0
    return az, dip


def convert_dip(value: float, convention: str) -> float:
    """Convert a source dip to the canonical positive-downward dip."""
    if convention == "positive_down":
        return float(value)
    if convention == "negative_down":
        return -float(value)
    if convention == "inclination_from_vertical":
        # 0 = vertical down, 90 = horizontal, 180 = vertical up
        return 90.0 - float(value)
    raise DesurveyError(f"Unknown dip convention {convention!r}")


def _rf(beta: float) -> float:
    return 1.0 if beta < 1e-9 else (2.0 / beta) * math.tan(beta / 2.0)


def _slerp(t1: np.ndarray, t2: np.ndarray, beta: float, f: float) -> np.ndarray:
    if beta < 1e-9:
        v = t1 + f * (t2 - t1)
        return v / np.linalg.norm(v)
    s = math.sin(beta)
    return (math.sin((1 - f) * beta) * t1 + math.sin(f * beta) * t2) / s


@dataclass
class Desurveyed:
    collar: np.ndarray
    md: np.ndarray  # station depths (including the collar station at 0)
    tangents: np.ndarray  # (n, 3)
    positions: np.ndarray  # (n, 3)
    total_depth: float
    warnings: list[str] = field(default_factory=list)
    dogleg_severity: list[float] = field(default_factory=list)  # deg / 30 m per segment

    def _segment(self, md: float) -> int:
        i = int(np.searchsorted(self.md, md, side="right") - 1)
        return max(0, min(i, len(self.md) - 2)) if len(self.md) > 1 else 0

    def at(self, md: float) -> tuple[np.ndarray, np.ndarray]:
        """Position and tangent at measured depth ``md`` (beyond the last station: straight tangent line)."""
        if md < 0:
            raise DesurveyError("Measured depth must be >= 0")
        if len(self.md) == 1 or md >= self.md[-1]:
            t = self.tangents[-1]
            return self.positions[-1] + (md - self.md[-1]) * t, t
        i = self._segment(md)
        m1, m2 = self.md[i], self.md[i + 1]
        t1, t2 = self.tangents[i], self.tangents[i + 1]
        beta = math.acos(max(-1.0, min(1.0, float(t1 @ t2))))
        f = (md - m1) / (m2 - m1)
        tf = _slerp(t1, t2, beta, f)
        p = self.positions[i] + ((md - m1) / 2.0) * (t1 + tf) * _rf(f * beta)
        return p, tf

    def positions_at(self, mds) -> np.ndarray:
        return np.array([self.at(float(m))[0] for m in mds])

    def trace(self, step: float = 5.0) -> tuple[np.ndarray, np.ndarray]:
        """Sampled trace (md, xyz) including every survey station and the total depth."""
        pts = set(np.round(self.md, 9).tolist())
        pts.update(np.arange(0.0, self.total_depth, step).tolist())
        pts.add(float(self.total_depth))
        mds = np.array(sorted(m for m in pts if 0 <= m <= self.total_depth + 1e-9))
        return mds, self.positions_at(mds)


def desurvey(
    collar: tuple[float, float, float],
    surveys: list[tuple[float, float, float]],
    total_depth: float,
    *,
    default_orientation: tuple[float, float] | None = None,
    dls_warn: float = 5.0,
) -> Desurveyed:
    """Minimum-curvature desurvey.

    ``surveys``: (md, azimuth, dip positive-down). Rules (each reported as a warning):
      * no surveys: use ``default_orientation`` (collar azimuth/dip); if absent, assume vertical;
      * first survey below 0 m: the collar orientation is taken from the first survey;
      * beyond the last survey: straight line along the last tangent to total depth.
    """
    warnings: list[str] = []
    if not (total_depth > 0 and math.isfinite(total_depth)):
        raise DesurveyError("Total depth must be a positive number")
    rows = sorted(surveys, key=lambda r: r[0])
    for md, az, dip in rows:
        if not all(math.isfinite(v) for v in (md, az, dip)):
            raise DesurveyError("Survey contains missing values")
        if md < 0:
            raise DesurveyError(f"Negative survey depth {md}")
        if not 0 <= az <= 360:
            raise DesurveyError(f"Azimuth {az} outside [0, 360]")
        if not -90 <= dip <= 90:
            raise DesurveyError(f"Dip {dip} outside [-90, 90]")
    mds = [r[0] for r in rows]
    if len(set(mds)) != len(mds):
        raise DesurveyError("Duplicate survey depths")
    if not rows:
        if default_orientation is not None:
            rows = [(0.0, default_orientation[0], default_orientation[1])]
            warnings.append("No survey: collar azimuth/dip used for the whole hole (straight).")
        else:
            rows = [(0.0, 0.0, 90.0)]
            warnings.append("No survey and no collar orientation: hole assumed VERTICAL.")
    if rows[0][0] > 0:
        warnings.append(f"First survey at {rows[0][0]:g} m: orientation from 0 m taken from it.")
        rows = [(0.0, rows[0][1], rows[0][2])] + rows
    if rows[-1][0] > total_depth + 1e-9:
        warnings.append(f"Survey at {rows[-1][0]:g} m is deeper than the total depth {total_depth:g} m.")
    elif rows[-1][0] < total_depth * 0.5 and len(rows) > 1:
        warnings.append(f"Last survey at {rows[-1][0]:g} m; extrapolated straight to {total_depth:g} m.")
    md = np.array([r[0] for r in rows], dtype=float)
    tang = np.array([direction(r[1], r[2]) for r in rows])
    pos = np.zeros((len(rows), 3))
    pos[0] = np.asarray(collar, dtype=float)
    dls = []
    for i in range(len(rows) - 1):
        t1, t2 = tang[i], tang[i + 1]
        c = max(-1.0, min(1.0, float(t1 @ t2)))
        beta = math.acos(c)
        if beta > math.radians(179):
            raise DesurveyError(f"Dogleg of {math.degrees(beta):.1f} deg between {md[i]:g} and {md[i + 1]:g} m is not physical")
        dmd = md[i + 1] - md[i]
        pos[i + 1] = pos[i] + (dmd / 2.0) * (t1 + t2) * _rf(beta)
        sev = math.degrees(beta) * 30.0 / dmd
        dls.append(sev)
        if sev > dls_warn:
            warnings.append(f"Dogleg severity {sev:.1f} deg/30 m between {md[i]:g} and {md[i + 1]:g} m (> {dls_warn:g}).")
    return Desurveyed(np.asarray(collar, float), md, tang, pos, float(total_depth), warnings, dls)


# ---------------------------------------------------------------- interval validation


def check_intervals(
    rows: list[tuple[str, float, float]], total_depths: dict[str, float], tol: float = 1e-6, full_coverage: bool = False
) -> list[dict]:
    """Validate (hole_id, from, to) rows of one interval table.

    Reports orphan holes, invalid from/to, intervals beyond total depth, overlaps and gaps.
    ``full_coverage`` (e.g. lithology logs): gaps, including 0 m to the first interval and the last
    interval to total depth, are warnings. Otherwise (sampling tables such as assays) internal gaps
    are reported with level "info" because unsampled intervals are normal.
    """
    issues: list[dict] = []
    by: dict[str, list[tuple[float, float, int]]] = {}
    for k, (h, f, t) in enumerate(rows):
        if h not in total_depths:
            issues.append({"rule": "orphan", "hole_id": h, "row": k, "message": f"Hole {h} has no collar"})
            continue
        if f is None or t is None or not (math.isfinite(f) and math.isfinite(t)):
            issues.append({"rule": "missing", "hole_id": h, "row": k, "message": "from/to missing"})
            continue
        if f < 0 or t <= f:
            issues.append({"rule": "from_to", "hole_id": h, "row": k, "from": f, "to": t, "message": f"Invalid interval {f:g}-{t:g} m"})
            continue
        if t > total_depths[h] + tol:
            issues.append({"rule": "beyond_td", "hole_id": h, "row": k, "from": f, "to": t,
                           "message": f"Interval {f:g}-{t:g} m extends beyond total depth {total_depths[h]:g} m"})
        by.setdefault(h, []).append((f, t, k))
    for h, iv in by.items():
        iv.sort()
        for (f1, t1, k1), (f2, t2, k2) in zip(iv, iv[1:]):
            if f2 < t1 - tol:
                issues.append({"rule": "overlap", "hole_id": h, "row": k2, "from": f2, "to": t2,
                               "message": f"{f2:g}-{t2:g} m overlaps {f1:g}-{t1:g} m"})
            elif f2 > t1 + tol:
                issues.append({"rule": "gap", "level": "warning" if full_coverage else "info", "hole_id": h, "row": k2,
                               "from": t1, "to": f2, "message": f"Gap {t1:g}-{f2:g} m"})
        if full_coverage:
            if iv[0][0] > tol:
                issues.append({"rule": "gap", "level": "warning", "hole_id": h, "row": iv[0][2], "from": 0.0, "to": iv[0][0],
                               "message": f"Not logged from 0 to {iv[0][0]:g} m"})
            end = max(t for _, t, _ in iv)
            if end < total_depths[h] - tol:
                issues.append({"rule": "gap", "level": "warning", "hole_id": h, "row": iv[-1][2], "from": end, "to": total_depths[h],
                               "message": f"Not logged from {end:g} m to total depth {total_depths[h]:g} m"})
    for i in issues:
        i.setdefault("level", "error" if i["rule"] in ("orphan", "missing", "from_to", "overlap") else "warning")
    return issues
