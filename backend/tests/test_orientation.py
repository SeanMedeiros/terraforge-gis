"""Reference tests for structural orientation mathematics."""

import math

import numpy as np
import pytest

from terraforge.geology import orientation as o


@pytest.mark.parametrize("strike,dd", [(30, 120), (300, 30), (0, 90), (270, 0), (359.5, 89.5)])
def test_rhr_strike_dip_direction(strike, dd):
    assert o.strike_rhr_to_dip_direction(strike) == pytest.approx(dd)
    assert o.dip_direction_to_strike_rhr(dd) == pytest.approx(strike % 360)


@pytest.mark.parametrize("s,az", [("N30E", 30), ("N30W", 330), ("S30E", 150), ("S30W", 210), ("N0E", 0), ("S90W", 270)])
def test_quadrant_bearings(s, az):
    assert o.parse_quadrant_bearing(s) == pytest.approx(az)


@pytest.mark.parametrize(
    "text,dd,dip",
    [
        ("N30E 45SE", 120, 45),
        ("N30E/45NW", 300, 45),
        ("S45W 30NW", 315, 30),
        ("030/45SE", 120, 45),
        ("210/45SE", 120, 45),  # same plane written from the other strike end
        ("dd:120/45", 120, 45),
        ("rhr:030/45", 120, 45),
    ],
)
def test_parse_plane(text, dd, dip):
    got = o.parse_plane(text)
    assert got == pytest.approx((dd, dip))


@pytest.mark.parametrize("bad", ["030/45", "N30E 45NE", "N100E 45SE", "dd:400/30", "dd:120/95"])
def test_parse_plane_rejects_ambiguous_or_invalid(bad):
    with pytest.raises(o.OrientationError):
        o.parse_plane(bad)


def test_pole_of_plane():
    assert o.pole_of_plane(120, 45) == pytest.approx((300, 45))
    assert o.pole_of_plane(0, 0) == pytest.approx((180, 90))
    assert o.plane_from_pole(300, 45) == pytest.approx((120, 45))
    # pole vector is perpendicular to every line in the plane
    n = o.plane_normal(120, 45)
    for rake in (0, 37, 90, 151):
        assert abs(n @ o.line_to_vector(*o.line_from_rake(120, 45, rake))) < 1e-12


def test_vector_round_trip():
    for t, p in [(0, 0), (45, 30), (359, 89), (123.4, 12.3)]:
        tt, pp = o.vector_to_line(o.line_to_vector(t, p))
        assert pp == pytest.approx(p, abs=1e-9)
        if p > 0:
            assert tt == pytest.approx(t, abs=1e-9)


def test_rake_reference():
    # Plane strike 000 (RHR) dip 30 -> dd 090; rake 30.
    # Analytic: plunge = asin(sin(rake) sin(dip)); tan(trend - strike) = tan(rake) cos(dip)
    t, p = o.line_from_rake(90, 30, 30)
    assert p == pytest.approx(math.degrees(math.asin(0.5 * 0.5)), abs=1e-10)
    assert t == pytest.approx(math.degrees(math.atan(math.tan(math.radians(30)) * math.cos(math.radians(30)))), abs=1e-10)
    assert o.line_from_rake(90, 30, 0) == pytest.approx((0, 0))
    assert o.line_from_rake(90, 30, 90) == pytest.approx((90, 30))  # rake 90 = dip line
    assert o.rake_of_line(90, 30, t, p) == pytest.approx(30, abs=1e-9)
    with pytest.raises(o.OrientationError):
        o.rake_of_line(90, 30, 0, 60)


def test_plane_intersection_symmetric_reference():
    # Planes dd 000/45 and dd 090/45 intersect along trend 045 with plunge atan(tan45*cos45)
    t, p = o.plane_intersection(0, 45, 90, 45)
    assert t == pytest.approx(45, abs=1e-10)
    assert p == pytest.approx(math.degrees(math.atan(math.cos(math.radians(45)))), abs=1e-10)
    with pytest.raises(o.OrientationError):
        o.plane_intersection(10, 20, 10, 20)


def test_apparent_dip():
    assert o.apparent_dip(90, 45, 90) == pytest.approx(45)
    assert o.apparent_dip(90, 45, 0) == pytest.approx(0, abs=1e-12)
    assert o.apparent_dip(90, 45, 270) == pytest.approx(-45)
    assert o.apparent_dip(90, 45, 150) == pytest.approx(math.degrees(math.atan(math.cos(math.radians(60)))))


def test_projection_radii():
    xy = o.project([0, 90, 0, 0], [0, 0, 90, 45], "equal_area")
    assert xy[0] == pytest.approx([0, 1])  # north, horizontal -> top of primitive
    assert xy[1] == pytest.approx([1, 0])  # east
    assert xy[2] == pytest.approx([0, 0], abs=1e-12)  # vertical -> centre
    assert np.hypot(*xy[3]) == pytest.approx(math.sqrt(2) * math.sin(math.radians(22.5)))
    ea = o.project([0], [45], "equal_angle")
    assert np.hypot(*ea[0]) == pytest.approx(math.tan(math.radians(22.5)))


