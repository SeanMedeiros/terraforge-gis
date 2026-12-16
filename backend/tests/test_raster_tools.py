"""Focal statistics, polygonise and mosaic.

All rasters are SYNTHETIC. Focal statistics are checked against a direct cell-by-cell computation with NumPy's
nan-aware functions; polygons against cell counts; the mosaic against the input values cell by cell.
"""

from collections import Counter

import numpy as np
import pytest
from rasterio.transform import Affine

from terraforge.processing import rastertools as rt
from terraforge.processing.rastertools import combine, focal, footprint, snapped_union

from .test_rasterops import X0, Y1, _imp, _plane, _read, _run, _tif

# ------------------------------------------------------------------ focal: pure


def _brute(arr, stat, fp, min_count=1, keep_nodata=True):
    r = fp.shape[0] // 2
    H, W = arr.shape
    out = np.full(arr.shape, np.nan)
    for i in range(H):
        for j in range(W):
            vals = [arr[i + di, j + dj] for di, dj in np.argwhere(fp) - r
                    if 0 <= i + di < H and 0 <= j + dj < W and np.isfinite(arr[i + di, j + dj])]
            if len(vals) < max(1, min_count) or (keep_nodata and not np.isfinite(arr[i, j])):
                continue
            v = np.array(vals)
            if stat == "majority":
                c = Counter(vals)
                top = max(c.values())
                out[i, j] = min(k for k, n in c.items() if n == top)
            else:
                out[i, j] = {"mean": v.mean(), "median": np.median(v), "min": v.min(), "max": v.max(), "range": v.max() - v.min(),
                             "std": v.std(), "sum": v.sum(), "count": len(v)}[stat]
    return out


@pytest.mark.parametrize("shape,radius", [("square", 1), ("circle", 2), ("square", 2)])
def test_focal_matches_direct_computation(shape, radius):
    rng = np.random.default_rng(3)
    arr = rng.normal(100, 15, (19, 23))
    arr[rng.random(arr.shape) < 0.15] = np.nan
    fp = footprint(shape, radius)
    for stat in ("mean", "median", "min", "max", "range", "std", "sum", "count"):
        for mc, keep in ((1, True), (4, False)):
            got = focal(arr, stat, fp, mc, keep)
            ref = _brute(arr, stat, fp, mc, keep)
            np.testing.assert_allclose(got, ref, rtol=1e-10, atol=1e-9, equal_nan=True, err_msg=f"{stat} {shape} r={radius} mc={mc}")
    cls = rng.integers(1, 5, (19, 23)).astype(float)
    cls[rng.random(cls.shape) < 0.1] = np.nan
    np.testing.assert_array_equal(focal(cls, "majority", fp), _brute(cls, "majority", fp))


def test_footprints_and_plane():
    assert footprint("square", 1).sum() == 9
    assert footprint("circle", 1).sum() == 5  # centre + 4 neighbours at distance 1
    assert footprint("circle", 2).sum() == 13
    assert footprint("circle", 3).sum() == 29
    # on a plane z = a*col + b*row the mean is the plane itself away from the edges, and the 3 x 3 std is
    # sqrt(2/3 * (a^2 + b^2)) (offsets -1, 0, 1 in each direction, independent and uniform)
    a, b = 0.7, -0.3
    rows, cols = np.mgrid[0:12, 0:15]
    z = 50 + a * cols + b * rows
    fp = footprint("square", 1)
    np.testing.assert_allclose(focal(z, "mean", fp)[1:-1, 1:-1], z[1:-1, 1:-1], atol=1e-12)
    np.testing.assert_allclose(focal(z, "std", fp)[1:-1, 1:-1], np.sqrt(2 / 3 * (a * a + b * b)), atol=1e-12)
    np.testing.assert_allclose(focal(z, "range", fp)[1:-1, 1:-1], 2 * (abs(a) + abs(b)), atol=1e-12)


def test_combine_and_snapped_union():
    n = np.nan
    s = [np.array([1.0, n, 3, n]), np.array([2.0, 5, n, n]), np.array([0.0, 6, 9, n])]
    np.testing.assert_array_equal(combine(s, "first"), [1, 5, 3, n])
    np.testing.assert_array_equal(combine(s, "last"), [0, 6, 9, n])
    np.testing.assert_array_equal(combine(s, "min"), [0, 5, 3, n])
    np.testing.assert_array_equal(combine(s, "max"), [2, 6, 9, n])
    np.testing.assert_allclose(combine(s, "mean"), [1, 5.5, 6, n])
    t = Affine(10, 0, 1000, 0, -10, 2000)
    tr, W, H = snapped_union(t, [(1000, 1900, 1100, 2000), (1095, 1872, 1203, 1995)])  # second not on A's cells
    assert (tr.c, tr.f, W, H) == (1000, 2000, 21, 13)  # 1000 -> 1210, 2000 -> 1870 in whole cells of A


