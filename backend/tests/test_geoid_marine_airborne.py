"""Geoid undulation (EGM96 and imported grids), the indirect effect, and marine / airborne Bouguer corrections.

All survey data are SYNTHETIC. The geoid interpolation is checked against PROJ (an independent implementation reading
the same grid); the layer attraction against the closed-form flat disc and point-mass limits.
"""

import math

import numpy as np
import pandas as pd
import pytest
from pyproj import Transformer

from terraforge.geophysics import gravity as gr
from terraforge.geophysics.geoid import EGM96_FILE, undulation

from .test_geophysics_api import import_csv, job

MGAL_PER_GCC_M = 2 * math.pi * gr.G * 1000 * 1e5  # 0.0419 mGal per (g/cm3 * m)


def _proj_egm96():
    from pyproj import datadir

    datadir.append_data_dir(str(EGM96_FILE.parent))
    return Transformer.from_pipeline(
        "+proj=pipeline +step +proj=axisswap +order=2,1 +step +proj=unitconvert +xy_in=deg +xy_out=rad "
        f"+step +proj=vgridshift +grids={EGM96_FILE.name} +multiplier=1 "
        "+step +proj=unitconvert +xy_in=rad +xy_out=deg +step +proj=axisswap +order=2,1")


def test_egm96_matches_proj_everywhere():
    rng = np.random.default_rng(0)
    lat = np.concatenate([rng.uniform(-89.9, 89.9, 3000), [10, 10, 10, -3.3, 0.0, -5.79]])
    lon = np.concatenate([rng.uniform(-180, 180, 3000), [179.9, -179.9, 180.0, 179.875, 0.0, -35.21]])  # across 180°
    ref = np.array(_proj_egm96().transform(lat, lon, np.zeros_like(lat))[2])
    np.testing.assert_allclose(undulation(lon, lat), ref, atol=1e-9)
    # range of the global model (NGA): about -107 m (south of India) to +85 m (New Guinea)
    n = undulation(*np.meshgrid(np.arange(-180, 180, 0.5), np.arange(-89.5, 90, 0.5)))
    assert -108 < np.nanmin(n) < -105 and 84 < np.nanmax(n) < 86


def test_imported_geoid_grid_in_another_crs(tmp_path):
    """A regional N grid in UTM, planar function of position: bilinear interpolation must reproduce it exactly."""
    import rasterio
    from rasterio.transform import from_origin

    x0, y1, res = 250000.0, 9400000.0, 1000.0
    cx = x0 + (np.arange(60) + 0.5) * res
    cy = y1 - (np.arange(50) + 0.5) * res
    N = (-5.0 + 1e-5 * (cx[None, :] - x0) - 2e-5 * (y1 - cy[:, None])).astype("float64")
    p = tmp_path / "geoid_utm.tif"
    with rasterio.open(p, "w", driver="GTiff", width=60, height=50, count=1, dtype="float64", crs="EPSG:31985",
                       transform=from_origin(x0, y1, res, res)) as d:
        d.write(N, 1)
    to_ll = Transformer.from_crs("EPSG:31985", "EPSG:4326", always_xy=True)
    px, py = np.array([262345.0, 290000.0, 300100.0]), np.array([9385000.0, 9361234.0, 9372000.0])
    lon, lat = to_ll.transform(px, py)
    expect = -5.0 + 1e-5 * (px - x0) - 2e-5 * (y1 - py)
    np.testing.assert_allclose(undulation(lon, lat, p), expect, atol=1e-6)
    assert np.isnan(undulation([lon[0] + 5], [lat[0]], p)).all()  # outside the grid


