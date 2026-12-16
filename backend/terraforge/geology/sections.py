"""Geological cross-section geometry (pure functions, no database).

Section coordinate system
-------------------------
A section is defined by a polyline A -> A' (vertices in a *projected* CRS, metres) and a
half-width ``w`` (projection corridor). Every point (x, y) of the map is located by:

* chainage ``d`` — distance along the polyline from A to the foot of the perpendicular
  on the nearest segment (metres);
* offset ``o`` — signed perpendicular distance to that segment (metres).
  **Positive offset = left of the direction A -> A'.** With A drawn on the left of the
  section view, the viewer stands on the right-hand side of the line, so a positive offset
  means the object lies *behind* the section plane.

Objects with ``|o| > w`` or whose perpendicular foot falls before A or after A' are outside
the corridor and are not projected.

Projection onto the section plane is orthogonal (along the segment normal), elevations are
kept unchanged. Projected objects keep their offset so that the viewer can show it; they are
never presented as lying on the section line.

Apparent dip
------------
For a plane with dip direction ``dd`` and true dip ``delta`` cut by a vertical section of
azimuth ``alpha`` (direction A -> A' of the segment), the apparent dip is::

    tan(delta_app) = tan(delta) * cos(alpha - dd)

positive when the trace dips towards A' (Ragan, 2009, §2). Azimuths must be referred to the
same north as the section azimuth; the section azimuth is a *grid* azimuth of the section CRS,
so true-north measurements are rotated by the grid azimuth of true north (meridian
convergence) at the measurement location before computing the apparent dip.

For a line (trend ``t``, plunge ``p``) the projection onto the section plane has the apparent
plunge::

    tan(p_app) = tan(p) / |cos(t - alpha)|

with sign positive towards A'; the angle between the line and the section plane,
``asin(|cos p * sin(t - alpha)|)``, is reported so that strongly oblique lines are recognisable.

Vertical exaggeration
---------------------
Display only. A line of true slope angle ``theta`` appears with angle
``atan(VE * tan(theta))``; all stored geometry (topography, interpretation) is in true metres.

References
----------
Ragan, D.M. (2009). Structural Geology: An Introduction to Geometrical Techniques, 4th ed.
  Cambridge University Press. Chapters 2 (apparent dip) and 6 (lines).
Groshong, R.H. (2006). 3-D Structural Geology, 2nd ed. Springer. Chapter 7 (cross-sections,
  projection of data onto the section plane, vertical exaggeration).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


class SectionError(ValueError):
    pass


@dataclass
class Located:
    d: np.ndarray  # chainage (m)
    offset: np.ndarray  # signed perpendicular offset (m), positive = left of A->A'
    segment: np.ndarray  # index of the nearest segment
    inside_ends: np.ndarray  # False when the perpendicular foot falls before A or after A'


@dataclass
class SectionLine:
    xy: np.ndarray  # (n, 2) vertices, projected metres
    chainage: np.ndarray = field(init=False)  # (n,) chainage of each vertex
    azimuth: np.ndarray = field(init=False)  # (n-1,) grid azimuth of each segment, degrees [0, 360)
    _u: np.ndarray = field(init=False, repr=False)  # unit direction per segment
    _len: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        xy = np.asarray(self.xy, dtype=float)
        if xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < 2:
            raise SectionError("A section line needs at least two vertices (x, y)")
        if not np.all(np.isfinite(xy)):
            raise SectionError("Section vertices must be finite numbers")
        seg = np.diff(xy, axis=0)
        ln = np.hypot(seg[:, 0], seg[:, 1])
        if np.any(ln < 1e-6):
            raise SectionError("Section line has repeated vertices (zero-length segment)")
        self.xy = xy
        self._len = ln
        self._u = seg / ln[:, None]
        self.chainage = np.concatenate([[0.0], np.cumsum(ln)])
        self.azimuth = np.degrees(np.arctan2(self._u[:, 0], self._u[:, 1])) % 360.0

    @property
    def length(self) -> float:
        return float(self.chainage[-1])

    @property
    def n_segments(self) -> int:
        return len(self._len)

    def locate(self, x, y) -> Located:
        """Chainage/offset of points (vectorised) relative to the nearest segment."""
        px = np.atleast_1d(np.asarray(x, dtype=float))
        py = np.atleast_1d(np.asarray(y, dtype=float))
        n = len(px)
        best_dist = np.full(n, np.inf)
        best_d = np.zeros(n)
        best_o = np.zeros(n)
        best_s = np.zeros(n, dtype=int)
        best_inside = np.zeros(n, dtype=bool)
        last = self.n_segments - 1
        for i in range(self.n_segments):
            x0, y0 = self.xy[i]
            ux, uy = self._u[i]
            rx, ry = px - x0, py - y0
            t = rx * ux + ry * uy  # along-segment distance
            o = ux * ry - uy * rx  # cross product: positive = left
            tc = np.clip(t, 0.0, self._len[i])
            dist = np.hypot(rx - tc * ux, ry - tc * uy)
            inside = np.ones(n, dtype=bool)
            if i == 0:
                inside &= t >= -1e-9
            if i == last:
                inside &= t <= self._len[i] + 1e-9
            better = dist < best_dist - 1e-12
            best_dist = np.where(better, dist, best_dist)
            best_d = np.where(better, self.chainage[i] + tc, best_d)
            best_o = np.where(better, np.where(np.abs(t - tc) < 1e-9, o, np.sign(o) * dist), best_o)
            best_s = np.where(better, i, best_s)
            best_inside = np.where(better, inside, best_inside)
        return Located(best_d, best_o, best_s, best_inside)

    def segment_at(self, d: float) -> int:
        i = int(np.searchsorted(self.chainage, d, side="right") - 1)
        return max(0, min(i, self.n_segments - 1))

    def point_at(self, d) -> np.ndarray:
        """Map (x, y) of chainage values (vectorised; clamped to [0, L])."""
        dd = np.clip(np.atleast_1d(np.asarray(d, dtype=float)), 0.0, self.length)
        seg = np.clip(np.searchsorted(self.chainage, dd, side="right") - 1, 0, self.n_segments - 1)
        s = dd - self.chainage[seg]
        return self.xy[seg] + s[:, None] * self._u[seg]

    def sample_chainages(self, step: float, max_samples: int = 5000) -> np.ndarray:
        """Regular chainages every ``step`` metres, including every vertex and A'."""
        if not (step > 0 and math.isfinite(step)):
            raise SectionError("Profile step must be positive")
        if self.length / step > max_samples:
            step = self.length / max_samples
        pts = set(np.round(np.arange(0.0, self.length, step), 9).tolist())
        pts.update(np.round(self.chainage, 9).tolist())
        return np.array(sorted(pts))


