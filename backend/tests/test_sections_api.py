"""Cross-section API end to end on PostGIS with a synthetic DEM, geology and drillholes.

All data in this test are SYNTHETIC (constructed so that every expected value is analytic).
"""

import json
import math

import numpy as np
import pytest
import rasterio
from pyproj import Geod, Transformer
from rasterio.transform import from_origin

from .conftest import upload

CRS = "EPSG:31983"  # SIRGAS 2000 / UTM 23S
TO_WGS = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
TO_UTM = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
Y0 = 7793000.0  # section along this northing, A at E 601000, A' at E 605000


def plane_z(e, n):
    return 500.0 + 0.02 * (e - 600000.0) - 0.01 * (n - 7790000.0)


def ll(e, n):
    return list(TO_WGS.transform(e, n))


@pytest.fixture
def setup(client, project, tmp_path):
    pid = project["id"]
    # --- DEM: 10 m pixels, plane surface, a NoData block between E 603900-604100
    x0, y0, px = 600000.0, 7796000.0, 10.0
    w, h = 600, 600
    cols = x0 + (np.arange(w) + 0.5) * px
    rows = y0 - (np.arange(h) + 0.5) * px
    E, N = np.meshgrid(cols, rows)
    z = plane_z(E, N).astype("float32")
    z[(E > 603900) & (E < 604100)] = -9999
    dem_path = tmp_path / "synthetic_dem.tif"
    with rasterio.open(dem_path, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32", crs=CRS,
                       transform=from_origin(x0, y0, px, px), nodata=-9999) as dst:
        dst.write(z, 1)
    up = upload(client, dem_path)
    r = client.post(f"/api/projects/{pid}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"]})
    assert r.status_code == 201, r.text
    dem = r.json()

    def layer(schema, name):
        r = client.post(f"/api/projects/{pid}/geology/layers", json={"schema_id": schema, "name": name})
        assert r.status_code == 201, r.text
        return r.json()

    units = layer("builtin:geological_unit", "Units")
    for code, e0, e1, color in (("A", 600500, 603000, "#aa0000"), ("B", 603000, 605500, "#0000aa")):
        ring = [ll(e0, 7791000), ll(e1, 7791000), ll(e1, 7795000), ll(e0, 7795000), ll(e0, 7791000)]
        r = client.post(f"/api/datasets/{units['id']}/features", json={"geometry": {"type": "Polygon", "coordinates": [ring]},
                                                                      "properties": {"unit_code": code, "color": color}})
        assert r.status_code == 201, r.text
    faults = layer("builtin:fault", "Faults")
    r = client.post(f"/api/datasets/{faults['id']}/features", json={
        "geometry": {"type": "LineString", "coordinates": [ll(602500, 7791000), ll(602500, 7795000)]},
        "properties": {"fault_type": "normal", "dip_direction": 90, "dip": 60}})
    assert r.status_code == 201, r.text
    st = layer("builtin:structural_measurement", "Structures")
    for e, n, props in (
        (604000, Y0 + 80, {"structure_type": "foliation", "dip_direction": 270, "dip": 30}),
        (604000, Y0 + 500, {"structure_type": "foliation", "dip_direction": 270, "dip": 30}),  # outside the corridor
        (601500, Y0 - 50, {"structure_type": "bedding", "dip_direction": 0, "dip": 40, "azimuth_reference": "magnetic_north"}),
    ):
        r = client.post(f"/api/datasets/{st['id']}/features", json={"geometry": {"type": "Point", "coordinates": ll(e, n)}, "properties": props})
        assert r.status_code == 201, r.text

    # --- drillholes (synthetic)
    zc1, zc2 = plane_z(602000, Y0), plane_z(603000, Y0 + 150)
    (tmp_path / "s_collar.csv").write_text(
        "HOLE,E,N,Z,TD,AZ,DIP\n"
        f"H1,602000,{Y0},{zc1},100,0,-90\n"
        f"H2,603000,{Y0 + 150},{zc2},200,180,-60\n"
        f"H3,603000,{Y0 + 1000},500,100,0,-90\n")
    (tmp_path / "s_lith.csv").write_text("HOLE,FROM,TO,LITH\nH1,0,40,SAP\nH1,40,100,GRN\nH2,0,200,GRN\n")
    up = upload(client, tmp_path / "s_collar.csv", tmp_path / "s_lith.csv")
    path = {i["file"]: i["path"] for i in up["items"]}
    r = client.post(f"/api/projects/{pid}/boreholes/import?upload_id={up['upload_id']}", json={
        "name": "Synthetic holes", "crs": CRS, "dip_convention": "negative_down",
        "collar": {"path": path["s_collar.csv"], "hole_id": "HOLE", "x": "E", "y": "N", "z": "Z", "total_depth": "TD", "azimuth": "AZ", "dip": "DIP"},
        "intervals": [{"path": path["s_lith.csv"], "table": "lithology", "hole_id": "HOLE", "depth_from": "FROM", "depth_to": "TO", "full_coverage": True}]})
    assert r.status_code == 201, r.text
    holes = r.json()
    return {"pid": pid, "dem": dem, "units": units, "faults": faults, "structures": st, "holes": holes}


