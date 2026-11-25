"""End-to-end API workflow tests against a real PostGIS database."""

import io
import json
import math

import geopandas as gpd
import numpy as np
import pyogrio
import pytest
import rasterio
from PIL import Image
from pyproj import Transformer

from .conftest import SAMPLES, upload, wait_job

GPKG = SAMPLES / "synthetic_geology_utm23s.gpkg"
DEM = SAMPLES / "synthetic_dem_utm23s.tif"
CSV = SAMPLES / "synthetic_soil_samples_utm23s.csv"
TO_WGS = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True)


def lonlat_to_tile(lon, lat, z):
    n = 2**z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def import_layer(client, project, up, layer=None, **kw):
    item = next(i for i in up["items"] if i["kind"] in ("vector", "table", "raster"))
    body = {"path": item["path"], "layer": layer, **kw}
    return client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json=body)


def test_health(client):
    r = client.get("/api/system/health").json()
    assert r["status"] == "ok" and r["postgis"]


def test_inspect_geopackage(client):
    up = upload(client, GPKG)
    item = up["items"][0]
    assert item["kind"] == "vector"
    assert set(item["layers"]) == {"geological_units", "structural_measurements", "faults"}
    assert item["crs"]["epsg"] == 31983
    r = client.get(f"/api/uploads/{up['upload_id']}/inspect", params={"path": item["path"], "layer": "faults"}).json()
    assert r["geometry_type"] == "LineString" and r["feature_count"] == 2


def test_vector_import_preserves_coordinates_and_attributes(client, project):
    up = upload(client, GPKG)
    r = import_layer(client, project, up, layer="structural_measurements")
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["feature_count"] == 60 and ds["crs"]["epsg"] == 31983 and ds["crs"]["origin"] == "source"
    assert ds["source_sha256"] and ds["data_status"] == "raw"
    # Export in native CRS and compare with source exactly
    resp = client.get(f"/api/datasets/{ds['id']}/export", params={"format": "gpkg"})
    assert resp.status_code == 200
    out = gpd.read_file(io.BytesIO(resp.content))
    src = gpd.read_file(GPKG, layer="structural_measurements")
    assert out.crs.to_epsg() == 31983
    np.testing.assert_allclose(out.geometry.x.values, src.geometry.x.values, atol=1e-9)
    np.testing.assert_allclose(out.geometry.y.values, src.geometry.y.values, atol=1e-9)
    np.testing.assert_allclose(out["dip"].values, src["dip"].values)
    assert list(out["station"]) == list(src["station"])
    # WGS84 display geometry is consistent with PROJ
    first_id = client.get(f"/api/datasets/{ds['id']}/features", params={"limit": 1}).json()["features"][0]["id"]
    f = client.get(f"/api/datasets/{ds['id']}/features/{first_id}").json()
    lon, lat = TO_WGS.transform(*f["geometry_native"]["coordinates"][:2])
    assert f["geometry"]["coordinates"][0] == pytest.approx(lon, abs=1e-9)
    assert f["geometry"]["coordinates"][1] == pytest.approx(lat, abs=1e-9)


def test_assigning_conflicting_crs_is_refused(client, project):
    up = upload(client, GPKG)
    r = import_layer(client, project, up, layer="faults", assign_crs="EPSG:4326")
    assert r.status_code == 422 and "reprojection" in r.text


def test_csv_requires_explicit_crs(client, project):
    up = upload(client, CSV)
    item = up["items"][0]
    assert item["kind"] == "table" and item["guess_x"] == "easting" and item["guess_y"] == "northing"
    r = import_layer(client, project, up, x_field="easting", y_field="northing")
    assert r.status_code == 422 and "CRS" in r.text
    r = import_layer(client, project, up, x_field="easting", y_field="northing", assign_crs="EPSG:31983")
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["crs"]["origin"] == "user_assigned" and ds["feature_count"] == 120
    lin = client.get(f"/api/datasets/{ds['id']}/lineage").json()
    assert lin["runs"][0]["operation"] == "import.vector"
    assert any("assigned by the user" in w for w in lin["runs"][0]["warnings"])