# ------------------------------------------------------------------ through the processing API


def test_focal_statistics_api_blocks_are_seamless(client, project, tmp_path, monkeypatch):
    rng = np.random.default_rng(11)
    arr = rng.normal(0, 1, (600, 40)).astype("float32")  # taller than one 512-row block
    arr[rng.random(arr.shape) < 0.05] = -9999
    ds = _imp(client, project, _tif(tmp_path / "noise.tif", arr, 10.0, nodata=-9999))
    ref_in = np.where(arr == -9999, np.nan, arr).astype("float64")
    for stat, rad, shape in (("mean", 2, "square"), ("std", 1, "circle")):
        j = _run(client, project, "raster.focal_stats", {"raster": ds["id"]}, {"statistic": stat, "radius": rad, "shape": shape})
        out, tr = _read(j["output_dataset_ids"][0])
        ref = focal(ref_in, stat, footprint(shape, rad)).astype("float32")
        np.testing.assert_allclose(out, ref, rtol=1e-5, atol=1e-5, equal_nan=True)
        assert (tr.c, tr.f) == (X0, Y1)
    # median with small row blocks (forces several blocks and halos)
    monkeypatch.setattr(rt, "STACK_BUDGET", 40 * 25 * 37)
    j = _run(client, project, "raster.focal_stats", {"raster": ds["id"]}, {"statistic": "median", "radius": 2, "min_valid": 0.5})
    out, _ = _read(j["output_dataset_ids"][0])
    np.testing.assert_allclose(out, focal(ref_in, "median", footprint("square", 2), 13).astype("float32"), rtol=1e-6, equal_nan=True)
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "raster.focal_stats", "inputs": {"raster": ds["id"]},
                                                                 "parameters": {"statistic": "median", "radius": 11}})
    assert r.status_code == 422 and "limited" in r.text


def test_polygonise_api(client, project, tmp_path):
    cls = np.zeros((8, 10), dtype="int16")
    cls[1:3, 1:4] = 5  # 6 cells
    cls[3, 4] = 5  # touches the block above only at a corner
    cls[5:8, 6:10] = 7  # 12 cells
    cls[0, 9] = -1  # NoData
    ds = _imp(client, project, _tif(tmp_path / "classes.tif", cls, 20.0, nodata=-1, dtype="int16"))

    def polys(conn):
        j = _run(client, project, "raster.polygonise", {"raster": ds["id"]}, {"connectivity": conn})
        fc = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}/features", params={"limit": 1000}).json()
        return [f["properties"] for f in fc["features"]]

    p4, p8 = polys(4), polys(8)
    count = lambda ps, v: sorted(p["n_cells"] for p in ps if p["value"] == v)  # noqa: E731
    assert count(p4, 5) == [1, 6] and count(p8, 5) == [7]
    assert count(p4, 7) == [12] and count(p4, 0) == [80 - 6 - 1 - 12 - 1]
    for ps in (p4, p8):
        assert all(abs(p["area"] - p["n_cells"] * 400.0) < 1e-6 for p in ps)
        assert sum(p["n_cells"] for p in ps) == 79  # every valid cell exactly once
    flt = _imp(client, project, _tif(tmp_path / "cont.tif", _plane(6, 10.0).astype("float32"), 10.0))
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "raster.polygonise", "inputs": {"raster": flt["id"]}, "parameters": {}})
    assert r.status_code in (200, 201, 202), r.text  # checked at run time (values are read)
    from .conftest import wait_job

    j = wait_job(client, r.json()["id"], 60)
    assert j["status"] == "failed" and "non-integer" in str(j), j