def make_section(client, s, **kw):
    body = {"name": "A–A′", "crs": CRS, "line_crs": CRS, "line": [[601000, Y0], [605000, Y0]], "width": 200,
            "settings": {"dem_id": s["dem"]["id"], "layer_ids": [s["units"]["id"], s["faults"]["id"], s["structures"]["id"]],
                         "borehole_dataset_ids": [s["holes"]["id"]], "interval_table": "lithology", "interval_field": "LITH"},
            "display": {"ve": 2}}
    body.update(kw)
    r = client.post(f"/api/projects/{s['pid']}/sections", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def true_to_grid(lon, lat, az):
    """Independent: grid azimuth of a geodesic direction (geodesic step projected to UTM)."""
    g = Geod(ellps="GRS80")
    lon2, lat2, _ = g.fwd(lon, lat, az, 1.0)
    (x1, x2), (y1, y2) = TO_UTM.transform([lon, lon2], [lat, lat2])
    return math.degrees(math.atan2(x2 - x1, y2 - y1)) % 360


def test_section_data(client, setup):
    sec = make_section(client, setup)
    assert sec["length"] == pytest.approx(4000) and sec["crs"] == CRS
    d = client.get(f"/api/sections/{sec['id']}/data").json()
    assert d["segments"][0]["azimuth_grid"] == pytest.approx(90)

    # topography = DEM plane (bilinear is exact on a plane), NoData gap reported, not filled
    topo = d["topography"]
    dd, zz = np.array(topo["d"], float), np.array([np.nan if v is None else v for v in topo["z"]], float)
    assert topo["step"] == pytest.approx(10)
    ok = ~np.isnan(zz)
    assert np.allclose(zz[ok], plane_z(601000 + dd[ok], Y0), atol=1e-3)
    gap = dd[~ok]
    assert gap.size > 0 and gap.min() >= 2890 and gap.max() <= 3110
    assert any("NoData" in w for w in d["warnings"])

    # surface units: A on 0-2000 m, B on 2000-4000 m; together they cover the section
    su = d["surface_units"]
    assert [(u["unit"], u["d0"], u["d1"]) for u in su] == [("A", 0, pytest.approx(2000, abs=1e-3)), ("B", pytest.approx(2000, abs=1e-3), 4000)]
    assert su[0]["color"] == "#aa0000"

    # fault crossing at 1500 m; apparent dip from the TRUE dip direction rotated to grid
    (fx,) = d["line_crossings"]
    assert fx["d"] == pytest.approx(1500, abs=1e-3)
    assert fx["trace_section_angle"] == pytest.approx(90, abs=0.05)
    assert fx["z_surface"] == pytest.approx(plane_z(602500, Y0), abs=1e-3)
    lon, lat = TO_WGS.transform(602500, Y0)
    dd_grid = true_to_grid(lon, lat, 90)
    ref = math.degrees(math.atan(math.tan(math.radians(60)) * math.cos(math.radians(90 - dd_grid))))
    assert fx["apparent_dip"] == pytest.approx(ref, abs=0.01)
    assert abs(dd_grid - 90) > 0.1  # convergence is not negligible here (UTM 23S, ~1 deg from CM)

    # structures: one inside the corridor (offset +80, left of A->A'), one outside, one magnetic uncorrected
    sts = sorted(d["structures"], key=lambda s: s["d"])
    assert len(sts) == 2
    mag, fol = sts
    assert fol["d"] == pytest.approx(3000, abs=1e-3) and fol["offset"] == pytest.approx(80, abs=1e-3)
    assert fol["z"] is None and fol["z_source"] is None  # in the NoData block: no elevation invented
    g270 = true_to_grid(*TO_WGS.transform(604000, Y0 + 80), 270)
    assert fol["apparent_dip"] == pytest.approx(math.degrees(math.atan(math.tan(math.radians(30)) * math.cos(math.radians(90 - g270)))), abs=0.01)
    assert fol["apparent_dip"] < -29.9  # dips towards A (west)
    assert mag["azimuth_uncorrected"] is True and mag["offset"] == pytest.approx(-50, abs=1e-3)
    assert abs(mag["apparent_dip"]) < 2.0  # dip direction ~ perpendicular to the section
    assert mag["z"] == pytest.approx(plane_z(601500, Y0 - 50), abs=1e-3) and mag["z_source"] == "dem"
    assert any("magnetic north" in w for w in d["warnings"])

    # drillholes: H1 on the line, H2 inclined towards the line, H3 far away (excluded)
    bh = {h["hole_id"]: h for h in d["boreholes"]}
    assert set(bh) == {"H1", "H2"}
    h1 = bh["H1"]
    assert h1["collar"]["d"] == pytest.approx(1000, abs=1e-3) and h1["collar"]["offset"] == pytest.approx(0, abs=1e-3)
    assert h1["collar"]["dem_z"] == pytest.approx(h1["collar"]["z"], abs=1e-3)
    assert h1["trace"][-1][1] == pytest.approx(plane_z(602000, Y0) - 100, abs=1e-3)
    lith = {i["value"]: i for i in h1["intervals"]}
    assert set(lith) == {"SAP", "GRN"}
    assert lith["SAP"]["path"][0][1] == pytest.approx(plane_z(602000, Y0), abs=1e-3)
    assert lith["SAP"]["path"][-1][1] == pytest.approx(plane_z(602000, Y0) - 40, abs=1e-3)
    h2 = bh["H2"]
    assert h2["collar"]["offset"] == pytest.approx(150, abs=1e-3)
    assert h2["trace"][-1][2] == pytest.approx(150 - 200 * math.cos(math.radians(60)), abs=1e-3)
    assert h2["trace"][-1][1] == pytest.approx(plane_z(603000, Y0 + 150) - 200 * math.sin(math.radians(60)), abs=1e-3)
    assert h2["trace"][-1][0] == pytest.approx(2000, abs=1e-3)
    lo, hi = d["auto_z"]
    assert lo < h2["trace"][-1][1] and hi > max(v for v in topo["z"] if v is not None)
    assert d["provenance"]["inputs"] and d["assumptions"]
    assert d["profiles"] == []
    # any grid can be profiled along the line (here the DEM itself): values equal the plane
    client.patch(f"/api/sections/{sec['id']}", json={"settings": {**sec["settings"], "profile_raster_ids": [setup["dem"]["id"]]}})
    p = client.get(f"/api/sections/{sec['id']}/data").json()["profiles"][0]
    pd_, pv = np.array(p["d"]), np.array([np.nan if v is None else v for v in p["v"]])
    ok = ~np.isnan(pv)
    assert ok.sum() > 100 and np.allclose(pv[ok], plane_z(601000 + pd_[ok], Y0), atol=1e-3)


def test_line_in_wgs84_is_transformed_and_crs_checked(client, setup):
    sec = make_section(client, setup, line_crs="EPSG:4326", line=[ll(601000, Y0), ll(605000, Y0)])
    assert sec["line"][0] == pytest.approx([601000, Y0], abs=1e-3)
    assert sec["length"] == pytest.approx(4000, abs=1e-3)
    assert sec["line_wgs84"][0] == pytest.approx(ll(601000, Y0), abs=1e-9)
    r = client.post(f"/api/projects/{setup['pid']}/sections", json={"name": "x", "crs": "EPSG:4326", "line": [[0, 0], [1, 1]], "width": 10})
    assert r.status_code == 422 and "projected" in r.text
    r = client.post(f"/api/projects/{setup['pid']}/sections", json={"name": "x", "crs": CRS, "line_crs": CRS, "line": [[0, 0], [0, 0]], "width": 10})
    assert r.status_code == 422
    r = client.post(f"/api/projects/{setup['pid']}/sections", json={"name": "x", "crs": CRS, "line_crs": CRS, "line": [[0, 0], [100, 0]], "width": 10,
                                                                    "settings": {"dem_id": setup["units"]["id"]}})
    assert r.status_code == 422 and "raster" in r.text


def test_interpretation_save_concurrency_and_3d_export(client, setup):
    sec = make_section(client, setup)
    feats = [{"id": "F1", "kind": "line", "role": "fault", "coords": [[1500, 540], [1700, 200]], "properties": {"label": "F1"}},
             {"id": "U1", "kind": "polygon", "role": "unit", "coords": [[0, 500], [1000, 500], [1000, 300], [0, 300]], "properties": {"unit_code": "A"}}]
    r = client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": 0, "features": feats})
    assert r.status_code == 200, r.text
    assert r.json()["interpretation_version"] == 1
    assert client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": 0, "features": []}).status_code == 409
    bad = [{"id": "F1", "kind": "line", "role": "fault", "coords": [[0, 0]]}]
    assert client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": 1, "features": bad}).status_code == 422
    got = client.get(f"/api/sections/{sec['id']}").json()
    assert got["interpretation"]["features"][0]["coords"] == [[1500, 540], [1700, 200]]
    assert got["interpretation"]["data_status"] == "interpreted"
    gj = client.get(f"/api/sections/{sec['id']}/interpretation.geojson").json()
    f1 = next(f for f in gj["features"] if f["id"] == "F1")
    assert f1["geometry"]["coordinates"][0] == pytest.approx([602500, Y0, 540])
    assert f1["geometry"]["coordinates"][1] == pytest.approx([602700, Y0, 200])
    u1 = next(f for f in gj["features"] if f["id"] == "U1")
    ring = u1["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and len(ring) == 5
    assert f1["properties"]["data_status"] == "interpreted"
    # observed data are unaffected by interpretation
    d = client.get(f"/api/sections/{sec['id']}/data").json()
    assert "interpretation" not in json.dumps(d["line_crossings"])


def test_patch_delete_duplicate_and_project_file(client, setup):
    sec = make_section(client, setup)
    r = client.patch(f"/api/sections/{sec['id']}", json={"name": "B–B′", "width": 40, "display": {"ve": 5, "z_min": 0}})
    assert r.status_code == 200 and r.json()["width"] == 40 and r.json()["display"]["ve"] == 5
    d = client.get(f"/api/sections/{sec['id']}/data").json()
    assert {s["hole_id"] for s in d["boreholes"]} == {"H1"}  # H2 stays >= 50 m from the line
    client.put(f"/api/sections/{sec['id']}/interpretation", json={"base_version": 0, "features": [
        {"id": "C1", "kind": "line", "role": "contact", "coords": [[0, 480], [4000, 520]]}]})
    doc = client.get(f"/api/projects/{setup['pid']}/export").json()
    assert doc["sections"][0]["name"] == "B–B′" and doc["sections"][0]["interpretation"]["features"][0]["id"] == "C1"
    dup = client.post(f"/api/projects/{setup['pid']}/duplicate").json()
    secs = client.get(f"/api/projects/{dup['id']}/sections").json()
    assert len(secs) == 1 and secs[0]["id"] != sec["id"]
    new_ids = {x["id"] for x in client.get(f"/api/projects/{dup['id']}/datasets").json()}
    s = secs[0]["settings"]
    assert s["dem_id"] in new_ids and set(s["layer_ids"]) <= new_ids and set(s["borehole_dataset_ids"]) <= new_ids
    d2 = client.get(f"/api/sections/{secs[0]['id']}/data").json()
    assert d2["topography"] is not None and d2["surface_units"]
    assert client.delete(f"/api/sections/{sec['id']}").status_code == 204
    assert client.get(f"/api/sections/{sec['id']}").status_code == 404