def test_vector_tiles_and_identify(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="geological_units").json()
    lon, lat = TO_WGS.transform(604300, 7794400)  # inside the synthetic granite (centre 604300, 7794400)
    x, y = lonlat_to_tile(lon, lat, 12)
    r = client.get(f"/api/tiles/vector/{ds['id']}/12/{x}/{y}.pbf")
    assert r.status_code == 200 and len(r.content) > 100
    r = client.get(f"/api/tiles/vector/{ds['id']}/12/0/0.pbf")
    assert r.status_code == 204
    idf = client.get(f"/api/projects/{project['id']}/identify",
                     params={"lon": lon, "lat": lat, "tolerance_m": 1, "dataset_ids": ds["id"]}).json()
    codes = {res["properties"]["unit_code"] for res in idf["results"]}
    assert codes == {"Ng"}


def test_attribute_table_filter_sort_stats(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="structural_measurements").json()
    src = gpd.read_file(GPKG, layer="structural_measurements")
    r = client.get(f"/api/datasets/{ds['id']}/features",
                   params={"filter_field": "dip", "filter_op": "gt", "filter_value": "50", "sort": "dip", "order": "desc"}).json()
    assert r["total"] == int((src["dip"] > 50).sum())
    dips = [f["properties"]["dip"] for f in r["features"]]
    assert dips == sorted(dips, reverse=True)
    st = client.get(f"/api/datasets/{ds['id']}/stats").json()
    dip = next(f for f in st["fields"] if f["field"] == "dip")
    assert dip["mean"] == pytest.approx(src["dip"].mean())
    assert dip["min"] == pytest.approx(src["dip"].min())


