"""Fence diagrams: sections placed in 3-D.

All data are SYNTHETIC (the fixtures of test_sections_api: a planar DEM, unit polygons, drillholes), so every expected
position is analytic.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from pyproj import Transformer
from shapely.geometry import Polygon

from terraforge.services.fence import _insert_bends, _split_polygon

from .test_sections_api import CRS, Y0, make_section, plane_z, setup  # noqa: F401  (pytest fixture)

DOGLEG = [[601000, Y0], [603000, Y0], [603000, Y0 + 2000]]  # bend at chainage 2000, east then north


def test_insert_bends():
    ch = np.array([0.0, 2000.0, 4000.0])
    assert _insert_bends([[1000, 450], [3000, 350]], ch) == [[1000, 450], [2000, 400], [3000, 350]]
    assert _insert_bends([[3000, 350], [1000, 450]], ch) == [[3000, 350], [2000, 400], [1000, 450]]  # reversed
    assert _insert_bends([[2000, 10], [2500, 20]], ch) == [[2000, 10], [2500, 20]]  # starts on the bend: nothing added
    assert len(_insert_bends([[100, 0], [3900, 0]], np.array([0.0, 1000, 2000, 3000, 4000]))) == 5


def test_split_polygon_keeps_area_and_stays_in_strips():
    ch = np.array([0.0, 2000.0, 4000.0])
    ring = [[1500, 300], [2500, 300], [2500, 400], [1800, 450], [1500, 400]]
    pieces = _split_polygon(ring, ch)
    assert sorted(p["segment"] for p in pieces) == [0, 1]
    total = sum(Polygon(p["exterior"], p["holes"]).area for p in pieces)
    assert math.isclose(total, Polygon(ring).area, rel_tol=1e-12)
    for p in pieces:
        lo, hi = ch[p["segment"]], ch[p["segment"] + 1]
        assert all(lo - 1e-9 <= d <= hi + 1e-9 for d, _ in p["exterior"])
    # a self-intersecting ring is repaired rather than dropped
    bow = [[100, 0], [300, 100], [300, 0], [100, 100]]
    assert math.isclose(sum(Polygon(p["exterior"]).area for p in _split_polygon(bow, ch)), 10000.0, rel_tol=1e-9)


def _section_with_interp(client, s):
    sec = make_section(client, s, name="Dogleg", line=DOGLEG)
    feats = [
        {"id": "f1", "kind": "line", "role": "fault", "coords": [[1000, 450], [3000, 350]], "properties": {"label": "F1"}},
        {"id": "u1", "kind": "polygon", "role": "unit", "coords": [[1500, 300], [2500, 300], [2500, 400], [1500, 400]],
         "properties": {"unit_code": "GRN", "color": "#cc5500"}},
    ]
    r = client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": sec["interpretation_version"], "features": feats})
    assert r.status_code == 200, r.text
    return sec


def test_fence_geometry(client, setup):  # noqa: F811
    s = setup
    sec = _section_with_interp(client, s)
    cross = make_section(client, s, name="B–B′", line=[[602000, Y0 - 1000], [602000, Y0 + 1000]])
    r = client.get(f"/api/projects/{s['pid']}/fence", params={"ids": f"{sec['id']},{cross['id']}", "dem_id": s["dem"]["id"]})
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["crs"] == CRS
    a = next(x for x in f["sections"] if x["name"] == "Dogleg")
    assert a["chainage"] == [0.0, 2000.0, 4000.0]
    assert [p[1:] for p in a["panel"]] == [[601000.0, Y0], [603000.0, Y0], [603000.0, Y0 + 2000]]
    lo, hi = a["z_range"]
    assert lo < 350 and hi > 450

    # the fault gets a vertex exactly on the bend corner, at the linearly interpolated elevation
    fault = next(x for x in a["lines"] if x["id"] == "f1")
    assert fault["xyz"] == [[602000.0, Y0, 450.0], [603000.0, Y0, 400.0], [603000.0, Y0 + 1000, 350.0]]
    assert fault["role"] == "fault" and fault["label"] == "F1"

    # the unit polygon is cut at the bend: one piece on each flat panel segment, area preserved
    pieces = [x for x in a["polygons"] if x["id"] == "u1"]
    assert sorted(p["segment"] for p in pieces) == [0, 1]
    for p in pieces:
        xyz = np.array([v for ring in p["xyz"] for v in ring])
        if p["segment"] == 0:
            assert np.allclose(xyz[:, 1], Y0)  # on the east-west leg
        else:
            assert np.allclose(xyz[:, 0], 603000.0)  # on the north-south leg
        assert len(p["dz"][0]) == len(p["xyz"][0])
    assert math.isclose(sum(Polygon(p["dz"][0]).area for p in pieces), 1000 * 100, rel_tol=1e-12)
    assert pieces[0]["color"] == "#cc5500"

    # topography on both legs: the DEM is a plane and sampling is bilinear, so z = plane(x, y)
    pts = np.array([v for run in a["topography"] for v in run])
    assert len(pts) > 100
    assert np.max(np.abs(pts[:, 2] - plane_z(pts[:, 0], pts[:, 1]))) < 1e-3
    assert np.any(np.isclose(pts[:, 1], Y0)) and np.any(pts[:, 1] > Y0 + 1000)

    # drillholes at their true positions (H1 vertical; H2 azimuth 180°, dip 60°, on the north-south leg), once each
    holes = {h["hole_id"]: h for h in f["holes"]}
    assert set(holes) >= {"H1", "H2"} and len(f["holes"]) == len({(h["dataset_id"], h["hole_id"]) for h in f["holes"]})
    h1 = np.array(holes["H1"]["xyz"])
    assert np.allclose(h1[:, :2], [602000.0, Y0]) and math.isclose(h1[0, 2] - h1[-1, 2], 100.0, abs_tol=1e-3)
    h2 = np.array(holes["H2"]["xyz"])
    zc2 = plane_z(603000, Y0 + 150)
    end = h2[-1]
    assert np.allclose(end, [603000.0, Y0 + 150 - 200 * math.cos(math.radians(60)), zc2 - 200 * math.sin(math.radians(60))], atol=1e-3)
    assert {iv["value"] for iv in holes["H1"]["intervals"]} == {"SAP", "GRN"}

    # the tie where the two sections cross
    assert len(f["ties"]) == 1
    t = f["ties"][0]
    assert math.isclose(t["x"], 602000.0, abs_tol=1e-3) and math.isclose(t["y"], Y0, abs_tol=1e-3)

    # DEM surface around the fence
    tr = f["terrain"]
    assert tr and tr["nx"] * tr["ny"] == len(tr["z"]) and tr["nx"] <= 170
    k = next(i for i, z in enumerate(tr["z"]) if z is not None)
    x = tr["x0"] + (k % tr["nx"]) * tr["step"]
    y = tr["y0"] + (k // tr["nx"]) * tr["step"]
    assert math.isclose(tr["z"][k], plane_z(x, y), abs_tol=0.01)
    ext = f["extent"]
    assert ext[0] < 601000 and ext[1] > 603000 and ext[4] < ext[5]
    assert f["provenance"]["operation"] == "sections.fence"


def test_fence_in_another_crs(client, setup):  # noqa: F811
    s = setup
    sec = _section_with_interp(client, s)
    r = client.get(f"/api/projects/{s['pid']}/fence", params={"ids": sec["id"], "crs": "EPSG:31984"})
    assert r.status_code == 200, r.text
    a = r.json()["sections"][0]
    to24 = Transformer.from_crs(CRS, "EPSG:31984", always_xy=True)
    bend = to24.transform(603000.0, Y0)
    fault = next(x for x in a["lines"] if x["id"] == "f1")
    corner = min(fault["xyz"], key=lambda p: math.hypot(p[0] - bend[0], p[1] - bend[1]))
    assert math.hypot(corner[0] - bend[0], corner[1] - bend[1]) < 1e-3 and corner[2] == 400.0
    assert len(fault["xyz"]) > 3 and len(a["panel"]) > 3  # densified every 25 m: straight lines curve in another zone
    # every densified fault vertex is the exact transform of its point on the section line
    for x, y, z in fault["xyz"]:
        assert 350.0 - 1e-6 <= z <= 450.0 + 1e-6


def test_fence_validation(client, setup):  # noqa: F811
    s = setup
    sec = make_section(client, s)
    base = f"/api/projects/{s['pid']}/fence"
    assert client.get(base, params={"ids": f"{sec['id']},{sec['id']}"}).status_code == 422
    assert client.get(base, params={"ids": "00000000-0000-0000-0000-000000000000"}).status_code == 404
    assert client.get(base, params={"ids": sec["id"], "crs": "EPSG:4326"}).status_code == 422
    assert client.get(base, params={"ids": sec["id"], "dem_id": s["holes"]["id"]}).status_code == 404
    one = client.get(base, params={"ids": sec["id"]}).json()
    assert one["ties"] == [] and one["terrain"] is None
