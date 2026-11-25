"""Radiometrics: IAEA dose rate, masked ratios, ternary stretch, and the workflow on the SYNTHETIC survey."""

import numpy as np
import pytest
import rasterio

from terraforge.geophysics import radiometrics as rad
from terraforge.services.storage import abs_from_data

from .conftest import SAMPLES
from .test_geophysics_api import _storage, import_csv, job


def test_dose_rate_iaea_coefficients():
    # IAEA-TECDOC-1363 (2003): 1 % K = 13.078 nGy/h, 1 ppm eU = 5.675, 1 ppm eTh = 2.494
    assert rad.dose_rate(1, 0, 0) == pytest.approx(13.078)
    assert rad.dose_rate(0, 1, 0) == pytest.approx(5.675)
    assert rad.dose_rate(0, 0, 1) == pytest.approx(2.494)
    # average crust (K 2 %, eU 2.5 ppm, eTh 10 ppm) ~ 65 nGy/h
    assert rad.dose_rate(2, 2.5, 10) == pytest.approx(2 * 13.078 + 2.5 * 5.675 + 10 * 2.494)


def test_ratio_masking_and_stretch():
    r = rad.ratio([2.0, 2.0, np.nan, 3.0], [4.0, 0.1, 4.0, 2.0], 0.5)
    assert r[0] == 0.5 and np.isnan(r[1]) and np.isnan(r[2]) and r[3] == 1.5
    a = np.arange(101, dtype=float)
    b, lo, hi = rad.stretch(a, 0, 100)
    assert lo == 0 and hi == 100 and b[0] == 0 and b[-1] == 255 and b[50] == 128
    k = np.array([[0.0, 1.0], [np.nan, 1.0]])
    rgba, lim = rad.ternary(k, k, k, 0, 100)
    assert rgba.shape == (4, 2, 2) and rgba[3, 1, 0] == 0 and rgba[3, 0, 0] == 255 and tuple(rgba[:3, 0, 1]) == (255, 255, 255)
    with pytest.raises(rad.RadiometricsError):
        rad.ternary(k, k[:1], k)


REG = {"method": "radiometrics", "channel": "K_PCT", "channel_kind": "concentration", "units": "%", "line_field": "LINE", "order_field": "FID",
       "data_status": "corrected", "survey": {"platform": "airborne", "line_spacing_m": 200, "sensor_height_m": 80},
       "radiometrics": {"k_field": "K_PCT", "u_field": "EU_PPM", "th_field": "ETH_PPM", "corrections_applied": "SYNTHETIC: concentrations generated directly"}}


