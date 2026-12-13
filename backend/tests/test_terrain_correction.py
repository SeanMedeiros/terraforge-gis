"""Terrain correction: near zone on slopes, zone partition and Earth curvature. SYNTHETIC terrain only."""

import math

import numpy as np
import pytest
from scipy.integrate import quad

from terraforge.geophysics import gravity as gr

RHO = 2.67


def _plane_tc(slope: float, radius: float) -> float:
    """Exact terrain correction (mGal) of an infinite inclined plane through the station, out to ``radius``.

    In polar coordinates the terrain height is h = m r cos(theta); a vertical column from the station level to h
    attracts G rho r dr dtheta (1/r - 1/sqrt(r^2 + h^2)) (upward or, for missing mass below, the same magnitude), so
    TC = G rho R  integral_0^2pi (1 - (1 + m^2 cos^2 theta)^-1/2) dtheta: linear in R and exact."""
    m = slope
    i = quad(lambda t: 1 - 1 / math.sqrt(1 + m * m * math.cos(t) ** 2), 0, 2 * math.pi)[0]
    return gr.G * RHO * 1000.0 * radius * i * gr.SI_TO_MGAL


def _plane_dem(slope, cell, radius):
    n = int(2 * radius / cell) + 41
    n += n % 2 == 0
    c = n * cell / 2
    xs = (np.arange(n) + 0.5) * cell
    return np.tile(500.0 + slope * (xs - c), (n, 1)), c, n * cell


@pytest.mark.parametrize("deg", [10.0, 20.0, 35.0])
def test_inclined_plane_any_station_position(deg):
    m = math.tan(math.radians(deg))
    cell, radius = 25.0, 1000.0
    dem, c, y1 = _plane_dem(m, cell, radius)
    exact = _plane_tc(m, radius)
    # stations anywhere in their DEM cell, on the plane
    offsets = [(0, 0), (6, 0), (12, 0), (12, 12), (0, 12), (-9, 4), (-12.4, -7)]
    sx = np.array([c + dx for dx, _ in offsets])
    sy = np.array([c + dy for _, dy in offsets])
    sz = 500.0 + m * (sx - c)
    tc, info = gr.terrain_correction(dem, 0.0, y1, cell, sx, sy, sz, RHO, radius, radius, curvature=False)
    assert info["near_zone_cells"] == 7 and info["near_subdivision"] == 5
    assert np.max(np.abs(tc / exact - 1)) < 0.004, tc / exact - 1
    # without the near zone, the flat-topped cell under an off-centre station puts misplaced mass against it
    old, _ = gr.terrain_correction(dem, 0.0, y1, cell, sx, sy, sz, RHO, radius, radius, curvature=False,
                                   near_subdivision=1)
    assert np.max(old / exact - 1) > 0.05


def test_zones_partition_the_ground_exactly():
    """On a DEM constant within each outer-zone block, block averaging changes nothing: splitting into inner and
    outer zones must give the all-fine result exactly (no gap or double count at the boundary, edge cells kept)."""
    rng = np.random.default_rng(7)
    cell, fac = 20.0, 4
    nb_y, nb_x = 37, 41
    blocks = 300 + rng.uniform(-150, 150, (nb_y, nb_x))
    dem = np.kron(blocks, np.ones((fac, fac)))
    # extra rows and columns at the south and east edges, outside whole blocks
    dem = np.pad(dem, ((0, 3), (0, 2)), mode="edge") + np.pad(np.zeros_like(dem), ((0, 3), (0, 2)), constant_values=40)
    ny, nx = dem.shape
    y1 = ny * cell
    sx = np.array([1000.0, 2400.0, nx * cell - 70.0])
    sy = np.array([1500.0, 2200.0, 60.0])  # the last one next to the south-east edge strips
    sz = np.array([310.0, 250.0, 420.0])
    kw = {"curvature": False, "near_cells": 0, "near_subdivision": 1}
    # an outer radius beyond the whole DEM: only the inner/outer boundary differs between the two runs
    fine, _ = gr.terrain_correction(dem, 0.0, y1, cell, sx, sy, sz, RHO, 1e5, 1e5, **kw)
    split, info = gr.terrain_correction(dem, 0.0, y1, cell, sx, sy, sz, RHO, 400.0, 1e5, outer_cell=fac * cell, **kw)
    assert info["outer_cell_m"] == fac * cell
    # same ground, different prism sizes: the far cells' attraction is the same up to the block discretisation;
    # with uniform blocks the only difference is prism splitting, which is exact (attraction is additive)
    np.testing.assert_allclose(split, fine, rtol=1e-9)
    with pytest.raises(gr.GravityError):
        gr.terrain_correction(dem, 0.0, y1, cell, sx, sy, sz, RHO, 50.0, 1500.0, outer_cell=fac * cell, **kw)


