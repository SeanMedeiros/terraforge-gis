"""Drape-to-level continuation by equivalent sources. SYNTHETIC data only."""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import eqsource as eq

INC, DEC = -30.0, -20.0
SOURCES = [(2000.0, 2500.0, -400.0, 3e7), (3500.0, 1800.0, -600.0, 5e7), (1200.0, 1000.0, -300.0, 1.5e7)]


def dipole_tmi(x, y, z, srcs=SOURCES, inc=INC, dec=DEC):
    """Total-field anomaly (nT, up to a constant factor) of induced point dipoles: harmonic above the sources.
    x east, y north, z up."""
    i, d = np.radians(inc), np.radians(dec)
    f = np.array([np.cos(i) * np.sin(d), np.cos(i) * np.cos(d), -np.sin(i)])
    x, y, z = (np.asarray(a, float) for a in (x, y, z))
    out = np.zeros(np.broadcast(x, y, z).shape)
    for sx, sy, sz, m in srcs:
        r = np.stack(np.broadcast_arrays(x - sx, y - sy, z - sz))
        rr = np.sqrt((r ** 2).sum(0))
        mr = np.tensordot(m * f, r, axes=1)
        b = 100 * (3 * r * mr / rr ** 5 - (m * f)[:, *([None] * rr.ndim)] / rr ** 3)
        out += np.tensordot(f, b, axes=1)
    return out


def draped_lines(clearance=80.0):
    xs, ys = np.arange(0, 5000, 10.0), np.arange(0, 4000, 100.0)
    x, y = (a.ravel() for a in np.meshgrid(xs, ys))
    terrain = 150 + 120 * np.sin(x / 700) * np.cos(y / 900) + 60 * np.sin((x + y) / 400)
    return x, y, terrain + clearance


def test_block_mean():
    x = np.array([0.0, 4.0, 12.0, 14.0, 16.0])
    bx, by, bz, bv, n = eq.block_mean(x, np.zeros(5), x * 2, x * 10, 10.0)
    np.testing.assert_allclose(bx, [2.0, 14.0])
    np.testing.assert_allclose(bv, [20.0, 140.0])
    np.testing.assert_array_equal(n, [2, 3])


def test_equivalent_sources_continue_a_draped_survey_to_a_level():
    """Observations 80 m above rugged terrain (heights 58-402 m); continued to a level at 450 m, the field matches the
    analytic one to 1 % of its range, whereas the draped values differ from it by far more."""
    x, y, z = draped_lines()
    t = dipole_tmi(x, y, z)
    bx, by, bz, bv, _ = eq.block_mean(x, y, z, t, 50.0)
    m = eq.fit(bx, by, bz, bv, depth=150.0, damping=1e-3)
    assert m.rms_misfit < 1e-3 * np.ptp(bv)
    gx, gy = np.meshgrid(np.arange(300, 4700, 50.0), np.arange(300, 3700, 50.0))
    true = dipole_tmi(gx, gy, 450.0)
    pred = m.predict(gx, gy, np.full(gx.shape, 450.0)).reshape(gx.shape)
    err = np.abs(pred - true).max() / np.ptp(true)
    assert err < 0.01, err
    draped_at_nodes = dipole_tmi(gx, gy, 150 + 120 * np.sin(gx / 700) * np.cos(gy / 900) + 60 * np.sin((gx + gy) / 400) + 80)
    assert np.abs(draped_at_nodes - true).max() / np.ptp(true) > 1.0  # the correction matters here


def test_level_to_level_is_upward_continuation():
    """Flat observations at 100 m continued to 300 m equal the analytic field at 300 m (to 1 % of its range)."""
    xs, ys = np.arange(0, 5000, 80.0), np.arange(0, 4000, 80.0)
    x, y = (a.ravel() for a in np.meshgrid(xs, ys))
    z = np.full(x.shape, 100.0)
    m = eq.fit(x, y, z, dipole_tmi(x, y, z), depth=240.0, damping=1e-3)
    gx, gy = np.meshgrid(np.arange(500, 4500, 100.0), np.arange(500, 3500, 100.0))
    true = dipole_tmi(gx, gy, 300.0)
    assert np.abs(m.predict(gx, gy, 300.0).reshape(gx.shape) - true).max() / np.ptp(true) < 0.01