def test_equal_area_property():
    """Uniformly distributed directions must give uniform density on the Schmidt net."""
    rng = np.random.default_rng(3)
    v = rng.normal(size=(200000, 3))
    v[:, 2] = np.abs(v[:, 2])
    t, p = zip(*[(0, 0)])  # placeholder to keep linters calm
    tr = np.degrees(np.arctan2(v[:, 1], v[:, 0])) % 360
    pl = np.degrees(np.arcsin(v[:, 2] / np.linalg.norm(v, axis=1)))
    xy = o.project(tr, pl, "equal_area")
    r = np.hypot(xy[:, 0], xy[:, 1])
    # fraction inside radius 0.5 should equal area ratio 0.25
    assert (r < 0.5).mean() == pytest.approx(0.25, abs=0.005)
    _ = (t, p)


def test_great_circle_points_lie_in_plane():
    pts = o.plane_great_circle(120, 45, 31)
    n = o.plane_normal(120, 45)
    for t, p in pts:
        assert abs(o.line_to_vector(t, p) @ n) < 1e-9


def _sample_vmf(mean, kappa, n, rng):
    """Wood (1994) sampler for the von Mises-Fisher distribution on S2."""
    w = 1 + np.log(rng.random(n) + (1 - rng.random(n)) * np.exp(-2 * kappa)) / kappa
    phi = rng.random(n) * 2 * np.pi
    s = np.sqrt(np.clip(1 - w**2, 0, None))
    local = np.column_stack([s * np.cos(phi), s * np.sin(phi), w])
    mean = mean / np.linalg.norm(mean)
    a = np.array([1.0, 0, 0]) if abs(mean[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(mean, a)
    u /= np.linalg.norm(u)
    v = np.cross(mean, u)
    return local[:, 0:1] * u + local[:, 1:2] * v + local[:, 2:3] * mean


def test_fisher_statistics_recovers_parameters():
    rng = np.random.default_rng(42)
    mean = o.line_to_vector(130, 40)
    v = _sample_vmf(mean, 50.0, 4000, rng)
    f = o.fisher_stats(v)
    assert o.angle_between_lines(f.mean_trend, f.mean_plunge, 130, 40) < 0.5
    assert f.kappa == pytest.approx(50, rel=0.06)
    # alpha95 ~ 140 / sqrt(k N) degrees for large k (Fisher approximation)
    assert f.alpha95 == pytest.approx(140 / math.sqrt(50 * 4000), rel=0.1)


def test_fisher_axial_handles_mixed_hemisphere_vectors():
    v = np.array([o.line_to_vector(90, 2), -o.line_to_vector(270, 2) * -1, o.line_to_vector(270, 1)])
    f = o.fisher_stats(v, axial=True)
    assert f.mean_plunge < 3
    assert f.mean_trend % 180 == pytest.approx(90, abs=2)


def test_fisher_identical_vectors():
    f = o.fisher_stats(np.tile(o.line_to_vector(10, 20), (5, 1)))
    assert f.alpha95 == 0.0 and f.kappa == math.inf


def test_eigen_girdle_recovers_fold_axis():
    """Poles to planes that all contain one axis lie on a great circle whose pole (e3) is the axis."""
    axis = (40.0, 20.0)
    # better construction: rotate a plane containing the axis around the axis
    av = o.line_to_vector(*axis)
    perp = np.cross(av, [0, 0, 1.0])
    perp /= np.linalg.norm(perp)
    other = np.cross(av, perp)
    poles = []
    for ang in np.radians(np.arange(0, 180, 7.5)):
        normal = math.cos(ang) * perp + math.sin(ang) * other
        poles.append(normal)
    e = o.orientation_tensor(np.array(poles))
    assert o.angle_between_lines(*e.eigenvectors[2], *axis) < 1e-6
    assert e.K < 0.2  # girdle


def test_eigen_cluster_shape():
    rng = np.random.default_rng(7)
    v = _sample_vmf(o.line_to_vector(200, 60), 100, 500, rng)
    e = o.orientation_tensor(v)
    assert e.K > 1 and e.eigenvalues[0] > 0.95
    assert abs(sum(e.eigenvalues) - 1) < 1e-12


def test_rose_counts():
    r = o.rose_counts([5, 185, 95, 275, 359], bin_size=10, axial=True)
    assert r["n"] == 5 and len(r["counts"]) == 36
    assert r["counts"][0] == 2 and r["counts"][18] == 2  # mirrored
    assert r["counts"][9] == 2  # 95 and 275 fold to 95
    d = o.rose_counts([5, 185, 359], bin_size=30, axial=False)
    assert d["counts"][0] == 1 and d["counts"][6] == 1 and d["counts"][11] == 1
    with pytest.raises(o.OrientationError):
        o.rose_counts([1], bin_size=7)
