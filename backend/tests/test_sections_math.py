"""Cross-section geometry: chainage/offset, apparent dip/plunge, convergence, bilinear sampling."""

import math

import numpy as np
import pytest
from pyproj import Proj, Transformer
from shapely.geometry import LineString, Point

from terraforge.geology import sections as sx


def test_locate_straight_line_sign_and_ends():
    ln = sx.SectionLine([[0, 0], [1000, 0]])  # A west -> A' east, azimuth 90
    assert ln.length == 1000 and ln.azimuth[0] == pytest.approx(90)
    loc = ln.locate([300, 300, 1100, -1, 0], [50, -20, 0, 5, 0])
    assert loc.d[:2] == pytest.approx([300, 300])
    assert loc.offset[0] == pytest.approx(50)  # north of an eastward line = left = positive
    assert loc.offset[1] == pytest.approx(-20)
    assert list(loc.inside_ends) == [True, True, False, False, True]


def test_locate_dogleg_and_point_at():
    ln = sx.SectionLine([[0, 0], [100, 0], [100, 100]])
    assert list(ln.chainage) == [0, 100, 200]
    assert ln.azimuth == pytest.approx([90, 0])
    loc = ln.locate([50, 110], [10, 50])
    assert loc.d == pytest.approx([50, 150])
    assert loc.offset == pytest.approx([10, -10])  # east of a northward segment = right = negative
    assert ln.point_at([150])[0] == pytest.approx([100, 50])
    assert ln.segment_at(150) == 1


def test_locate_matches_shapely_for_random_points():
    rng = np.random.default_rng(42)
    xy = np.cumsum(rng.uniform(50, 300, size=(6, 2)) * [1, 1] * rng.choice([-1, 1], size=(6, 2)) * [1, 0.3], axis=0)
    xy[:, 0] = np.cumsum(np.abs(rng.uniform(100, 300, 6)))  # monotonic in x to avoid self-overlap
    ln = sx.SectionLine(xy)
    ls = LineString(xy)
    pts = rng.uniform([xy[:, 0].min(), xy[:, 1].min() - 50], [xy[:, 0].max(), xy[:, 1].max() + 50], size=(300, 2))
    loc = ln.locate(pts[:, 0], pts[:, 1])
    for (x, y), d, o in zip(pts, loc.d, loc.offset):
        p = Point(x, y)
        assert abs(o) == pytest.approx(ls.distance(p), abs=1e-6)
        # chainage: the foot point is at distance |o| from p
        fx, fy = ln.point_at([d])[0]
        assert math.hypot(fx - x, fy - y) == pytest.approx(ls.distance(p), abs=1e-6)


def test_section_errors():
    with pytest.raises(sx.SectionError):
        sx.SectionLine([[0, 0]])
    with pytest.raises(sx.SectionError):
        sx.SectionLine([[0, 0], [0, 0], [10, 0]])


def _apparent_dip_vector(dd, dip, az):
    """Independent: intersection line of the plane with the vertical section plane."""
    r, dr = math.radians(dd), math.radians(dip)
    dvec = np.array([math.sin(r) * math.cos(dr), math.cos(r) * math.cos(dr), -math.sin(dr)])  # (E, N, Up)
    svec = np.array([math.sin(r - math.pi / 2), math.cos(r - math.pi / 2), 0.0])
    n_plane = np.cross(svec, dvec)
    a = math.radians(az)
    u = np.array([math.sin(a), math.cos(a), 0.0])  # section direction (E, N, U)
    n_sec = np.cross(u, [0, 0, 1.0])
    v = np.cross(n_plane, n_sec)
    v /= np.linalg.norm(v)
    if v @ u < 0:
        v = -v
    # v points towards A'; its vertical component (z up) negative = dipping towards A'
    return -math.degrees(math.asin(np.clip(v[2], -1, 1))) if abs(v @ u) > 1e-12 else 90.0


@pytest.mark.parametrize("dd,dip,az", [(90, 60, 90), (90, 60, 0), (90, 60, 270), (130, 35, 75), (300, 80, 10), (45, 10, 200)])
def test_apparent_dip(dd, dip, az):
    got = sx.apparent_dip(dd, dip, az)
    ref = _apparent_dip_vector(dd, dip, az)
    if abs((az - dd) % 180 - 90) < 1e-9:
        assert got == pytest.approx(0, abs=1e-9)
    else:
        assert got == pytest.approx(ref, abs=1e-6)
    assert sx.apparent_dip(dd, dip, dd) == pytest.approx(dip)
    assert sx.apparent_dip(dd, dip, dd + 180) == pytest.approx(-dip)


def test_strike_section_angle():
    assert sx.strike_section_angle(90, 90) == pytest.approx(90)  # section along dip
    assert sx.strike_section_angle(90, 0) == pytest.approx(0)  # section along strike
    assert sx.strike_section_angle(90, 45) == pytest.approx(45)


