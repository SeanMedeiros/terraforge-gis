"""Gravity reductions (pure functions). Units: mGal (1 mGal = 1e-5 m/s^2), metres, g/cm^3.

Formulas
--------
* Normal gravity on the WGS 84 ellipsoid, Somigliana closed form (NIMA TR8350.2, eq. 4-1)::

      gamma(phi) = gamma_e (1 + k sin^2 phi) / sqrt(1 - e^2 sin^2 phi)
      gamma_e = 9.7803253359 m/s^2, k = 0.00193185265241, e^2 = 0.00669437999013

  phi is the GEODETIC latitude.
* Normal gravity at ellipsoidal height h, second-order (Hinze et al., 2005, eq. 5)::

      gamma_h = gamma - (0.3087691 - 0.0004398 sin^2 phi) h + 7.2125e-8 h^2   [mGal, h in m]

  The free-air anomaly is g_obs - gamma_h. With ORTHOMETRIC heights (above the geoid) and no geoid
  undulation, the result is the classical (geoidal) free-air anomaly; the difference (indirect effect,
  ~0.3086 mGal per metre of undulation) is reported as an assumption, never applied silently.
* Atmospheric correction (Hinze et al., 2005, eq. 4; Wenzel 1985): the normal field includes the
  atmosphere's mass, so ``delta_atm = 0.874 - 9.9e-5 h + 3.56e-9 h^2`` mGal is ADDED to the anomaly.
* Bouguer slab: 2 pi G rho h = 0.041936 rho h mGal (rho in g/cm^3, h in m; G = 6.67430e-11, CODATA 2018).
* Spherical cap (slab + Bullard B; Bullard 1936, LaFehr 1991): the vertical attraction, at the top of the cap, of the
  part of a spherical shell between radii R and R + h within an arc of S = 166.735 km (R = 6 371 008.77 m, the GRS80
  mean radius). Computed by integrating the exact attraction of the shell segment: in u = cos(theta) the integral is
  closed-form, leaving a one-dimensional integral in r done numerically (relative accuracy ~1e-12). Checked against a
  complete shell (closed form) and the sign change of cap - slab near 4150 m (Argast et al., 2009).
* Terrain correction: sum of the vertical attraction of right rectangular prisms between the station
  elevation and the DEM surface (Nagy, 1966; Plouff, 1976 closed form), always positive: mass above
  the station pulls up, and the slab assumed mass in valleys below it. Complete Bouguer = simple
  Bouguer + TC. Near the station the DEM is re-gridded finely around it (bilinear heights); terrain is
  lowered by the curvature drop d^2 / 2R relative to the station's tangent plane.
* Instrument drift (relative meters): readings are scaled by the calibration factor and tied to a base
  station of known gravity by linear interpolation of the base readings in time:
  ``g(t) = g_base + c r(t) - c R_base(t)``. Readings outside the time span of the base occupations are
  NOT extrapolated (reported).
* Earth tide (optional, relative readings): the Newtonian tidal acceleration of the Moon and the Sun at the station
  (exact point-mass difference, all degrees), projected on the ellipsoidal vertical and multiplied by a gravimetric
  factor (default 1.16 for an elastic Earth). Positions from astropy's built-in ephemerides (ERFA), offline.

References
----------
NIMA (2000). TR8350.2: Department of Defense World Geodetic System 1984, 3rd ed.
Hinze, W.J. et al. (2005). New standards for reducing gravity data: the North American gravity
  database. Geophysics 70(4), J25-J32.
Nagy, D. (1966). The gravitational attraction of a right rectangular prism. Geophysics 31(2), 362-371.
Plouff, D. (1976). Gravity and magnetic fields of polygonal prisms and application to magnetic terrain
  corrections. Geophysics 41(4), 727-741.
Blakely, R.J. (1995). Potential Theory in Gravity and Magnetic Applications, §9.
"""

from __future__ import annotations

import math

import numpy as np

G = 6.67430e-11  # m^3 kg^-1 s^-2 (CODATA 2018)
SI_TO_MGAL = 1e5
GAMMA_E = 9.7803253359
K_SOMIGLIANA = 0.00193185265241
E2 = 0.00669437999013
BOUGUER_FACTOR = 2 * math.pi * G * 1000.0 * SI_TO_MGAL  # mGal per (g/cm^3 * m) = 0.0419...


class GravityError(ValueError):
    pass


def normal_gravity(lat_deg) -> np.ndarray:
    """WGS 84 normal gravity on the ellipsoid (mGal) at geodetic latitude."""
    s2 = np.sin(np.radians(np.asarray(lat_deg, dtype=float))) ** 2
    return GAMMA_E * (1 + K_SOMIGLIANA * s2) / np.sqrt(1 - E2 * s2) * SI_TO_MGAL