def test_mosaic_api(client, project, tmp_path):
    res = 10.0
    a = np.full((4, 6), 1.0, dtype="float32")
    b = np.full((4, 6), 2.0, dtype="float32")
    b[0, 0] = -9999
    A = _imp(client, project, _tif(tmp_path / "A.tif", a, res))
    B = _imp(client, project, _tif(tmp_path / "B.tif", b, res, x0=X0 + 40, y1=Y1 - 20, nodata=-9999))  # overlaps A by 2 x 2 cells
    for rule, overlap in (("first", 1.0), ("last", 2.0), ("min", 1.0), ("max", 2.0), ("mean", 1.5)):
        j = _run(client, project, "raster.mosaic", {"A": A["id"], "B": B["id"]}, {"rule": rule})
        out, tr = _read(j["output_dataset_ids"][0])
        assert out.shape == (6, 10) and (tr.c, tr.f, tr.a) == (X0, Y1, res)
        assert np.all(out[0:2, 0:6] == 1) and np.all(out[2:4, 0:4] == 1)
        assert np.all(out[2:4, 6:10] == 2) and np.all(out[4:6, 4:10] == 2)
        assert out[2, 4] == 1.0  # B's NoData cell: only A counts there, whatever the rule
        assert np.all(out[2:4, 5] == overlap) and out[3, 4] == overlap
        assert np.isnan(out[0:2, 6:10]).all() and np.isnan(out[4:6, 0:4]).all()  # outside both inputs
    # a raster off A's cells and one in another CRS are accepted with a warning
    C = _imp(client, project, _tif(tmp_path / "C.tif", a, res, x0=X0 + 5))
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "raster.mosaic", "inputs": {"A": A["id"], "B": C["id"]}, "parameters": {}})
    v = r.json()
    assert r.status_code == 200 and v["valid"] and any("not aligned" in w for w in v["warnings"]), v
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "raster.mosaic", "inputs": {"A": A["id"], "B": B["id"]}, "parameters": {}})
    assert r.json()["valid"] and r.json()["warnings"] == []  # aligned: copied, not resampled
    import rasterio

    d = tmp_path / "D.tif"
    with rasterio.open(d, "w", driver="GTiff", width=6, height=4, count=1, dtype="float32", crs="EPSG:32723",
                       transform=Affine(res, 0, X0, 0, -res, Y1), nodata=None) as dst:
        dst.write(a * 3, 1)
    D = _imp(client, project, d)
    j = _run(client, project, "raster.mosaic", {"A": A["id"], "B": D["id"]}, {"rule": "last"})
    assert any("another CRS" in w for w in j.get("warnings", [])), j
    out, _ = _read(j["output_dataset_ids"][0])
    assert np.nanmax(out) == 3.0  # D (EPSG:32723 ~ SIRGAS UTM 23S) lands on A's cells


# ------------------------------------------------------------------ viewshed


def _all_targets(H, W):
    ii, jj = np.mgrid[0:H, 0:W]
    return np.column_stack([ii.ravel(), jj.ravel()])


def test_viewshed_flat_wall_and_bowl():
    from terraforge.processing.rastertools import line_of_sight

    H, W = 41, 81
    flat = np.zeros((H, W))
    tg = _all_targets(H, W)
    assert line_of_sight(flat, 20, 0, 2.0, tg, 10.0, 10.0).all()  # flat ground, eye above it: everything visible
    # a wall one cell thick at column a, height Hw < eye: on the observer's row a ground cell at distance d (cells)
    # is hidden exactly when d < a * h / (h - Hw)
    a, h, hw = 10, 5.0, 3.0
    wall = flat.copy()
    wall[:, a] = hw
    vis = line_of_sight(wall, 20, 0, h, tg, 10.0, 10.0).reshape(H, W)
    edge = a * h / (h - hw)  # 25 cells
    row = vis[20]
    assert row[:a + 1].all()  # up to and including the wall top
    assert not row[a + 1:int(np.ceil(edge))].any() and row[int(np.ceil(edge)):].all()
    # a wall above the eye hides the whole ground behind it on that row
    wall[:, a] = 8.0
    assert not line_of_sight(wall, 20, 0, h, tg, 10.0, 10.0).reshape(H, W)[20, a + 1:].any()
    # a bowl seen from its centre: all visible
    ii, jj = np.mgrid[0:H, 0:H]
    bowl = 0.01 * ((ii - 20) ** 2 + (jj - 20) ** 2)
    assert line_of_sight(bowl, 20, 20, bowl[20, 20] + 1.0, _all_targets(H, H), 10.0, 10.0).all()


def test_viewshed_curvature_horizon():
    """On a flat DEM with curvature and refraction the ground horizon is at sqrt(2 R h / (1 - k))."""
    from terraforge.processing.rastertools import EARTH_RADIUS_M, line_of_sight

    res, h, k = 100.0, 30.0, 0.13
    horizon = np.sqrt(2 * EARTH_RADIUS_M * h / (1 - k))  # ~21 km
    n = int(1.5 * horizon / res)
    dem = np.zeros((1, n))
    tg = np.column_stack([np.zeros(n - 1, int), np.arange(1, n)])
    vis = line_of_sight(dem, 0, 0, h, tg, res, res, curv=(1 - k) / (2 * EARTH_RADIUS_M))
    d = np.arange(1, n) * res
    assert vis[d < horizon - res].all() and not vis[d > horizon + res].any()
    # a target 50 m tall is seen up to sqrt(2R'h) + sqrt(2R'ht)
    vis50 = line_of_sight(dem, 0, 0, h, tg, res, res, target_h=50.0, curv=(1 - k) / (2 * EARTH_RADIUS_M))
    far = horizon + np.sqrt(2 * EARTH_RADIUS_M * 50.0 / (1 - k))
    assert vis50[d < far - 2 * res].all() and not vis50[d > far + 2 * res].any()