# ------------------------------------------------------------------ orientations


def apparent_dip(dip_direction: float, dip: float, section_azimuth: float) -> float:
    """Signed apparent dip (degrees): positive = trace dips towards A' (increasing chainage)."""
    if not 0 <= dip <= 90:
        raise SectionError(f"Dip {dip} outside [0, 90]")
    if dip == 90:
        return 90.0  # vertical plane appears vertical in any section it is not parallel to
    return math.degrees(math.atan(math.tan(math.radians(dip)) * math.cos(math.radians(section_azimuth - dip_direction))))


def strike_section_angle(dip_direction: float, section_azimuth: float) -> float:
    """Acute angle (degrees) between the strike of a plane and the section line (90 = section along dip)."""
    strike = (dip_direction - 90.0) % 180.0
    a = abs((section_azimuth % 180.0) - strike) % 180.0
    return min(a, 180.0 - a)


def apparent_plunge(trend: float, plunge: float, section_azimuth: float) -> tuple[float, float]:
    """(apparent plunge in the section plane, angle between line and section plane), degrees.

    Apparent plunge is signed: positive = plunging towards A'. A line perpendicular to the
    section projects as a vertical line (apparent plunge 90).
    """
    if not 0 <= plunge <= 90:
        raise SectionError(f"Plunge {plunge} outside [0, 90]")
    t, p, a = math.radians(trend), math.radians(plunge), math.radians(section_azimuth)
    along = math.cos(p) * math.cos(t - a)
    across = math.cos(p) * math.sin(t - a)
    vert = math.sin(p)
    app = math.degrees(math.atan2(vert, abs(along))) if (abs(along) > 1e-12 or vert > 1e-12) else 0.0
    if along < 0:
        app = -app
    obliquity = math.degrees(math.asin(min(1.0, abs(across))))
    return app, obliquity