def height_correction(lat_deg, h) -> np.ndarray:
    """gamma_h - gamma (mGal, negative upward), second order in h (Hinze et al. 2005)."""
    s2 = np.sin(np.radians(np.asarray(lat_deg, dtype=float))) ** 2
    h = np.asarray(h, dtype=float)
    return -(0.3087691 - 0.0004398 * s2) * h + 7.2125e-8 * h**2


def atmospheric_correction(h) -> np.ndarray:
    h = np.asarray(h, dtype=float)
    return 0.874 - 9.9e-5 * h + 3.56e-9 * h**2


def bouguer_slab(h, density: float) -> np.ndarray:
    return BOUGUER_FACTOR * density * np.asarray(h, dtype=float)


CAP_ARC = 166735.0  # m, Bullard (1936); LaFehr (1991)
CAP_EARTH_RADIUS = 6371008.77  # m, GRS80 mean radius


def shell_segment(rp: float, r_lo: float, r_hi: float, alpha_lo: float, alpha_hi: float) -> float:
    """Attraction toward the centre (mGal, density 1 g/cm^3) at radius rp on the axis of the part of a spherical shell
    between radii r_lo..r_hi and angular distances alpha_lo..alpha_hi from the axis. In u = cos(theta) the angular
    integral of G (rp - r u) / l^3 (l^2 = rp^2 + r^2 - 2 rp r u) is closed-form; the radial one is done by adaptive
    quadrature (relative accuracy ~1e-12)."""
    from scipy.integrate import quad

    if r_hi <= r_lo or alpha_hi <= alpha_lo:
        return 0.0
    c_lo, c_hi = math.cos(alpha_hi), math.cos(alpha_lo)  # u range

    def F(r: float, u: float) -> float:
        A, B = rp * rp + r * r, 2 * rp * r
        dd = A - B * u
        if u >= 1.0:  # A - B = (rp - r)^2: written without the 0/0 at r = rp (mass below the point: +, above: -)
            return math.copysign((rp + r) / (rp * B), rp - r) - 2 * r * abs(rp - r) / (B * B)
        sq = math.sqrt(dd)
        return (rp - r * A / B) * (2 / B) / sq - (r / B) * (2 / B) * sq

    def inner(r: float) -> float:
        return 2 * math.pi * r * r * (F(r, c_hi) - F(r, c_lo))

    pts = [rp] if r_lo < rp < r_hi else None
    v, _ = quad(inner, r_lo, r_hi, limit=200, epsabs=0, epsrel=1e-12, points=pts)
    return G * 1000.0 * v * SI_TO_MGAL


def _cap_unit(h: float, radius: float = CAP_EARTH_RADIUS, arc: float = CAP_ARC, alpha: float | None = None) -> float:
    """Vertical attraction (mGal) at radius R + h of the shell R..R+h within angular radius alpha (= arc / R), for a
    density of 1 g/cm^3 (negative h: the shell R+h..R above the point, attracting upward)."""
    if h == 0:
        return 0.0
    a = arc / radius if alpha is None else alpha
    lo, hi = (radius, radius + h) if h > 0 else (radius + h, radius)
    return shell_segment(radius + h, lo, hi, 0.0, a)


def bouguer_cap(h, density: float) -> np.ndarray:
    """Spherical-cap Bouguer correction (mGal): slab + Bullard B. h in m (> -1000), density in g/cm^3. Values are
    interpolated (cubic) from the exact integral on a 10 m table over the heights present, so large station sets stay
    fast; the table's own error is below 1e-6 mGal."""
    h = np.asarray(h, dtype=float)
    out = np.full(h.shape, np.nan)
    ok = np.isfinite(h)
    if not ok.any():
        return out
    lo, hi = math.floor(h[ok].min() / 10) * 10 - 20, math.ceil(h[ok].max() / 10) * 10 + 20
    grid = np.arange(lo, hi + 10, 10.0)
    from scipy.interpolate import CubicSpline

    tab = np.array([_cap_unit(float(x)) for x in grid])
    out[ok] = CubicSpline(grid, tab)(h[ok]) * density
    return out


def bullard_b(h, density: float) -> np.ndarray:
    """Bullard B term (mGal): spherical cap minus slab."""
    return bouguer_cap(h, density) - bouguer_slab(h, density)


WATER_DENSITY = 1.03  # g/cm^3, sea water


def layer_cap_unit(h_obs: float, lo: float, hi: float, radius: float = CAP_EARTH_RADIUS, arc: float = CAP_ARC) -> float:
    """Vertical attraction (mGal, density 1 g/cm^3) at radius R + h_obs of the spherical layer R+lo .. R+hi within the
    cap's angular radius (positive = toward the centre). The observation point may be above the layer (airborne)."""
    if hi <= lo:
        return 0.0
    return shell_segment(radius + h_obs, radius + lo, radius + hi, 0.0, arc / radius)


