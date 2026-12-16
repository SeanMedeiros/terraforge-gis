"""Structural-geology orientation mathematics.

Conventions (explicit; never inferred silently)
-----------------------------------------------
* Azimuths are degrees clockwise from the reference north of the measurement
  (true / magnetic / grid — recorded separately in the data), range [0, 360).
* **Planes** are canonically stored as *dip direction / dip* (``dd``, ``dip``).
  *Strike* is accepted only with an explicit convention:
  - ``strike_rhr``: right-hand rule — the dip direction is strike + 90°;
  - quadrant notation (e.g. ``N30E 45SE``) where the dip quadrant resolves the ambiguity.
* **Lines** are *trend / plunge*, plunge positive downwards, [0, 90].
* Vectors use a right-handed North-East-Down frame (x = north, y = east, z = down).
  Directional data are axial; vectors are reduced to the lower hemisphere.

References
----------
Fisher, R.A. (1953). Dispersion on a sphere. Proc. R. Soc. Lond. A 217, 295-305.
Woodcock, N.H. (1977). Specification of fabric shapes using an eigenvalue method.
  GSA Bulletin 88, 1231-1236.
Allmendinger, R.W., Cardozo, N., Fisher, D.M. (2012). Structural Geology Algorithms:
  Vectors and Tensors. Cambridge University Press.
Ragan, D.M. (2009). Structural Geology: An Introduction to Geometrical Techniques, 4th ed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

EPS = 1e-12


class OrientationError(ValueError):
    pass


# ---------------------------------------------------------------- validation


def check_azimuth(v: float, name: str = "azimuth") -> float:
    if v is None or not math.isfinite(v):
        raise OrientationError(f"{name} is missing or not finite")
    if v < 0 or v > 360:
        raise OrientationError(f"{name} {v} outside [0, 360]")
    return 0.0 if v == 360 else float(v)


def check_inclination(v: float, name: str = "dip") -> float:
    if v is None or not math.isfinite(v):
        raise OrientationError(f"{name} is missing or not finite")
    if v < 0 or v > 90:
        raise OrientationError(f"{name} {v} outside [0, 90]")
    return float(v)


def norm_az(a: float) -> float:
    a = math.fmod(a, 360.0)
    if a < 0:
        a += 360.0
    return 0.0 if abs(a - 360.0) < 1e-9 else a


# ---------------------------------------------------------------- planes


def strike_rhr_to_dip_direction(strike: float) -> float:
    return norm_az(check_azimuth(strike, "strike") + 90.0)


def dip_direction_to_strike_rhr(dd: float) -> float:
    return norm_az(check_azimuth(dd, "dip direction") - 90.0)


_QUAD = re.compile(r"^\s*([NS])\s*(\d+(?:\.\d+)?)\s*([EW])\s*$", re.I)
_DIPQ = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(N|S|E|W|NE|NW|SE|SW)\s*$", re.I)
_QUAD_AZ = {"N": 0.0, "NE": 45.0, "E": 90.0, "SE": 135.0, "S": 180.0, "SW": 225.0, "W": 270.0, "NW": 315.0}


def parse_quadrant_bearing(s: str) -> float:
    """'N30E' -> 30, 'N30W' -> 330, 'S30E' -> 150, 'S30W' -> 210."""
    m = _QUAD.match(s)
    if not m:
        raise OrientationError(f"Not a quadrant bearing: {s!r}")
    ns, ang, ew = m.group(1).upper(), float(m.group(2)), m.group(3).upper()
    if ang > 90:
        raise OrientationError(f"Quadrant angle {ang} > 90 in {s!r}")
    if ns == "N":
        return norm_az(ang if ew == "E" else 360 - ang)
    return norm_az(180 - ang if ew == "E" else 180 + ang)


def _ang_diff(a: float, b: float) -> float:
    d = abs(norm_az(a) - norm_az(b)) % 360
    return min(d, 360 - d)


def plane_from_strike_and_dip_quadrant(strike_az: float, dip_str: str) -> tuple[float, float]:
    """Strike azimuth (either end) + dip with quadrant ('45SE') -> (dip direction, dip).

    The dip direction is the strike normal (strike ± 90) lying in the stated quadrant.
    """
    m = _DIPQ.match(dip_str)
    if not m:
        raise OrientationError(f"Dip must be like '45SE', got {dip_str!r}")
    dip = check_inclination(float(m.group(1)))
    q = _QUAD_AZ[m.group(2).upper()]
    c1, c2 = norm_az(strike_az + 90), norm_az(strike_az - 90)
    d1, d2 = _ang_diff(c1, q), _ang_diff(c2, q)
    if abs(d1 - d2) < 1e-9:
        raise OrientationError(f"Dip quadrant {m.group(2)} does not resolve the strike ambiguity for strike {strike_az}")
    # A diagonal quadrant (NE, SE, ...) is a 90-degree sector; a cardinal letter (N, E, ...) a half-circle.
    tol = 45.0 if len(m.group(2)) == 2 else 90.0
    if min(d1, d2) > tol + 1e-9 or (tol == 90.0 and min(d1, d2) >= 90.0):
        raise OrientationError(f"Dip quadrant {m.group(2)} is inconsistent with strike {strike_az}")
    return (c1 if d1 < d2 else c2), dip


def parse_plane(text: str) -> tuple[float, float]:
    """Parse common notations into (dip direction, dip).

    Accepted: 'N30E 45SE', 'N30E/45SE', '030/45SE' (strike azimuth + dip quadrant),
    'dd:120/45' (dip direction), 'rhr:030/45' (right-hand-rule strike).
    Bare '030/45' is rejected as ambiguous.
    """
    t = text.strip()
    low = t.lower()
    if low.startswith("dd:"):
        a, d = re.split(r"[/\s,]+", t[3:].strip())[:2]
        return check_azimuth(float(a), "dip direction"), check_inclination(float(d))
    if low.startswith("rhr:"):
        a, d = re.split(r"[/\s,]+", t[4:].strip())[:2]
        return strike_rhr_to_dip_direction(float(a)), check_inclination(float(d))
    parts = [p for p in re.split(r"[/\s,]+", t) if p]
    if len(parts) != 2:
        raise OrientationError(f"Cannot parse plane {text!r}")
    s, d = parts
    strike = parse_quadrant_bearing(s) if _QUAD.match(s) else check_azimuth(float(s), "strike")
    if _DIPQ.match(d) and re.search(r"[A-Za-z]", d):
        return plane_from_strike_and_dip_quadrant(strike, d)
    raise OrientationError(
        f"Ambiguous plane {text!r}: give the dip quadrant (e.g. 045/30SE) or prefix with 'dd:' or 'rhr:'"
    )


# ---------------------------------------------------------------- vectors


def line_to_vector(trend: float, plunge: float) -> np.ndarray:
    t, p = math.radians(trend), math.radians(plunge)
    return np.array([math.cos(p) * math.cos(t), math.cos(p) * math.sin(t), math.sin(p)])


def lines_to_vectors(trend: np.ndarray, plunge: np.ndarray) -> np.ndarray:
    t, p = np.radians(trend), np.radians(plunge)
    return np.column_stack([np.cos(p) * np.cos(t), np.cos(p) * np.sin(t), np.sin(p)])


def vector_to_line(v: np.ndarray) -> tuple[float, float]:
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v)
    if n < EPS:
        raise OrientationError("Zero vector has no orientation")
    v = v / n
    if v[2] < 0:
        v = -v
    plunge = math.degrees(math.asin(min(1.0, v[2])))
    if abs(v[0]) < EPS and abs(v[1]) < EPS:
        return 0.0, 90.0
    trend = norm_az(math.degrees(math.atan2(v[1], v[0])))
    if plunge < 1e-9:  # horizontal axial line: report trend in [0, 180)
        plunge = 0.0
        trend = trend % 180.0
    return trend, plunge


def pole_of_plane(dd: float, dip: float) -> tuple[float, float]:
    """Lower-hemisphere pole (trend, plunge) of a plane given by dip direction/dip."""
    dd, dip = check_azimuth(dd, "dip direction"), check_inclination(dip)
    return norm_az(dd + 180.0), 90.0 - dip


def plane_from_pole(trend: float, plunge: float) -> tuple[float, float]:
    trend, plunge = check_azimuth(trend, "trend"), check_inclination(plunge, "plunge")
    return norm_az(trend + 180.0), 90.0 - plunge


def plane_normal(dd: float, dip: float) -> np.ndarray:
    return line_to_vector(*pole_of_plane(dd, dip))


def dip_vector(dd: float, dip: float) -> np.ndarray:
    return line_to_vector(dd, dip)


def strike_vector(dd: float) -> np.ndarray:
    return line_to_vector(norm_az(dd - 90.0), 0.0)


def line_from_rake(dd: float, dip: float, rake: float) -> tuple[float, float]:
    """Line in a plane from its rake (pitch), measured in the plane from the RHR strike
    direction towards the dip direction, 0-180 degrees."""
    if not 0 <= rake <= 180:
        raise OrientationError(f"rake {rake} outside [0, 180]")
    r = math.radians(rake)
    v = math.cos(r) * strike_vector(dd) + math.sin(r) * dip_vector(dd, dip)
    return vector_to_line(v)


def rake_of_line(dd: float, dip: float, trend: float, plunge: float, tol_deg: float = 2.0) -> float:
    """Rake of a line in a plane; raises if the line is not within tol_deg of the plane."""
    n = plane_normal(dd, dip)
    v = line_to_vector(trend, plunge)
    off = math.degrees(math.asin(min(1.0, abs(float(n @ v)))))
    if off > tol_deg:
        raise OrientationError(f"Line is {off:.2f} deg out of the plane (tolerance {tol_deg})")
    s = strike_vector(dd)
    dv = dip_vector(dd, dip)
    r = math.degrees(math.atan2(float(v @ dv), float(v @ s)))
    return r if r >= 0 else r + 180.0


def plane_intersection(dd1: float, dip1: float, dd2: float, dip2: float) -> tuple[float, float]:
    """Intersection line (trend, plunge) of two planes."""
    c = np.cross(plane_normal(dd1, dip1), plane_normal(dd2, dip2))
    if np.linalg.norm(c) < 1e-9:
        raise OrientationError("Planes are parallel; intersection undefined")
    return vector_to_line(c)


def angle_between_lines(t1: float, p1: float, t2: float, p2: float) -> float:
    """Acute angle between two axial lines (degrees)."""
    c = abs(float(line_to_vector(t1, p1) @ line_to_vector(t2, p2)))
    return math.degrees(math.acos(min(1.0, c)))


def apparent_dip(dd: float, dip: float, section_azimuth: float) -> float:
    """Apparent dip (degrees, signed: positive = dipping towards section_azimuth)."""
    return math.degrees(math.atan(math.tan(math.radians(dip)) * math.cos(math.radians(section_azimuth - dd))))


def plane_great_circle(dd: float, dip: float, n: int = 91) -> np.ndarray:
    """Points (trend, plunge) along the lower-hemisphere trace of a plane (rake 0..180)."""
    s, d = strike_vector(dd), dip_vector(dd, dip)
    r = np.radians(np.linspace(0, 180, n))
    v = np.cos(r)[:, None] * s + np.sin(r)[:, None] * d
    out = np.empty((n, 2))
    for i, vi in enumerate(v):
        vi = vi / np.linalg.norm(vi)
        out[i, 1] = math.degrees(math.asin(np.clip(vi[2], -1, 1)))
        out[i, 0] = norm_az(math.degrees(math.atan2(vi[1], vi[0])))
    return out


# ---------------------------------------------------------------- projections


def project(trend: np.ndarray, plunge: np.ndarray, kind: str = "equal_area", radius: float = 1.0) -> np.ndarray:
    """Lower-hemisphere stereographic projection. Returns (x east, y north) in units of ``radius``.

    equal_area (Lambert / Schmidt net): r = R*sqrt(2)*sin((90-p)/2)
    equal_angle (stereographic / Wulff net): r = R*tan((90-p)/2)
    """
    t = np.radians(np.asarray(trend, dtype=float))
    half = np.radians(90.0 - np.asarray(plunge, dtype=float)) / 2.0
    if kind == "equal_area":
        r = radius * math.sqrt(2.0) * np.sin(half)
    elif kind == "equal_angle":
        r = radius * np.tan(half)
    else:
        raise OrientationError(f"Unknown projection {kind}")
    return np.column_stack([r * np.sin(t), r * np.cos(t)])


# ---------------------------------------------------------------- statistics


@dataclass
class FisherStats:
    n: int
    mean_trend: float
    mean_plunge: float
    resultant_length: float
    mean_resultant_length: float
    kappa: float | None
    alpha95: float | None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _align_axial(v: np.ndarray) -> np.ndarray:
    """Flip axial vectors into a common hemisphere around the principal eigenvector."""
    t = v.T @ v
    w, e = np.linalg.eigh(t)
    e1 = e[:, np.argmax(w)]
    s = np.sign(v @ e1)
    s[s == 0] = 1
    return v * s[:, None]


def fisher_stats(v: np.ndarray, axial: bool = True, p: float = 0.05) -> FisherStats:
    """Fisher (1953) mean, concentration and alpha95 cone for unit vectors (N x 3)."""
    v = np.asarray(v, dtype=float)
    n = len(v)
    if n == 0:
        raise OrientationError("No data")
    v = v / np.linalg.norm(v, axis=1)[:, None]
    if axial:
        v = _align_axial(v)
    s = v.sum(axis=0)
    r = float(np.linalg.norm(s))
    mt, mp = vector_to_line(s)
    kappa = alpha = None
    if n >= 2:
        if n - r > 1e-12:
            kappa = (n - 1) / (n - r)
            cos_a = 1.0 - (n - r) / r * ((1.0 / p) ** (1.0 / (n - 1)) - 1.0)
            alpha = math.degrees(math.acos(max(-1.0, min(1.0, cos_a))))
        else:
            kappa, alpha = math.inf, 0.0
    return FisherStats(n, mt, mp, r, r / n, kappa, alpha)


@dataclass
class EigenStats:
    n: int
    eigenvalues: list[float]  # normalised, S1 >= S2 >= S3, sum = 1
    eigenvectors: list[tuple[float, float]]  # (trend, plunge) for e1, e2, e3
    K: float | None  # Woodcock shape: ln(S1/S2)/ln(S2/S3); >1 cluster, <1 girdle
    C: float | None  # Woodcock strength: ln(S1/S3)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def orientation_tensor(v: np.ndarray) -> EigenStats:
    v = np.asarray(v, dtype=float)
    n = len(v)
    if n < 2:
        raise OrientationError("At least 2 orientations are required for eigen analysis")
    v = v / np.linalg.norm(v, axis=1)[:, None]
    t = (v.T @ v) / n
    w, e = np.linalg.eigh(t)
    order = np.argsort(w)[::-1]
    w, e = w[order], e[:, order]
    w = np.clip(w, 0, None)
    vecs = [vector_to_line(e[:, i]) for i in range(3)]
    K: float | None
    C: float | None
    tiny = 1e-12
    if w[2] > tiny:
        C = math.log(w[0] / w[2])
        denom = math.log(w[1] / w[2])
        K = math.log(w[0] / w[1]) / denom if abs(denom) > 1e-15 else math.inf
    elif w[1] > tiny:  # perfect girdle: limit K -> 0, C -> inf
        K, C = 0.0, math.inf
    else:  # all vectors parallel: perfect cluster
        K, C = math.inf, math.inf
    return EigenStats(n, [float(x) for x in w], vecs, K, C)


# ---------------------------------------------------------------- Bingham distribution


_GL_U, _GL_W = np.polynomial.legendre.leggauss(160)  # nodes on [-1, 1] for the integral over the cosine of colatitude


def bingham_moments(k1: float, k2: float) -> tuple[float, float, float]:
    """Normalising constant c(k1, k2) of the Bingham density exp(k1 x1² + k2 x2²) on the unit sphere (k3 = 0), and the
    moments E[x1²], E[x2²].

    With x3 = u and the azimuth phi in the x1-x2 plane, the integral over phi has a closed form in modified Bessel
    functions: with a = (1 - u²) k1, b = (1 - u²) k2, d = (a - b) / 2,
    int exp(a cos² + b sin²) dphi = 2 pi e^{(a+b)/2} I0(d), int cos² … = pi e^{(a+b)/2} (I0(d) + I1(d)),
    int sin² … = pi e^{(a+b)/2} (I0(d) - I1(d)). The remaining integral over u uses Gauss-Legendre quadrature.
    Exponentially scaled Bessel functions keep it finite for large |k|.
    """
    from scipy.special import ive

    u, w = _GL_U, _GL_W
    s2 = 1.0 - u * u
    a, b = s2 * k1, s2 * k2
    d = (a - b) / 2.0
    scale = np.exp((a + b) / 2.0 + np.abs(d))  # e^{(a+b)/2} times the scaling of ive
    i0, i1 = ive(0, d), ive(1, d)
    c = float(np.sum(w * 2 * math.pi * scale * i0))
    m1 = float(np.sum(w * math.pi * scale * (i0 + i1) * s2)) / c
    m2 = float(np.sum(w * math.pi * scale * (i0 - i1) * s2)) / c
    return c, m1, m2


def bingham_fit(tau1: float, tau2: float) -> tuple[float, float]:
    """Maximum-likelihood Bingham concentrations (k1 <= k2 <= 0, k3 = 0) for the two smallest normalised eigenvalues
    tau1 <= tau2 of the orientation tensor (Bingham 1974): the solution of E[x1²] = tau1, E[x2²] = tau2, found by
    minimising the convex negative log-likelihood ln c(k) - k1 tau1 - k2 tau2."""
    from scipy.optimize import minimize

    if not (0 < tau1 <= tau2 <= 1.0 / 2.0 + 1e-12 and tau1 + tau2 < 1):
        raise OrientationError("Eigenvalues outside the range of a Bingham fit")

    def f(k):
        c, m1, m2 = bingham_moments(k[0], k[1])
        return math.log(c) - k[0] * tau1 - k[1] * tau2, np.array([m1 - tau1, m2 - tau2])

    r = minimize(f, x0=np.array([-1.0, -0.5]), jac=True, method="L-BFGS-B", bounds=[(-5000.0, 0.0), (-5000.0, 0.0)],
                 options={"ftol": 1e-15, "gtol": 1e-12, "maxiter": 500})
    k1, k2 = float(r.x[0]), float(r.x[1])
    return (k1, k2) if k1 <= k2 else (k2, k1)


@dataclass
class BinghamStats:
    n: int
    eigenvalues: list[float]  # tau, ascending: tau1 <= tau2 <= tau3
    axes: list[tuple[float, float]]  # (trend, plunge) of the eigenvectors in the same order
    k: list[float]  # concentrations k1 <= k2 <= k3 = 0
    confidence: float
    ellipses: list[dict]  # per axis: semi-angles (deg) toward the other two axes, or None when undefined

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def bingham_stats(v: np.ndarray, p: float = 0.05) -> BinghamStats:
    """Bingham fit and large-sample confidence regions of the three eigenvectors (Bingham 1974; Fisher, Lewis &
    Embleton 1987, §6.3).

    The angular standard deviation of eigenvector i toward eigenvector j is sqrt(1 / (2 n (k_i - k_j)(tau_i - tau_j)));
    the (1 - p) region is the ellipse whose semi-axes are these times sqrt(chi²_2(1 - p)) (2.448 for 95 %). An axis
    whose region is wider than 90° is reported as undefined (e.g. the two axes spanning a girdle)."""
    from scipy.stats import chi2

    v = np.asarray(v, dtype=float)
    n = len(v)
    if n < 3:
        raise OrientationError("At least 3 orientations are required for a Bingham fit")
    v = v / np.linalg.norm(v, axis=1)[:, None]
    t = (v.T @ v) / n
    w, e = np.linalg.eigh(t)  # ascending
    w = np.clip(w, 1e-12, None)
    w = w / w.sum()
    k1, k2 = bingham_fit(float(w[0]), float(w[1]))
    ks = [k1, k2, 0.0]
    q = math.sqrt(chi2.ppf(1 - p, 2))
    names = ["e1 (minimum)", "e2 (intermediate)", "e3 (maximum)"]
    ellipses: list[dict] = []
    for i in range(3):
        semi = {}
        for j in range(3):
            if j == i:
                continue
            den = 2 * n * (ks[i] - ks[j]) * (w[i] - w[j])
            semi[j] = math.degrees(q / math.sqrt(den)) if den > 1e-12 else math.inf
        a, b = [j for j in range(3) if j != i]
        ok = all(math.isfinite(x) and x < 90.0 for x in semi.values())
        ellipses.append({"axis": names[i], "toward": [names[a], names[b]],
                         "semi_angles_deg": [semi[a], semi[b]] if ok else None})
    axes = [vector_to_line(e[:, i]) for i in range(3)]
    return BinghamStats(n, [float(x) for x in w], axes, ks, 1 - p, ellipses)


def confidence_ellipse(center: tuple[float, float], toward: tuple[tuple[float, float], tuple[float, float]],
                       semi_deg: tuple[float, float], npts: int = 73) -> tuple[np.ndarray, np.ndarray]:
    """Boundary (trend, plunge) of a confidence ellipse on the sphere around the line ``center`` with semi-angles toward
    the two lines ``toward`` (orthogonal to it): the boundary points lie at angle theta(t) from the centre in the
    direction cos t A + sin t B, with 1/theta² = cos² t / a² + sin² t / b²."""
    c = lines_to_vectors(np.array([center[0]]), np.array([center[1]]))[0]
    A = lines_to_vectors(np.array([toward[0][0]]), np.array([toward[0][1]]))[0]
    B = lines_to_vectors(np.array([toward[1][0]]), np.array([toward[1][1]]))[0]
    A = A - (A @ c) * c
    A /= np.linalg.norm(A)
    B = np.cross(c, A) * (1 if np.cross(c, A) @ B >= 0 else -1)
    a, b = (math.radians(x) for x in semi_deg)
    tt = np.linspace(0, 2 * math.pi, npts)
    th = 1.0 / np.sqrt((np.cos(tt) / a) ** 2 + (np.sin(tt) / b) ** 2)
    d = np.cos(tt)[:, None] * A + np.sin(tt)[:, None] * B
    pts = np.cos(th)[:, None] * c + np.sin(th)[:, None] * d
    tr, pl = zip(*[vector_to_line(x) for x in pts])
    return np.array(tr), np.array(pl)


# ---------------------------------------------------------------- rose diagrams


def rose_counts(azimuths: np.ndarray, bin_size: float = 10.0, axial: bool = True) -> dict:
    """Histogram of azimuths. ``axial`` folds data into [0,180) and mirrors the bins
    (strike/trend of axial lines); otherwise directions over [0,360) (e.g. dip directions)."""
    if 180.0 % bin_size and axial or 360.0 % bin_size:
        raise OrientationError("bin size must divide 180 (axial) or 360 evenly")
    a = np.mod(np.asarray(azimuths, dtype=float), 360.0)
    if axial:
        a = np.mod(a, 180.0)
        edges = np.arange(0, 180.0 + bin_size, bin_size)
        c, _ = np.histogram(a, bins=edges)
        counts = np.concatenate([c, c])
        edges = np.arange(0, 360.0 + bin_size, bin_size)
    else:
        edges = np.arange(0, 360.0 + bin_size, bin_size)
        counts, _ = np.histogram(a, bins=edges)
    return {"bin_size": bin_size, "axial": axial, "edges": edges.tolist(), "counts": counts.astype(int).tolist(), "n": int(len(a))}


# ---------------------------------------------------------------- density contouring (Kamb)


def unproject(x: np.ndarray, y: np.ndarray, kind: str = "equal_area") -> tuple[np.ndarray, np.ndarray]:
    """Inverse of :func:`project` (unit radius). Points just outside the primitive circle map to negative plunges
    (upper hemisphere), which for axial data are simply the antipodal directions; this keeps densities
    continuous across the rim of the net."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    r = np.hypot(x, y)
    if kind == "equal_area":
        half = np.arcsin(np.clip(r / math.sqrt(2.0), 0, 1))
    elif kind == "equal_angle":
        half = np.arctan(r)
    else:
        raise OrientationError(f"Unknown projection {kind}")
    plunge = 90.0 - np.degrees(2 * half)
    trend = np.degrees(np.arctan2(x, y)) % 360.0
    return trend, plunge