def test_editing_validation_and_audit(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="geological_units").json()
    did = ds["id"]
    lon0, lat0 = TO_WGS.transform(601000, 7799000)
    lon1, lat1 = TO_WGS.transform(601500, 7799500)
    poly = {"type": "Polygon", "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]]}
    r = client.post(f"/api/datasets/{did}/features", json={"geometry": poly, "properties": {"unit_code": "X1"}})
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["warnings"], "new polygon overlaps an existing unit -> topology warning expected"
    # native coordinates are back in UTM
    xs = [c[0] for c in f["geometry_native"]["coordinates"][0]]
    assert min(xs) == pytest.approx(601000, abs=1e-6) and max(xs) == pytest.approx(601500, abs=1e-6)
    bowtie = {"type": "Polygon", "coordinates": [[[lon0, lat0], [lon1, lat1], [lon1, lat0], [lon0, lat1], [lon0, lat0]]]}
    r = client.post(f"/api/datasets/{did}/features", json={"geometry": bowtie, "properties": {}})
    assert r.status_code == 422 and "Self-intersection" in r.text
    r = client.post(f"/api/datasets/{did}/features", json={"geometry": {"type": "Point", "coordinates": [lon0, lat0]}})
    assert r.status_code == 422 and "geometry type" in r.text
    r = client.post(f"/api/datasets/{did}/features", json={"geometry": poly, "properties": {"nope": 1}})
    assert r.status_code == 422
    # add field + typed attribute edit
    assert client.post(f"/api/datasets/{did}/fields", json={"name": "thickness_m", "type": "real"}).status_code == 201
    r = client.patch(f"/api/datasets/{did}/features/{f['id']}", json={"properties": {"thickness_m": "12.5"}})
    assert r.json()["properties"]["thickness_m"] == 12.5
    r = client.patch(f"/api/datasets/{did}/features/{f['id']}", json={"properties": {"thickness_m": "abc"}})
    assert r.status_code == 422
    r = client.delete(f"/api/datasets/{did}/features/{f['id']}")
    assert r.status_code == 200 and r.json()["feature"]["properties"]["unit_code"] == "X1"
    log = client.get(f"/api/datasets/{did}/edits").json()
    assert [e["operation"] for e in log] == ["delete", "update", "insert"]
    assert client.get(f"/api/datasets/{did}").json()["feature_count"] == 4


def test_spatial_select(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="structural_measurements").json()
    src = gpd.read_file(GPKG, layer="structural_measurements")
    xmin, ymin, xmax, ymax = 600000, 7792500, 605000, 7800000
    (lon0, lon1), (lat0, lat1) = TO_WGS.transform([xmin, xmax], [ymin, ymax])
    poly = {"type": "Polygon", "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]]}
    ids = client.post(f"/api/datasets/{ds['id']}/select", json={"geometry": poly}).json()["ids"]
    # Rectangle in UTM is not exactly a rectangle in lon/lat; allow tiny edge tolerance by checking points away from edges
    inside = src.cx[xmin + 20:xmax - 20, ymin + 20:ymax - 20]
    assert len(ids) >= len(inside)
    assert len(ids) <= len(src.cx[xmin - 20:xmax + 20, ymin - 20:ymax + 20])


def test_raster_import_tiles_sampling_histogram(client, project):
    up = upload(client, DEM)
    r = import_layer(client, project, up)
    assert r.status_code == 201, r.text
    ds = r.json()
    md = ds["metadata"]
    assert md["count"] == 1 and md["nodata"] == [-9999.0] and md["overviews"]
    with rasterio.open(DEM) as src:
        z = src.read(1, masked=True)
        assert md["stats"][0]["min"] == pytest.approx(float(z.min()), rel=1e-6)
        x, y = 605012.5, 7795012.5  # a pixel centre
        row, col = src.index(x, y)
        expected = float(z[row, col])
    lon, lat = TO_WGS.transform(x, y)
    idf = client.get(f"/api/projects/{project['id']}/identify",
                     params={"lon": lon, "lat": lat, "dataset_ids": ds["id"]}).json()
    assert idf["results"][0]["bands"][0]["value"] == pytest.approx(expected, rel=1e-6)
    # nodata pixel reports nodata
    lon, lat = TO_WGS.transform(600050, 7799950)
    idf = client.get(f"/api/projects/{project['id']}/identify",
                     params={"lon": lon, "lat": lat, "dataset_ids": ds["id"]}).json()
    assert idf["results"][0]["bands"][0]["nodata"] is True
    tx, ty = lonlat_to_tile(*TO_WGS.transform(605000, 7796000), 13)
    png = client.get(f"/api/tiles/raster/{ds['id']}/13/{tx}/{ty}.png", params={"cmap": "terrain"})
    assert png.status_code == 200
    img = np.array(Image.open(io.BytesIO(png.content)))
    assert img.shape == (256, 256, 4) and (img[..., 3] == 255).sum() > 1000
    h = client.get(f"/api/datasets/{ds['id']}/histogram", params={"bins": 32}).json()
    assert sum(h["counts"]) == int(z.count())
    # Original preserved byte-for-byte
    assert client.get(f"/api/datasets/{ds['id']}/source").content == DEM.read_bytes()


def test_hillshade_job_and_provenance(client, project):
    up = upload(client, DEM)
    dem = import_layer(client, project, up).json()
    v = client.post(f"/api/projects/{project['id']}/jobs/validate",
                    json={"operation": "terrain.hillshade", "inputs": {"dem": dem["id"]}, "parameters": {"azimuth": 400}}).json()
    assert not v["valid"]
    r = client.post(f"/api/projects/{project['id']}/jobs",
                    json={"operation": "terrain.hillshade", "inputs": {"dem": dem["id"]}, "parameters": {"azimuth": 315, "altitude": 45}})
    assert r.status_code == 202, r.text
    job = wait_job(client, r.json()["id"])
    assert job["status"] == "succeeded", job
    out_id = job["output_dataset_ids"][0]
    out = client.get(f"/api/datasets/{out_id}").json()
    assert out["data_status"] == "processed" and out["metadata"]["dtypes"] == ["uint8"]
    # Compare an interior pixel with the analytic implementation on the source array
    from terraforge.processing.terrain import hillshade_from_gradients, horn_gradients

    with rasterio.open(DEM) as src:
        z = src.read(1).astype("float64")
    dzdx, dzdy = horn_gradients(z[99:102, 199:202], 25.0, 25.0)
    expected = round(1 + 254 * float(hillshade_from_gradients(dzdx, dzdy, 315, 45)[0, 0]))
    resp = client.get(f"/api/datasets/{out_id}/export", params={"format": "tif"})
    with rasterio.open(io.BytesIO(resp.content)) as hs:
        a = hs.read(1)
        assert hs.nodata == 0
        assert int(a[100, 200]) == expected
        assert (a[0, :] == 0).all() and (a[:7, :11] == 0).all()  # edges and nodata neighbourhood
    lin = client.get(f"/api/datasets/{out_id}/lineage").json()
    ops = sorted(r["operation"] for r in lin["runs"])
    assert ops == ["import.raster", "terrain.hillshade"]
    hs_run = next(r for r in lin["runs"] if r["operation"] == "terrain.hillshade")
    assert hs_run["parameters"]["azimuth"] == 315 and hs_run["library_versions"]["gdal"]
    assert any("z_factor" in w for w in hs_run["warnings"])


def test_geographic_dem_rejected_for_terrain(client, project):
    up = upload(client, DEM)
    dem = import_layer(client, project, up).json()
    r = client.post(f"/api/projects/{project['id']}/jobs",
                    json={"operation": "raster.reproject", "inputs": {"raster": dem["id"]}, "parameters": {"target_crs": "EPSG:4326"}})
    job = wait_job(client, r.json()["id"])
    assert job["status"] == "succeeded", job
    geo = job["output_dataset_ids"][0]
    r = client.post(f"/api/projects/{project['id']}/jobs",
                    json={"operation": "terrain.slope", "inputs": {"dem": geo}, "parameters": {}})
    assert r.status_code == 422 and "geographic" in r.text


def test_vector_reprojection_job(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="structural_measurements").json()
    r = client.post(f"/api/projects/{project['id']}/jobs",
                    json={"operation": "vector.reproject", "inputs": {"layer": ds["id"]}, "parameters": {"target_crs": "EPSG:4674"}})
    job = wait_job(client, r.json()["id"])
    assert job["status"] == "succeeded", job
    out = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}/export", params={"format": "gpkg"})
    g = gpd.read_file(io.BytesIO(out.content))
    src = gpd.read_file(GPKG, layer="structural_measurements")
    t = Transformer.from_crs("EPSG:31983", "EPSG:4674", always_xy=True)
    ex, ey = t.transform(src.geometry.x.values, src.geometry.y.values)
    assert g.crs.to_epsg() == 4674
    np.testing.assert_allclose(g.geometry.x.values, ex, atol=1e-10)
    np.testing.assert_allclose(g.geometry.y.values, ey, atol=1e-10)
    assert list(g["station"]) == list(src["station"])


def test_project_save_load_autosave_export_duplicate(client, project):
    pid = project["id"]
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="faults").json()
    state = {
        "layers": [{"id": "g1", "type": "group", "name": "Geology", "visible": True, "children": [
            {"id": "l1", "type": "layer", "datasetId": ds["id"], "name": "Faults", "visible": True, "opacity": 0.8,
             "style": {"kind": "single", "stroke": "#c00", "strokeWidth": 2}}]}],
        "view": {"center": [-44.0, -19.9], "zoom": 11.5, "bearing": 12, "pitch": 0},
        "bookmarks": [{"name": "Fault zone", "center": [-44.0, -19.9], "zoom": 13}],
    }
    assert client.put(f"/api/projects/{pid}/state", json={"state": state}).status_code == 200
    got = client.get(f"/api/projects/{pid}").json()
    assert got["state"] == state and not got["has_recovery"]
    # autosave does not overwrite the saved state; recovery is offered
    st2 = json.loads(json.dumps(state))
    st2["view"]["zoom"] = 14
    client.put(f"/api/projects/{pid}/autosave", json={"state": st2})
    got = client.get(f"/api/projects/{pid}").json()
    assert got["state"]["view"]["zoom"] == 11.5 and got["has_recovery"]
    assert client.get(f"/api/projects/{pid}/recovery").json()["state"]["view"]["zoom"] == 14
    v = client.get(f"/api/projects/{pid}/validate", params={"verify_checksums": True}).json()
    assert v["valid"], v
    # project file round-trip
    doc = client.get(f"/api/projects/{pid}/export").json()
    assert doc["format"] == "terraforge-project" and doc["datasets"][0]["id"] == ds["id"]
    assert "features" not in json.dumps(doc["datasets"])  # data not embedded
    client.put(f"/api/projects/{pid}/state", json={"state": {"layers": []}})
    r = client.post("/api/projects/import", files={"file": ("p.tfproj.json", json.dumps(doc).encode())})
    assert r.status_code == 201 and r.json()["state"] == state and r.json()["missing_datasets"] == []
    dup = client.post(f"/api/projects/{pid}/duplicate").json()
    dup_full = client.get(f"/api/projects/{dup['id']}").json()
    new_ds = dup_full["datasets"][0]
    assert new_ds["id"] != ds["id"] and new_ds["feature_count"] == 2
    assert dup_full["state"]["layers"][0]["children"][0]["datasetId"] == new_ds["id"]
    assert client.get(f"/api/projects/{dup['id']}/validate").json()["valid"]


