"""Ocean tide loading from BLQ coefficients.

Reference: the first test case of the IERS program HARDISP (Onsala, 2009-06-25 01:10:45 UTC, 24 hourly values of the
up/south/west displacement), as published in Orekit's OceanLoadingTest (Apache-2.0). Gravity survey data are SYNTHETIC.
"""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import oceanload as ol

ONSALA_BLQ = """
  ONSALA
$$ CSR4.0_f_PP ID: 2009-06-25 17:43:24
$$ Computed by OLMPP by H G Scherneck, Onsala Space Observatory, 2009
$$ Onsala,                              lon/lat:   11.9264   57.3958    0.00
  .00352 .00123 .00080 .00032 .00187 .00112 .00063 .00003 .00082 .00044 .00037
  .00144 .00035 .00035 .00008 .00053 .00049 .00018 .00009 .00012 .00005 .00006
  .00086 .00023 .00023 .00006 .00029 .00028 .00010 .00007 .00004 .00002 .00001
   -64.7  -52.0  -96.2  -55.2  -58.8 -151.4  -65.6 -138.1    8.4    5.2    2.1
    85.5  114.5   56.5  113.6   99.4   19.1   94.1  -10.4 -167.4 -170.0 -177.7
   109.5  147.0   92.7  148.8   50.5  -55.1   36.4 -170.4  -15.0    2.3    5.2
"""

# HARDISP output for the record above: up, south, west (m), hourly from 2009-06-25 01:10:45
HARDISP_REF = np.array([
    [0.003094, -0.001538, -0.000895], [0.001812, -0.000950, -0.000193], [0.000218, -0.000248, 0.000421],
    [-0.001104, 0.000404, 0.000741], [-0.001668, 0.000863, 0.000646], [-0.001209, 0.001042, 0.000137],
    [0.000235, 0.000926, -0.000667], [0.002337, 0.000580, -0.001555], [0.004554, 0.000125, -0.002278],
    [0.006271, -0.000291, -0.002615], [0.006955, -0.000537, -0.002430], [0.006299, -0.000526, -0.001706],
    [0.004305, -0.000244, -0.000559], [0.001294, 0.000245, 0.000793], [-0.002163, 0.000819, 0.002075],
    [-0.005375, 0.001326, 0.003024], [-0.007695, 0.001622, 0.003448], [-0.008669, 0.001610, 0.003272],
    [-0.008143, 0.001262, 0.002557], [-0.006290, 0.000633, 0.001477], [-0.003566, -0.000155, 0.000282],
    [-0.000593, -0.000941, -0.000766], [0.001992, -0.001561, -0.001457], [0.003689, -0.001889, -0.001680]])

# A gravity record in the Onsala "gravity + tilt" layout (SYNTHETIC values, nm/s² by SCF = 1e4 relative to mGal)
GRAV_BLQ = """
  SYN-1
$$ Ocean loading gravity+tilt. Gravity is defined positive upwards and Tilt positive east and north.
$$ SYN-1, GRAV TILT lon/lat:  -44.0430  -19.9000   900.000
$$ SYNTHETIC SCF=1.0E+04,1.0E+03,1.0E+03
  52.99 27.70 10.08  7.53 37.82 25.05 11.57  5.64  1.93  0.98  0.87
  30.99 17.62  5.76  5.09  6.24  4.44  2.06  1.32  0.82  0.35  0.62
  19.95 11.06  3.80  3.41  1.82  2.61  0.67  0.87  0.76  0.37  0.42
 -140.2 -72.1 -171.1 -74.8 -10.4 -17.6 -12.9 -25.3 -168.0 -174.6 161.0
   95.6 145.4  82.6 139.8 -20.6 -21.0 -19.1 -52.4 -136.7 174.0 163.4
   42.1 101.9  15.5  99.6  80.7  57.3  91.2  35.4  13.6  19.3   7.0
"""


def test_hardisp_reference_case():
    site, = [s for s in ol.parse_blq(ONSALA_BLQ)]
    assert (site.name, site.lon, site.lat, site.kind) == ("ONSALA", 11.9264, 57.3958, "displacement")
    t = np.datetime64("2009-06-25T01:10:45") + np.arange(24) * np.timedelta64(3600, "s")
    d = ol.synthesise(site.amp, site.phase_lag_deg, t)  # rows of the BLQ: up, west, south
    got = np.column_stack([d[:, 0], d[:, 2], d[:, 1]])
    # HARDISP prints 6 decimals; Orekit accepts 3.4e-6 to 4.7e-6 m against the same values
    np.testing.assert_allclose(got, HARDISP_REF, atol=4e-6)
    assert np.abs(got - HARDISP_REF).max() < 3.5e-6