@dataclass
class KambDensity:
    method: str
    n: int
    sigma: float  # expected density of a uniform distribution, in standard deviations (Kamb's 3σ)
    counting_angle_deg: float | None  # half-apex angle of the counting cone (classic Kamb)
    values: np.ndarray  # density in σ units: uniform data give `sigma` on average with a standard deviation of 1


def kamb_density(vecs: np.ndarray, nodes: np.ndarray, method: str = "exponential_kamb", sigma: float = 3.0) -> KambDensity:
    """Density of axial orientation data at unit-vector ``nodes``, in standard deviations (σ).

    ``kamb`` (Kamb 1959): count the axes inside a cone of half-apex angle θ around each node (both ends of
    each axis). θ is chosen so that the count expected from n uniformly distributed axes is ``sigma`` standard
    deviations of that count: the cone covers the fraction A = 1 − cos θ of the sphere, the count is binomial
    (n, A), and nA = s·sqrt(nA(1 − A)) gives A = s²/(n + s²).

    ``exponential_kamb`` (Vollmer 1995): the cone is replaced by the smooth weight exp(f(|cos ψ| − 1)) with
    f = 2(1 + n/s²). Its mean under uniformity is n/f and its standard deviation sqrt(n(f/2 − 1))/f, so the
    same normalisation holds: uniform data give s on average, with standard deviation 1.

    The result is count / (standard deviation of the count under uniformity), as in Kamb's contouring: values
    around ``sigma`` are what randomly oriented data produce, and (value − sigma) is a z-score per node.
    """
    v = np.asarray(vecs, float)
    n = v.shape[0]
    if n == 0:
        raise OrientationError("No data to contour")
    cos = np.abs(nodes @ v.T)  # (nodes, n): axial angular distance
    s2 = sigma * sigma
    if method == "kamb":
        a = s2 / (n + s2)
        cos_theta = 1.0 - a
        count = (cos >= cos_theta).sum(axis=1).astype(float)
        units = math.sqrt(n * a * (1 - a))
        angle = math.degrees(math.acos(cos_theta))
    elif method == "exponential_kamb":
        f = 2.0 * (1.0 + n / s2)
        count = np.exp(f * (cos - 1.0)).sum(axis=1)
        units = math.sqrt(n * (f / 2.0 - 1.0)) / f
        angle = None
    else:
        raise OrientationError(f"Unknown contouring method {method}")
    return KambDensity(method, n, sigma, angle, count / units)


