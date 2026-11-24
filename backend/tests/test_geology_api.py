"""Geology API: schemas, geological layers, QC, conversion, stereonet."""

import math

import geopandas as gpd
import numpy as np
import pytest
from pyproj import Transformer

from terraforge.geology import orientation as ori
from terraforge.geology import schemas as gs

from .conftest import SAMPLES, upload

GPKG = SAMPLES / "synthetic_geology_utm23s.gpkg"
TO_WGS = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True)


def imp(client, project, layer):
    up = upload(client, GPKG)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                    json={"path": up["items"][0]["path"], "layer": layer})
    assert r.status_code == 201, r.text
    return r.json()


def test_builtin_schemas_are_valid_and_listed(client, project):
    r = client.get(f"/api/projects/{project['id']}/geology/schemas").json()
    ids = {s["id"] for s in r}
    assert {"builtin:structural_measurement", "builtin:fault", "builtin:geological_unit"} <= ids
    sm = gs.BUILTIN["builtin:structural_measurement"]
    assert sm.field("dip").max == 90 and sm.by_role("dip_direction").name == "dip_direction"


def test_validate_record_rules():
    s = gs.BUILTIN["builtin:structural_measurement"]
    fm = {f.name: f.name for f in s.fields}
    assert gs.validate_record(s, fm, {"structure_type": "bedding", "dip_direction": 120, "dip": 45}) == []
    e = gs.validate_record(s, fm, {"structure_type": "bedding", "dip_direction": 120})
    assert e and e[0]["rule"] == "conditional"
    e = gs.validate_record(s, fm, {"structure_type": "lineation", "trend": 400, "plunge": 10})
    assert any(x["rule"] == "range" for x in e)
    e = gs.validate_record(s, fm, {"structure_type": "bedrock", "dip_direction": 1, "dip": 1})
    assert e[0]["rule"] == "domain"
    e = gs.validate_record(s, fm, {"structure_type": "joint", "dip_direction": 10, "dip": 5, "azimuth_reference": "magnetic_north"})
    assert e and "declination" in e[0]["message"]
    u = gs.BUILTIN["builtin:geological_unit"]
    assert gs.validate_record(u, {"color": "color", "unit_code": "unit_code"}, {"unit_code": "A", "color": "red"})[0]["rule"] == "type"


def test_custom_schema_create_and_reject_invalid(client, project):
    base = gs.BUILTIN["builtin:sample"].model_dump(by_alias=True)
    base["name"] = "Soil sample (company standard)"
    base["fields"].append({"name": "depth_cm", "type": "real", "min": 0, "max": 200, "unit": "cm"})
    r = client.post(f"/api/projects/{project['id']}/geology/schemas", json={"definition": base})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert any(s["id"] == sid for s in client.get(f"/api/projects/{project['id']}/geology/schemas").json())
    bad = dict(base, fields=base["fields"] + [{"name": "depth_cm", "type": "real"}])
    assert client.post(f"/api/projects/{project['id']}/geology/schemas", json={"definition": bad}).status_code == 422
    bad2 = dict(base, fields=[{"name": "x", "type": "real", "min": 5, "max": 1}])
    assert client.post(f"/api/projects/{project['id']}/geology/schemas", json={"definition": bad2}).status_code == 422


