"""Ties between cross-sections: where section lines cross, and the mis-ties of their interpretations there.

All data are SYNTHETIC; expected values are analytic or come from an independent implementation (shapely).
"""

import numpy as np
import pytest
from pyproj import Transformer
from shapely.geometry import LineString

from terraforge.geology.sections import line_intersections, misties, z_crossings

from .test_sections_api import CRS, Y0, make_section, setup  # noqa: F401 - fixture re-export


def test_intersections_match_shapely_on_random_polylines():
    rng = np.random.default_rng(7)
    checked = 0
    for _ in range(200):
        a = np.cumsum(rng.normal(0, 300, (rng.integers(2, 7), 2)), axis=0)
        b = np.cumsum(rng.normal(0, 300, (rng.integers(2, 7), 2)), axis=0) + rng.normal(0, 200, 2)
        pts, overlap = line_intersections(a, b)
        assert not overlap
        ref = LineString(a).intersection(LineString(b))
        ref_pts = [] if ref.is_empty else [(g.x, g.y) for g in getattr(ref, "geoms", [ref])]
        assert len(pts) == len(ref_pts)
        for p in ref_pts:
            assert min(np.hypot(p[0] - x, p[1] - y) for x, y in pts) < 1e-6
        checked += len(pts)
    assert checked > 50  # the random set does exercise crossings


def test_intersection_special_cases():
    assert line_intersections([[0, 0], [10, 0]], [[5, -5], [5, 5]]) == ([(5.0, 0.0)], False)
    # crossing exactly at a vertex of both lines: reported once
    assert line_intersections([[0, 0], [5, 5], [10, 0]], [[0, 10], [5, 5], [10, 10]])[0] == [(5.0, 5.0)]
    # collinear overlap has no single tie point
    assert line_intersections([[0, 0], [10, 0]], [[5, 0], [20, 0]]) == ([], True)
    # touching end to end on the same line is a point, not an overlap
    assert line_intersections([[0, 0], [10, 0]], [[10, 0], [20, 0]])[1] is False
    assert line_intersections([[0, 0], [10, 0]], [[0, 1], [10, 1]]) == ([], False)


def test_z_crossings_and_misties():
    v = [[0, 100], [10, 90], [20, 100]]
    assert z_crossings(v, 5) == [95.0]
    assert z_crossings(v, 10) == [90.0]  # vertex counted once
    assert z_crossings(v, 25) == []
    fold = [[0, 0], [10, 10], [0, 20]]  # recumbent: crosses d = 5 twice
    assert z_crossings(fold, 5) == [15.0, 5.0]
    fa = [{"id": "1", "kind": "line", "role": "contact", "coords": [[0, 100], [100, 80]], "properties": {"label": "Top B"}},
          {"id": "2", "kind": "line", "role": "fault", "coords": [[40, 120], [60, 0]], "properties": {"label": "F1"}},
          {"id": "3", "kind": "line", "role": "contact", "coords": [[0, 50], [100, 50]], "properties": {}},  # unnamed: ignored
          {"id": "4", "kind": "polygon", "role": "unit", "coords": [[0, 0], [100, 0], [100, 10]], "properties": {"unit_code": "A"}}]
    fb = [{"id": "x", "kind": "line", "role": "contact", "coords": [[0, 95], [200, 85]], "properties": {"unit_code": "Top B"}}]
    rows = misties(fa, fb, 50.0, 100.0)
    assert [(r["role"], r["name"]) for r in rows] == [("fault", "F1"), ("contact", "Top B")]
    top = rows[1]
    assert top["z_a"] == [90.0] and top["z_b"] == [90.0] and top["dz"] == pytest.approx(0.0)
    assert rows[0]["z_a"] == [60.0] and rows[0]["z_b"] == [] and rows[0]["dz"] is None


def _interp(client, sec, feats):
    r = client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": sec["interpretation_version"], "features": feats})
    assert r.status_code == 200, r.text


