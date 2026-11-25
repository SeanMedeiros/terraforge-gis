"""3-D geological model through the API on the SYNTHETIC demo data: defaults, constraint preview (map contacts,
structural data, a drillhole contact), refusals, model job, outputs and consistency of the modelled geological map
with the input map."""

import json
import math

import geopandas as gpd
import numpy as np
import pytest

from .conftest import SAMPLES, upload, wait_job

GPKG = SAMPLES / "synthetic_geology_utm23s.gpkg"


def _imp(client, project, path, **body):
    up = upload(client, path)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"], **body})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def setup(client, project, tmp_path):
    dem = _imp(client, project, SAMPLES / "synthetic_dem_utm23s.tif")
    units = _imp(client, project, GPKG, layer="geological_units")
    struct = _imp(client, project, GPKG, layer="structural_measurements")
    # one vertical drillhole logging Pmv over Pms (contact at 50 m) — constructed for this test
    (tmp_path / "c.csv").write_text("HOLE_ID,E,N,Z,TD,AZ,DIP\nT1,607000,7796000,900,200,0,-90\n")
    (tmp_path / "l.csv").write_text("HOLE_ID,FROM,TO,UNIT\nT1,0,5,soil\nT1,5,50,Pmv\nT1,50,200,Pms\n")
    up = upload(client, tmp_path / "c.csv", tmp_path / "l.csv")
    p = {i["file"]: i["path"] for i in up["items"]}
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json={
        "name": "Test hole", "crs": "EPSG:31983", "dip_convention": "negative_down",
        "collar": {"path": p["c.csv"], "hole_id": "HOLE_ID", "x": "E", "y": "N", "z": "Z", "total_depth": "TD", "azimuth": "AZ", "dip": "DIP"},
        "intervals": [{"path": p["l.csv"], "table": "lithology", "hole_id": "HOLE_ID", "depth_from": "FROM", "depth_to": "TO", "full_coverage": True}]})
    assert r.status_code == 201, r.text
    return dem, units, struct, r.json()


def _spec(units, struct, holes, extent, res=(32, 24, 20), with_orient=True):
    src = [{"type": "map_units", "dataset_id": units["id"], "unit_field": "unit_code", "spacing_m": 150}]
    if with_orient:
        src.append({"type": "orientations", "dataset_id": struct["id"], "unit": "Pms", "convention": "dip_direction", "azimuth_field": "dip_direction",
                    "dip_field": "dip", "azimuth_reference": "true_north", "filter_field": "structure_type", "filter_values": ["foliation", "bedding"]})
    if holes:
        src.append({"type": "drillholes", "dataset_id": holes["id"], "table": "lithology", "field": "UNIT", "mapping": {"Pmv": "Pmv", "Pms": "Pms"}})
    return {"name": "Synthetic model", "extent": extent, "resolution": list(res),
            "series": [{"name": "Metamorphic pile", "kind": "stratigraphic", "relation": "erode", "units": ["Pmv", "Pms"]}],
            "basement": "Pmq", "colors": {"Pmq": "#e8d9a8", "Pms": "#b8c9a1", "Pmv": "#7fa58a"}, "sources": src}


