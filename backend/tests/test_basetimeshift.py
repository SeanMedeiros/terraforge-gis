"""Time shift and amplitude ratio between a distant base station and the survey. SYNTHETIC data only."""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import levelling as lv

SHIFT = 420.0  # the survey sees each variation 7 min after the base records it
SCALE = 0.8


def _variation(t):
    return 15 * np.sin(2 * np.pi * t / 5400) + 6 * np.sin(2 * np.pi * t / 1200)


def _series():
    t = np.arange(0.0, 4 * 3600.0, 1.0)
    base = 23400 + _variation(t)
    ts = np.arange(1800.0, 3 * 3600.0, 1.0)
    obs = 23500 + SCALE * _variation(ts - SHIFT)  # a constant anomaly-free field plus the delayed, damped variation
    return t, base, ts, obs


def test_shift_and_scale_recover_the_delayed_variation():
    t, base, ts, obs = _series()
    plain = lv.diurnal_correct(ts, obs, t, base, datum=23400.0)
    fixed = lv.diurnal_correct(ts, obs, t, base, datum=23400.0, time_shift=SHIFT, scale=SCALE)
    e_plain = np.nanmax(np.abs(plain.corrected - 23500))
    e_fixed = np.nanmax(np.abs(fixed.corrected - 23500))
    # linear interpolation of a 1 Hz record: error <= dt^2/8 * max|v''| = (1/8) * (15 w1^2 + 6 w2^2) ~ 2e-5 nT
    assert e_plain > 5 and e_fixed < 1e-3, (e_plain, e_fixed)
    assert fixed.time_shift == SHIFT and fixed.scale == SCALE


def test_shift_sign_convention_reads_the_base_earlier():
    tb = np.array([0.0, 10.0, 20.0])
    bb = np.array([0.0, 10.0, 20.0])  # base = time
    r = lv.diurnal_correct(np.array([15.0]), np.array([100.0]), tb, bb, datum=0.0, time_shift=5.0)
    assert r.correction[0] == pytest.approx(10.0)  # base read at t - shift = 10
    assert r.base_span == (5.0, 25.0)


def test_shift_moves_the_coverage_and_rejects_bad_values():
    tb = np.arange(0.0, 100.0)
    r = lv.diurnal_correct(np.arange(0.0, 100.0), np.zeros(100), tb, np.zeros(100), time_shift=30.0)
    assert r.n_outside == 30  # survey times before the shifted record start are left blank
    assert np.isnan(r.corrected[:30]).all() and np.isfinite(r.corrected[30:]).all()
    with pytest.raises(lv.LevellingError):
        lv.diurnal_correct(tb, np.zeros(100), tb, np.zeros(100), scale=0)
    with pytest.raises(lv.LevellingError):
        lv.diurnal_correct(tb, np.zeros(100), tb, np.zeros(100), time_shift=np.nan)


def test_time_shift_through_the_diurnal_operation(client, project, tmp_path):
    from tests.test_levelling import _import, _job

    t, base, ts, obs = _series()
    ts, obs = ts[::4], obs[::4]
    survey = pd.DataFrame({"LINE": 1, "FID": ts, "X": 600000 + (ts - ts[0]) * 50.0, "Y": 7790000.0, "TMI": obs})
    sp = tmp_path / "synthetic_survey_shifted.csv"
    survey.to_csv(sp, index=False)
    bp = tmp_path / "synthetic_distant_base.csv"
    pd.DataFrame({"TIME": t, "BASEMAG": base}).to_csv(bp, index=False)
    s = _import(client, project, sp, {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    b = _import(client, project, bp, {"attribute_table": True})
    reg = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
           "order_field": "FID", "data_status": "raw", "survey": {"platform": "airborne"}}
    assert client.put(f"/api/datasets/{s['id']}/geophysics", json=reg).status_code == 200
    j = _job(client, project, "magnetics.diurnal", {"survey": s["id"], "base": b["id"]},
             {"base_time_field": "TIME", "base_value_field": "BASEMAG", "datum": "value", "datum_value": 23400,
              "base_time_shift": SHIFT, "base_scale": SCALE})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    rec = out["metadata"]["geophysics"]["corrections"][-1]
    assert rec["base_time_shift"] == SHIFT and rec["base_scale"] == SCALE
    vals = [f["properties"]["TMI_DC"] for f in
            client.get(f"/api/datasets/{out['id']}/features", params={"limit": 5000}).json()["features"]]
    assert np.nanmax(np.abs(np.array(vals, dtype=float) - 23500)) < 1e-3

    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "magnetics.diurnal", "inputs": {"survey": s["id"], "base": b["id"]},
        "parameters": {"base_time_field": "TIME", "base_value_field": "BASEMAG", "base_time_shift": SHIFT}}).json()
    assert v["valid"] and any("not estimated" in w for w in v["warnings"])
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "magnetics.diurnal", "inputs": {"survey": s["id"]},
        "parameters": {"source": "survey_column", "base_column": "TMI", "base_time_shift": 60}}).json()
    assert not bad["valid"] and "base_record" in " ".join(bad["errors"])