def test_ties_api_same_crs(client, setup):  # noqa: F811
    a = make_section(client, setup)  # E-W along Y0 from E 601000 to 605000
    b = make_section(client, setup, name="B–B′", line=[[603000, Y0 - 1000], [603000, Y0 + 1000]])  # S -> N
    c = make_section(client, setup, name="C–C′", line=[[601000, Y0 + 3000], [605000, Y0 + 3000]])  # parallel to A, no tie
    _interp(client, a, [{"id": "c1", "kind": "line", "role": "contact", "coords": [[1500, 480], [2500, 460]], "properties": {"label": "Top GRN"}},
                        {"id": "f1", "kind": "line", "role": "fault", "coords": [[1900, 540], [2100, 200]], "properties": {"label": "F1"}}])
    _interp(client, b, [{"id": "c1", "kind": "line", "role": "contact", "coords": [[0, 480], [2000, 475]], "properties": {"label": "Top GRN"}}])
    r = client.get(f"/api/projects/{setup['pid']}/sections/ties", params={"ids": f"{a['id']},{b['id']},{c['id']}"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["ties"]) == 1 and out["overlaps"] == []
    t = out["ties"][0]
    assert (t["a"], t["b"]) == (a["id"], b["id"])
    assert t["d_a"] == pytest.approx(2000.0, abs=1e-6) and t["d_b"] == pytest.approx(1000.0, abs=1e-6)
    assert (t["x"], t["y"]) == (pytest.approx(603000.0), pytest.approx(Y0))
    assert t["angle"] == pytest.approx(90.0)
    lon, lat = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True).transform(603000.0, Y0)
    assert (t["lon"], t["lat"]) == (pytest.approx(lon, abs=1e-8), pytest.approx(lat, abs=1e-8))
    rows = {m["name"]: m for m in t["misties"]}
    assert rows["Top GRN"]["z_a"] == [470.0] and rows["Top GRN"]["z_b"] == [477.5] and rows["Top GRN"]["dz"] == pytest.approx(7.5)
    assert rows["F1"]["z_a"] == [370.0] and rows["F1"]["z_b"] == [] and rows["F1"]["dz"] is None
    # validation
    base = f"/api/projects/{setup['pid']}/sections/ties"
    assert client.get(base, params={"ids": a["id"]}).status_code == 422
    assert client.get(base, params={"ids": f"{a['id']},{a['id']}"}).status_code == 422
    assert client.get(base, params={"ids": f"{a['id']},00000000-0000-0000-0000-000000000000"}).status_code == 404
    assert client.get(base, params={"ids": f"{a['id']},nope"}).status_code == 400


def test_ties_across_crs_do_not_depend_on_the_crs_used(client, setup):  # noqa: F811
    """B is stored in SIRGAS 2000 / Brazil Polyconic (EPSG:5880), A in UTM 23S. Intersecting in A's CRS
    (B transformed) and in B's CRS (A transformed) must give the same point and the same chainages."""
    a = make_section(client, setup)
    b = make_section(client, setup, name="B–B′", crs="EPSG:5880", line=[[603000, Y0 - 1000], [603200, Y0 + 1000]])
    base = f"/api/projects/{setup['pid']}/sections/ties"
    ab = client.get(base, params={"ids": f"{a['id']},{b['id']}"}).json()["ties"]
    ba = client.get(base, params={"ids": f"{b['id']},{a['id']}"}).json()["ties"]
    assert len(ab) == 1 and len(ba) == 1
    t1, t2 = ab[0], ba[0]
    # same geographic point (1e-7 degrees ~ 1 cm)
    assert t1["lon"] == pytest.approx(t2["lon"], abs=1e-7) and t1["lat"] == pytest.approx(t2["lat"], abs=1e-7)
    # chainage on each section, each in its own CRS, agree within 5 cm whichever CRS the crossing was found in
    assert t1["d_a"] == pytest.approx(t2["d_b"], abs=0.05) and t1["d_b"] == pytest.approx(t2["d_a"], abs=0.05)
    assert t1["angle"] == pytest.approx(t2["angle"], abs=0.05)
    # the tie lies on A (northing Y0) close to where the straight UTM line from (603000, Y0-1000) to (603200, Y0+1000)
    # would cross it; B is straight in EPSG:5880, not in UTM, so allow a small departure
    assert t1["y"] == pytest.approx(Y0, abs=1e-6) and t1["x"] == pytest.approx(603100.0, abs=2.0)
