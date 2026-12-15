"""Regional terrain correction (outer radius to 166.7 km) for the spherical-cap reduction. SYNTHETIC data only."""

import math

import numpy as np
import pytest
from scipy.integrate import quad

from terraforge.geophysics import gravity as gr

R = gr.CAP_EARTH_RADIUS


def test_radial_line_mass_matches_quadrature():
    P = np.array([1.0e3, 2.0e3, 6.372e6])
    e = np.array([0.3, 0.2, 1.0])
    e /= np.linalg.norm(e)
    r1, r2 = 6.371e6, 6.3725e6

    def toward_centre(t):
        v = (t + r1) * e - P
        return -(v / np.linalg.norm(v) ** 3) @ P / np.linalg.norm(P)

    num = quad(toward_centre, 0, r2 - r1, epsrel=1e-12)[0]
    assert gr.radial_column_gz(*P, *e, np.array([r1]), np.array([r2]))[0] == pytest.approx(num, rel=1e-10)


@pytest.mark.parametrize(("height", "step", "r_from"), [(1500.0, 0.02, 5000.0), (300.0, 0.02, 5000.0),
                                                       (1500.0, 0.05, 20000.0)])
def test_uniform_ring_matches_the_exact_shell(height, step, r_from):
    """Terrain at a constant height over the whole ring r_from..166.7 km is a spherical shell segment between the
    station's sphere and the terrain: its exact attraction comes from the shell integral. Higher terrain gives a
    positive correction near the station but its far part lies below the station's horizontal."""
    lat0, lon0, hs = -23.0, -45.0, 800.0
    ny, nx = int(3.2 / step), int(3.6 / step)
    tc, info = gr.regional_terrain_correction(np.full((ny, nx), height), lon0 - 1.8, lat0 + 1.6, step, step,
                                              np.array([lon0 + 0.0031]), np.array([lat0 - 0.0047]), np.array([hs]),
                                              2.67, r_from)
    lo, hi = sorted((R + hs, R + height))
    exact = -math.copysign(1.0, height - hs) * gr.shell_segment(R + hs, lo, hi, r_from / R, gr.CAP_ARC / R) * 2.67
    assert tc[0] == pytest.approx(exact, rel=0.005), (tc[0], exact)
    assert info["subdivision"] == 9 and info["to_m"] == gr.CAP_ARC


def test_far_terrain_below_the_horizon_reduces_the_correction():
    """A uniform layer only beyond 60 km, 200 m higher than the station, lies below the station's horizontal
    (the sphere drops by 280 m at 60 km): its excess mass pulls down, so the correction is negative."""
    step = 0.05
    tc, _ = gr.regional_terrain_correction(np.full((64, 72), 1000.0), -46.8, -21.4, step, step, np.array([-45.0]),
                                           np.array([-23.0]), np.array([800.0]), 2.67, 60000.0)
    lo, hi = R + 800.0, R + 1000.0
    exact = -gr.shell_segment(R + 800.0, lo, hi, 60000.0 / R, gr.CAP_ARC / R) * 2.67
    assert tc[0] < 0 and tc[0] == pytest.approx(exact, rel=0.005)


def test_local_prisms_and_regional_columns_agree():
    """A Gaussian hill (800 m, sigma 1.2 km) about 6.5 km from the station, described once as a projected DEM (prisms from the sphere through
    the station) and once as a longitude/latitude grid (radial columns): both give the same correction."""
    from pyproj import Transformer

    lon0, lat0, hs = -45.0, -23.0, 800.0
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:31983", always_xy=True)
    to_geo = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True)
    hlon, hlat = lon0 + 0.06, lat0 + 0.02  # hill centre, ~6.5 km away

    def terrain(lo, la):
        dx = (lo - hlon) * 111195.0 * math.cos(math.radians(lat0))
        dy = (la - hlat) * 111195.0
        return hs + 800.0 * np.exp(-(dx * dx + dy * dy) / (2 * 1200.0 ** 2))

    sx, sy = to_utm.transform(lon0, lat0)
    cell, half = 50.0, 14000.0
    xs = sx - half + (np.arange(int(2 * half / cell)) + 0.5) * cell
    ys = sy + half - (np.arange(int(2 * half / cell)) + 0.5) * cell
    X, Y = np.meshgrid(xs, ys)
    lo, la = to_geo.transform(X, Y)
    local, _ = gr.terrain_correction(terrain(lo, la), sx - half, sy + half, cell, np.array([sx]), np.array([sy]),
                                     np.array([hs]), 2.67, 13000.0, 13000.0, reference="sphere")
    step = 0.0025
    glon = lon0 - 0.2 + (np.arange(int(0.4 / step)) + 0.5) * step
    glat = lat0 + 0.2 - (np.arange(int(0.4 / step)) + 0.5) * step
    GL, GA = np.meshgrid(glon, glat)
    regional, _ = gr.regional_terrain_correction(terrain(GL, GA), lon0 - 0.2, lat0 + 0.2, step, step, np.array([lon0]),
                                                 np.array([lat0]), np.array([hs]), 2.67, 1.0, 13000.0)
    assert local[0] > 0.05
    assert regional[0] == pytest.approx(local[0], rel=0.01), (local[0], regional[0])


