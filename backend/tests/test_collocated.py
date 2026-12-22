"""Collocated co-kriging (Markov model 1): the kriging system against an independent solution, its limits, a
simulation check that the estimates beat kriging and the co-kriging variance matches the actual error, and the job
with a raster and with a block model as the secondary (SYNTHETIC drillholes)."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology import collocated as CC
from terraforge.geology import kriging as K
from terraforge.geology import variography as V

from .conftest import upload
from .test_bhedit import bh  # noqa: F401  (fixture)
from .test_blockmodel import _job

MODEL = V.Model.from_dict({"nugget": 0.1, "structures": [{"type": "spherical", "sill": 0.9, "ranges": [40, 30, 20]}],
                           "azimuth": 30, "dip": 0, "rake": 0})


def _setup(seed=1, n=40):
    rng = np.random.default_rng(seed)
    xyz = rng.uniform(0, 100, (n, 3)) * [1, 1, 0.3]
    z = rng.normal(2, 1, n)
    targets = np.array([[50.0, 50.0, 15.0], [10.0, 90.0, 5.0], [95.0, 5.0, 25.0]])
    return xyz, z, targets


@pytest.mark.parametrize("support", ["block", "point"])
@pytest.mark.parametrize("method", ["sck", "ock"])
def test_system_against_independent_solution(method, support):
    xyz, z, targets = _setup()
    rho, var_y, mz, my = 0.6, 4.0, 2.0, 10.0
    y0 = np.array([12.0, 7.5, 10.0])
    bs, nd = (10.0, 10.0, 5.0), (3, 3, 2)
    search = K.Search((300, 300, 300), min_samples=1, max_samples=100)
    r = CC.collocated_krige(xyz, z, None, targets, y0, MODEL, search, rho, var_y, mz, my, method, support, bs, nd)
    disc = K.discretisation(bs, nd)
    b = rho * np.sqrt(var_y / MODEL.sill)
    cov = lambda h: MODEL.sill - MODEL.gamma(h)
    for t in range(3):
        n = len(z)
        C = cov(xyz[:, None] - xyz[None])
        cb = np.array([cov(targets[t] + disc - p).mean() for p in xyz])
        cvv = np.mean([cov(d1 - disc).mean() for d1 in disc])
        if support == "block":
            cy, cvy = b * cb, b * cvv
        else:
            cy, cvy = b * cov(targets[t] - xyz), b * cov(disc).mean()
        k = n + 1 + (method == "ock")
        A = np.zeros((k, k))
        A[:n, :n], A[:n, n], A[n, :n], A[n, n] = C, cy, cy, var_y
        rhs = np.concatenate([cb, [cvy]])
        if method == "ock":
            A[: n + 1, n + 1] = A[n + 1, : n + 1] = 1
            rhs = np.append(rhs, 1)
        sol = np.linalg.solve(A, rhs)
        lam, nu = sol[:n], sol[n]
        if method == "sck":
            est = mz + lam @ (z - mz) + nu * (y0[t] - my)
            var = cvv - lam @ cb - nu * cvy
        else:
            est = lam @ z + nu * (y0[t] - my + mz)
            var = cvv - lam @ cb - nu * cvy - sol[n + 1]
        assert r.estimate[t] == pytest.approx(est, rel=1e-9) and r.variance[t] == pytest.approx(var, rel=1e-9)
        assert r.secondary_weight[t] == pytest.approx(nu, rel=1e-9, abs=1e-12)


def test_limits():
    xyz, z, targets = _setup()
    search = K.Search((300, 300, 300), min_samples=1, max_samples=100)
    # ρ = 0: simple collocated co-kriging is simple kriging, with a zero secondary weight
    r = CC.collocated_krige(xyz, z, None, targets, np.array([5.0, 0.0, -5.0]), MODEL, search, 0.0, 2.0, 2.0, 0.0, "sck",
                            "block", (10, 10, 5), (3, 3, 2))
    k = K.krige(xyz, z, None, targets, MODEL, search, "sk", 2.0, (10, 10, 5), (3, 3, 2))
    assert np.allclose(r.estimate, k.estimate) and np.allclose(r.variance, k.variance) and np.allclose(r.secondary_weight, 0)
    # ordinary: the weights add up to one
    r = CC.collocated_krige(xyz, z, None, targets, np.array([5.0, 0.0, -5.0]), MODEL, search, 0.5, 2.0, 2.0, 0.0, "ock", "point")
    assert np.allclose(r.weight_sum + r.secondary_weight, 1)
    # a target without a secondary value is skipped
    r = CC.collocated_krige(xyz, z, None, targets, np.array([5.0, np.nan, 1.0]), MODEL, search, 0.5, 2.0, 2.0, 0.0, "sck", "point")
    assert r.no_secondary == 1 and np.isnan(r.estimate[1]) and np.isfinite(r.estimate[[0, 2]]).all()
    with pytest.raises(ValueError):
        CC.markov_b(1.0, 1.0, MODEL)


def test_simulation_beats_kriging_and_variance_is_calibrated():
    """Gaussian field Z (spherical, range 40) and Y = ρZ + √(1−ρ²)ε: the cross-covariance is ρ C_Z(h), exactly MM1.
    Over 30 realisations with 25 data, simple collocated co-kriging has a smaller error than simple kriging and its
    variance matches its actual mean squared error."""
    model = V.Model.from_dict({"nugget": 0.0, "structures": [{"type": "spherical", "sill": 1.0, "ranges": [40, 40, 40]}],
                               "azimuth": 0, "dip": 0, "rake": 0})
    rng = np.random.default_rng(5)
    g = np.stack(np.meshgrid(np.arange(0, 120, 4.0), np.arange(0, 120, 4.0), indexing="ij"), -1).reshape(-1, 2)
    pts = np.column_stack([g, np.zeros(len(g))])
    L = np.linalg.cholesky(K.covariance(model, pts[:, None] - pts[None]) + 1e-9 * np.eye(len(pts)))
    rho = 0.7
    search = K.Search((200, 200, 200), min_samples=1, max_samples=30)
    mse_ck = mse_k = var_ck = var_k = 0.0
    for _ in range(30):
        zt = L @ rng.standard_normal(len(pts))
        yt = rho * zt + np.sqrt(1 - rho * rho) * rng.standard_normal(len(pts))
        di = rng.choice(len(pts), 25, replace=False)
        ti = np.setdiff1d(np.arange(len(pts)), di)
        ck = CC.collocated_krige(pts[di], zt[di], None, pts[ti], yt[ti], model, search, rho, 1.0, 0.0, 0.0, "sck", "point")
        k = K.krige(pts[di], zt[di], None, pts[ti], model, search, "sk", 0.0)
        mse_ck += np.mean((ck.estimate - zt[ti]) ** 2) / 30
        var_ck += np.mean(ck.variance) / 30
        mse_k += np.mean((k.estimate - zt[ti]) ** 2) / 30
        var_k += np.mean(k.variance) / 30
    assert mse_ck < 0.75 * mse_k
    assert var_ck == pytest.approx(mse_ck, rel=0.1) and var_k == pytest.approx(mse_k, rel=0.15)


def test_pair_statistics():
    rng = np.random.default_rng(0)
    z = rng.normal(size=500)
    y = 2 * z + rng.normal(size=500) + 3
    y[:10] = np.nan
    s = CC.pair_statistics(z, y)
    ok = np.isfinite(y)
    assert s["n"] == 490 and s["rho"] == pytest.approx(np.corrcoef(z[ok], y[ok])[0, 1], rel=1e-12)
    assert s["mean_y"] == pytest.approx(y[ok].mean()) and s["var_y"] == pytest.approx(y[ok].var())
    with pytest.raises(ValueError):
        CC.pair_statistics(z[:2], y[:2])


def _variogram(client, project, ds):
    job = _job(client, project, "borehole.composite", {"boreholes": ds},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    model = {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}],
             "azimuth": 0, "dip": 0, "rake": 0}
    return client.post(f"/api/projects/{project['id']}/variograms", json={
        "name": "Au all", "dataset_id": ds, "source": {"table": "comp_4m", "field": "Au_ppm"}, "model": model,
        "experimental": {}, "fit": None}).json()


def test_cck_job_with_raster_and_block_model(client, project, bh, tmp_path):  # noqa: F811
    import rasterio
    from rasterio.transform import from_origin

    ds = bh["id"]
    v = _variogram(client, project, ds)
    common = {"variogram_id": v["id"], "block_size": [100, 100, 20], "padding": 0, "cross_validation": False,
              "search": {"min_samples": 3, "max_samples": 24, "max_per_hole": 6}, "discretisation": [3, 3, 2]}
    # secondary 1: a SYNTHETIC smooth raster over the drillholes (EPSG:31983, 50 m cells)
    x0, y1, nx, ny = 601000.0, 7799000.0, 100, 100
    X, Y = np.meshgrid(x0 + 25 + 50 * np.arange(nx), y1 - 25 - 50 * np.arange(ny))
    arr = np.sin((X - x0) / 900.0) + np.cos((Y - y1) / 700.0)
    p = tmp_path / "synthetic_secondary.tif"
    with rasterio.open(p, "w", driver="GTiff", width=nx, height=ny, count=1, dtype="float32", crs="EPSG:31983",
                       transform=from_origin(x0, y1, 50, 50), nodata=float("nan")) as dst:
        dst.write(arr.astype("float32"), 1)
    up = upload(client, p)
    rid = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                      json={"path": up["items"][0]["path"]}).json()["id"]
    url = f"/api/projects/{project['id']}/jobs/validate"
    bad = client.post(url, json={"operation": "blockmodel.cck", "inputs": {"boreholes": ds}, "parameters": {**common, "name": "x"}}).json()
    assert not bad["valid"] and "exactly one" in bad["errors"][0]
    job = _job(client, project, "blockmodel.cck", {"boreholes": ds, "secondary_raster": rid}, {**common, "name": "Au CCK raster"})
    assert job["status"] == "succeeded", job
    out = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()["metadata"]["block_model"]
    co = out["collocated"]
    assert co["support"] == "point" and co["secondary"]["kind"] == "raster" and co["rho_source"] == "pairs"
    assert co["b"] == pytest.approx(co["rho"] * np.sqrt(co["var_y"] / (0.0002 + 0.0008)))
    # the block's secondary value is the raster at its centre
    o, s, sh = out["origin"], out["block_size"], out["shape"]
    get = lambda d, f: np.frombuffer(client.get(f"/api/datasets/{d}/blockmodel/field.bin", params={"field": f}).content, dtype="<f4").astype(float)
    sec = get(job["output_dataset_ids"][0], "secondary")
    k = int(np.flatnonzero(np.isfinite(sec))[0])
    i, j = k % sh[0], (k // sh[0]) % sh[1]
    cx, cy = o[0] + (i + 0.5) * s[0], o[1] + (j + 0.5) * s[1]
    ci, cj = int((cx - x0) // 50), int((y1 - cy) // 50)
    assert sec[k] == pytest.approx(float(arr[cj, ci]), rel=1e-5)

    # secondary 2: the kriged Au model itself (block support, its grid is used; strongly correlated)
    job = _job(client, project, "blockmodel.krige", {"boreholes": ds}, {**common, "name": "Au OK"})
    assert job["status"] == "succeeded", job
    okid = job["output_dataset_ids"][0]
    v2 = client.post(url, json={"operation": "blockmodel.cck", "inputs": {"boreholes": ds, "secondary_model": okid},
                                "parameters": {**common, "name": "x"}}).json()
    assert not v2["valid"] and "field" in v2["errors"][0]
    job = _job(client, project, "blockmodel.cck", {"boreholes": ds, "secondary_model": okid},
               {**common, "name": "Au CCK block", "secondary_field": "estimate", "method": "sk"})
    assert job["status"] == "succeeded", job
    cid = job["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{cid}").json()["metadata"]["block_model"]
    co = meta["collocated"]
    assert co["support"] == "block" and meta["method"] == "sck" and co["rho"] > 0.3
    ok_meta = client.get(f"/api/datasets/{okid}").json()["metadata"]["block_model"]
    assert meta["origin"] == ok_meta["origin"] and meta["shape"] == ok_meta["shape"]
    est, sec, w = get(cid, "estimate"), get(cid, "secondary"), get(cid, "secondary_weight")
    fin = np.isfinite(est)
    assert np.allclose(sec[fin], get(okid, "estimate")[fin]) and np.all(w[fin] > 0)
    # UC refuses a collocated model as panels
    bad = client.post(url, json={"operation": "blockmodel.uc", "inputs": {"panels": cid},
                                 "parameters": {"name": "u", "smu_size": [10, 10, 5], "cutoffs": [0.01]}}).json()
    assert not bad["valid"] and "collocated" in bad["errors"][0]
