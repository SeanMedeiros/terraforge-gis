"""Base-station record filtering before the diurnal correction. SYNTHETIC data only."""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import levelling as lv


def _base(seed=1, n_spikes=25):
    """1 Hz base record over 4 h: diurnal variation (hours), 0.3 nT white noise and +-20..60 nT spikes."""
    rng = np.random.default_rng(seed)
    t = np.arange(0.0, 4 * 3600.0, 1.0)
    true = 23400 + 15 * np.sin(2 * np.pi * t / 5400) + 5 * np.sin(2 * np.pi * t / 900)
    b = true + rng.normal(0, 0.3, len(t))
    idx = rng.choice(np.arange(100, len(t) - 100), n_spikes, replace=False)
    b[idx] += rng.choice([-1, 1], n_spikes) * rng.uniform(20, 60, n_spikes)
    return t, true, b, idx


def test_despike_finds_the_spikes_and_nothing_else():
    t, _, b, idx = _base()
    r = lv.filter_base(t, b, despike_window=60, despike_k=5)
    assert set(r.spikes.tolist()) == set(t[idx].tolist()) and r.n_spikes == len(idx)
    assert len(r.t) == len(t) - len(idx)


def test_lowpass_reduces_noise_and_keeps_the_diurnal_variation():
    t, true, b, _ = _base(n_spikes=0)
    r = lv.filter_base(t, b, lowpass_window=31)
    inner = (r.t > 60) & (r.t < t[-1] - 60)
    err = r.b[inner] - true[inner]
    assert np.std(b[inner] - true[inner]) == pytest.approx(0.3, rel=0.05)
    assert np.std(err) < 0.3 / np.sqrt(31) * 1.3  # white noise: sigma / sqrt(n)
    # the 900 s component loses (1 - sinc) of its amplitude in a 31 s window: < 0.2 %, i.e. < 0.01 nT
    assert np.max(np.abs(err)) < 0.3


def test_running_mean_is_exact_on_a_trend_and_handles_irregular_sampling():
    t = np.cumsum(np.random.default_rng(2).uniform(0.5, 1.5, 2000))
    b = 23000 + 0.01 * t
    r = lv.filter_base(t, b, lowpass_window=20)
    inner = (t > t[0] + 15) & (t < t[-1] - 15)
    # a running mean preserves a line only where the window is symmetric in time; irregular samples make it slightly
    # asymmetric, so the error is bounded by slope x half the largest sample interval
    assert np.max(np.abs(r.b[inner] - b[inner])) < 0.01 * 1.5


def test_filtered_base_improves_the_diurnal_correction():
    t, true, b, _ = _base(seed=4, n_spikes=40)
    ts = np.arange(120.0, 4 * 3600.0 - 120, 0.5)
    obs = 23500 + (np.interp(ts, t, true) - 23400)  # survey sees the true variation only
    raw = lv.diurnal_correct(ts, obs, t, b, datum=23400.0)
    f = lv.filter_base(t, b, despike_window=60, despike_k=5, lowpass_window=31)
    good = lv.diurnal_correct(ts, obs, f.t, f.b, datum=23400.0)
    e_raw = np.nanmax(np.abs(raw.corrected - 23500))
    e_good = np.nanmax(np.abs(good.corrected - 23500))
    assert e_raw > 15 and e_good < 0.5, (e_raw, e_good)


def test_base_filter_through_the_diurnal_operation(client, project, tmp_path):
    from tests.test_levelling import _import, _job

    t, true, b, idx = _base(seed=5, n_spikes=10)
    t, true, b = t[:3600], true[:3600], b[:3600]
    idx = idx[idx < 3600]
    ts = np.arange(60.0, 3500.0, 1.0)
    x = (ts - 60) * 50.0
    survey = pd.DataFrame({"LINE": 1, "FID": ts, "X": 600000 + x, "Y": 7790000.0, "TMI": 23500 + np.interp(ts, t, true) - 23400})
    sp = tmp_path / "synthetic_survey_basefilter.csv"
    survey.to_csv(sp, index=False)
    bp = tmp_path / "synthetic_noisy_base.csv"
    pd.DataFrame({"TIME": t, "BASEMAG": b}).to_csv(bp, index=False)
    s = _import(client, project, sp, {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    base = _import(client, project, bp, {"attribute_table": True})
    reg = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
           "order_field": "FID", "data_status": "raw", "survey": {"platform": "airborne"}}
    assert client.put(f"/api/datasets/{s['id']}/geophysics", json=reg).status_code == 200
    j = _job(client, project, "magnetics.diurnal", {"survey": s["id"], "base": base["id"]},
             {"base_time_field": "TIME", "base_value_field": "BASEMAG", "datum": "value", "datum_value": 23400,
              "base_despike_window": 60, "base_despike_k": 5, "base_lowpass_window": 31})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    rec = out["metadata"]["geophysics"]["corrections"][-1]
    assert rec["base_filter"]["n_spikes"] == len(idx) and rec["base_filter"]["lowpass_window"] == 31
    vals = [f["properties"]["TMI_DC"] for f in client.get(f"/api/datasets/{out['id']}/features", params={"limit": 5000}).json()["features"]]
    assert np.nanmax(np.abs(np.array(vals, dtype=float) - 23500)) < 0.5

    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "magnetics.diurnal", "inputs": {"survey": s["id"]},
        "parameters": {"source": "survey_column", "base_column": "TMI", "base_lowpass_window": 30}}).json()
    assert not bad["valid"] and "base_record" in " ".join(bad["errors"])