def test_viewshed_agrees_with_dense_sampling():
    """Independent check: line of sight sampled 20 times per cell with bilinear interpolation, on a smooth random DEM."""
    from scipy.interpolate import RegularGridInterpolator
    from scipy.ndimage import gaussian_filter

    from terraforge.processing.rastertools import line_of_sight

    rng = np.random.default_rng(5)
    H = W = 45
    dem = gaussian_filter(rng.normal(0, 40, (H, W)), 3)
    o = (22, 22)
    eye = dem[o] + 2.0
    tg = _all_targets(H, W)
    fast = line_of_sight(dem, *o, eye, tg, 10.0, 10.0)
    f = RegularGridInterpolator((np.arange(H), np.arange(W)), dem)
    ref = np.zeros(len(tg), bool)
    for n, (i, j) in enumerate(tg):
        L = max(abs(i - o[0]), abs(j - o[1]))
        if L == 0:
            ref[n] = True
            continue
        t = np.linspace(0, 1, 20 * L + 1)[1:-1]
        z = f(np.column_stack([o[0] + t * (i - o[0]), o[1] + t * (j - o[1])]))
        ref[n] = np.all(eye + t * (dem[i, j] - eye) >= z - 1e-9)
    agree = (fast == ref).mean()
    assert agree > 0.97, agree  # differences only where a line grazes the terrain
    assert 0.2 < ref.mean() < 0.9  # the DEM does hide part of the area


def test_viewshed_api(client, project, tmp_path):
    import json

    res = 10.0
    dem = np.zeros((30, 60), dtype="float32")
    dem[:, 30] = 20.0  # a 20 m wall across the middle
    D = _imp(client, project, _tif(tmp_path / "wall.tif", dem, res))
    obs = tmp_path / "observers.geojson"
    obs.write_text(json.dumps({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::31983"}},
                               "features": [{"type": "Feature", "properties": {"name": n}, "geometry": {"type": "Point", "coordinates": [X0 + (c + 0.5) * res, Y1 - 15.5 * res]}}
                                            for n, c in (("west", 5), ("east", 55))]}))
    O = _imp(client, project, obs)
    j = _run(client, project, "raster.viewshed", {"dem": D["id"], "observers": O["id"]}, {"max_distance": 250, "curvature": False})
    out, _ = _read(j["output_dataset_ids"][0])
    # observers' row: west of the wall only the west observer (within 25 cells), east of it only the east one, both
    # see the wall top; each side is beyond the other observer's radius or hidden by the wall
    np.testing.assert_array_equal(out[15], [1] * 30 + [2] + [1] * 29)
    assert np.isnan(out[0, 30])  # 29 cells from both observers: beyond the 250 m radius, not analysed
    assert out[0, 5] == 1 and out[29, 55] == 1
    meta = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()["metadata"]["viewshed"]
    assert [o["visible_cells"] > 0 for o in meta["observers"]] == [True, True] and meta["curvature"] is False
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "raster.viewshed", "inputs": {"dem": D["id"], "observers": O["id"]},
                                                                          "parameters": {"max_distance": 50_000}})
    assert r.json()["valid"] is False and "limited" in r.json()["errors"][0]


# ------------------------------------------------------------------ histogram matching


def test_histogram_matching_matches_scikit_image_and_keeps_order():
    from skimage.exposure import match_histograms

    from terraforge.processing.rastertools import match_histogram

    rng = np.random.default_rng(2)
    src = rng.gamma(2.0, 3.0, (40, 50))
    ref = rng.normal(500, 40, (30, 35))
    got = match_histogram(src, ref)
    np.testing.assert_allclose(got, match_histograms(src, ref), rtol=1e-12)
    o = np.argsort(src.ravel())
    assert np.all(np.diff(got.ravel()[o]) >= -1e-12)  # monotonic
    np.testing.assert_allclose(np.quantile(got, [0.1, 0.5, 0.9]), np.quantile(ref, [0.1, 0.5, 0.9]), rtol=0.01)
    # NoData on both sides is ignored and kept
    s2, r2 = src.copy(), ref.copy()
    s2[:5] = np.nan
    r2[:, :3] = np.nan
    g2 = match_histogram(s2, r2)
    assert np.isnan(g2[:5]).all() and np.isfinite(g2[5:]).all()
    np.testing.assert_allclose(g2[5:], match_histograms(src[5:], ref[:, 3:]), rtol=1e-12)