def test_create_geological_layer_and_edit_with_schema_enforcement(client, project):
    r = client.post(f"/api/projects/{project['id']}/geology/layers",
                    json={"schema_id": "builtin:structural_measurement", "name": "Field structures"})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["feature_count"] == 0 and ds["crs"]["epsg"] == 31983 and ds["geometry_type"] == "Point"
    assert ds["metadata"]["geology"]["schema_id"] == "builtin:structural_measurement"
    lin = client.get(f"/api/datasets/{ds['id']}/lineage").json()
    assert lin["runs"][0]["operation"] == "create.geological_layer"
    lon, lat = TO_WGS.transform(605000, 7795000)
    pt = {"type": "Point", "coordinates": [lon, lat]}
    ok = client.post(f"/api/datasets/{ds['id']}/features", json={"geometry": pt, "properties": {"structure_type": "foliation", "dip_direction": 125, "dip": 40}})
    assert ok.status_code == 201, ok.text
    assert ok.json()["geometry_native"]["coordinates"] == pytest.approx([605000, 7795000], abs=1e-6)
    bad = client.post(f"/api/datasets/{ds['id']}/features", json={"geometry": pt, "properties": {"structure_type": "foliation", "dip": 95}})
    assert bad.status_code == 422 and "maximum 90" in bad.text
    bad = client.post(f"/api/datasets/{ds['id']}/features", json={"geometry": pt, "properties": {"structure_type": "folation"}})
    assert bad.status_code == 422 and "allowed values" in bad.text
    # incomplete record is accepted but reported by QC
    client.post(f"/api/datasets/{ds['id']}/features", json={"geometry": pt, "properties": {"structure_type": "lineation", "trend": 30}})
    qc = client.get(f"/api/datasets/{ds['id']}/geology/qc").json()
    assert qc["feature_count"] == 2 and qc["features_with_issues"] == 1
    assert qc["issue_counts"] == {"conditional": 1}


def test_bind_imported_layer_and_qc(client, project):
    ds = imp(client, project, "structural_measurements")
    r = client.put(f"/api/datasets/{ds['id']}/geology", json={"schema_id": "builtin:structural_measurement"})
    assert r.status_code == 200, r.text
    fmap = r.json()["metadata"]["geology"]["field_map"]
    assert fmap["dip_direction"] == "dip_direction" and fmap["structure_type"] == "structure_type"
    qc = client.get(f"/api/datasets/{ds['id']}/geology/qc").json()
    assert qc["features_with_issues"] == 0 and qc["feature_count"] == 60
    r = client.put(f"/api/datasets/{ds['id']}/geology", json={"schema_id": "builtin:structural_measurement", "field_map": {"dip": "nope"}})
    assert r.status_code == 422
    r = client.put(f"/api/datasets/{ds['id']}/geology", json={"schema_id": "builtin:structural_measurement", "field_map": {"dip": "station"}})
    assert r.status_code == 422 and "cannot hold" in r.text


@pytest.mark.parametrize(
    "body,expect",
    [
        ({"text": "N30E 45SE"}, {"dip_direction": 120, "dip": 45, "strike_rhr": 30}),
        ({"kind": "plane", "convention": "strike_rhr/dip", "azimuth": 30, "inclination": 45}, {"dip_direction": 120}),
        ({"kind": "plane", "convention": "dip_direction/dip", "azimuth": 300, "inclination": 20}, {"strike_rhr": 210}),
    ],
)
def test_convert(client, body, expect):
    r = client.post("/api/geology/orientation/convert", json=body)
    assert r.status_code == 200, r.text
    for k, v in expect.items():
        assert r.json()["plane"][k] == pytest.approx(v)


def test_convert_reports_quadrant_pole_and_rake(client):
    r = client.post("/api/geology/orientation/convert", json={"text": "dd:120/45", "rake": 90}).json()
    assert r["plane"]["quadrant"] == "N30E 45SE"
    assert r["plane"]["pole"] == {"trend": 300, "plunge": 45}
    assert r["line_from_rake"]["trend"] == pytest.approx(120) and r["line_from_rake"]["plunge"] == pytest.approx(45)
    assert client.post("/api/geology/orientation/convert", json={"text": "030/45"}).status_code == 422
    assert client.post("/api/geology/orientation/convert", json={"kind": "line", "convention": "strike_rhr/dip", "azimuth": 1, "inclination": 1}).status_code == 422
    i = client.post("/api/geology/orientation/intersection", json={"plane1": [0, 45], "plane2": [90, 45]}).json()
    assert i["trend"] == pytest.approx(45) and i["plunge"] == pytest.approx(math.degrees(math.atan(math.sqrt(0.5))), abs=1e-3)


