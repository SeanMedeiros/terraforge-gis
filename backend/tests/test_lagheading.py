"""Lag (parallax) and heading corrections. SYNTHETIC data only."""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import lagheading as lh


def test_lag_distance_is_exact_on_a_linear_profile_and_blank_past_the_end():
    s = np.r_[0.0, np.cumsum(np.random.default_rng(1).uniform(5, 15, 199))]  # irregular sampling
    v = 3.0 + 0.02 * s
    out = lh.lag_shift_distance(s, v, 37.5)
    inside = s + 37.5 <= s[-1]
    np.testing.assert_allclose(out[inside], 3.0 + 0.02 * (s[inside] + 37.5), atol=1e-12)
    assert np.isnan(out[~inside]).all() and (~inside).sum() >= 2
    back = lh.lag_shift_distance(s, v, -20.0)
    assert np.isnan(back[s < 20]).all()
    np.testing.assert_allclose(back[s >= 20], 3.0 + 0.02 * (s[s >= 20] - 20), atol=1e-12)
    np.testing.assert_array_equal(lh.lag_shift_distance(s, v, 0.0), v)


def test_lag_distance_propagates_gaps_and_handles_stationary_samples():
    s = np.array([0.0, 10.0, 10.0, 20.0, 30.0, 40.0])
    v = np.array([0.0, 1.0, 1.0, 2.0, np.nan, 4.0])
    out = lh.lag_shift_distance(s, v, 5.0)
    assert out[0] == pytest.approx(0.5) and out[1] == pytest.approx(1.5) and out[2] == pytest.approx(1.5)
    assert np.isnan(out[3]) and np.isnan(out[4]) and np.isnan(out[5])  # next to the NaN, then past the end


def test_lag_samples():
    v = np.arange(6.0)
    np.testing.assert_array_equal(lh.lag_shift_samples(v, 2)[:4], [2, 3, 4, 5])
    assert np.isnan(lh.lag_shift_samples(v, 2)[4:]).all()
    np.testing.assert_array_equal(lh.lag_shift_samples(v, -1)[1:], [0, 1, 2, 3, 4])
    assert np.isnan(lh.lag_shift_samples(v, 9)).all()


def test_opposite_lines_agree_after_lag_correction():
    """A sensor 30 m behind the antenna shifts an anomaly backwards along the direction of travel, so eastbound and
    westbound lines over the same body disagree; the correction restores the true position on both."""
    lag = 30.0
    xs = np.arange(0.0, 3000.0, 10.0)
    f = lambda x: 50.0 * np.exp(-(((x - 1500.0) / 120.0) ** 2))  # noqa: E731
    east = f(xs - lag)            # eastbound, antenna at x: sensor at x - lag
    xw = xs[::-1]                 # westbound, in the order flown
    west = f(xw + lag)
    s_e, s_w = xs - xs[0], np.abs(xw - xw[0])
    ce = lh.lag_shift_distance(s_e, east, lag)
    cw = lh.lag_shift_distance(s_w, west, lag)[::-1]  # back to increasing x
    ok = np.isfinite(ce) & np.isfinite(cw)
    before = np.max(np.abs(east - west[::-1]))
    after = np.max(np.abs(ce - cw)[ok])
    assert before > 15 and after < 1e-9
    np.testing.assert_allclose(ce[ok], f(xs[ok]), atol=1e-9)


def test_heading_interpolation_and_travel_azimuth():
    h, o = [0, 90, 180, 270], [2.0, -1.0, -3.0, 1.0]
    assert lh.heading_offset(45, h, o) == pytest.approx(0.5)
    assert lh.heading_offset(315, h, o) == pytest.approx(1.5)
    assert lh.heading_offset(360, h, o) == pytest.approx(2.0)
    assert lh.heading_offset(-90, h, o) == pytest.approx(1.0)
    np.testing.assert_allclose(lh.heading_offset([0, 180], [180], [4.0]), [4.0, 4.0])
    with pytest.raises(lh.LagHeadingError):
        lh.heading_offset(0, [0, 360], [1, 2])
    with pytest.raises(lh.LagHeadingError):
        lh.heading_offset(0, [0, 90], [1])
    assert lh.travel_azimuth(np.array([0, 10.0]), np.array([0, 0.0])) == pytest.approx(90)
    assert lh.travel_azimuth(np.array([10, 0.0]), np.array([0, 0.0])) == pytest.approx(270)
    assert lh.travel_azimuth(np.array([0, 0.0]), np.array([5, 0.0])) == pytest.approx(180)