def density_grid(vecs: np.ndarray, kind: str = "equal_area", method: str = "exponential_kamb", sigma: float = 3.0,
                 size: int = 101, pad: float = 0.04) -> tuple[np.ndarray, KambDensity]:
    """Density on a regular grid over the projected net (unit radius, padded beyond the primitive circle).
    Returns (coordinates of the grid axis, KambDensity with values shaped (size, size) indexed [row=y, col=x])."""
    ax = np.linspace(-1 - pad, 1 + pad, size)
    gx, gy = np.meshgrid(ax, ax)
    t, p = unproject(gx.ravel(), gy.ravel(), kind)
    nodes = lines_to_vectors(t, p)
    d = kamb_density(vecs, nodes, method, sigma)
    d.values = d.values.reshape(size, size)
    return ax, d


def contour_lines(ax: np.ndarray, values: np.ndarray, level: float) -> list[list[list[float]]]:
    """Iso-lines of a grid as polylines in projected coordinates (marching squares)."""
    from skimage.measure import find_contours

    step = ax[1] - ax[0]
    out = []
    for c in find_contours(values, level):
        xy = np.column_stack([ax[0] + c[:, 1] * step, ax[0] + c[:, 0] * step])
        if len(xy) >= 2:
            out.append(np.round(xy, 5).tolist())
    return out