def test_fit_guards():
    with pytest.raises(eq.EqSourceError, match="10 observations"):
        eq.fit(np.arange(5.0), np.zeros(5), np.zeros(5), np.zeros(5), 10.0)
    with pytest.raises(eq.EqSourceError, match="depth"):
        eq.fit(np.arange(20.0), np.zeros(20), np.zeros(20), np.zeros(20), 0.0)


def test_drape_to_level_operation(client, project, tmp_path):
    import rasterio

    from terraforge.services.storage import abs_from_data
    from tests.conftest import wait_job
    from tests.test_geophysics_api import REG, _storage, import_csv, job

    x, y, z = draped_lines()
    x, y = x + 600000.0, y + 7790000.0
    srcs = [(sx + 600000.0, sy + 7790000.0, sz, mm) for sx, sy, sz, mm in SOURCES]
    t = 23500 + dipole_tmi(x, y, z, srcs)
    sel = np.arange(len(x)) % 2 == 0  # 20 m along-line sampling keeps the test quick
    df = pd.DataFrame({"LINE": (y[sel] - 7790000.0) // 100, "FID": np.arange(sel.sum()), "X": x[sel], "Y": y[sel],
                       "TMI": t[sel], "ALT": z[sel]})
    p = tmp_path / "synthetic_draped_mag_lines.csv"
    df.to_csv(p, index=False)
    ds = import_csv(client, project, p)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG).status_code == 200

    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "geophysics.drape_to_level", "inputs": {"survey": ds["id"]},
        "parameters": {"height_field": "ALT", "level_height": 450, "cell_size": 50}}).json()
    assert v["valid"], v
    low = client.post(f"/api/projects/{project['id']}/jobs", json={
        "operation": "geophysics.drape_to_level", "inputs": {"survey": ds["id"]},
        "parameters": {"height_field": "ALT", "level_height": -200, "cell_size": 50}}).json()
    j = job(client, project, "geophysics.drape_to_level", {"survey": ds["id"]},
            {"height_field": "ALT", "level_height": 450, "cell_size": 50, "blank_distance": 120})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    info = out["metadata"]["geophysics"]["drape_to_level"]
    assert info["n_sources"] == 4000 and info["source_depth_m"] == 150 and info["fraction_above_level"] == 0
    assert out["metadata"]["geophysics"]["channel"] == "TMI"

    with rasterio.open(abs_from_data(_storage(out["id"]))) as src:
        grid = src.read(1)
        tr = src.transform
    rows, cols = np.nonzero(np.isfinite(grid))
    gx, gy = tr.c + (cols + 0.5) * tr.a, tr.f + (rows + 0.5) * tr.e
    inner = (gx > 600300) & (gx < 604700) & (gy > 7790300) & (gy < 7793600)
    true = 23500 + dipole_tmi(gx[inner], gy[inner], 450.0, srcs)
    err = np.abs(grid[rows, cols][inner] - true).max() / np.ptp(true)
    assert err < 0.01, err

    # a level through the sources is refused
    lj = wait_job(client, low["id"], 120)
    assert lj["status"] == "failed" and "above the sources" in str(lj.get("error") or lj), lj


def _terrain(x, y):
    return 150 + 120 * np.sin(x / 700) * np.cos(y / 900) + 60 * np.sin((x + y) / 400)


@pytest.mark.parametrize(("level", "depth", "max_err", "rms_err"), [(450.0, 420.0, 0.015, 0.002), (120.0, 300.0, 0.01, 0.002)])
def test_equivalent_sources_continue_a_level_grid_to_a_drape(level, depth, max_err, rms_err):
    """A grid observed at a level, continued to a drape 160 m above rugged terrain (drape heights 138-482 m): from a
    level at 450 m most of the drape is below it (downward by up to 312 m); from 120 m it is all above (upward). The
    result matches the analytic field on the drape surface, whereas the level grid differs from it by far more."""
    gx, gy = np.meshgrid(np.arange(0, 5000, 50.0) + 25, np.arange(0, 4000, 50.0) + 25)
    v = dipole_tmi(gx, gy, level)
    bx, by, bz, bv, _ = eq.block_mean(gx.ravel(), gy.ravel(), np.full(gx.size, level), v.ravel(), 100.0)
    m = eq.fit(bx, by, bz, bv, depth=depth, damping=1e-3)
    drape = _terrain(gx, gy) + 160
    assert 137 < drape.min() < 139 and 481 < drape.max() < 483
    pred = m.predict(gx, gy, drape).reshape(gx.shape)
    true = dipole_tmi(gx, gy, drape)
    inner = (gx > 300) & (gx < 4700) & (gy > 300) & (gy < 3700)
    span = np.ptp(true[inner])
    err = np.abs(pred - true)[inner]
    assert err.max() / span < max_err and np.sqrt(np.mean(err ** 2)) / span < rms_err, (err.max() / span, level)
    assert np.abs(v - true)[inner].max() / span > 0.3  # the level grid is far from the draped field