def test_geomodel_preview_job_and_outputs(client, project, setup):
    dem, units, struct, holes = setup
    d = client.get(f"/api/projects/{project['id']}/geomodels/defaults", params={"dem_id": dem["id"]}).json()
    assert d["extent"][:4] == [600000.0, 610000.0, 7792500.0, 7800000.0] and d["extent"][4] < d["extent"][5]
    extent = d["extent"][:4] + [0.0, 1200.0]
    pv = client.post(f"/api/projects/{project['id']}/geomodels/preview", params={"dem_id": dem["id"]}, json=_spec(units, struct, holes, extent)).json()
    assert pv["ok"], pv
    c = pv["constraints"]
    assert c["points"]["Pms"] > 20 and c["points"]["Pmv"] > 20 and c["orientations"]["Pms"] > 30
    assert any("Ng" in w for w in pv["warnings"])  # granite not in the pile: stated, not modelled
    hole_pts = [p for p in pv["points"] if p["source"] == "drillhole T1"]
    assert len(hole_pts) == 1 and hole_pts[0]["surface"] == "Pmv" and hole_pts[0]["z"] == pytest.approx(850, abs=0.01)
    # true-north azimuths converted to grid: normals tilt towards ~ESE (dip direction 120°) after convergence
    o = np.array([[p["gx"], p["gy"]] for p in pv["orientations"]])
    az = np.degrees(np.arctan2(o[:, 0], o[:, 1])) % 360
    assert 100 < np.median(az) < 140
    bad = client.post(f"/api/projects/{project['id']}/geomodels/preview", params={"dem_id": dem["id"]},
                      json=_spec(units, struct, holes, extent, with_orient=False)).json()
    assert not bad["ok"] and "no orientation" in bad["error"]
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "geomodel.compute", "inputs": {"dem": dem["id"]},
                                                                "parameters": _spec(units, struct, holes, extent)})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 300)
    assert j["status"] == "succeeded", j
    model = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    gmap = client.get(f"/api/datasets/{j['output_dataset_ids'][1]}").json()
    g = model["metadata"]["geomodel"]
    assert model["kind"] == "geomodel" and model["data_status"] == "interpreted"
    assert g["unit_ids"] == {"1": "Pmv", "2": "Pms", "3": "Pmq"} and {s["name"] for s in g["surfaces"]} == {"Pmv", "Pms"}
    assert g["cell_counts"]["0"] > 0 and all(g["cell_counts"].get(str(k), 0) > 0 for k in (1, 2, 3))
    assert {units["id"], struct["id"], holes["id"], dem["id"]} <= set(client.get(f"/api/datasets/{model['id']}/lineage").json()["runs"][0]["input_dataset_ids"])
    # the modelled geological map reproduces the input map (contacts honoured at their DEM elevation)
    feats = client.get(f"/api/datasets/{gmap['id']}/features", params={"limit": 100, "geometry": True}).json()["features"]
    from shapely.geometry import shape

    model_map = gpd.GeoDataFrame([f["properties"] for f in feats], geometry=[shape(f["geometry"]) for f in feats], crs="EPSG:4326").to_crs(31983)
    truth = gpd.read_file(GPKG, layer="geological_units").to_crs(31983)
    rng = np.random.default_rng(3)
    pts = gpd.GeoDataFrame(geometry=gpd.points_from_xy(rng.uniform(600500, 609500, 1500), rng.uniform(7793000, 7799500, 1500)), crs=31983)
    a = gpd.sjoin(pts, truth[["unit_code", "geometry"]], predicate="within").drop(columns="index_right")
    a = gpd.sjoin(a, model_map[["unit", "geometry"]], predicate="within")
    a = a[a.unit_code != "Ng"]
    assert len(a) > 1000 and (a.unit_code == a.unit).mean() > 0.9
    # viewer scene, block and downloads
    sc = client.get(f"/api/datasets/{model['id']}/geomodel/scene").json()
    assert len(sc["surfaces"]) == 2 and len(sc["boreholes"]) == 1 and sc["boreholes"][0]["intervals"][1]["unit"] == "Pmv"
    assert len(sc["topography"]["z"]) == 24 and len(sc["topography"]["z"][0]) == 32
    blk = client.get(f"/api/datasets/{model['id']}/geomodel/block.bin").content
    assert len(blk) == 32 * 24 * 20 and set(blk) <= {0, 1, 2, 3}
    vti = client.get(f"/api/datasets/{model['id']}/geomodel/download/model.vti")
    assert vti.status_code == 200 and b'WholeExtent="0 32 0 24 0 20"' in vti.content
    obj = client.get(f"/api/datasets/{model['id']}/geomodel/download/surfaces.obj").text
    assert "o Pmv" in obj and "o Pms" in obj
    assert client.get(f"/api/datasets/{model['id']}/geomodel/download/../../etc").status_code == 404
    inp = json.loads(client.get(f"/api/datasets/{model['id']}/geomodel/download/inputs.json").text)
    assert inp["spec"]["basement"] == "Pmq" and len(inp["points"]) == sum(c["points"].values())
    assert math.isclose(g["cell_size"][0], 10000 / 32)


def test_geomodel_job_refusals(client, project, setup):
    dem, units, struct, _ = setup
    sp = _spec(units, struct, None, [600000, 610000, 7792500, 7800000, 0, 1200], res=(200, 200, 200))
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "geomodel.compute", "inputs": {"dem": dem["id"]}, "parameters": sp})
    assert r.status_code == 422 and "Resolution" in r.text
    sp = _spec(units, struct, None, [600000, 610000, 7792500, 7800000, 0, 1200])
    sp["series"].append({"name": "F", "kind": "fault", "units": ["F1"]})
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "geomodel.compute", "inputs": {"dem": dem["id"]}, "parameters": sp})
    assert r.status_code == 422 and "must come before" in r.text