def test_crs_endpoints(client):
    r = client.post("/api/crs/transform", json={"source_crs": "EPSG:4326", "target_crs": "EPSG:31983",
                                                "coordinates": [[-45, 0]]}).json()
    assert r["coordinates"][0] == pytest.approx([500000, 10000000], abs=1e-6)
    assert client.get("/api/crs/info", params={"code": "EPSG:31983"}).json()["units"] == "metre"
    assert client.get("/api/crs/info", params={"code": "foo"}).status_code == 422


def test_export_formats(client, project):
    up = upload(client, GPKG)
    ds = import_layer(client, project, up, layer="faults").json()
    for fmt in ("geojson", "shp", "csv", "fgb"):
        r = client.get(f"/api/datasets/{ds['id']}/export", params={"format": fmt})
        assert r.status_code == 200, (fmt, r.text)
    gj = json.loads(client.get(f"/api/datasets/{ds['id']}/export", params={"format": "geojson"}).content)
    assert -50 < gj["features"][0]["geometry"]["coordinates"][0][0] < -40  # RFC 7946 lon/lat
    r = client.get(f"/api/datasets/{ds['id']}/export", params={"format": "gpkg", "crs": "EPSG:3857"})
    assert gpd.read_file(io.BytesIO(r.content)).crs.to_epsg() == 3857
    _ = pyogrio  # imported for completeness