def test_level_to_drape_operation(client, project, tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from terraforge.services.storage import abs_from_data
    from tests.conftest import upload, wait_job
    from tests.test_geophysics_api import _storage, job

    x0, y1 = 600000.0, 7794000.0
    gx, gy = np.meshgrid(np.arange(0, 5000, 50.0) + 25, 4000 - (np.arange(0, 4000, 50.0) + 25))  # rows go south
    srcs = [(sx + x0, sy + y1 - 4000, sz, mm) for sx, sy, sz, mm in SOURCES]
    grid = dipole_tmi(gx + x0, gy + y1 - 4000, 450.0, srcs)
    # terrain model on a finer, offset grid (bilinear resampling to the grid nodes)
    tx, ty = np.meshgrid(np.arange(-100, 5100, 25.0) + 12.5, 4100 - (np.arange(0, 4300, 25.0) + 12.5))
    paths = []
    for name, arr, tr in (("synthetic_level_mag_grid.tif", grid, from_origin(x0, y1, 50, 50)),
                          ("synthetic_terrain.tif", _terrain(tx, ty), from_origin(x0 - 100, y1 + 100, 25, 25))):
        p = tmp_path / name
        with rasterio.open(p, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1, dtype="float32",
                           crs="EPSG:31983", transform=tr, nodata=float("nan")) as dst:
            dst.write(arr.astype("float32"), 1)
        up = upload(client, p)
        r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                        json={"path": up["items"][0]["path"]})
        assert r.status_code == 201, r.text
        paths.append(r.json()["id"])
    gid, did = paths
    base = {"operation": "geophysics.level_to_drape", "inputs": {"grid": gid, "dem": did}}
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json=base | {"parameters": {"clearance": 80}}).json()
    assert not v["valid"] and "level height" in " ".join(v["errors"])  # nothing records the level
    v = client.post(f"/api/projects/{project['id']}/jobs/validate",
                    json=base | {"parameters": {"clearance": 80, "level_height": 450}}).json()
    assert v["valid"] and any("no geophysical metadata" in w for w in v["warnings"])
    shallow = client.post(f"/api/projects/{project['id']}/jobs", json=base | {
        "parameters": {"clearance": 160, "level_height": 450, "block_size": 100, "depth": 200}}).json()
    j = job(client, project, "geophysics.level_to_drape", base["inputs"],
            {"clearance": 160, "level_height": 450, "block_size": 100, "depth": 420})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    info = out["metadata"]["geophysics"]["level_to_drape"]
    assert info["n_sources"] == 2000 and info["clearance_m"] == 160 and info["terrain_model"] == did
    assert 0.5 < info["fraction_below_level"] < 1 and 300 < info["max_downward_continuation_m"] < 320
    assert any("below the level" in w for w in j.get("warnings") or [])
    with rasterio.open(abs_from_data(_storage(out["id"]))) as src:
        res = src.read(1)
    true = dipole_tmi(gx + x0, gy + y1 - 4000, _terrain(gx, gy) + 160, srcs)
    inner = (gx > 300) & (gx < 4700) & (gy > 300) & (gy < 3700)
    assert np.abs(res - true)[inner].max() / np.ptp(true[inner]) < 0.015
    # sources too shallow for the lowest drape point: refused with the depth needed
    sj = wait_job(client, shallow["id"], 120)
    assert sj["status"] == "failed" and "use a larger depth" in str(sj.get("error") or sj), sj