def test_radiometrics_workflow_recovers_units(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_radiometrics_utm23s.csv")
    bad = REG | {"radiometrics": REG["radiometrics"] | {"u_field": "NOPE"}}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=bad).status_code == 422
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"channel_kind": "total_field"}).status_code == 422
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG)
    assert r.status_code == 200, r.text
    # QC per channel
    qk = client.post(f"/api/datasets/{ds['id']}/geophysics/qc", json={"channel": "K_PCT", "vmin": -1, "vmax": 20}).json()
    qu = client.post(f"/api/datasets/{ds['id']}/geophysics/qc", json={"channel": "EU_PPM", "vmin": -5, "vmax": 100}).json()
    assert qk["parameters"]["channel"] == "K_PCT" and qu["parameters"]["channel"] == "EU_PPM"
    meta = client.get(f"/api/datasets/{ds['id']}/geophysics").json()
    assert set(meta["qc_by_channel"]) == {"K_PCT", "EU_PPM"}
    # flags are per channel: eTh has no QC of its own, so excluding flags there is refused rather than borrowing eU/K flags
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "geophysics.grid", "inputs": {"survey": ds["id"]},
                                                                "parameters": {"channel": "ETH_PPM", "cell_size": 50, "exclude_flagged": True}})
    assert r.status_code == 422 and "ETH_PPM" in r.text
    # dose rate and ratios
    j = job(client, project, "radiometrics.derived", {"survey": ds["id"]}, {})
    der = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert der["metadata"]["geophysics"]["channel"] == "dose_ngy_h"
    assert any("Negative concentrations" in w for w in j["warnings"])  # eU noise produces a few negatives, kept
    f = client.get(f"/api/datasets/{der['id']}/features", params={"limit": 5}).json()["features"][0]["properties"]
    assert f["dose_ngy_h"] == pytest.approx(13.078 * f["K_PCT"] + 5.675 * f["EU_PPM"] + 2.494 * f["ETH_PPM"], abs=1e-3)
    # grid the three channels on the same grid, ternary image
    grids = {}
    for ch in ("K_PCT", "ETH_PPM", "EU_PPM"):
        gj = job(client, project, "geophysics.grid", {"survey": ds["id"]}, {"channel": ch, "cell_size": 50, "method": "linear", "exclude_flagged": False})
        grids[ch] = gj["output_dataset_ids"][0]
    g = client.get(f"/api/datasets/{grids['K_PCT']}").json()
    assert g["metadata"]["geophysics"]["units"] == "%"
    assert client.get(f"/api/datasets/{grids['EU_PPM']}").json()["metadata"]["geophysics"]["units"] == "ppm"
    tj = job(client, project, "radiometrics.ternary", {"k": grids["K_PCT"], "th": grids["ETH_PPM"], "u": grids["EU_PPM"]}, {})
    t = client.get(f"/api/datasets/{tj['output_dataset_ids'][0]}").json()
    assert t["metadata"]["ternary"]["percentiles"] == [2.0, 98.0] and t["metadata"]["count"] == 4
    # values at the centres of granite (high K/Th/U) and quartzite (low): ternary bright vs dark; K grid near the unit value
    import geopandas as gpd

    units = gpd.read_file(SAMPLES / "synthetic_geology_utm23s.gpkg", layer="geological_units").set_index("unit_code")
    with rasterio.open(abs_from_data(_storage(grids["K_PCT"]))) as kk, rasterio.open(abs_from_data(_storage(t["id"]))) as tt:
        for code, kval in (("Ng", 4.2), ("Pmq", 0.5)):
            p = units.loc[code, "geometry"].representative_point()
            r_, c_ = kk.index(p.x, p.y)
            win = kk.read(1, window=((r_ - 2, r_ + 3), (c_ - 2, c_ + 3)))
            assert np.nanmean(win) == pytest.approx(kval, abs=0.4), code
            rgb = tt.read(window=((r_, r_ + 1), (c_, c_ + 1)))[:3, 0, 0].astype(int)
            if code == "Ng":
                assert rgb.min() > 150
            else:
                assert rgb.max() < 120
    # ratio grid eU/eTh with masking
    rj = job(client, project, "radiometrics.grid_ratio", {"numerator": grids["EU_PPM"], "denominator": grids["ETH_PPM"]}, {"min_denominator": 2})
    assert client.get(f"/api/datasets/{rj['output_dataset_ids'][0]}").json()["metadata"]["geophysics"]["units"] == "ratio"


def test_rgba_tile_respects_alpha_band(tmp_path):
    """Ternary composites carry an alpha band: blank cells and the area outside the grid must render transparent, not black."""
    import io

    import numpy as np
    import rasterio
    from PIL import Image
    from rasterio.enums import ColorInterp
    from rasterio.transform import from_origin

    from terraforge.services.tiles import render_raster_tile

    rgba = np.full((4, 64, 64), 200, dtype=np.uint8)
    rgba[3, :, :32] = 0  # left half blank
    p = tmp_path / "t.tif"
    # ~640 m square near 0,0 in Web Mercator
    with rasterio.open(p, "w", driver="GTiff", width=64, height=64, count=4, dtype="uint8", crs="EPSG:3857",
                       transform=from_origin(0, 640, 10, 10), photometric="RGB", alpha="YES") as dst:
        dst.write(rgba)
        dst.colorinterp = [ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha]
    # z=15 tile containing the raster's NE corner region (tile x 16384, y 16383 spans 0..1223 m E, 0..1223 m N)
    png = render_raster_tile(p, 15, 16384, 16383, bands=[1, 2, 3], vmin=[0, 0, 0], vmax=[255, 255, 255])
    a = np.asarray(Image.open(io.BytesIO(png)))[..., 3]
    opaque = a > 0
    assert 0.05 < opaque.mean() < 0.2  # only the right half of a 640 m square inside a 1223 m tile is opaque
    cols = np.where(opaque.any(axis=0))[0]
    assert cols.min() > 40  # left (alpha = 0) half stays transparent
