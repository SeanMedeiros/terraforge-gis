"""Time–depth conversion: closed forms against numerical integration, table interpolation, linear fit, layer cake,
and the two operations on the SYNTHETIC seismic line with the SYNTHETIC checkshot of well SYN-S1
(true v(z) = 1800 + 0.6·z m/s, 0.5 ms picking noise on the checkshot times)."""

import numpy as np
import pandas as pd
import pytest
from scipy.integrate import quad

from terraforge.geophysics import timedepth as td

from .conftest import SAMPLES, wait_job

CS = pd.read_csv(SAMPLES / "synthetic_seismic_checkshot_syn_s1.csv", comment="#")
TRUTH = pd.read_csv(SAMPLES / "synthetic_seismic_horizons_truth.csv", comment="#")
V0, K = 1800.0, 0.6
PAIRS = [f"{t}:{z}" for t, z in zip(CS.TWT_MS, CS.DEPTH_M)]


def test_linear_model_matches_numerical_integration_and_round_trips():
    m = td.Linear(V0, K)
    for z in (10.0, 250.0, 1000.0, 3000.0):
        t_num = 2 * quad(lambda s: 1 / (V0 + K * s), 0, z)[0]  # τ = 2∫dz/v
        assert m.time(z) == pytest.approx(t_num, rel=1e-12)
        assert m.depth(m.time(z)) == pytest.approx(z, rel=1e-12)
        # instantaneous velocity at depth z is dz/d(τ/2) = v0·exp(kτ/2) = v0 + k·z
        assert V0 * np.exp(K * m.time(z) / 2) == pytest.approx(V0 + K * z, rel=1e-12)
    assert td.Linear(V0, 0.0).depth(1.0) == pytest.approx(900.0)  # k = 0 → constant
    assert td.Constant(2400).depth(0.5) == pytest.approx(600.0) and td.Constant(2400).time(600) == pytest.approx(0.5)
    with pytest.raises(td.TimeDepthError):
        td.Linear(50, 0.5)


def test_checkshot_table_interpolation_and_extrapolation():
    m = td.Linear(V0, K)
    zz = np.arange(50.0, 1501.0, 50.0)
    tab = td.Table(m.time(zz), zz)  # (0, 0) added
    assert tab.twt_s[0] == 0 and tab.z[0] == 0 and tab.vint.size == zz.size
    tq = np.linspace(0, m.time(1500.0), 3000)
    # piecewise-linear error of a convex curve: below 0.11 m with 50 m spacing (measured 0.103 m)
    assert np.abs(tab.depth(tq) - m.depth(tq)).max() < 0.11
    assert np.allclose(tab.time(tab.depth(tq)), tq, atol=1e-12)
    # below the table: last interval velocity
    t_last, z_last, v_last = tab.twt_s[-1], tab.z[-1], tab.vint[-1]
    assert tab.depth(t_last + 0.1) == pytest.approx(z_last + v_last * 0.05)
    for bad in (["100:90", "90:180"], ["0:10"], ["100:x"], ["100:2"], ["-5:0"]):  # not increasing, zero mismatch, text, v<100, negative
        with pytest.raises(td.TimeDepthError):
            td.parse_table(bad)
    assert td.parse_table(["200 180", "400;390"]).z.tolist() == [0, 180, 390]


def test_linear_fit_recovers_the_synthetic_checkshot_model():
    lin, rms = td.fit_linear(td.parse_table(PAIRS))
    assert lin.v0 == pytest.approx(V0, rel=0.005) and lin.k == pytest.approx(K, rel=0.02)
    assert 0.35e-3 < rms < 0.75e-3  # the 0.5 ms noise of the checkshot times
    # exact data → exact model
    z = np.arange(100.0, 2001.0, 100.0)
    e, _ = td.fit_linear(td.Table(td.Linear(2100, 0.35).time(z), z))
    assert e.v0 == pytest.approx(2100, rel=1e-6) and e.k == pytest.approx(0.35, rel=1e-5)
    with pytest.raises(td.TimeDepthError):
        td.fit_linear(td.parse_table(["100:90", "200:190"]))


def test_layer_cake_is_exact_and_flags_crossings():
    t1 = np.array([0.2, 0.2, 0.3, np.nan])
    t2 = np.array([0.5, 0.15, 0.6, 0.6])
    (z1, z2), crossed = td.layer_cake([t1, t2], [2000.0, 3000.0])
    assert np.allclose(z1[:3], [200, 200, 300]) and np.isnan(z1[3])
    assert z2[0] == pytest.approx(200 + 3000 * 0.3 / 2) and z2[2] == pytest.approx(300 + 450)
    assert np.isnan(z2[1]) and np.isnan(z2[3]) and crossed == 1  # crossing; no depth above on trace 3
    with pytest.raises(td.TimeDepthError):
        td.layer_cake([t1], [2000.0, 3000.0])


