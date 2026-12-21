"""Earth tide for relative gravity readings. Ephemerides: astropy built-in (offline). Survey data are SYNTHETIC."""

import math
import time

import numpy as np
import pytest

from terraforge.geophysics import gravity as gr

R = 6378137.0


def _station_on_x_axis():
    return np.array([[R, 0.0, 0.0, 1.0, 0.0, 0.0]])  # equator, longitude 0, up = +x


def test_tidal_acceleration_matches_the_point_mass_limits():
    """Moon at the zenith, the nadir and the horizon: exact point-mass values, and their degree-2 limits
    2GMr/d^3 (zenith, nadir) and -GMr/d^3 (horizon)."""
    d = 384400e3
    st = _station_on_x_axis()
    zen = gr.tidal_vertical(st, np.array([[d, 0, 0]]), gr.GM_MOON)[0]
    nad = gr.tidal_vertical(st, np.array([[-d, 0, 0]]), gr.GM_MOON)[0]
    hor = gr.tidal_vertical(st, np.array([[0, d, 0]]), gr.GM_MOON)[0]
    gm = gr.GM_MOON
    assert zen == pytest.approx(gm * (1 / (d - R) ** 2 - 1 / d ** 2), rel=1e-12)
    assert nad == pytest.approx(gm * (-1 / (d + R) ** 2 + 1 / d ** 2), rel=1e-12)
    assert hor == pytest.approx(-gm * R / (d * d + R * R) ** 1.5, rel=1e-12)
    two = 2 * gm * R / d ** 3
    assert zen == pytest.approx(two, rel=0.03) and nad == pytest.approx(two, rel=0.03)
    assert hor == pytest.approx(-two / 2, rel=1e-3)
    # in gravity units: the Moon overhead lowers gravity by ~0.11 mGal, times 1.16
    assert -1.16 * zen * 1e5 == pytest.approx(-0.128, abs=0.005)


def test_ephemeris_reproduces_the_2016_perigee_and_apogee():
    """Geocentric Moon distance: 356 509 km at 2016-11-14 11:23 UTC, the closest since 1948, and 406 662 km at the
    apogee of 2016-10-31 (published by the Paris Observatory, Sky & Telescope and EarthSky)."""
    moon, _ = gr._bodies_itrs(np.arange(np.datetime64("2016-11-14T09:00"), np.datetime64("2016-11-14T14:00"),
                                        np.timedelta64(1, "m")))
    dist = np.linalg.norm(moon, axis=-1) / 1000.0
    i = int(np.argmin(dist))
    assert dist[i] == pytest.approx(356509.0, abs=5.0)
    assert abs(i - (2 * 60 + 23)) <= 20  # minutes after 09:00
    far, _ = gr._bodies_itrs(np.arange(np.datetime64("2016-10-30T12:00"), np.datetime64("2016-11-01T12:00"),
                                       np.timedelta64(10, "m")))
    # ERFA's lunar theory gives 7 km more at apogee (1.7e-5 relative: < 1e-5 mGal of tide)
    assert np.linalg.norm(far, axis=-1).max() / 1000.0 == pytest.approx(406662.0, abs=10.0)


def test_tide_series_has_the_lunar_periods_and_size():
    """Sixty days at 45 N: the strongest semidiurnal line is M2 (12.42 h), the strongest diurnal line is K1/O1
    (23.93 / 25.82 h), and the range stays below 0.35 mGal."""
    t = np.arange(np.datetime64("2026-01-01T00:00"), np.datetime64("2026-03-02T00:00"), np.timedelta64(30, "m"))
    g = gr.earth_tide(np.full(t.size, 45.0), np.full(t.size, 10.0), np.zeros(t.size), t)
    assert 0.15 < np.ptp(g) < 0.35
    spec = np.abs(np.fft.rfft((g - g.mean()) * np.hanning(g.size)))
    f = np.fft.rfftfreq(g.size, d=0.5)  # cycles per hour
    semi = (f > 1 / 13.5) & (f < 1 / 11.5)
    diur = (f > 1 / 27.0) & (f < 1 / 22.5)
    p_semi = 1 / f[semi][np.argmax(spec[semi])]
    p_diur = 1 / f[diur][np.argmax(spec[diur])]
    assert p_semi == pytest.approx(12.42, abs=0.05)
    assert min(abs(p_diur - 23.93), abs(p_diur - 25.82)) < 0.15


def test_tide_is_removed_from_relative_readings(client, project, tmp_path):
    """Readings of the synthetic survey with the tide added (date 2026-03-10, local time = UTC-3): the reduction with
    the Earth tide on gives back the tide-free result; without it, it differs."""
    import pandas as pd

    from tests.test_geophysics_api import job
    from tests.test_gravity_api import REG, _setup

    ds0, _ = _setup(client, project)
    df = pd.read_csv("../sample-data/synthetic_gravity_stations_utm23s.csv")
    from pyproj import Transformer

    lon, lat = Transformer.from_crs("EPSG:31983", "EPSG:4326", always_xy=True).transform(df.X.to_numpy(), df.Y.to_numpy())
    utc = np.datetime64("2026-03-10") + (df.TIME_H.to_numpy() + 3.0) * np.timedelta64(3600, "s")
    tide = gr.earth_tide(lat, lon, df.ELEV.to_numpy(), utc)
    cal = REG["gravity"].get("calibration_factor") or 1.0
    df2 = df.assign(READING=df.READING + tide / cal)
    p = tmp_path / "synthetic_gravity_with_tide.csv"
    df2.to_csv(p, index=False)
    from tests.conftest import upload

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

    _, ref = rows(job(client, project, "gravity.reduce", {"survey": ds0["id"]}, {"density": 2.67}))
    _, raw = rows(job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"density": 2.67}))
    out, cor = rows(job(client, project, "gravity.reduce", {"survey": ds["id"]},
                        {"density": 2.67, "earth_tide": True, "tide_date": "2026-03-10", "tide_utc_offset_h": -3}))
    assert (cor.sba_mgal - ref.sba_mgal).abs().max() < 2e-4  # rounding of the stored values
    assert (raw.sba_mgal - ref.sba_mgal).abs().max() > 0.01  # the drift line does not absorb the tide
    tinfo = out["metadata"]["geophysics"]["reduction"]["tide"]
    assert tinfo["gravimetric_factor"] == 1.16 and tinfo["survey_date"] == "2026-03-10"
    assert cor.tide_mgal.abs().max() < 0.35
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "gravity.reduce", "inputs": {"survey": ds["id"]},
        "parameters": {"density": 2.67, "earth_tide": True}}).json()
    assert v["valid"] and any("already apply" in w for w in v["warnings"])
    no_date = client.post(f"/api/projects/{project['id']}/jobs", json={
        "operation": "gravity.reduce", "inputs": {"survey": ds["id"]}, "parameters": {"density": 2.67, "earth_tide": True}})
    assert no_date.status_code in (200, 201, 202)
    # wait for the job: a job still running when the next test empties the tables can deadlock it
    for _ in range(240):
        if client.get(f"/api/jobs/{no_date.json()['id']}").json()["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.25)
    else:
        raise AssertionError("gravity.reduce did not finish")
    assert math.isfinite(tinfo["range_mgal"][0])