def test_layer_attraction_limits():
    a = gr.CAP_ARC
    # flat limit: with a sphere of growing radius the cap tends to a disc of radius a; the difference falls as 1/R
    def disc(hobs, lo, hi):
        return MGAL_PER_GCC_M * ((hi - lo) + math.sqrt(a * a + (hobs - hi) ** 2) - math.sqrt(a * a + (hobs - lo) ** 2))
    for hobs, lo, hi in ((3000, 0, 800), (5, -4000, 0)):  # airborne over land; sensor just above a water layer
        d8 = gr.layer_cap_unit(hobs, lo, hi, radius=1e8) / disc(hobs, lo, hi) - 1
        d9 = gr.layer_cap_unit(hobs, lo, hi, radius=1e9) / disc(hobs, lo, hi) - 1
        assert abs(d9) < 1e-4 and d8 / d9 == pytest.approx(10.0, rel=0.01)
    # far above the cap the layer is a point mass at (almost) the Earth's centre distance
    R, t, hobs = gr.CAP_EARTH_RADIUS, 1000.0, 5e7
    alpha = a / R
    mass = 1000.0 * (2 * math.pi / 3) * (1 - math.cos(alpha)) * ((R + t) ** 3 - R**3)  # kg, density 1 g/cm3
    pm = gr.G * mass / (R + hobs - (R + t / 2)) ** 2 * 1e5  # point mass at the cap (~ distance hobs)
    assert gr.layer_cap_unit(hobs, 0, t) == pytest.approx(pm, rel=2e-3)
    # ground stations: identical to the existing spherical-cap correction
    h = np.array([10.0, 850.0, 2400.0])
    np.testing.assert_allclose(gr.bouguer_layer(h, h, 2.67, geometry="spherical_cap"), gr.bouguer_cap(h, 2.67), rtol=1e-6)
    # marine slab: 2 pi G (rho - rho_w) d added to the anomaly (correction negative)
    assert gr.bouguer_layer(0.0, np.array([-4000.0]), 2.67, 1.03)[0] == pytest.approx(-MGAL_PER_GCC_M * 1.64 * 4000)
    # airborne slab: independent of the altitude
    assert gr.bouguer_layer(np.array([2000.0]), np.array([600.0]), 2.67)[0] == pytest.approx(MGAL_PER_GCC_M * 2.67 * 600)


def _survey(client, project, tmp_path, rows, reg_extra, platform="ground"):
    p = tmp_path / "grav.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    reg = {"method": "gravity", "channel": "G", "channel_kind": "observed_gravity", "units": "mGal", "data_status": "corrected",
           "survey": {"platform": platform}, "gravity": {"elevation_field": "H", **reg_extra}}
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg)
    assert r.status_code == 200, r.text
    return ds, r.json()


def _features(client, j):
    out = j["output_dataset_ids"][0]
    feats = client.get(f"/api/datasets/{out}/features", params={"limit": 1000}).json()["features"]
    return pd.DataFrame([f["properties"] for f in feats]), client.get(f"/api/datasets/{out}").json()


def test_indirect_effect_with_egm96(client, project, tmp_path):
    # stations near Natal (UTM 25S coordinates given in EPSG:31983 would be far west; use 23S coordinates in Brazil)
    to_ll = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True)
    rows = [{"X": 600000 + 1000 * i, "Y": 7800000 - 500 * i, "H": 50.0 + 100 * i, "G": 978600.0 - 0.2 * i} for i in range(6)]
    ds, reg = _survey(client, project, tmp_path, rows, {"height_type": "orthometric"})
    assert any("geoid model" in w for w in reg["warnings"])
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"geoid_model": "egm96", "atmospheric": False})
    df, out = _features(client, j)
    lon, lat = to_ll.transform([r["X"] for r in rows], [r["Y"] for r in rows])
    N = undulation(lon, lat)
    df = df.sort_values("H")
    np.testing.assert_allclose(df.geoid_n_m, N, atol=1e-4)
    np.testing.assert_allclose(df.h_used_m, df.H + N, atol=1e-3)
    # indirect effect: free-air ~ -0.3086 N; simple Bouguer ~ (-0.3086 + 0.1119) N for 2.67 g/cm3
    np.testing.assert_allclose(df.ie_faa_mgal, -0.3086 * N, rtol=0.003)
    np.testing.assert_allclose(df.ie_sba_mgal, (-0.3086 + MGAL_PER_GCC_M * 2.67) * N, rtol=0.005)
    red = out["metadata"]["geophysics"]["reduction"]
    assert "EGM96" in red["indirect_effect"]["geoid"]
    # without a geoid model: classical anomalies, no indirect-effect fields
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"atmospheric": False})
    df2, _ = _features(client, j)
    assert "ie_faa_mgal" not in df2 and np.allclose(df2.sort_values("H").sba_mgal, df.sba_mgal + df.ie_sba_mgal, atol=2e-3)


