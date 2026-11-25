"""Point clouds: algorithms on analytic and SYNTHETIC data (outliers, PMF ground filter, TIN/IDW, grids), and the
API workflow (LAS/LAZ import with CRS rules, statistics, preview, ground classification, DTM/DSM/CHM/density)."""

import struct

import laspy
import numpy as np
import pytest
import rasterio
from scipy.ndimage import map_coordinates

from terraforge import lidar as L
from terraforge.services.storage import abs_from_data

from .conftest import SAMPLES, upload, wait_job

LAZ = SAMPLES / "synthetic_lidar_unclassified_utm23s.laz"
TRUTH = np.load(SAMPLES / "synthetic_lidar_truth.npz")["classification"]


def _path(dsid):
    import uuid

    from terraforge.db import session_factory
    from terraforge.models import Dataset

    with session_factory()() as s:
        return abs_from_data(s.get(Dataset, uuid.UUID(dsid)).storage_path)


def _dem_at(x, y):
    with rasterio.open(SAMPLES / "synthetic_dem_utm23s.tif") as d:
        arr = d.read(1).astype(float)
        inv = ~d.transform
    c, r = inv * (np.asarray(x), np.asarray(y))
    return map_coordinates(arr, [np.asarray(r) - 0.5, np.asarray(c) - 0.5], order=1)


def test_grid_statistics_and_interpolation_exact_on_planes():
    rng = np.random.default_rng(0)
    x, y = rng.uniform(0, 100, 20000), rng.uniform(0, 50, 20000)
    z = 10 + 0.1 * x - 0.05 * y
    g = L.GridSpec.covering(x, y, 5.0)
    assert (g.nx, g.ny) == (20, 10)
    cx, cy = g.centres()
    truth = 10 + 0.1 * cx[None, :] - 0.05 * cy[:, None]
    tin = L.interpolate_surface(x, y, z, g, "tin")
    assert np.nanmax(np.abs(tin - truth)) < 1e-9  # linear TIN reproduces a plane exactly
    idw = L.interpolate_surface(x, y, z, g, "idw")
    assert np.nanmax(np.abs(idw - truth)) < 0.1  # IDW is not exact on planes (weighted mean of neighbours: bias ~ gradient × spacing)
    c = L.grid_count(x, y, g)
    assert c.sum() == 20000
    mx = L.grid_stat(x, y, z, g, "max")
    assert np.all(mx >= L.grid_stat(x, y, z, g, "mean")) and np.all(L.grid_stat(x, y, z, g, "min") <= mx)
    # gaps are not filled
    keep = ~((x > 40) & (x < 60))
    t2 = L.interpolate_surface(x[keep], y[keep], z[keep], g, "tin", max_gap=4)
    assert np.isnan(t2[:, (cx > 44) & (cx < 56)]).all()
    assert L.decimate_indices(10, 20).tolist() == list(range(10))
    d = L.decimate_indices(1000, 100, seed=3)
    assert len(d) == 100 and np.all(np.diff(d) > 0) and np.array_equal(d, L.decimate_indices(1000, 100, seed=3))


def test_outliers_and_pmf_on_synthetic_tile():
    las = laspy.read(LAZ)
    x, y, z = np.asarray(las.x), np.asarray(las.y), np.asarray(las.z)
    low = L.low_outliers(x, y, z)
    assert (low == (TRUTH == 7)).all()  # all 60 planted outliers, no false positive (incl. ground under canopy)
    g, steps = L.pmf_ground(x[~low], y[~low], z[~low])
    gt = TRUTH[~low] == 2
    assert [s["window_cells"] for s in steps] == [3, 5, 9, 17, 33] and steps[-1]["dh_m"] == pytest.approx(2.7)
    assert (g & gt).sum() / gt.sum() > 0.999  # ground kept
    assert (g & ~gt).sum() / (~gt).sum() < 0.001  # buildings and canopy removed
    # a window smaller than the buildings leaves roofs as ground (documented limitation)
    g9, _ = L.pmf_ground(x[~low], y[~low], z[~low], max_window_m=10)
    assert g9[TRUTH[~low] == 6].mean() > 0.5
    with pytest.raises(L.LidarError):
        L.pmf_ground(x, y, z, cell=1, max_window_m=1)


def _imp(client, project, path, **body):
    up = upload(client, path)
    assert up["items"][0]["kind"] == "pointcloud", up
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"], **body})
    return r, up


def _job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 300)
    assert j["status"] == "succeeded", j
    return j