def displayed_angle(angle_deg: float, ve: float) -> float:
    """Angle as drawn with vertical exaggeration ``ve`` (sign preserved)."""
    if ve <= 0:
        raise SectionError("Vertical exaggeration must be positive")
    if abs(angle_deg) >= 90:
        return angle_deg
    return math.degrees(math.atan(ve * math.tan(math.radians(angle_deg))))


def grid_azimuth_of_true_north(transformer_from_lonlat, lon, lat, dlat: float = 1e-5) -> np.ndarray:
    """Grid azimuth (degrees) of the true-north direction at (lon, lat) in a projected CRS.

    Computed numerically from the projected displacement of a small step along the meridian,
    so it does not depend on any sign convention of the meridian convergence. A direction with
    true azimuth ``a`` has grid azimuth ``a + g``.
    """
    lon = np.atleast_1d(np.asarray(lon, dtype=float))
    lat = np.atleast_1d(np.asarray(lat, dtype=float))
    lat2 = np.where(lat + dlat > 90, lat - dlat, lat + dlat)
    x1, y1 = transformer_from_lonlat.transform(lon, lat)
    x2, y2 = transformer_from_lonlat.transform(lon, lat2)
    g = np.degrees(np.arctan2(np.asarray(x2) - x1, np.asarray(y2) - y1))
    g = np.where(lat2 < lat, g + 180.0, g)
    return ((g + 180.0) % 360.0) - 180.0


# ------------------------------------------------------------------ raster sampling


def bilinear(arr: np.ndarray, valid: np.ndarray, col: np.ndarray, row: np.ndarray) -> np.ndarray:
    """Bilinear interpolation at fractional pixel-centre coordinates.

    ``col``/``row`` are in pixel-centre units (0 = centre of the first pixel). Points within half
    a pixel of the raster edge are clamped to the edge pixels; points outside the raster or whose
    neighbourhood touches an invalid (NoData) cell return NaN — gaps are never filled.
    """
    h, w = arr.shape
    col = np.asarray(col, dtype=float)
    row = np.asarray(row, dtype=float)
    out = np.full(col.shape, np.nan)
    ok = (col >= -0.5) & (col <= w - 0.5) & (row >= -0.5) & (row <= h - 0.5) & np.isfinite(col) & np.isfinite(row)
    if not ok.any():
        return out
    c = np.clip(col[ok], 0, w - 1)
    r = np.clip(row[ok], 0, h - 1)
    c0 = np.clip(np.floor(c).astype(int), 0, max(w - 2, 0))
    r0 = np.clip(np.floor(r).astype(int), 0, max(h - 2, 0))
    c1 = np.minimum(c0 + 1, w - 1)
    r1 = np.minimum(r0 + 1, h - 1)
    fc = c - c0
    fr = r - r0
    v00, v01, v10, v11 = arr[r0, c0], arr[r0, c1], arr[r1, c0], arr[r1, c1]
    good = valid[r0, c0] & valid[r0, c1] & valid[r1, c0] & valid[r1, c1]
    val = (v00 * (1 - fc) * (1 - fr) + v01 * fc * (1 - fr) + v10 * (1 - fc) * fr + v11 * fc * fr)
    res = np.where(good, val, np.nan)
    out[ok] = res
    return out