def test_marine_and_airborne_bouguer(client, project, tmp_path):
    rows = [{"X": 600000 + 1000 * i, "Y": 7800000.0, "H": 5.0, "DEPTH": 500.0 + 700 * i, "G": 978500.0} for i in range(5)]
    ds, _ = _survey(client, project, tmp_path, rows, {"height_type": "orthometric", "water_depth_field": "DEPTH"}, platform="marine")
    for geom in ("slab", "spherical_cap"):
        j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"bouguer_geometry": geom, "atmospheric": False})
        df, out = _features(client, j)
        df = df.sort_values("DEPTH")
        expect = gr.bouguer_layer(np.full(5, 5.0), -df.DEPTH.to_numpy(), 2.67, 1.03, geom)
        np.testing.assert_allclose(df.bouguer_corr_mgal, expect, atol=1e-3)
        assert (df.sba_mgal > df.faa_mgal).all()  # water replaced by rock: anomaly increases
        if geom == "slab":
            np.testing.assert_allclose(df.sba_mgal - df.faa_mgal, MGAL_PER_GCC_M * 1.64 * df.DEPTH, rtol=1e-6)
    assert out["metadata"]["geophysics"]["reduction"]["survey_type"] == "marine"
    # marine survey without the depth field is refused
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json={"method": "gravity", "channel": "G", "channel_kind": "observed_gravity",
                                                                    "units": "mGal", "survey": {"platform": "marine"},
                                                                    "gravity": {"elevation_field": "H", "height_type": "orthometric", "survey_type": "marine"}})
    assert r.status_code == 422 and "water depth" in r.text
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json={"method": "gravity", "channel": "G", "channel_kind": "observed_gravity",
                                                                    "units": "mGal", "survey": {"platform": "ground"},
                                                                    "gravity": {"elevation_field": "H", "height_type": "orthometric", "survey_type": "marine",
                                                                                "water_depth_field": "DEPTH"}})
    assert r.status_code == 422 and "contradicts" in r.text

    rows = [{"X": 600000 + 1000 * i, "Y": 7801000.0, "H": 1200.0 + 50 * i, "TERRAIN": 200.0 + 150 * i, "G": 978300.0} for i in range(5)]
    ds, _ = _survey(client, project, tmp_path, rows, {"height_type": "ellipsoidal", "terrain_height_field": "TERRAIN"}, platform="airborne")
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"bouguer_geometry": "spherical_cap", "atmospheric": False})
    df, _ = _features(client, j)
    df = df.sort_values("TERRAIN")
    np.testing.assert_allclose(df.bouguer_corr_mgal, gr.bouguer_layer(df.H.to_numpy(), df.TERRAIN.to_numpy(), 2.67, geometry="spherical_cap"), atol=1e-3)
    # Bullard B seen from the aircraft differs from the ground value of the same terrain thickness
    ground = gr.bullard_b(df.TERRAIN.to_numpy(), 2.67)
    assert np.all(np.abs(df.bullard_b_mgal.to_numpy() - ground) > 1e-3)
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "gravity.reduce", "inputs": {"survey": ds["id"]},
                                                                          "parameters": {"bouguer_geometry": "spherical_cap", "terrain_dem_id": ds["id"],
                                                                                         "tc_regional_dem_id": ds["id"]}})
    assert r.json()["valid"] is False and "ground surveys" in r.json()["errors"][0]