def test_stereonet_matches_independent_computation(client, project):
    ds = imp(client, project, "structural_measurements")
    sug = client.get(f"/api/datasets/{ds['id']}/structural/fields").json()
    assert sug["planar"]["dip_direction"] == "dip_direction" and sug["type_field"] == "structure_type"
    src = gpd.read_file(GPKG, layer="structural_measurements")
    planar = src[src.structure_type.isin(["foliation", "bedding"])]
    r = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={
        "convention": "dip_direction/dip", "azimuth_field": "dip_direction", "inclination_field": "dip",
        "type_field": "structure_type", "types": ["foliation", "bedding"], "great_circles": True,
    })
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["n_plotted"] == len(planar) and s["kind"] == "poles_to_planes"
    v = ori.lines_to_vectors(((planar.dip_direction + 180) % 360).values, (90 - planar.dip).values)
    f = ori.fisher_stats(v)
    assert s["stats"]["fisher"]["mean_trend"] == pytest.approx(f.mean_trend)
    assert s["stats"]["fisher"]["alpha95"] == pytest.approx(f.alpha95)
    mp = s["stats"]["fisher"]["mean_plane"]
    # synthetic data were generated around dip direction 120 / dip 45 (SE-dipping foliation)
    assert abs(((mp["dip_direction"] - 120 + 180) % 360) - 180) < 8 and abs(mp["dip"] - 45) < 5
    first = s["items"][0]
    assert first["xy"] == pytest.approx(ori.project([first["trend"]], [first["plunge"]])[0].tolist(), abs=1e-6)
    assert len(first["great_circle"]) == 61
    assert sum(s["rose"]["counts"]) == 2 * s["n_plotted"]  # axial rose is mirrored
    assert sum(s["rose_dip_direction"]["counts"]) == s["n_plotted"]
    assert len(s["stats"]["fisher"]["cone"]) == 73


def test_stereonet_skips_invalid_values(client, project):
    r = client.post(f"/api/projects/{project['id']}/geology/layers", json={"schema_id": "builtin:structural_measurement", "name": "x"}).json()
    did = r["id"]
    lon, lat = TO_WGS.transform(605000, 7795000)
    pt = {"type": "Point", "coordinates": [lon, lat]}
    for props in ({"structure_type": "lineation", "trend": 40, "plunge": 20}, {"structure_type": "lineation", "trend": 42, "plunge": 25},
                  {"structure_type": "lineation", "trend": 44}):
        client.post(f"/api/datasets/{did}/features", json={"geometry": pt, "properties": props})
    s = client.post(f"/api/datasets/{did}/structural/stereonet", json={
        "convention": "trend/plunge", "azimuth_field": "trend", "inclination_field": "plunge"}).json()
    assert s["n_plotted"] == 2 and len(s["skipped"]) == 1 and s["kind"] == "lines"
    assert any("skipped" in w for w in s["warnings"])
    _ = np


def test_lineations_lie_in_mean_foliation_plane(client, project):
    """Synthetic lineations were built in their foliation planes (rake 75): the mean lineation must lie
    (within dispersion) in the mean foliation plane, and its rake must be close to 75."""
    ds = imp(client, project, "structural_measurements")
    base = {"type_field": "structure_type"}
    fol = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={
        **base, "convention": "dip_direction/dip", "azimuth_field": "dip_direction", "inclination_field": "dip", "types": ["foliation"]}).json()
    lin = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={
        **base, "convention": "trend/plunge", "azimuth_field": "trend", "inclination_field": "plunge", "types": ["mineral_lineation"]}).json()
    assert lin["n_plotted"] == 12 and lin["kind"] == "lines"
    mp = fol["stats"]["fisher"]["mean_plane"]
    lt, lp = lin["stats"]["fisher"]["mean_trend"], lin["stats"]["fisher"]["mean_plunge"]
    n = ori.plane_normal(mp["dip_direction"], mp["dip"])
    off = math.degrees(math.asin(abs(float(n @ ori.line_to_vector(lt, lp)))))
    assert off < 6
    assert ori.rake_of_line(mp["dip_direction"], mp["dip"], lt, lp, tol_deg=6) == pytest.approx(75, abs=10)