# ------------------------------------------------------------------ interpretation


INTERP_KINDS = {"line", "polygon"}
INTERP_ROLES = {"contact", "fault", "unit", "horizon", "other"}


def validate_interpretation(features: list[dict], length: float) -> list[str]:
    """Validate interpretation features (section coordinates d, z in true metres). Returns warnings."""
    warnings: list[str] = []
    ids = set()
    for i, f in enumerate(features):
        fid = f.get("id")
        if not isinstance(fid, str) or not fid or len(fid) > 64:
            raise SectionError(f"Feature {i}: id must be a non-empty string")
        if fid in ids:
            raise SectionError(f"Duplicate feature id {fid}")
        ids.add(fid)
        if f.get("kind") not in INTERP_KINDS:
            raise SectionError(f"Feature {fid}: kind must be one of {sorted(INTERP_KINDS)}")
        if f.get("role") not in INTERP_ROLES:
            raise SectionError(f"Feature {fid}: role must be one of {sorted(INTERP_ROLES)}")
        coords = f.get("coords")
        if not isinstance(coords, list):
            raise SectionError(f"Feature {fid}: coords must be a list of [d, z]")
        need = 2 if f["kind"] == "line" else 3
        if len(coords) < need:
            raise SectionError(f"Feature {fid}: a {f['kind']} needs at least {need} vertices")
        for c in coords:
            if not (isinstance(c, list) and len(c) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in c)):
                raise SectionError(f"Feature {fid}: invalid vertex {c!r}")
        ds = [c[0] for c in coords]
        if min(ds) < -1e-6 or max(ds) > length + 1e-6:
            warnings.append(f"Feature {fid} extends beyond the section ends (0–{length:.1f} m)")
        if f["kind"] == "polygon":
            from shapely.geometry import Polygon

            if not Polygon(coords).is_valid:
                warnings.append(f"Polygon {fid} is not a valid simple polygon (self-intersection)")
        if not isinstance(f.get("properties", {}), dict):
            raise SectionError(f"Feature {fid}: properties must be an object")
    return warnings


def section_to_world(line: SectionLine, coords: list[list[float]]) -> list[list[float]]:
    """(d, z) section coordinates -> (x, y, z) in the section CRS."""
    arr = np.asarray(coords, dtype=float)
    xy = line.point_at(arr[:, 0])
    return [[float(x), float(y), float(z)] for (x, y), z in zip(xy, arr[:, 1])]


# ------------------------------------------------------------------ ties between sections

def line_intersections(a, b, tol: float = 1e-6) -> tuple[list[tuple[float, float]], bool]:
    """Points where polylines ``a`` and ``b`` ((n, 2) arrays in the same projected CRS) cross.

    Exact segment-by-segment intersection. A crossing at a shared vertex is returned once. When the
    lines share a collinear stretch, no point is defined there; ``overlap`` is then True.
    """
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    p, r = a[:-1, None, :], np.diff(a, axis=0)[:, None, :]
    q, s = b[None, :-1, :], np.diff(b, axis=0)[None, :, :]
    den = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
    qp = q - p
    cross_qp_s = qp[..., 0] * s[..., 1] - qp[..., 1] * s[..., 0]
    cross_qp_r = qp[..., 0] * r[..., 1] - qp[..., 1] * r[..., 0]
    scale = np.hypot(r[..., 0], r[..., 1]) * np.hypot(s[..., 0], s[..., 1])
    parallel = np.abs(den) <= 1e-12 * scale
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(parallel, np.nan, cross_qp_s / den)
        u = np.where(parallel, np.nan, cross_qp_r / den)
    la = np.hypot(r[..., 0], r[..., 1])
    lb = np.hypot(s[..., 0], s[..., 1])
    ok = (~parallel) & (t >= -tol / la) & (t <= 1 + tol / la) & (u >= -tol / lb) & (u <= 1 + tol / lb)
    pts: list[tuple[float, float]] = []
    for i, j in zip(*np.nonzero(ok)):
        x, y = p[i, 0] + t[i, j] * r[i, 0]
        if not any(math.hypot(x - x0, y - y0) <= max(tol, 1e-6) * 10 for x0, y0 in pts):
            pts.append((float(x), float(y)))
    # collinear overlap: parallel segments on the same line whose extents overlap
    coll = parallel & (np.abs(cross_qp_r) <= 1e-9 * np.maximum(la, 1.0) ** 2)
    overlap = False
    for i, j in zip(*np.nonzero(coll)):
        ua = r[i, 0] / la[i, 0]  # unit direction of segment i of a
        t0 = float(qp[i, j] @ ua)  # positions of b's segment ends along it
        t1 = t0 + float(s[0, j] @ ua)
        if max(min(t0, t1), 0.0) < min(max(t0, t1), float(la[i, 0])) - tol:
            overlap = True
            break
    pts.sort(key=lambda xy: (xy[0], xy[1]))
    return pts, overlap