def test_depth_conversion_operations_on_the_sample_line(client, project):
    from .test_seismic_horizons import _seismic

    ds = _seismic(client, project)
    pid = project["id"]
    for r, seeds in (("R1", (20, 380)), ("R3", (20, 380))):
        h = client.post(f"/api/datasets/{ds['id']}/seismic/horizons", json={"name": r, "event": "peak"}).json()
        tru = TRUTH[f"{r}_TWT_MS"].to_numpy()
        assert client.post(f"/api/seismic/horizons/{h['id']}/track", json={
            "base_version": 1, "seeds": [{"trace": s, "t_ms": tru[s] + 3} for s in seeds]}).status_code == 200

    def run(op, inputs, params):
        j = client.post(f"/api/projects/{pid}/jobs", json={"operation": op, "inputs": inputs, "parameters": params}).json()
        return wait_job(client, j["id"], 180)

    def rows(dsid):
        import io

        csv = client.get(f"/api/datasets/{dsid}/export", params={"format": "csv"})
        assert csv.status_code == 200, csv.text
        return pd.read_csv(io.StringIO(csv.text))

    # checkshot table → every pick of R1 and R3 in depth; against the true depth of the true time
    j = run("seismic.horizons_to_depth", {"line": ds["id"]}, {"model": "table", "table": PAIRS, "datum_elevation_m": 350})
    assert j["status"] == "succeeded", j
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert out["data_status"] == "interpreted" and out["feature_count"] == 2 * len(TRUTH)
    assert out["metadata"]["time_depth"]["model"] == "table" and len(out["metadata"]["time_depth"]["depth_m"]) == len(CS) + 1
    df = rows(out["id"])
    lin = td.Linear(V0, K)
    for r in ("R1", "R3"):
        d = df[df.HORIZON == r].sort_values("TRACE")
        true_z = lin.depth(TRUTH[f"{r}_TWT_MS"].to_numpy()[d.TRACE.to_numpy()] / 1000)
        ok = ~d.TRACE.isin([234, 235, 236, 237]).to_numpy()
        err = (d.DEPTH_M.to_numpy() - true_z)[ok]
        assert np.sqrt(np.mean(err ** 2)) < 2.0 and np.abs(err).max() < 6.0  # pick error (~1 ms) + checkshot noise
        assert np.allclose(d.ELEV_M, 350 - d.DEPTH_M, atol=0.011)
        assert np.allclose(d.VAVG_MS, 2 * d.DEPTH_M / (d.TWT_MS / 1000), rtol=1e-3)
    # layer cake: exact arithmetic on the stored picks
    j = run("seismic.horizons_to_depth", {"line": ds["id"]}, {"method": "layer_cake", "interval_velocities": [2000, 2600]})
    assert j["status"] == "succeeded", j
    lc = rows(j["output_dataset_ids"][0])
    a, b = lc[lc.HORIZON == "R1"].set_index("TRACE"), lc[lc.HORIZON == "R3"].set_index("TRACE")
    common = a.index.intersection(b.index)
    assert np.allclose(a.DEPTH_M, 2000 * a.TWT_MS / 2000, atol=0.01)
    assert np.allclose(b.loc[common, "DEPTH_M"], a.loc[common, "DEPTH_M"] + 2600 * (b.loc[common, "TWT_MS"] - a.loc[common, "TWT_MS"]) / 2000, atol=0.02)
    # wrong number of velocities, unknown horizon → failed jobs
    assert run("seismic.horizons_to_depth", {"line": ds["id"]}, {"method": "layer_cake", "interval_velocities": [2000]})["status"] == "failed"
    assert run("seismic.horizons_to_depth", {"line": ds["id"]}, {"model": "constant", "velocity_ms": 2000, "horizons": ["R9"]})["status"] == "failed"
    # point layer with a TWT field: linear fit from the checkshot, constant velocity
    pts = run("seismic.horizon_export", {"line": ds["id"]}, {"horizon": "R3"})["output_dataset_ids"][0]
    j = run("seismic.time_to_depth", {"layer": pts}, {"model": "linear_fit", "table": PAIRS})
    assert j["status"] == "succeeded", j
    meta = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()["metadata"]["time_depth"]
    assert meta["fitted_v0_ms"] == pytest.approx(V0, rel=0.005) and meta["twt_field"] == "TWT_MS"
    c = rows(run("seismic.time_to_depth", {"layer": pts}, {"model": "constant", "velocity_ms": 2500})["output_dataset_ids"][0])
    assert np.allclose(c.DEPTH_M, 2500 * c.TWT_MS / 2000, atol=0.006) and np.allclose(c.VAVG_MS, 2500, atol=0.5)
    bad = client.post(f"/api/projects/{pid}/jobs", json={"operation": "seismic.time_to_depth", "inputs": {"layer": pts},
                                                          "parameters": {"model": "constant", "velocity_ms": 2500, "twt_field": "NOPE"}})
    assert bad.status_code == 422 and "NOPE" in bad.text  # checked before the job starts