def test_phase_convention_and_spectrum():
    """With M2 only, the series is A cos(V_M2 - lag): checked against the M2 Doodson argument (2 tau) by least squares."""
    amp = np.zeros(11)
    lag = np.zeros(11)
    amp[0], lag[0] = 100.0, 40.0
    t = np.datetime64("2026-01-01") + np.arange(0, 30 * 24 * 3600, 1800) * np.timedelta64(1, "s")
    y = ol.synthesise(amp, lag, t)[:, 0]
    V = 2 * ol.doodson_arguments(t)[:, 0]
    X = np.column_stack([np.cos(V), np.sin(V)])
    c, s = np.linalg.lstsq(X, y, rcond=None)[0]
    A, phi = np.hypot(c, s), np.degrees(np.arctan2(s, c))  # y ~ A cos(V - phi)
    # M2's nodal satellite (Doodson 2 0 0 0 -1 0, amplitude -0.023589 vs 0.632208) shares M2's admittance and modulates it
    # over 18.6 years: y = Re[A e^{-i lag} (1 + r e^{-i N'}) e^{iV}], r = -0.023589 / 0.632208
    Np = ol.doodson_arguments(t)[:, 4].mean()
    z = 100.0 * np.exp(-1j * np.radians(40.0)) * (1 + (-0.023589 / 0.632208) * np.exp(-1j * Np))
    assert A == pytest.approx(abs(z), rel=0.005) and phi == pytest.approx(-np.degrees(np.angle(z)), abs=0.3)
    assert abs(abs(z) - 100.0) > 1.0  # 2026 is near a minimum of the nodal factor: the modulation is visible
    # spectrum peak at 12.42 h
    f = np.fft.rfftfreq(len(y), d=0.5)  # cycles per hour
    peak = f[np.argmax(np.abs(np.fft.rfft(y - y.mean())))]
    assert 1 / peak == pytest.approx(12.42, abs=0.05)
    # linear in the coefficients
    a2 = np.zeros(11)
    a2[4] = 30.0
    y2 = ol.synthesise(a2, lag, t)[:, 0]
    np.testing.assert_allclose(ol.synthesise(amp + a2, lag, t)[:, 0], y + y2, atol=1e-9)


def test_gravity_record_units_and_sign():
    site, = ol.parse_blq(GRAV_BLQ)
    assert site.kind == "gravity" and site.scale == [1e4, 1e3, 1e3] and (site.lon, site.lat) == (-44.043, -19.9)
    t = np.datetime64("2026-03-10") + np.arange(48) * np.timedelta64(3600, "s")
    raw = ol.synthesise(site.amp[0], site.phase_lag_deg[0], t)[:, 0]  # nm/s², positive upwards
    up = ol.gravity_change(site, t)
    np.testing.assert_allclose(up, -raw / 1e4)  # decrease of g for positive upward values; mGal
    np.testing.assert_allclose(ol.gravity_change(site, t, "positive_increase"), raw / 1e4)
    np.testing.assert_allclose(ol.gravity_change(site, t, units="ugal"), -raw / 1e3)
    assert 0.002 < np.abs(up).max() < 0.02  # a few µGal: the size of ocean loading inland
    site.scale = []
    with pytest.raises(ol.OceanLoadingError, match="SCF"):
        ol.gravity_change(site, t)
    with pytest.raises(ol.OceanLoadingError, match="No complete site"):
        ol.parse_blq("ONSALA\n 1 2 3\n")


def test_ocean_loading_is_removed_from_relative_readings(client, project, tmp_path):
    from pyproj import Transformer

    from tests.conftest import upload
    from tests.test_geophysics_api import job
    from tests.test_gravity_api import REG, _setup

    ds0, _ = _setup(client, project)
    df = pd.read_csv("../sample-data/synthetic_gravity_stations_utm23s.csv")
    lon, lat = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True).transform(df.X.to_numpy(), df.Y.to_numpy())
    site, = ol.parse_blq(GRAV_BLQ.replace("-44.0430  -19.9000", f"{lon.mean():.4f}  {lat.mean():.4f}"))
    utc = np.datetime64("2026-03-10") + (df.TIME_H.to_numpy() + 3.0) * np.timedelta64(3600, "s")
    load = ol.gravity_change(site, utc)
    cal = REG["gravity"].get("calibration_factor") or 1.0
    p = tmp_path / "synthetic_gravity_with_loading.csv"
    df.assign(READING=df.READING + load / cal).to_csv(p, index=False)
    up = upload(client, p)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                    json={"path": up["items"][0]["path"], "x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    assert r.status_code == 201, r.text
    ds = r.json()
    for d in (ds0, ds):
        assert client.put(f"/api/datasets/{d['id']}/geophysics", json=REG).status_code == 200

    def rows(j):
        out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
        fs = client.get(f"/api/datasets/{out['id']}/features", params={"limit": 1000}).json()["features"]
        return out, pd.DataFrame([f["properties"] for f in fs]).sort_values(["STATION", "TIME_H"]).reset_index(drop=True)

    blq = GRAV_BLQ.replace("-44.0430  -19.9000", f"{lon.mean():.4f}  {lat.mean():.4f}")
    _, ref = rows(job(client, project, "gravity.reduce", {"survey": ds0["id"]}, {"density": 2.67}))
    out, cor = rows(job(client, project, "gravity.reduce", {"survey": ds["id"]},
                        {"density": 2.67, "ocean_loading_blq": blq, "tide_date": "2026-03-10", "tide_utc_offset_h": -3}))
    assert (cor.sba_mgal - ref.sba_mgal).abs().max() < 2e-4
    np.testing.assert_allclose(cor.ocean_load_mgal.abs().max(), np.abs(load).max(), rtol=0.05)
    info = out["metadata"]["geophysics"]["reduction"]["ocean_loading"]
    assert info["convention"] == "positive_up" and info["sites"][0]["name"] == "SYN-1" and info["max_distance_km"] < 10
    # a site far from the survey is used with a warning; a displacement-only file is refused
    far = GRAV_BLQ.replace("-44.0430  -19.9000", "10.0000  50.0000")
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"density": 2.67, "ocean_loading_blq": far, "tide_date": "2026-03-10"})
    assert any("10 km" in w for w in j.get("warnings", [])), j
    v = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "gravity.reduce", "inputs": {"survey": ds["id"]},
                                                                 "parameters": {"ocean_loading_blq": ONSALA_BLQ, "tide_date": "2026-03-10"}})
    from tests.conftest import wait_job

    jj = wait_job(client, v.json()["id"], 60)
    assert jj["status"] == "failed" and "GRAV" in str(jj)
