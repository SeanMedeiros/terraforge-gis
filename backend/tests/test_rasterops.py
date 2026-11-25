"""Raster calculator (safe expression engine), clip, resample, contours and zonal statistics on analytic rasters."""

import uuid

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terraforge.processing.rasterops import ExpressionError, contour_lines, evaluate, parse_expression
from terraforge.services.storage import abs_from_data

from .conftest import upload, wait_job

X0, Y1 = 500000.0, 7800000.0


def _tif(path, arr, res, x0=X0, y1=Y1, nodata=None, dtype="float32"):
    with rasterio.open(path, "w", driver="GTiff", width=arr.shape[-1], height=arr.shape[-2], count=1 if arr.ndim == 2 else arr.shape[0],
                       dtype=dtype, crs="EPSG:31983", transform=from_origin(x0, y1, res, res), nodata=nodata) as d:
        d.write(arr if arr.ndim == 3 else arr[None])
    return path


def _plane(n, res, x0=X0, y1=Y1, a=0.5, b=-0.25, c=100.0):
    cx = x0 + (np.arange(n) + 0.5) * res
    cy = y1 - (np.arange(n) + 0.5) * res
    return c + a * (cx[None, :] - x0) + b * (y1 - cy[:, None])


def _imp(client, project, path, **body):
    up = upload(client, path)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"], **body})
    assert r.status_code == 201, r.text
    return r.json()


def _run(client, project, op, inputs, params, ok=True):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    if not ok:
        return r
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 120)
    assert j["status"] == "succeeded", j
    return j


def _read(dsid):
    from terraforge.db import session_factory
    from terraforge.models import Dataset

    with session_factory()() as s:
        p = abs_from_data(s.get(Dataset, uuid.UUID(dsid)).storage_path)
    with rasterio.open(p) as d:
        return d.read(1, masked=True).astype(float).filled(np.nan), d.transform


def test_expression_engine_whitelist():
    tree, used = parse_expression("(A - B) / (A + B)")
    assert used == {("A", 1), ("B", 1)}
    a, b = np.array([3.0, 1.0]), np.array([1.0, 1.0])
    assert np.allclose(evaluate(tree, {"A_1": a, "B_1": b}), [0.5, 0.0])
    t2, u2 = parse_expression("where((A > 1) and (A_2 <= 5), sqrt(A**2), -1) + pi*0")
    assert u2 == {("A", 1), ("A", 2)}
    assert np.allclose(evaluate(t2, {"A_1": np.array([0.5, 4.0]), "A_2": np.array([1.0, 9.0])}), [-1, -1])
    assert np.allclose(evaluate(parse_expression("1 < A < 3")[0], {"A_1": np.array([0, 2, 4.0])}), [0, 1, 0])
    for bad, msg in [("__import__('os')", "not allowed"), ("A.real", "not allowed"), ("(lambda: 1)()", "not allowed"), ("A[0]", "not allowed"),
                     ("'x' + A", "numeric"), ("G + 1", "Unknown name"), ("open(A)", "not allowed"), ("2 + 3", "no input"), ("A +", "Syntax"),
                     ("[A for A in B]", "not allowed"), ("A if B else C", "not allowed")]:
        with pytest.raises(ExpressionError, match=msg):
            parse_expression(bad)


def test_contour_positions_on_plane_and_cone():
    res = 10.0
    n = 50
    arr = _plane(n, res, a=1.0, b=0.0, c=0.0)  # z = x - X0
    tr = from_origin(X0, Y1, res, res)
    lines = contour_lines(arr, tr, [125.0, 250.0])
    for lev, xy in lines:
        assert np.allclose(xy[:, 0] - X0, lev, atol=1e-6)  # exact for a linear field
    # cone z = r: contour of level L is a circle of radius L (linear interpolation error < 1 % of a cell)
    cx = X0 + (np.arange(n) + 0.5) * res
    cy = Y1 - (np.arange(n) + 0.5) * res
    r = np.hypot(cx[None, :] - (X0 + 250), cy[:, None] - (Y1 - 250))
    (lev, xy), = contour_lines(r, tr, [150.0])
    rr = np.hypot(xy[:, 0] - (X0 + 250), xy[:, 1] - (Y1 - 250))
    assert np.allclose(xy[0], xy[-1]) and np.abs(rr - 150).max() < 0.1 * res