def test_shapefile_zip_upload(client, project, tmp_path):
    import zipfile

    src = gpd.read_file(GPKG, layer="faults")
    shp = tmp_path / "faults.shp"
    src.to_file(shp)
    z = tmp_path / "faults.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for p in tmp_path.glob("faults.*"):
            if p.suffix != ".zip":
                zf.write(p, p.name)
    up = upload(client, z)
    assert up["items"][0]["path"].endswith("faults.shp")
    ds = import_layer(client, project, up).json()
    assert ds["feature_count"] == 2 and ds["crs"]["epsg"] == 31983
    # multi-file source: integrity check covers all components (.shp/.shx/.dbf/.prj) and detects tampering
    v = client.get(f"/api/projects/{project['id']}/validate", params={"verify_checksums": True}).json()
    assert not [i for i in v["issues"] if "hecksum" in i["message"]]
    from terraforge.db import session_factory
    from terraforge.models import Dataset
    from terraforge.services.storage import abs_from_data

    with session_factory()() as db:
        dbf = abs_from_data(db.get(Dataset, __import__("uuid").UUID(ds["id"])).source_path).with_suffix(".dbf")
    dbf.write_bytes(dbf.read_bytes() + b" ")
    v = client.get(f"/api/projects/{project['id']}/validate", params={"verify_checksums": True}).json()
    assert [i for i in v["issues"] if i["message"] == "Checksum mismatch for faults"]


def test_3d_vector_z_preserved(client, project, tmp_path):
    """Regression: geometries with Z must import and export with Z intact (geom_native is unconstrained)."""
    from shapely.geometry import LineString, Point

    g = gpd.GeoDataFrame({"name": ["a", "b"]}, geometry=[Point(605000, 7795000, 912.5), Point(605100, 7795100, 899.25)], crs="EPSG:31983")
    p = tmp_path / "pts3d.gpkg"
    g.to_file(p, layer="pts3d")
    lines = gpd.GeoDataFrame({"n": [1]}, geometry=[LineString([(605000, 7795000, 900), (605200, 7795100, 850)])], crs="EPSG:31983")
    lines.to_file(p, layer="lines3d")
    up = upload(client, p)
    for layer, src in (("pts3d", g), ("lines3d", lines)):
        ds = import_layer(client, project, up, layer=layer).json()
        assert ds["metadata"]["has_z"] is True
        out = gpd.read_file(io.BytesIO(client.get(f"/api/datasets/{ds['id']}/export", params={"format": "gpkg"}).content))
        assert out.geometry.has_z.all()
        np.testing.assert_allclose(np.array([c for geom in out.geometry for c in geom.coords]), np.array([c for geom in src.geometry for c in geom.coords]))