def _regional_tif(path, west, north, step, ny, nx, fn):
    import rasterio
    from rasterio.transform import from_origin

    lon = west + (np.arange(nx) + 0.5) * step
    lat = north - (np.arange(ny) + 0.5) * step
    LO, LA = np.meshgrid(lon, lat)
    with rasterio.open(path, "w", driver="GTiff", width=nx, height=ny, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(west, north, step, step), nodata=float("nan")) as dst:
        dst.write(fn(LO, LA).astype("float32"), 1)


def test_reduction_with_a_regional_zone(client, project, tmp_path):
    from pyproj import Transformer

    from tests.conftest import upload
    from tests.test_geophysics_api import job
    from tests.test_gravity_api import REG, _setup

    ds, dem = _setup(client, project)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG).status_code == 200
    feats = client.get(f"/api/datasets/{ds['id']}/features", params={"limit": 1000}).json()["features"]
    xs = np.array([f["properties"]["X"] for f in feats])
    ys = np.array([f["properties"]["Y"] for f in feats])
    clon, clat = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True).transform(xs.mean(), ys.mean())

    def relief(lo, la):  # a synthetic regional landscape: a plateau to the east and a valley to the south-west
        return 900.0 + 500.0 * np.tanh((lo - clon - 0.4) / 0.2) - 300.0 * np.exp(-((lo - clon + 0.6) ** 2 + (la - clat + 0.5) ** 2) / 0.1)

    step = 0.02
    ids = {}
    for name, half in (("regional", 1.8), ("small", 0.6)):
        p = tmp_path / f"synthetic_regional_dem_{name}.tif"
        n = int(2 * half / step)
        _regional_tif(p, clon - half, clat + half, step, n, n, relief)
        up = upload(client, p)
        r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                        json={"path": up["items"][0]["path"]})
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]

    base = {"density": 2.67, "terrain_dem_id": dem["id"], "bouguer_geometry": "spherical_cap"}
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "gravity.reduce", "inputs": {"survey": ds["id"]},
        "parameters": base | {"bouguer_geometry": "slab", "tc_regional_dem_id": ids["regional"]}}).json()
    assert not v["valid"] and "spherical cap" in " ".join(v["errors"])
    plain = job(client, project, "gravity.reduce", {"survey": ds["id"]}, base)
    reg = job(client, project, "gravity.reduce", {"survey": ds["id"]}, base | {"tc_regional_dem_id": ids["regional"]})
    small = job(client, project, "gravity.reduce", {"survey": ds["id"]}, base | {"tc_regional_dem_id": ids["small"]})
    assert any("reaches only" in w for w in small.get("warnings") or [])
    assert not any("reaches only" in w for w in reg.get("warnings") or [])

    def props(j):
        out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
        fs = client.get(f"/api/datasets/{out['id']}/features", params={"limit": 1000}).json()["features"]
        return out, [f["properties"] for f in fs]

    _, a = props(plain)
    out, b = props(reg)
    rinfo = out["metadata"]["geophysics"]["reduction"]["terrain"]["regional"]
    assert rinfo["to_m"] == gr.CAP_ARC and rinfo["from_m"] == 5000.0 and rinfo["coverage_m"] > gr.CAP_ARC
    tr = np.array([q["tc_regional_mgal"] for q in b])
    assert np.isfinite(tr).all() and np.ptp(tr) > 0.05  # varies across the survey with the regional relief
    for p, q in zip(a, b):
        assert q["tc_mgal"] == pytest.approx(p["tc_mgal"] + q["tc_regional_mgal"], abs=2e-4)
        assert q["cba_mgal"] == pytest.approx(p["cba_mgal"] + q["tc_regional_mgal"], abs=3e-4)
    # one station recomputed directly
    lo, la = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True).transform(b[0]["X"], b[0]["Y"])
    n = int(2 * 1.8 / step)
    west, north = clon - 1.8, clat + 1.8
    LO, LA = np.meshgrid(west + (np.arange(n) + 0.5) * step, north - (np.arange(n) + 0.5) * step)
    direct, _ = gr.regional_terrain_correction(relief(LO, LA).astype("float32").astype(float), west, north, step, step,
                                               np.array([lo]), np.array([la]), np.array([b[0]["ELEV"]]), 2.67, 5000.0)
    assert b[0]["tc_regional_mgal"] == pytest.approx(direct[0], abs=2e-3)