def test_raster_operations_api(client, project, tmp_path):
    n, res = 40, 10.0
    a = _imp(client, project, _tif(tmp_path / "a.tif", _plane(n, res).astype("float32"), res), name="A plane")
    b_arr = np.full((n, n), 2.0, "float32")
    b_arr[5, 5] = 0.0
    b = _imp(client, project, _tif(tmp_path / "b.tif", b_arr, res), name="B const")
    # coarser grid for C: warped onto A's grid
    c = _imp(client, project, _tif(tmp_path / "c.tif", _plane(n // 2, 2 * res).astype("float32"), 2 * res), name="C coarse")
    j = _run(client, project, "raster.calculator", {"A": a["id"], "B": b["id"]}, {"expression": "A / B"})
    assert any("±infinity" in w for w in j["warnings"])
    out, _ = _read(j["output_dataset_ids"][0])
    exp = _plane(n, res) / b_arr
    m = np.isfinite(exp)
    assert np.allclose(out[m], exp[m], rtol=1e-6) and np.isnan(out[5, 5])
    meta = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()["metadata"]
    assert meta["calculator"]["variables"] == {"A": "A plane", "B": "B const"}
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "raster.calculator", "inputs": {"A": a["id"], "C": c["id"]},
                                                                         "parameters": {"expression": "A - C", "resampling": "bilinear"}}).json()
    assert v["valid"] and any("not on A's grid" in w for w in v["warnings"])
    j = _run(client, project, "raster.calculator", {"A": a["id"], "C": c["id"]}, {"expression": "A - C", "resampling": "bilinear"})
    d, _ = _read(j["output_dataset_ids"][0])
    assert np.nanmax(np.abs(d[2:-2, 2:-2])) < 1e-3  # bilinear reproduces a plane in the interior
    r = _run(client, project, "raster.calculator", {"A": a["id"]}, {"expression": "A + B"}, ok=False)
    assert r.status_code == 422 and "no raster B" in r.text
    r = _run(client, project, "raster.calculator", {"A": a["id"]}, {"expression": "A_3 * 2"}, ok=False)
    assert r.status_code == 422 and "1 band" in r.text
    # clip by a polygon covering cells 10..19 (x) and 10..19 (y from top)
    gj = tmp_path / "poly.geojson"
    x0, x1, ytop, ybot = X0 + 100, X0 + 200, Y1 - 100, Y1 - 200
    gj.write_text('{"type":"FeatureCollection","crs":{"type":"name","properties":{"name":"EPSG:31983"}},"features":[{"type":"Feature","properties":{"name":"z1"},'
                  f'"geometry":{{"type":"Polygon","coordinates":[[[{x0},{ybot}],[{x1},{ybot}],[{x1},{ytop}],[{x0},{ytop}],[{x0},{ybot}]]]}}}}]}}')
    poly = _imp(client, project, gj, name="zone")
    j = _run(client, project, "raster.clip", {"raster": a["id"], "mask": poly["id"]}, {"crop": False})
    cl, _ = _read(j["output_dataset_ids"][0])
    assert np.isfinite(cl).sum() == 100 and np.isfinite(cl[10:20, 10:20]).all()
    j = _run(client, project, "raster.clip", {"raster": a["id"], "mask": poly["id"]}, {"crop": True})
    cl2, t2 = _read(j["output_dataset_ids"][0])
    assert cl2.shape == (10, 10) and t2.c == pytest.approx(X0 + 100)
    # resample by averaging 2×2 blocks: the average of a linear field is its value at the new centre
    j = _run(client, project, "raster.resample", {"raster": a["id"]}, {"resolution": 20.0, "method": "average"})
    rs, tr = _read(j["output_dataset_ids"][0])
    assert rs.shape == (20, 20) and np.allclose(rs, _plane(20, 20.0), atol=1e-4)
    # contours of the plane: z = 100 + 0.5x' − 0.25y'; level lines are straight with the right gradient direction
    j = _run(client, project, "raster.contours", {"raster": a["id"]}, {"interval": 10.0, "index_every": 5})
    ct = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert ct["metadata"]["contours"]["n_levels"] == 29 and ct["feature_count"] == 29  # z from 3.75 to 296.25: levels 10…290, one straight line each
    feats = client.get(f"/api/datasets/{ct['id']}/features", params={"limit": 200}).json()["features"]
    assert {f["properties"]["index"] for f in feats if f["properties"]["elev"] % 50 == 0} == {True}
    # zonal statistics: mean of a linear field over a cell-aligned square = value at its centre
    j = _run(client, project, "raster.zonal_stats", {"raster": a["id"], "zones": poly["id"]}, {})
    zs = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}/features", params={"limit": 5}).json()["features"][0]["properties"]
    assert zs["zs_count"] == 100 and zs["zs_nodata"] == 0 and zs["name"] == "z1"
    assert zs["zs_mean"] == pytest.approx(100 + 0.5 * 150 - 0.25 * 150, abs=1e-4)
    assert zs["zs_min"] == pytest.approx(100 + 0.5 * 105 - 0.25 * 195, abs=1e-3)
    ops = {o["id"]: o for o in client.get("/api/processing/operations").json()}
    assert [i["optional"] for i in ops["raster.calculator"]["inputs"]] == [False] + [True] * 5