def test_curvature_lowers_distant_terrain():
    """A flat DEM at the station height: relative to the tangent plane the ground drops by r^2 / 2R, so the
    correction is that of a thin missing layer, 2 pi G rho  integral (1 - r / sqrt(r^2 + t^2)) dr with t = r^2/2R."""
    cell, radius = 100.0, 20000.0
    n = int(2 * radius / cell) + 9
    dem = np.full((n, n), 500.0)
    c = n * cell / 2
    re = gr.EARTH_RADIUS
    exact = 2 * math.pi * gr.G * RHO * 1000.0 * gr.SI_TO_MGAL * quad(
        lambda r: 1 - r / math.sqrt(r * r + (r * r / (2 * re)) ** 2), 0, radius, limit=200)[0]
    tc, info = gr.terrain_correction(dem, 0.0, n * cell, cell, np.array([c]), np.array([c]), np.array([500.0]), RHO,
                                     2000.0, radius)
    assert info["curvature"] and exact == pytest.approx(9.2e-4, rel=0.05)  # tiny for flat ground
    assert tc[0] == pytest.approx(exact, rel=0.05)
    flat, _ = gr.terrain_correction(dem, 0.0, n * cell, cell, np.array([c]), np.array([c]), np.array([500.0]), RHO,
                                    2000.0, radius, curvature=False)
    assert flat[0] == 0
    # rugged terrain: the curvature run equals a flat-Earth run on the DEM lowered by d^2 / 2R at every cell centre
    rng = np.random.default_rng(3)
    m = 201
    rough = 500.0 + np.cumsum(np.cumsum(rng.normal(0, 4, (m, m)), axis=0), axis=1) * 0.05
    cm = m * cell / 2
    xc = (np.arange(m) + 0.5) * cell - cm
    drop = (xc[None, :] ** 2 + xc[::-1, None] ** 2) / (2 * re)
    args = (0.0, m * cell, cell, np.array([cm]), np.array([cm]), np.array([float(rough[m // 2, m // 2])]), RHO, 1e5, 1e5)
    curved, _ = gr.terrain_correction(rough, *args, near_subdivision=1)
    lowered, _ = gr.terrain_correction(rough - drop, *args, near_subdivision=1, curvature=False)
    assert curved[0] == pytest.approx(lowered[0], rel=1e-9) and curved[0] != pytest.approx(
        gr.terrain_correction(rough, *args, near_subdivision=1, curvature=False)[0][0], rel=1e-4)


def test_dem_at_is_bilinear():
    dem = np.array([[0.0, 10.0], [20.0, 30.0]])  # rows go south
    # centres at (5, 15), (15, 15), (5, 5), (15, 5) with x0 = 0, y1 = 20, cell = 10
    assert gr.dem_at(dem, 0.0, 20.0, 10.0, 10.0, 10.0)[0] == pytest.approx(15.0)
    assert gr.dem_at(dem, 0.0, 20.0, 10.0, 5.0, 15.0)[0] == pytest.approx(0.0)
    assert gr.dem_at(dem, 0.0, 20.0, 10.0, 0.0, 20.0)[0] == pytest.approx(0.0)  # clamped beyond the centres
