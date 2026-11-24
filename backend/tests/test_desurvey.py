"""Reference tests for minimum-curvature desurveying (analytic circular arcs)."""

import math

import numpy as np
import pytest

from terraforge.geology.drillholes import (
    DesurveyError, check_intervals, convert_dip, desurvey, direction, to_azimuth_dip,
)

C = (600000.0, 7800000.0, 900.0)


def test_direction_convention():
    assert direction(0, 90) == pytest.approx([0, 0, -1])
    assert direction(90, 0) == pytest.approx([1, 0, 0])
    assert direction(0, 0) == pytest.approx([0, 1, 0])
    assert direction(180, -30) == pytest.approx([0, -math.cos(math.radians(30)), 0.5])
    for az, dip in [(10, 60), (250, -5), (359, 89)]:
        a, d = to_azimuth_dip(direction(az, dip))
        assert (a, d) == pytest.approx((az, dip))


@pytest.mark.parametrize("v,conv,out", [(-60, "negative_down", 60), (60, "positive_down", 60), (30, "inclination_from_vertical", 60), (120, "inclination_from_vertical", -30)])
def test_dip_conventions(v, conv, out):
    assert convert_dip(v, conv) == pytest.approx(out)


def test_vertical_hole():
    d = desurvey(C, [(0, 0, 90), (100, 0, 90)], 150)
    p, t = d.at(130)
    assert p == pytest.approx([C[0], C[1], C[2] - 130])
    assert t == pytest.approx([0, 0, -1])


def test_straight_inclined_hole():
    d = desurvey(C, [(0, 90, 60), (200, 90, 60)], 200)
    p, _ = d.at(200)
    assert p == pytest.approx([C[0] + 200 * 0.5, C[1], C[2] - 200 * math.sin(math.radians(60))])


def _arc(a, b, R, s):
    """Exact circular arc starting at origin with tangent a, curving towards b (orthonormal)."""
    pos = R * math.sin(s / R) * a + R * (1 - math.cos(s / R)) * b
    tan = math.cos(s / R) * a + math.sin(s / R) * b
    return pos, tan


@pytest.mark.parametrize("stations", [[0, 300], [0, 150, 300], [0, 37, 120, 300]])
def test_planar_build_arc_is_exact(stations):
    # Vertical start, building towards north: a = down, b = north
    a, b = np.array([0, 0, -1.0]), np.array([0, 1.0, 0])
    R = 300 / (math.pi / 3)  # 60 degrees over 300 m
    surveys = []
    for s in stations:
        _, t = _arc(a, b, R, s)
        surveys.append((s, *to_azimuth_dip(t)))
    d = desurvey((0, 0, 0), surveys, 300)
    for s in np.linspace(0, 300, 41):
        p, t = d.at(s)
        ep, et = _arc(a, b, R, s)
        assert p == pytest.approx(ep, abs=1e-8)
        assert t == pytest.approx(et, abs=1e-10)


def test_3d_arc_with_azimuth_and_dip_change_is_exact():
    a = direction(30, 70)
    w = np.cross(a, [0, 0, 1.0])
    b = w / np.linalg.norm(w)  # perpendicular to a -> the arc turns in azimuth and dip
    b = np.cross(b, a)
    b = (b + 0.6 * (w / np.linalg.norm(w)))
    b = b - (b @ a) * a
    b /= np.linalg.norm(b)
    R = 250.0
    stations = [0, 80, 210, 400]
    surveys = [(s, *to_azimuth_dip(_arc(a, b, R, s)[1])) for s in stations]
    azs = [x[1] for x in surveys]
    assert max(azs) - min(azs) > 20  # azimuth really changes
    d = desurvey(C, surveys, 400)
    for s in np.linspace(0, 400, 57):
        p, _ = d.at(s)
        assert p == pytest.approx(np.array(C) + _arc(a, b, R, s)[0], abs=1e-7)
    assert all(abs(x - math.degrees(1 / R) * 30) < 1e-9 for x in d.dogleg_severity)


def test_azimuth_wrap_around_north():
    d1 = desurvey(C, [(0, 359, 60), (100, 1, 60)], 100)
    d2 = desurvey(C, [(0, -1 + 360, 60), (100, 1, 60)], 100)
    assert d1.at(100)[0] == pytest.approx(d2.at(100)[0])
    # symmetric turn across north: mid-way tangent points due north, end point has no net easting drift
    az_mid = to_azimuth_dip(d1.at(50)[1])[0]
    assert min(az_mid, 360 - az_mid) == pytest.approx(0, abs=1e-9)
    assert d1.at(100)[0][0] - C[0] == pytest.approx(0, abs=1e-9)


def test_extrapolation_rules_are_reported():
    d = desurvey(C, [(20, 45, 60), (60, 45, 60)], 200)
    assert any("First survey at 20" in w for w in d.warnings)
    p, _ = d.at(200)
    assert p == pytest.approx(np.array(C) + 200 * direction(45, 60))
    v = desurvey(C, [], 50)
    assert any("VERTICAL" in w for w in v.warnings) and v.at(50)[0] == pytest.approx([C[0], C[1], C[2] - 50])
    c = desurvey(C, [], 50, default_orientation=(120, 55))
    assert c.at(50)[0] == pytest.approx(np.array(C) + 50 * direction(120, 55))


@pytest.mark.parametrize("surveys", [[(0, 0, 95)], [(0, 400, 60)], [(0, 0, 60), (0, 10, 60)], [(-5, 0, 60)], [(0, 0, 90), (10, 0, -90)]])
def test_invalid_surveys_rejected(surveys):
    with pytest.raises(DesurveyError):
        desurvey(C, surveys, 100)


def test_dogleg_severity_warning():
    d = desurvey(C, [(0, 0, 60), (30, 20, 60)], 30, dls_warn=5)
    assert any("Dogleg severity" in w for w in d.warnings)


def test_trace_contains_stations_and_td():
    d = desurvey(C, [(0, 0, 60), (33.3, 10, 62)], 101)
    mds, xyz = d.trace(step=10)
    assert 33.3 in [round(m, 6) for m in mds] and mds[-1] == 101 and len(mds) == len(xyz)


def test_interval_checks():
    td = {"A": 100.0, "B": 50.0}
    rows = [("A", 0, 10), ("A", 10, 25), ("A", 30, 40), ("A", 38, 60), ("A", 90, 110), ("B", 5, 5), ("Z", 0, 1), ("B", 0, 50)]
    issues = check_intervals(rows, td)
    rules = sorted(i["rule"] for i in issues)
    assert rules == ["beyond_td", "from_to", "gap", "gap", "orphan", "overlap"]
    gap = next(i for i in issues if i["rule"] == "gap" and i["from"] == 25)
    assert gap["to"] == 30 and gap["level"] == "info"
    full = check_intervals([("A", 2, 10), ("A", 10, 80)], td, full_coverage=True)
    assert [(i["from"], i["to"], i["level"]) for i in full] == [(0.0, 2, "warning"), (80, 100.0, "warning")]