# --- through the API -------------------------------------------------------------------------------------------------

def test_heading_and_lag_operations(client, project, tmp_path):
    from tests.test_geophysics_api import REG, import_csv, job

    # SYNTHETIC: E-W lines flown alternately eastbound and westbound (FID increases in the direction of travel), a
    # Gaussian anomaly, a +4 nT error on eastbound and -2 nT on westbound headings, and a 25 m sensor lag.
    lag, err = 25.0, {90.0: 4.0, 270.0: -2.0}
    f = lambda x, y: 40.0 * np.exp(-(((x - 605000.0) / 150.0) ** 2 + ((y - 7795000.0) / 400.0) ** 2))  # noqa: E731
    rows = []
    for li, y in enumerate(np.arange(7794000.0, 7796001.0, 200.0)):
        xs = np.arange(603000.0, 607001.0, 10.0)
        east = li % 2 == 0
        xs = xs if east else xs[::-1]
        sensor_x = xs - lag if east else xs + lag
        true = 23500 + f(xs, y)
        rec = 23500 + f(sensor_x, y) + err[90.0 if east else 270.0]
        rows += [{"LINE": li, "FID": k, "X": x, "Y": y, "TMI": v, "TMI_TRUE": t} for k, (x, v, t) in enumerate(zip(xs, rec, true, strict=True))]
    p = tmp_path / "synthetic_lag_heading_lines.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG).status_code == 200

    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "magnetics.heading_correction", "inputs": {"survey": ds["id"]},
        "parameters": {"headings": [0, 90], "offsets": [1]}}).json()
    assert not v["valid"] and "one offset per heading" in " ".join(v["errors"])

    # cloverleaf: N/E/S/W offsets; E and W lines must get exactly +4 and -2
    hj = job(client, project, "magnetics.heading_correction", {"survey": ds["id"]},
             {"headings": [0, 90, 180, 270], "offsets": [1.0, 4.0, 1.0, -2.0]})
    hd = client.get(f"/api/datasets/{hj['output_dataset_ids'][0]}").json()
    g = hd["metadata"]["geophysics"]
    assert g["channel"] == "TMI_HC" and g["corrections"][-1]["operation"] == "magnetics.heading_correction"
    lines = g["corrections"][-1]["lines"]
    assert lines["0"]["heading_deg"] == pytest.approx(90) and lines["0"]["offset"] == pytest.approx(4.0)
    assert lines["1"]["heading_deg"] == pytest.approx(270) and lines["1"]["offset"] == pytest.approx(-2.0)

    lj = job(client, project, "geophysics.lag_correction", {"survey": hd["id"]}, {"mode": "distance", "lag_m": lag})
    nd = client.get(f"/api/datasets/{lj['output_dataset_ids'][0]}").json()
    assert nd["metadata"]["geophysics"]["channel"] == "TMI_HC_LAG"
    assert [c["operation"] for c in nd["metadata"]["geophysics"]["corrections"]][-2:] == [
        "magnetics.heading_correction", "geophysics.lag_correction"]

    feats, off = [], 0
    while True:
        page = client.get(f"/api/datasets/{nd['id']}/features", params={"offset": off, "limit": 5000}).json()
        feats += [ft["properties"] for ft in page["features"]]
        off += 5000
        if off >= page["total"]:
            break
    df = pd.DataFrame(feats)
    ok = df["TMI_HC_LAG"].notna()
    assert ok.mean() > 0.98 and (~ok).sum() == 11 * 3  # the last 25 m (2.5 samples -> 3) of each of the 11 lines
    raw_err = (df["TMI"] - df["TMI_TRUE"]).abs().max()
    fixed_err = (df.loc[ok, "TMI_HC_LAG"] - df.loc[ok, "TMI_TRUE"]).abs().max()
    # 25 m is not a multiple of the 10 m spacing: linear interpolation of the 150 m-wide anomaly errs by up to
    # h^2/8 |f''| = 100/8 * 2 * 40/150^2 = 0.044 nT
    assert raw_err > 8 and fixed_err < 0.05, (raw_err, fixed_err)
