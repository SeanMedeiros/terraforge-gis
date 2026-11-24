"""Numerical reference tests for terrain derivatives (analytic planes)."""

import math

import numpy as np
import pytest

from terraforge.processing import terrain
from terraforge.processing.terrain import (
    aspect_from_gradients,
    hillshade_from_gradients,
    horn_gradients,
    slope_from_gradients,
)


def plane(a_east: float, b_north: float, n=7, res=10.0):
    """z = a*x_east + b*y_north on a north-up grid (row 0 = north)."""
    cols = np.arange(n) * res
    rows = np.arange(n) * res
    X, R = np.meshgrid(cols, rows)
    Y = -R  # northing decreases with row index
    return a_east * X + b_north * Y


@pytest.mark.parametrize("a,b", [(0.1, 0.0), (0.0, 0.2), (0.3, -0.4), (-1.0, 1.0)])
def test_horn_gradient_exact_on_plane(a, b):
    z = plane(a, b)
    dzdx, dzdy = horn_gradients(z, 10.0, 10.0)
    assert np.allclose(dzdx, a)
    assert np.allclose(dzdy, -b)  # south-positive convention


def test_slope_angle_matches_analytic():
    a, b = 0.3, -0.4  # |grad| = 0.5
    dzdx, dzdy = horn_gradients(plane(a, b), 10.0, 10.0)
    s = np.degrees(slope_from_gradients(dzdx, dzdy))
    assert np.allclose(s, math.degrees(math.atan(0.5)), atol=1e-10)
    s2 = np.degrees(slope_from_gradients(dzdx, dzdy, z_factor=2.0))
    assert np.allclose(s2, math.degrees(math.atan(1.0)))


def test_slope_with_rectangular_pixels():
    # 10 m E-W, 20 m N-S pixels; z rises 1 m per metre east
    n = 6
    X = np.tile(np.arange(n) * 10.0, (n, 1))
    dzdx, dzdy = horn_gradients(X * 1.0, 10.0, 20.0)
    assert np.allclose(dzdx, 1.0) and np.allclose(dzdy, 0.0)


@pytest.mark.parametrize(
    "a,b,expected",
    [
        (1.0, 0.0, 270.0),   # rises to east -> faces west
        (-1.0, 0.0, 90.0),   # rises to west -> faces east
        (0.0, 1.0, 180.0),   # rises to north -> faces south
        (0.0, -1.0, 0.0),    # rises to south -> faces north
        (1.0, 1.0, 225.0),   # rises to NE -> faces SW
        (-1.0, -1.0, 45.0),  # rises to SW -> faces NE
    ],
)
def test_aspect_is_downslope_azimuth(a, b, expected):
    dzdx, dzdy = horn_gradients(plane(a, b), 10.0, 10.0)
    asp = aspect_from_gradients(dzdx, dzdy)
    assert np.allclose(asp, expected, atol=1e-9)


def test_aspect_flat_is_nan():
    dzdx, dzdy = horn_gradients(np.full((5, 5), 100.0), 1, 1)
    assert np.isnan(aspect_from_gradients(dzdx, dzdy)).all()


def test_hillshade_flat_equals_sin_altitude():
    dzdx, dzdy = horn_gradients(np.zeros((5, 5)), 1, 1)
    hs = hillshade_from_gradients(dzdx, dzdy, azimuth=315, altitude=30)
    assert np.allclose(hs, math.sin(math.radians(30)))


def test_hillshade_facing_sun_is_one_and_away_is_zero():
    # Surface facing west (aspect 270) with slope = zenith (45 deg) and sun from west at 45 deg altitude
    dzdx, dzdy = horn_gradients(plane(1.0, 0.0), 10, 10)  # slope 45 deg facing west
    hs = hillshade_from_gradients(dzdx, dzdy, azimuth=270, altitude=45)
    assert np.allclose(hs, 1.0)
    hs2 = hillshade_from_gradients(dzdx, dzdy, azimuth=90, altitude=45)
    assert np.allclose(hs2, 0.0)


def test_nan_propagates_from_window():
    z = plane(0.1, 0.1, n=7)
    z[3, 3] = np.nan
    dzdx, dzdy = horn_gradients(z, 10, 10)
    s = slope_from_gradients(dzdx, dzdy)
    # interior cells (2..4 in z) whose 3x3 window covers (3,3) -> NaN; others finite
    assert np.isnan(s[1:4, 1:4]).all()
    assert np.isfinite(s[0, 0]) and np.isfinite(s[4, 4])


def test_block_processing_equals_whole_array(tmp_path, monkeypatch):
    """The halo-based block writer must give the same result regardless of block size."""
    import rasterio
    from rasterio.transform import from_origin

    rng = np.random.default_rng(1)
    z = rng.normal(0, 5, (53, 41)).cumsum(axis=0).astype("float32")
    src = tmp_path / "dem.tif"
    with rasterio.open(src, "w", driver="GTiff", width=41, height=53, count=1, dtype="float32",
                       crs="EPSG:31983", transform=from_origin(600000, 7800000, 10, 10)) as d:
        d.write(z, 1)
    op = terrain.SlopeOp()
    p = terrain.SlopeParams()

    def run(block_rows):
        monkeypatch.setattr(terrain, "BLOCK_ROWS", block_rows)
        out = []
        with rasterio.open(src) as s:
            H = s.height
            for r0 in range(0, H, block_rows):
                r1 = min(H, r0 + block_rows)
                rr0, rr1 = max(0, r0 - 1), min(H, r1 + 1)
                zz = s.read(1, window=rasterio.windows.Window(0, rr0, 41, rr1 - rr0)).astype("float64")
                inner = op.compute_block(zz, 10, 10, p)
                full = np.full((rr1 - rr0, 41), np.nan)
                full[1:-1, 1:-1] = inner
                out.append(full[(r0 - rr0):(r0 - rr0) + (r1 - r0)])
        return np.vstack(out)

    whole = run(1000)
    for br in (1, 2, 7, 16):
        np.testing.assert_allclose(run(br), whole, equal_nan=True)
    # sanity: edges are nodata, interior finite
    assert np.isnan(whole[0]).all() and np.isnan(whole[-1]).all() and np.isnan(whole[:, 0]).all()
    assert np.isfinite(whole[1:-1, 1:-1]).all()