def z_crossings(coords, d: float, tol: float = 1e-6) -> list[float]:
    """Elevations at which a polyline in section coordinates ``[[d, z], ...]`` meets the vertical at
    chainage ``d`` (each crossing once; a vertex exactly on the vertical counts once)."""
    out: list[float] = []
    c = np.asarray(coords, dtype=float)
    for (d1, z1), (d2, z2) in zip(c[:-1], c[1:]):
        lo, hi = min(d1, d2), max(d1, d2)
        if d < lo - tol or d > hi + tol:
            continue
        if hi - lo <= tol:  # vertical segment on the tie line: both ends
            vals = [z1, z2]
        else:
            vals = [z1 + (z2 - z1) * (d - d1) / (d2 - d1)]
        for v in vals:
            if not any(abs(v - w) <= 1e-6 for w in out):
                out.append(float(v))
    return sorted(out, reverse=True)


TIE_ROLES = ("contact", "fault", "horizon", "other")


def _tie_key(f: dict) -> tuple[str, str] | None:
    if f.get("kind") != "line" or f.get("role") not in TIE_ROLES:
        return None
    pr = f.get("properties") or {}
    name = str(pr.get("label") or "").strip() or str(pr.get("unit_code") or "").strip()
    return (f["role"], name) if name else None


def misties(feats_a: list[dict], feats_b: list[dict], d_a: float, d_b: float) -> list[dict]:
    """Compare two sections' interpreted lines at their tie (the vertical shared by both sections).

    Lines are matched by role and name (label, else unit code); unnamed lines and polygons are not
    compared. For each name, the elevations where the lines cross the tie vertical on each section are
    listed; ``dz`` = z(B) - z(A) is given when there is exactly one crossing on each side.
    """
    za: dict[tuple[str, str], list[float]] = {}
    zb: dict[tuple[str, str], list[float]] = {}
    for feats, d, acc in ((feats_a, d_a, za), (feats_b, d_b, zb)):
        for f in feats:
            k = _tie_key(f)
            if k is None:
                continue
            acc.setdefault(k, []).extend(z_crossings(f.get("coords") or [], d))
    rows = []
    for k in sorted(set(za) | set(zb), key=lambda k: (k[1].lower(), k[0])):
        a_, b_ = sorted(za.get(k, []), reverse=True), sorted(zb.get(k, []), reverse=True)
        if not a_ and not b_:
            continue
        rows.append({"role": k[0], "name": k[1], "z_a": a_, "z_b": b_,
                     "dz": (b_[0] - a_[0]) if len(a_) == 1 and len(b_) == 1 else None})
    return rows


__all__ = [
    "SectionError", "SectionLine", "Located", "apparent_dip", "apparent_plunge", "strike_section_angle",
    "displayed_angle", "grid_azimuth_of_true_north", "bilinear", "validate_interpretation", "section_to_world",
    "line_intersections", "z_crossings", "misties", "TIE_ROLES",
]