def test_pointcloud_import_rules(client, project, tmp_path):
    r, up = _imp(client, project, LAZ, assign_crs="EPSG:4326")
    assert r.status_code == 422 and "already defines a CRS" in r.text
    assert up["items"][0]["crs"]["epsg"] == 31983 and up["items"][0]["point_count"] == 480000
    # a LAS without CRS needs one, and it must be projected
    h = laspy.LasHeader(point_format=1, version="1.2")
    las = laspy.LasData(h)
    las.x, las.y, las.z = np.array([0.0, 10, 20]), np.array([0.0, 5, 10]), np.array([1.0, 2, 3])
    las.write(tmp_path / "nocrs.las")
    r, up = _imp(client, project, tmp_path / "nocrs.las")
    assert up["items"][0]["crs_missing"] and r.status_code == 422 and "no CRS" in r.text
    r, _ = _imp(client, project, tmp_path / "nocrs.las", assign_crs="EPSG:4326")
    assert r.status_code == 422 and "projected" in r.text
    r, _ = _imp(client, project, tmp_path / "nocrs.las", assign_crs="EPSG:31983")
    assert r.status_code == 201, r.text
    assert any("assigned by the user" in w for w in r.json()["metadata"]["pointcloud"]["warnings"])


def test_pointcloud_workflow(client, project):
    r, _ = _imp(client, project, LAZ, name="Lidar tile (synthetic)")
    assert r.status_code == 201, r.text
    ds = r.json()
    pc = ds["metadata"]["pointcloud"]
    assert ds["kind"] == "pointcloud" and ds["feature_count"] == 480000 and pc["classes"] == {"1": 480000}
    assert pc["density_per_m2"] == pytest.approx(2.0, rel=0.02) and pc["fraction_unclassified"] == 1
    assert pc["version"] == "1.4" and pc["point_format"] == 6 and any("vertical" in w.lower() for w in pc["warnings"])
    fp = client.get(f"/api/datasets/{pc['footprint_layer']}").json()
    assert fp["geometry_type"].endswith("Polygon")
    # binary preview
    b = client.get(f"/api/datasets/{ds['id']}/pointcloud/preview.bin", params={"max_points": 100000}).content
    n, ox, oy = struct.unpack("<Idd", b[:20])
    assert n == 100000 and len(b) == 20 + n * 16
    xs = np.frombuffer(b[20:20 + 4 * n], "<f4") + ox
    assert xs.min() >= 603800 - 0.01 and xs.max() <= 604400 + 0.01
    # DTM before classification is refused
    rr = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "pointcloud.rasterize", "inputs": {"cloud": ds["id"]},
                                                                 "parameters": {"product": "dtm"}})
    assert rr.status_code == 422 and "no ground points" in rr.text
    j = _job(client, project, "pointcloud.classify_ground", {"cloud": ds["id"]}, {})
    cl = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    cpc = cl["metadata"]["pointcloud"]
    assert cpc["processing"][-1]["n_low_noise"] == 60 and cl["data_status"] == "processed"
    out = laspy.read(_path(cl["id"]))
    cls = np.asarray(out.classification)
    assert (cls[TRUTH == 7] == 7).all()
    assert (cls[TRUTH == 2] == 2).mean() > 0.999 and (cls[np.isin(TRUTH, [5, 6])] == 1).mean() > 0.999
    src = laspy.read(LAZ)
    assert np.array_equal(np.asarray(out.X), np.asarray(src.X)) and np.array_equal(np.asarray(out.intensity), np.asarray(src.intensity))
    assert out.header.parse_crs().to_epsg() == 31983
    assert laspy.read(_path(ds["id"])).classification.max() == 1  # original untouched
    # rasters
    res = {}
    for prod in ("dtm", "dsm", "chm", "density"):
        jj = _job(client, project, "pointcloud.rasterize", {"cloud": cl["id"]}, {"product": prod, "resolution_m": 2.0})
        res[prod] = client.get(f"/api/datasets/{jj['output_dataset_ids'][0]}").json()
    with rasterio.open(_path(res["dtm"]["id"])) as d:
        a = d.read(1)
        rows, cols = np.mgrid[0:d.height, 0:d.width]
        xx, yy = rasterio.transform.xy(d.transform, rows.ravel(), cols.ravel())
    e = a.ravel() - _dem_at(xx, yy)
    assert np.sqrt(np.nanmean(e ** 2)) < 0.05 and np.isnan(a).mean() < 0.03  # bare earth recovered to cm level
    assert res["dtm"]["metadata"]["pointcloud_product"]["units"] == "m"
    with rasterio.open(_path(res["chm"]["id"])) as d:
        chm = d.read(1)
    assert np.nanmax(chm) > 5 and np.nanmax(chm) < 20 and np.nanpercentile(chm, 50) < 0.2
    with rasterio.open(_path(res["density"]["id"])) as d:
        den = d.read(1)
    assert np.nanmean(den[2:-2, 2:-2]) == pytest.approx(2.0, rel=0.05)
    dl = client.get(f"/api/datasets/{cl['id']}/pointcloud/download")
    assert dl.status_code == 200 and dl.content[:4] == b"LASF"