def bouguer_layer(h_obs, t, density: float, water_density: float = WATER_DENSITY, geometry: str = "slab",
                  radius: float = CAP_EARTH_RADIUS, arc: float = CAP_ARC) -> np.ndarray:
    """Bouguer correction (mGal) of the layer between the reference surface (0) and the surface t, seen from h_obs.

    t >= 0 (land below the station or the aircraft): rock of ``density`` between 0 and t.
    t < 0 (sea floor at depth -t below the sea surface): the water layer t..0 is replaced by rock, i.e. a layer of
    density water - rock, so the correction is negative and the Bouguer anomaly increases (marine Bouguer anomaly).
    ``slab``: infinite slab 2 pi G (density contrast) |t|, independent of h_obs. ``spherical_cap``: the layer limited
    to the Bullard cap (166.735 km arc) on a sphere, attracting the point at height h_obs (h_obs >= max(t, 0)).
    """
    h_obs = np.broadcast_to(np.asarray(h_obs, dtype=float), np.shape(t)).astype(float)
    t = np.asarray(t, dtype=float)
    rho = np.where(t >= 0, density, water_density - density)
    if geometry == "slab":
        return BOUGUER_FACTOR * rho * np.abs(t)
    if geometry != "spherical_cap":
        raise ValueError(f"Unknown Bouguer geometry {geometry}")
    out = np.full(t.shape, np.nan)
    cache: dict[tuple[float, float], float] = {}
    for i in np.ndindex(t.shape):
        if not (np.isfinite(t[i]) and np.isfinite(h_obs[i])):
            continue
        key = (round(float(h_obs[i]), 2), round(float(t[i]), 2))  # 1 cm: far below the data's accuracy
        if key not in cache:
            lo, hi = (0.0, key[1]) if key[1] >= 0 else (key[1], 0.0)
            cache[key] = layer_cap_unit(key[0], lo, hi, radius, arc)
        out[i] = cache[key] * rho[i]
    return out


# ------------------------------------------------------------------ prisms


def _kernel(x, y, z):
    r = np.sqrt(x * x + y * y + z * z)
    with np.errstate(divide="ignore", invalid="ignore"):
        t1 = np.where(x == 0, 0.0, x * np.log(np.maximum(y + r, 1e-300)))
        t2 = np.where(y == 0, 0.0, y * np.log(np.maximum(x + r, 1e-300)))
        t3 = np.where(z == 0, 0.0, z * np.arctan(x * y / np.where(z == 0, 1.0, z * r)))
    return t1 + t2 - t3


def prism_gz(x1, x2, y1, y2, z1, z2, density: float) -> np.ndarray:
    """Vertical attraction (mGal, positive DOWN) at the origin of a right prism with uniform density (g/cm^3).

    Coordinates relative to the station: x east, y north, z DOWN (z1 < z2). Vectorised over prisms.
    """
    x1, x2, y1, y2, z1, z2 = (np.asarray(a, dtype=float) for a in (x1, x2, y1, y2, z1, z2))
    tot = np.zeros(np.broadcast(x1, x2, y1, y2, z1, z2).shape)
    for i, x in enumerate((x1, x2)):
        for j, y in enumerate((y1, y2)):
            for k, z in enumerate((z1, z2)):
                sign = (-1) ** (i + j + k)
                tot = tot + sign * _kernel(x, y, z)
    # orientation: (-1)^(i+j+k) with index 0 = lower bound gives the attraction of mass below (+z) as positive
    return G * density * 1000.0 * tot * SI_TO_MGAL


EARTH_RADIUS = 6371000.0  # mean radius (m), for the curvature drop d^2 / 2R