@pytest.mark.parametrize("t,p,az", [(90, 30, 90), (270, 30, 90), (45, 30, 90), (0, 0, 90), (120, 70, 30)])
def test_apparent_plunge(t, p, az):
    app, obl = sx.apparent_plunge(t, p, az)
    a = math.radians(az)
    u = np.array([math.sin(a), math.cos(a)])
    h = np.array([math.sin(math.radians(t)), math.cos(math.radians(t))]) * math.cos(math.radians(p))
    along = h @ u
    vert = math.sin(math.radians(p))
    if abs(along) < 1e-12 and vert < 1e-12:
        assert app == 0
    else:
        assert abs(app) == pytest.approx(math.degrees(math.atan2(vert, abs(along))), abs=1e-9)
        assert (app >= 0) == (along >= 0)
    assert obl == pytest.approx(math.degrees(math.asin(min(1, abs(h @ np.array([u[1], -u[0]]))))), abs=1e-9)


def test_displayed_angle():
    assert sx.displayed_angle(30, 1) == pytest.approx(30)
    assert sx.displayed_angle(45, 2) == pytest.approx(math.degrees(math.atan(2)))
    assert sx.displayed_angle(-20, 3) < 0
    assert sx.displayed_angle(90, 5) == 90


def test_grid_azimuth_of_true_north_vs_proj():
    # UTM 33N (CM 15E): 2 deg east of CM at 60N, grid north is east of true north
    t = Transformer.from_crs("EPSG:4326", "EPSG:32633", always_xy=True)
    g = float(sx.grid_azimuth_of_true_north(t, 17.0, 60.0)[0])
    approx = -2.0 * math.sin(math.radians(60))  # first-order: gamma = dlambda * sin(phi)
    assert g == pytest.approx(approx, abs=0.02)
    conv = Proj("EPSG:32633").get_factors(17.0, 60.0).meridian_convergence
    assert abs(g) == pytest.approx(abs(conv), abs=1e-4)
    # on the central meridian there is no convergence
    assert float(sx.grid_azimuth_of_true_north(t, 15.0, 45.0)[0]) == pytest.approx(0, abs=1e-6)


def test_bilinear():
    arr = np.arange(12, dtype=float).reshape(3, 4)
    valid = np.ones_like(arr, dtype=bool)
    # pixel centres
    assert sx.bilinear(arr, valid, np.array([0, 3, 2]), np.array([0, 2, 1])) == pytest.approx([0, 11, 6])
    # centre of four pixels -> mean
    assert sx.bilinear(arr, valid, np.array([0.5]), np.array([0.5]))[0] == pytest.approx((0 + 1 + 4 + 5) / 4)
    # a plane is reproduced exactly
    assert sx.bilinear(arr, valid, np.array([1.25]), np.array([1.75]))[0] == pytest.approx(1.75 * 4 + 1.25)
    # outside -> NaN, half-pixel edge clamped
    out = sx.bilinear(arr, valid, np.array([-0.6, -0.4, 3.4, 3.6]), np.array([0, 0, 0, 0]))
    assert np.isnan(out[0]) and out[1] == 0 and out[2] == 3 and np.isnan(out[3])
    valid[1, 1] = False
    assert np.isnan(sx.bilinear(arr, valid, np.array([0.5]), np.array([0.5]))[0])
    assert sx.bilinear(arr, valid, np.array([2.5]), np.array([1.5]))[0] == pytest.approx((6 + 7 + 10 + 11) / 4)


def test_interpretation_validation_and_world_coords():
    ln = sx.SectionLine([[1000, 5000], [2000, 5000]])
    good = [{"id": "f1", "kind": "line", "role": "fault", "coords": [[100, 0], [300, -500]], "properties": {}},
            {"id": "u1", "kind": "polygon", "role": "unit", "coords": [[0, 0], [100, 0], [100, -50]]}]
    assert sx.validate_interpretation(good, ln.length) == []
    with pytest.raises(sx.SectionError):
        sx.validate_interpretation([good[0], good[0]], ln.length)
    with pytest.raises(sx.SectionError):
        sx.validate_interpretation([{"id": "x", "kind": "line", "role": "fault", "coords": [[0, 0]]}], ln.length)
    with pytest.raises(sx.SectionError):
        sx.validate_interpretation([{"id": "x", "kind": "line", "role": "wrong", "coords": [[0, 0], [1, 1]]}], ln.length)
    w = sx.validate_interpretation([{"id": "x", "kind": "line", "role": "contact", "coords": [[0, 0], [1500, 1]]}], ln.length)
    assert w and "beyond" in w[0]
    assert sx.section_to_world(ln, [[250, -40]]) == [[1250, 5000, -40]]