def test_layer_terrain_correction_exact_cases():
    """Marine/airborne terrain correction: zero over flat terrain at the station's surface; a raised block (airborne) or
    a trench (marine) gives exactly minus / plus the prism attraction of the block; on land with s0 = elevation it is
    the ground terrain correction."""
    flat = np.full((200, 200), 300.0)
    kw = dict(r_inner=6000, r_outer=6000, outer_cell=100, curvature=False, near_subdivision=1)
    one = (np.array([10000.0]), np.array([10000.0]))
    assert gr.terrain_correction(flat, 0, 20000, 100, *one, np.array([1500.0]), 2.67, surface=np.array([300.0]), **kw)[0][0] == 0.0
    blk = flat.copy()
    blk[80:90, 120:130] = 500.0
    tc = gr.terrain_correction(blk, 0, 20000, 100, *one, np.array([1500.0]), 2.67, surface=np.array([300.0]), **kw)[0][0]
    assert tc == pytest.approx(-gr.prism_gz(2000, 3000, 1000, 2000, 1000, 1200, 2.67), rel=1e-9) and tc < 0
    sea = np.full((200, 200), -2000.0)
    sea[80:90, 120:130] = -2600.0
    tc = gr.terrain_correction(sea, 0, 20000, 100, *one, np.array([5.0]), 2.67, surface=np.array([-2000.0]), **kw)[0][0]
    assert tc == pytest.approx((2.67 - 1.03) * gr.prism_gz(2000, 3000, 1000, 2000, 2005, 2605, 1.0), rel=1e-9) and tc > 0
    # land, station on the terrain: the general form equals the ground correction (all zones, curvature, near zone)
    import rasterio

    from .conftest import SAMPLES

    with rasterio.open(SAMPLES / "synthetic_dem_utm23s.tif") as d:
        z = d.read(1, masked=True).astype(float).filled(np.nan)
        t = d.transform
    sx, sy = np.array([t.c + 5000.3, t.c + 6000.0]), np.array([t.f - 4000.0, t.f - 3500.7])
    pz = gr.dem_at(z, t.c, t.f, t.a, sx, sy)
    for ref in ("plane", "sphere"):
        g, _ = gr.terrain_correction(z, t.c, t.f, t.a, sx, sy, pz, 2.67, 1000, 4000, reference=ref)
        lay, _ = gr.terrain_correction(z, t.c, t.f, t.a, sx, sy, pz, 2.67, 1000, 4000, reference=ref, surface=pz)
        # the layer form subtracts two full columns (sea level to the surface): round-off ~1e-7 relative, i.e. 1e-7 mGal
        np.testing.assert_allclose(lay, g, rtol=1e-6)


def test_airborne_terrain_correction_api(client, project, tmp_path):
    import rasterio
    from rasterio.transform import from_origin

    from .conftest import upload

    dem = np.full((120, 120), 300.0, dtype="float32")
    dem[40:50, 70:80] = 500.0  # a hill east of the line
    p = tmp_path / "airborne_dem.tif"
    with rasterio.open(p, "w", driver="GTiff", width=120, height=120, count=1, dtype="float32", crs="EPSG:31983",
                       transform=from_origin(600000, 7812000, 100, 100)) as d:
        d.write(dem, 1)
    up = upload(client, p)
    D = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"]}).json()
    rows = [{"X": 604000 + 1000 * i, "Y": 7806000.0, "H": 1500.0, "TERRAIN": 300.0, "G": 978300.0} for i in range(5)]
    ds, _ = _survey(client, project, tmp_path, rows, {"height_type": "ellipsoidal", "terrain_height_field": "TERRAIN"}, platform="airborne")
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"terrain_dem_id": D["id"], "tc_inner_radius": 1000, "tc_outer_radius": 5000,
                                                                      "atmospheric": False})
    df, out = _features(client, j)
    df = df.sort_values("X")
    with rasterio.open(p) as d:
        z = d.read(1).astype(float)
    ref, _ = gr.terrain_correction(z, 600000, 7812000, 100, df.X.to_numpy(), df.Y.to_numpy(), df.H.to_numpy(), 2.67, 1000, 5000,
                                   surface=df.TERRAIN.to_numpy())
    np.testing.assert_allclose(df.tc_mgal, ref, atol=1e-4)
    assert (df.tc_mgal <= 0).all() and df.tc_mgal.min() < -0.01  # mass above the assumed slab, below the aircraft
    np.testing.assert_allclose(df.cba_mgal, df.sba_mgal + df.tc_mgal, atol=2e-4)
    assert out["metadata"]["geophysics"]["reduction"]["terrain"]["form"] == "marine/airborne layer"