def _bilinear(dem: np.ndarray, x0: float, y1: float, cell: float, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Bilinear interpolation of the DEM between cell centres (NaN if any of the four centres is NaN; clamped at the
    edges, i.e. constant beyond the outermost centres)."""
    ny, nx = dem.shape
    fc = np.clip((np.asarray(x, dtype=float) - x0) / cell - 0.5, 0, nx - 1)
    fr = np.clip((y1 - np.asarray(y, dtype=float)) / cell - 0.5, 0, ny - 1)
    c0 = np.minimum(np.floor(fc).astype(int), max(nx - 2, 0))
    r0 = np.minimum(np.floor(fr).astype(int), max(ny - 2, 0))
    c1, r1 = np.minimum(c0 + 1, nx - 1), np.minimum(r0 + 1, ny - 1)
    tx, ty = fc - c0, fr - r0
    return ((dem[r0, c0] * (1 - tx) + dem[r0, c1] * tx) * (1 - ty)
            + (dem[r1, c0] * (1 - tx) + dem[r1, c1] * tx) * ty)


def dem_at(dem: np.ndarray, x0: float, y1: float, cell: float, x, y) -> np.ndarray:
    """DEM height at points, bilinear between cell centres."""
    return _bilinear(np.asarray(dem, dtype=float), x0, y1, cell, np.atleast_1d(x), np.atleast_1d(y))


def _columns(X1, X2, Y1, Y2, H, pz, density, curvature, sphere=False):
    """|gz| summed over vertical prisms [X1, X2] x [Y1, Y2] (relative to the station) between the reference surface
    and the terrain height H. Reference: the station's tangent plane (Bouguer slab), with the terrain lowered by the
    curvature drop d^2 / 2R when asked; or, with ``sphere``, the sphere through the station (spherical cap), lowered
    by the same drop as the terrain."""
    drop = 0.0
    if curvature or sphere:
        d2 = ((X1 + X2) / 2) ** 2 + ((Y1 + Y2) / 2) ** 2
        drop = d2 / (2 * EARTH_RADIUS)
    top = H - drop - pz  # terrain relative to the station (up)
    base = -drop if sphere else np.zeros_like(top)  # reference surface relative to the station (up)
    keep = np.abs(top - base) >= 1e-9
    if not keep.any():
        return 0.0
    top, base = top[keep], base[keep]
    # z down: the column between the reference and the terrain spans z in [-max, -min]
    gz = prism_gz(X1[keep], X2[keep], Y1[keep], Y2[keep], -np.maximum(top, base), -np.minimum(top, base), density)
    return float(np.sum(np.abs(gz)))


def _layer_columns(X1, X2, Y1, Y2, H, pz, s0, density, water_density, curvature, sphere=False):
    """Terrain correction of marine and airborne surveys over vertical prisms (signed, mGal).

    The Bouguer layer at a column is the mass between sea level (0) and the surface s: rock of ``density`` where
    s >= 0, water replaced by rock (density water - rock) where s < 0. The simple Bouguer correction assumed the layer
    with the station's surface s0 everywhere (the terrain below the aircraft, or minus the water depth); the real
    surface is the DEM height H. The correction is the attraction of the assumed layer minus that of the real one, at
    the sensor (height pz). On land with s0 = pz it equals the ground terrain correction. Curvature as in ``_columns``.
    """
    drop = 0.0
    if curvature or sphere:
        d2 = ((X1 + X2) / 2) ** 2 + ((Y1 + Y2) / 2) ** 2
        drop = d2 / (2 * EARTH_RADIUS)
    base = (-drop if sphere else np.zeros_like(H)) - pz  # sea level, relative to the sensor (up)

    def layer(surface, rho):
        top = surface - pz
        keep = np.abs(top - base) >= 1e-9
        if not keep.any():
            return 0.0
        lo, hi = np.minimum(top, base)[keep], np.maximum(top, base)[keep]
        gz = prism_gz(X1[keep], X2[keep], Y1[keep], Y2[keep], -hi, -lo, 1.0)  # positive for mass below the sensor
        return float(np.sum(gz * rho[keep]))

    actual = H - drop
    assumed = np.full_like(H, s0) - (drop if sphere else 0.0)
    rho_a = np.where(H >= 0, density, water_density - density)
    rho_s = np.full_like(H, density if s0 >= 0 else water_density - density)
    return layer(assumed, rho_s) - layer(actual, rho_a)


def _station_centred_edges(lo: float, hi: float, p: float, step: float) -> np.ndarray:
    """Cell edges from lo to hi on a grid of spacing ``step`` with a cell centred on p (clipped at lo and hi)."""
    j = np.arange(np.floor((lo - p) / step - 0.5), np.ceil((hi - p) / step + 0.5) + 1)
    e = p + (j + 0.5) * step
    e = e[(e > lo) & (e < hi)]
    return np.concatenate([[lo], e, [hi]])


def terrain_correction(dem: np.ndarray, x0: float, y1: float, cell: float, sx: np.ndarray, sy: np.ndarray, sz: np.ndarray,
                       density: float, r_inner: float = 1000.0, r_outer: float = 5000.0, outer_cell: float | None = None,
                       progress=None, *, near_cells: int = 3, near_subdivision: int = 5,
                       curvature: bool = True, reference: str = "plane", surface: np.ndarray | None = None,
                       water_density: float = WATER_DENSITY) -> tuple[np.ndarray, dict]:
    """Terrain correction (mGal, >= 0) at stations (sx, sy, elevation sz) from a north-up DEM.

    ``dem`` rows go south; (x0, y1) = west/north edge; ``cell`` = DEM cell size (m). Three zones, which partition
    the ground without gaps or overlaps:

    * near zone: the (2 near_cells + 1)^2 DEM cells around the station's cell, re-gridded at cell / near_subdivision
      on a grid centred on the station (clipped to the block edges), with heights interpolated bilinearly between
      DEM cell centres. Flat-topped cell-size prisms next to a station on a slope would put a slab of misplaced mass
      right under or over it (up to +25 % on a 10-degree plane slope);
    * inner zone: the DEM cells within ``r_inner`` (judged by the centre of the outer-zone block they belong to), at
      the DEM resolution;
    * outer zone: the DEM block-averaged to ``outer_cell`` (default 4 cells), blocks with centres between ``r_inner``
      and ``r_outer``; DEM cells left over at the edges, outside whole blocks, stay at the DEM resolution.

    With ``curvature``, terrain at horizontal distance d is lowered by d^2 / 2R (R = 6371 km) relative to the plane
    tangent at the station. ``reference = "sphere"`` (for a spherical-cap Bouguer correction) measures the terrain
    from the sphere through the station instead of the tangent plane: both faces of each column are lowered by the
    drop, so terrain at the station height everywhere gives zero. NaN DEM cells are skipped and counted.

    ``surface`` (one value per station) switches to the marine/airborne form (``_layer_columns``): the station's
    Bouguer surface is ``surface`` (terrain below the aircraft, or minus the water depth) instead of its elevation,
    the sensor is at ``sz``, negative DEM heights are sea floor (water replaced by rock), and the result is signed.
    """
    if r_outer < r_inner:
        raise GravityError("Outer radius must be >= inner radius")
    if reference not in ("plane", "sphere"):
        raise GravityError("reference must be 'plane' or 'sphere'")
    sphere = reference == "sphere"
    if near_cells < 0 or near_subdivision < 1:
        raise GravityError("near_cells must be >= 0 and near_subdivision >= 1")
    dem = np.asarray(dem, dtype=float)
    ny, nx = dem.shape
    fac = max(1, int(round((outer_cell or 4 * cell) / cell)))
    ccell = cell * fac
    use_outer = r_outer > r_inner and fac > 1
    if use_outer and r_inner < ccell:
        raise GravityError(f"The inner radius ({r_inner:g} m) must be at least the outer-zone cell ({ccell:g} m)")
    nyb, nxb = (ny // fac, nx // fac) if use_outer else (0, 0)
    # block-averaged DEM for the outer zone (NaN if any sub-cell is NaN)
    coarse = dem[: nyb * fac, : nxb * fac].reshape(nyb, fac, nxb, fac).mean(axis=(1, 3)) if nyb and nxb else np.zeros((0, 0))
    xs_f = x0 + (np.arange(nx) + 0.5) * cell
    ys_f = y1 - (np.arange(ny) + 0.5) * cell
    xs_c = x0 + (np.arange(nxb) + 0.5) * ccell
    ys_c = y1 - (np.arange(nyb) + 0.5) * ccell
    k = near_subdivision
    out = np.zeros(len(sx))
    skipped = 0
    s_arr = None if surface is None else np.asarray(surface, dtype=float)
    cur = {"s0": None}

    def cols(X1, X2, Y1, Y2, H, pz):
        if s_arr is None:
            return _columns(X1, X2, Y1, Y2, H, pz, density, curvature, sphere)
        return _layer_columns(X1, X2, Y1, Y2, H, pz, cur["s0"], density, water_density, curvature, sphere)

    def fine(R, C, sel, px, py, pz):
        """|gz| of the selected DEM cells (near ones subdivided) and the number of NaN cells skipped."""
        X, Y = xs_f[C] - px, ys_f[R] - py
        scol, srow = int(np.floor((px - x0) / cell)), int(np.floor((y1 - py) / cell))
        near = sel & (np.abs(C - scol) <= near_cells) & (np.abs(R - srow) <= near_cells) if k > 1 else np.zeros_like(sel)
        H = dem[R, C]
        far = sel & ~near
        nskip = int((far & ~np.isfinite(H)).sum())
        far &= np.isfinite(H)
        h = cell / 2
        tot = cols(X[far] - h, X[far] + h, Y[far] - h, Y[far] + h, H[far], pz)
        if near.any():
            # the near block re-gridded on a sub-cell grid centred on the station, clipped to the block's outer cell
            # edges so that it covers exactly the cells it replaces (one rectangle; cell by cell if the block is not
            # whole, e.g. at the DEM edge)
            Rn, Cn = R[near], C[near]
            r0, r1, c0, c1 = Rn.min(), Rn.max(), Cn.min(), Cn.max()
            whole = len(Rn) == (r1 - r0 + 1) * (c1 - c0 + 1)
            rects = [(r0, r1, c0, c1)] if whole else [(rr, rr, cc, cc) for rr, cc in zip(Rn, Cn)]
            for ra, rb, ca, cb in rects:
                ex = _station_centred_edges(x0 + ca * cell, x0 + (cb + 1) * cell, px, cell / k)
                ey = _station_centred_edges(y1 - (rb + 1) * cell, y1 - ra * cell, py, cell / k)
                gx1, gy1 = np.meshgrid(ex[:-1], ey[:-1])
                gx2, gy2 = np.meshgrid(ex[1:], ey[1:])
                Hs = _bilinear(dem, x0, y1, cell, ((gx1 + gx2) / 2).ravel(), ((gy1 + gy2) / 2).ravel())
                ok = np.isfinite(Hs)
                if not ok.all():  # sub-cells next to NaN DEM cells
                    nskip += int(np.isnan(dem[ra:rb + 1, ca:cb + 1]).sum()) or 1
                tot += cols(gx1.ravel()[ok] - px, gx2.ravel()[ok] - px, gy1.ravel()[ok] - py, gy2.ravel()[ok] - py, Hs[ok], pz)
        return tot, nskip

    def window(lo_r, hi_r, lo_c, hi_c, px, py, reach):
        ci = np.where((np.abs(xs_f - px) <= reach + cell) & (np.arange(nx) >= lo_c) & (np.arange(nx) < hi_c))[0]
        ri = np.where((np.abs(ys_f - py) <= reach + cell) & (np.arange(ny) >= lo_r) & (np.arange(ny) < hi_r))[0]
        if not len(ci) or not len(ri):
            return None
        C, R = np.meshgrid(ci, ri)
        return R, C

    for n, (px, py, pz) in enumerate(zip(sx, sy, sz)):
        total = 0.0
        if s_arr is not None:
            cur["s0"] = float(s_arr[n])
        if use_outer:
            # cells of whole blocks: fine where their block centre is within r_inner
            w = window(0, nyb * fac, 0, nxb * fac, px, py, r_inner + ccell)
            if w is not None:
                R, C = w
                bd = np.hypot(xs_c[C // fac] - px, ys_c[R // fac] - py)
                t, ns = fine(R, C, bd <= r_inner, px, py, pz)
                total, skipped = total + t, skipped + ns
            # cells left over at the south and east edges, outside whole blocks: fine out to r_outer
            for w in (window(nyb * fac, ny, 0, nx, px, py, r_outer), window(0, nyb * fac, nxb * fac, nx, px, py, r_outer)):
                if w is not None:
                    R, C = w
                    t, ns = fine(R, C, np.hypot(xs_f[C] - px, ys_f[R] - py) <= r_outer, px, py, pz)
                    total, skipped = total + t, skipped + ns
        else:
            w = window(0, ny, 0, nx, px, py, r_inner)
            if w is not None:
                R, C = w
                t, ns = fine(R, C, np.hypot(xs_f[C] - px, ys_f[R] - py) <= r_inner, px, py, pz)
                total, skipped = total + t, skipped + ns
        # ---- outer zone
        if use_outer and coarse.size:
            ci = np.where(np.abs(xs_c - px) <= r_outer + ccell)[0]
            ri = np.where(np.abs(ys_c - py) <= r_outer + ccell)[0]
            if len(ci) and len(ri):
                X, Y = np.meshgrid(xs_c[ci] - px, ys_c[ri] - py)
                H = coarse[np.ix_(ri, ci)]
                d = np.hypot(X, Y)
                sel = (d <= r_outer) & (d > r_inner)
                skipped += int((sel & ~np.isfinite(H)).sum())
                sel &= np.isfinite(H)
                h = ccell / 2
                total += cols(X[sel] - h, X[sel] + h, Y[sel] - h, Y[sel] + h, H[sel], pz)
        out[n] = total
        if progress and n % 20 == 0:
            progress(n / max(1, len(sx)))
    return out, {"inner_radius_m": r_inner, "outer_radius_m": r_outer, "inner_cell_m": cell,
                 "outer_cell_m": ccell if use_outer else cell, "near_zone_cells": 2 * near_cells + 1 if k > 1 else 0,
                 "near_subdivision": k, "curvature": curvature or sphere, "reference": reference,
                 "earth_radius_m": EARTH_RADIUS if (curvature or sphere) else None,
                 "skipped_nodata_cells": skipped, "form": "ground" if s_arr is None else "marine/airborne layer"}


def radial_column_gz(px, py, pz, ex, ey, ez, r1, r2) -> np.ndarray:
    """Attraction toward the Earth's centre at P (unit line density, SI) of line masses along the unit radial
    directions e from r1 e to r2 e (r1 < r2), P given in geocentric Cartesian coordinates. Closed form: for the
    segment Q(t) = A + t e, t in [0, L], the integral of (Q - P) / |Q - P|^3 dt is
    e [-1/|Q - P|] + p / |p|^2 [s / |Q - P|], with a = A - P, s = a.e + t and p = a - (a.e) e."""
    ax, ay, az = r1 * ex - px, r1 * ey - py, r1 * ez - pz
    ae = ax * ex + ay * ey + az * ez
    qx, qy, qz = ax - ae * ex, ay - ae * ey, az - ae * ez  # perpendicular part
    p2 = qx * qx + qy * qy + qz * qz
    L = r2 - r1
    s0, s1 = ae, ae + L
    d0, d1 = np.sqrt(p2 + s0 * s0), np.sqrt(p2 + s1 * s1)
    along = -1.0 / d1 + 1.0 / d0
    perp = (s1 / d1 - s0 / d0) / p2
    gx, gy, gz = along * ex + perp * qx, along * ey + perp * qy, along * ez + perp * qz
    n = math.sqrt(px * px + py * py + pz * pz)
    return -(gx * px + gy * py + gz * pz) / n  # component toward the centre


def regional_terrain_correction(h_grid: np.ndarray, west: float, north: float, dlon: float, dlat: float,
                                slon: np.ndarray, slat: np.ndarray, sh: np.ndarray, density: float, r_from: float,
                                r_to: float = CAP_ARC, *, subdivision: int = 9, near_cells: float = 8.0,
                                progress=None) -> tuple[np.ndarray, dict]:
    """Terrain correction (mGal) from a regional terrain model on a regular longitude/latitude grid (rows go south;
    ``west``/``north`` = grid edges, ``dlon``/``dlat`` = cell size in degrees), between the arc distances r_from and
    r_to from each station, relative to the sphere through the station (for the spherical-cap Bouguer correction).

    Every cell is a line mass along the local vertical (radial direction) of a sphere of radius R = 6 371 008.77 m,
    from the station's sphere R + h_s to the terrain R + h, of density rho x cell area: an excess where the terrain
    is higher, a deficit where it is lower. The correction is minus their attraction toward the Earth's centre
    (terrain beyond the horizon can lie below the station's horizontal even when it is higher than the station).
    Cells that straddle r_from or r_to, or lie within ``near_cells`` cell sizes of the station, are split into
    subdivision^2 sub-cells of the same height, selected by their own centres."""
    R = CAP_EARTH_RADIUS
    h_grid = np.asarray(h_grid, dtype=float)
    ny, nx = h_grid.shape
    lat_c = north - (np.arange(ny) + 0.5) * dlat
    lon_c = west + (np.arange(nx) + 0.5) * dlon
    LON, LAT = np.meshgrid(lon_c, lat_c)
    ok = np.isfinite(h_grid)
    lon_f, lat_f, h_f = LON[ok], LAT[ok], h_grid[ok]
    area_f = R * R * math.radians(dlon) * math.radians(dlat) * np.cos(np.radians(lat_f))
    half = 0.5 * np.hypot(R * math.radians(dlon) * np.cos(np.radians(lat_f)), R * math.radians(dlat))
    k = max(1, int(subdivision))
    off = (np.arange(k) + 0.5) / k - 0.5

    def unit(lo, la):
        lo, la = np.radians(lo), np.radians(la)
        return np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)

    ex, ey, ez = unit(lon_f, lat_f)
    lin = density * 1000.0 * area_f  # kg/m per cell
    out = np.zeros(len(sh))
    counts = []

    def attraction(sx, sy, sz, hs, e, hh, lm):
        dh = hh - hs
        nz = dh != 0
        if not nz.any():
            return 0.0
        rs = R + hs
        g = radial_column_gz(rs * sx, rs * sy, rs * sz, e[0][nz], e[1][nz], e[2][nz],
                             R + np.minimum(hh[nz], hs), R + np.maximum(hh[nz], hs))
        return -float(np.sum(np.sign(dh[nz]) * lm[nz] * g))

    for i, (lo, la, hs) in enumerate(zip(slon, slat, sh)):
        sx, sy, sz = unit(lo, la)
        d = R * np.arccos(np.clip(ex * sx + ey * sy + ez * sz, -1.0, 1.0))
        edge = (np.abs(d - r_from) <= half) | (np.abs(d - r_to) <= half) | (d < near_cells * 2 * half)
        whole = (d > r_from) & (d <= r_to) & ~edge
        total = attraction(sx, sy, sz, hs, (ex[whole], ey[whole], ez[whole]), h_f[whole], lin[whole])
        n_sub = 0
        if edge.any() and k >= 1:
            sl = (lon_f[edge][:, None, None] + off[None, None, :] * dlon) * np.ones((1, k, 1))
            sa = (lat_f[edge][:, None, None] + off[None, :, None] * dlat) * np.ones((1, 1, k))
            sl, sa = sl.ravel(), sa.ravel()
            hh = np.repeat(h_f[edge], k * k)
            se = unit(sl, sa)
            sd = R * np.arccos(np.clip(se[0] * sx + se[1] * sy + se[2] * sz, -1.0, 1.0))
            keep = (sd > r_from) & (sd <= r_to)
            lm = density * 1000.0 * R * R * math.radians(dlon / k) * math.radians(dlat / k) * np.cos(np.radians(sa))
            total += attraction(sx, sy, sz, hs, (se[0][keep], se[1][keep], se[2][keep]), hh[keep], lm[keep])
            n_sub = int(keep.sum())
        out[i] = total * G * SI_TO_MGAL
        counts.append(int(whole.sum()) + n_sub)
        if progress and i % 10 == 0:
            progress(i / max(1, len(sh)))
    return out, {"from_m": r_from, "to_m": r_to, "earth_radius_m": R, "cell_deg": [dlon, dlat], "subdivision": k,
                 "columns_per_station": [min(counts), max(counts)] if counts else [0, 0]}


# ------------------------------------------------------------------ earth tide
GM_MOON = 4.9028000661e12  # m^3/s^2 (JPL DE430/440)
GM_SUN = 1.32712440041e20  # m^3/s^2 (JPL DE430/440)
GRAVIMETRIC_FACTOR = 1.16  # delta = 1 + h - 3k/2 for the degree-2 body tide (elastic Earth)


def tidal_vertical(station: np.ndarray, body: np.ndarray, gm: float) -> np.ndarray:
    """Vertical (up) component, m/s^2, of the tidal acceleration of a point mass ``gm`` at geocentric position
    ``body`` (..., 3). ``station`` (..., 6) holds the station's geocentric position (columns 0-2) and its unit up
    vector (columns 3-5). Tidal acceleration = attraction at the station minus attraction at the Earth's centre,
    exact to all degrees."""
    r, up = station[..., :3], station[..., 3:]
    d = body - r
    a = gm * (d / np.linalg.norm(d, axis=-1, keepdims=True) ** 3 - body / np.linalg.norm(body, axis=-1, keepdims=True) ** 3)
    return np.sum(a * up, axis=-1)


def _bodies_itrs(times_utc):
    """Geocentric Earth-fixed (ITRS) positions (m) of the Moon and the Sun at the given UTC times, from astropy's
    built-in ephemerides, without any network access (IERS tables bundled with astropy; UT1 degraded to UTC beyond
    them, which moves the tide by far less than a microgal)."""
    import warnings

    from astropy.coordinates import ITRS, get_body
    from astropy.time import Time
    from astropy.utils import iers

    iers.conf.auto_download = False
    iers.conf.iers_degraded_accuracy = "warn"
    t = Time(times_utc, scale="utc")
    out = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name in ("moon", "sun"):
            c = get_body(name, t).transform_to(ITRS(obstime=t))
            out.append(np.stack([c.cartesian.x.to_value("m"), c.cartesian.y.to_value("m"), c.cartesian.z.to_value("m")], axis=-1))
    return out


def earth_tide(lat, lon, h, times_utc, factor: float = GRAVIMETRIC_FACTOR) -> np.ndarray:
    """Tidal change of gravity (mGal; positive = gravity increased) at stations lat/lon (degrees, geodetic), h (m,
    ellipsoidal or orthometric: the difference does not matter here) and UTC times (numpy datetime64 or strings).
    Corrected gravity = observed - tide."""
    from pyproj import Transformer

    lat, lon, h = (np.asarray(v, dtype=float) for v in (lat, lon, h))
    x, y, z = Transformer.from_crs("EPSG:4979", "EPSG:4978", always_xy=True).transform(lon, lat, h)
    up = np.stack([np.cos(np.radians(lat)) * np.cos(np.radians(lon)), np.cos(np.radians(lat)) * np.sin(np.radians(lon)),
                   np.sin(np.radians(lat))], axis=-1)
    st = np.concatenate([np.stack([x, y, z], axis=-1), up], axis=-1)
    moon, sun = _bodies_itrs(times_utc)
    a_up = tidal_vertical(st, moon, GM_MOON) + tidal_vertical(st, sun, GM_SUN)
    return -factor * a_up * SI_TO_MGAL  # an upward pull lowers gravity


# ------------------------------------------------------------------ drift


def drift_correct(t: np.ndarray, reading: np.ndarray, is_base: np.ndarray, base_g: float, calibration: float = 1.0) -> tuple[np.ndarray, dict]:
    """Observed gravity (mGal) from relative readings with linear drift between base occupations.

    Returns (g, info). Readings outside the [first, last] base time are NaN (no extrapolation).
    """
    t = np.asarray(t, dtype=float)
    r = np.asarray(reading, dtype=float) * calibration
    b = np.asarray(is_base, dtype=bool)
    if b.sum() < 2:
        raise GravityError("At least two base-station readings are needed for a drift correction")
    o = np.argsort(t[b], kind="stable")
    tb, rb = t[b][o], r[b][o]
    if np.any(np.diff(tb) <= 0):
        raise GravityError("Base readings must have distinct times")
    base_at = np.interp(t, tb, rb)
    g = base_g + r - base_at
    outside = (t < tb[0]) | (t > tb[-1]) | ~np.isfinite(t)
    g[outside] = np.nan
    rates = np.diff(rb) / np.diff(tb)
    return g, {"n_base_readings": int(b.sum()), "drift_rates_per_time_unit": [round(float(v), 6) for v in rates],
               "outside_base_span": int(outside.sum()), "calibration_factor": calibration}


__all__ = ["G", "GravityError", "normal_gravity", "height_correction", "atmospheric_correction", "bouguer_slab", "bouguer_cap", "bullard_b", "regional_terrain_correction", "shell_segment", "earth_tide", "BOUGUER_FACTOR",
           "prism_gz", "terrain_correction", "dem_at", "drift_correct"]
