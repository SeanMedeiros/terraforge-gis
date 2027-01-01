"""Seismic horizon picking: event snapping, best-first tracking, storage/API, export and project files.

The SYNTHETIC line (synthetic_seismic_line_utm23s.sgy) has five reflectors whose true times per trace are in
synthetic_seismic_horizons_truth.csv (same geometry as the generator), with a 60 ms fault throw between traces
235 and 236 and random noise (R4 is the weakest: peak amplitude ÷ noise standard deviation 3.6 on 10–60 Hz band-passed traces).
"""

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import horizons as hz
from terraforge.geophysics.seismic import bandpass, ricker

from .conftest import SAMPLES, wait_job

TRUTH = pd.read_csv(SAMPLES / "synthetic_seismic_horizons_truth.csv", comment="#")
EVENTS = {"R1": "peak", "R2": "trough", "R3": "peak", "R4": "trough", "R5": "peak"}
FAULT = (235, 236)


def _sample():
    import segyio

    with segyio.open(str(SAMPLES / "synthetic_seismic_line_utm23s.sgy"), ignore_geometry=True) as f:
        return segyio.tools.collect(f.trace[:]).astype(float), segyio.tools.dt(f) / 1e6


# ------------------------------------------------------------------ library


def test_events_are_refined_below_the_sample_interval():
    dt = 0.002
    t = np.arange(500) * dt
    tw, w = ricker(30.0, 0.0001)
    t0 = 0.4113  # between samples
    tr = np.interp(t - t0, tw, w, left=0, right=0)
    pk = hz.events(tr, dt, "peak", 0.35, 0.45)
    assert len(pk) == 1 and abs(pk[0] - t0) < 0.0002  # 0.2 ms with 2 ms sampling
    tro = hz.events(tr, dt, "trough", 0.35, 0.47)
    assert len(tro) == 2 and all(abs(abs(x - t0) - 0.0129) < 0.0015 for x in tro)  # Ricker side lobes at ±√(3/2)/(πf)
    zp, zn = hz.events(tr, dt, "zero_pos", 0.38, 0.45), hz.events(tr, dt, "zero_neg", 0.38, 0.45)
    assert len(zp) == 1 and len(zn) == 1 and zp[0] < t0 < zn[0]
    assert abs(hz.snap(tr, dt, 0.405, "peak", 0.01) - pk[0]) < 1e-12 and hz.snap(tr, dt, 0.1, "peak", 0.01) is None
    with pytest.raises(hz.HorizonError):
        hz.events(tr, dt, "crest", 0, 1)


def test_tracking_follows_a_dipping_event_and_stops_at_a_fault():
    dt, ns, ntr = 0.002, 400, 120
    tw, w = ricker(30.0, 0.0001)
    t = np.arange(ns) * dt
    truth = np.array([0.30 + 0.0004 * i + (0.05 if i >= 70 else 0.0) for i in range(ntr)])
    data = np.array([np.interp(t - truth[i], tw, w, left=0, right=0) for i in range(ntr)])
    picks, notes = hz.track(data, dt, {10: 0.303}, event="peak")
    got = np.array(sorted(picks))
    assert got.min() == 0 and got.max() == 69  # stops at the 50 ms throw (search ±8 ms)
    err = np.array([picks[i].t - truth[i] for i in got])
    assert np.abs(err).max() < 0.0003 and any("Not tracked: traces 70–119" in n for n in notes)
    # a second seed on the other side fills it; locked picks are kept as they are
    locked = {5: hz.Pick(0.2, "manual")}
    picks2, _ = hz.track(data, dt, {10: 0.303, 100: 0.392}, event="peak", locked=locked)
    assert picks2[5].t == 0.2 and picks2[5].kind == "manual"
    # the (deliberately wrong) manual pick stops tracking from the seed, and has no event to grow from: traces 0–4 stay empty
    assert sorted(picks2) == list(range(5, ntr))
    assert all(abs(picks2[i].t - truth[i]) < 0.0003 for i in picks2 if picks2[i].kind == "auto")


def test_sample_line_tracking_against_the_truth():
    d, dt = _sample()
    df = bandpass(d, dt, 10.0, 60.0)
    ntr = d.shape[0]
    near = set(range(FAULT[0] - 1, FAULT[1] + 2))
    res = {}
    for r, ev in EVENTS.items():
        tru = TRUTH[f"{r}_TWT_MS"].to_numpy() / 1000
        for seeds in ((10, ntr - 10), (10, 100, 200, 300, ntr - 10)):
            p, _ = hz.track(df, dt, {s: tru[s] + 0.004 for s in seeds}, event=ev)
            tr = np.array([i for i in sorted(p) if i not in near])
            e = np.abs(np.array([p[i].t for i in tr]) - tru[tr]) * 1000
            res[(r, len(seeds))] = (len(p), float(e.max()), float(np.sqrt(np.mean(e ** 2))))
    for r in ("R1", "R3", "R5"):  # strong reflectors: whole line from one seed on each side of the fault
        n, mx, rms = res[(r, 2)]
        assert n == ntr and mx < 6 and rms < 1.2, (r, res[(r, 2)])
    assert res[("R2", 5)][0] == ntr and res[("R2", 5)][2] < 1.5  # weaker: seeds every 100 traces
    assert res[("R4", 5)][0] < ntr / 2  # weakest reflector: the tracker stops rather than follow noise
    assert all(v[1] < 6 for v in res.values())  # never a cycle skip or a jump across the fault


# ------------------------------------------------------------------ API


def _seismic(client, project):
    from .test_seismic_api import _import

    r = _import(client, project)
    assert r.status_code == 201, r.text
    return r.json()


def test_horizon_api_tracking_editing_export_and_project_files(client, project):
    ds = _seismic(client, project)
    base = f"/api/datasets/{ds['id']}/seismic/horizons"
    h = client.post(base, json={"name": "R3 top", "event": "peak", "colour": "#1c7ed6"}).json()
    assert h["n_picks"] == 0 and h["version"] == 1 and h["data_status"] == "interpreted"
    assert client.post(base, json={"name": "R3 top"}).status_code == 422  # unique per line
    assert client.post(base, json={"name": "x", "event": "crest"}).status_code == 422
    tru = TRUTH["R3_TWT_MS"].to_numpy()
    r = client.post(f"/api/seismic/horizons/{h['id']}/track", json={"base_version": 1, "seeds": [{"trace": 10, "t_ms": tru[10] + 4},
                                                                                                   {"trace": 399, "t_ms": tru[399] - 4}]})
    assert r.status_code == 200, r.text
    h = r.json()
    assert h["n_picks"] == len(TRUTH) and h["n_seeds"] == 2 and h["version"] == 2
    t = np.array(h["picks"]["t_ms"])
    ok = ~np.isin(np.array(h["picks"]["trace"]), [234, 235, 236, 237])
    assert np.abs(t - tru)[ok].max() < 6
    assert h["settings"]["min_corr"] == 0.5 and h["settings"]["low"] == 10.0
    # stale version → conflict
    assert client.post(f"/api/seismic/horizons/{h['id']}/track", json={"base_version": 1, "seeds": []}).status_code == 409
    # manual pick snapped to the peak, erase auto picks in a range (the manual one stays), clear auto picks
    e = client.post(f"/api/seismic/horizons/{h['id']}/edit", json={"base_version": 2, "ops": [
        {"op": "manual", "trace": 50, "t_ms": tru[50] - 3}, {"op": "erase", "trace": 40, "trace_to": 60, "only_auto": True}]}).json()
    p = dict(zip(e["picks"]["trace"], zip(e["picks"]["t_ms"], e["picks"]["kind"])))
    assert p[50][1] == "manual" and abs(p[50][0] - tru[50]) < 2.5 and 45 not in p and 61 in p and e["n_picks"] == len(TRUTH) - 20
    # retrack fills the gap again from the seeds and the manual pick
    r = client.post(f"/api/seismic/horizons/{h['id']}/track", json={"base_version": e["version"], "seeds": [], "retrack": True}).json()
    assert r["n_picks"] == len(TRUTH) and dict(zip(r["picks"]["trace"], r["picks"]["kind"]))[50] == "manual"
    c = client.post(f"/api/seismic/horizons/{h['id']}/edit", json={"base_version": r["version"], "ops": [{"op": "clear_auto"}]}).json()
    assert c["n_picks"] == 3
    r = client.post(f"/api/seismic/horizons/{h['id']}/track", json={"base_version": c["version"], "seeds": []}).json()
    # picks CSV with positions
    csv = client.get(f"/api/seismic/horizons/{h['id']}/picks.csv").text
    assert csv.startswith("# horizon: R3 top") and "TWT_MS" in csv.splitlines()[1] and len(csv.splitlines()) == len(TRUTH) + 2
    # export operation → interpreted point layer
    j = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "seismic.horizon_export", "inputs": {"line": ds["id"]},
                                                                "parameters": {"horizon": "R3 top"}}).json()
    j = wait_job(client, j["id"], 120)
    assert j["status"] == "succeeded", j
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert out["data_status"] == "interpreted" and out["feature_count"] == len(TRUTH)
    assert out["metadata"]["seismic_horizon"]["name"] == "R3 top" and out["metadata"]["seismic_horizon"]["version"] == r["version"]
    bad = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "seismic.horizon_export", "inputs": {"line": ds["id"]},
                                                                  "parameters": {"horizon": "nope"}}).json()
    assert wait_job(client, bad["id"], 60)["status"] == "failed"
    # project file and duplicate carry the horizon
    doc = client.get(f"/api/projects/{project['id']}/export").json()
    assert [x["name"] for x in doc["seismic_horizons"]] == ["R3 top"] and len(doc["seismic_horizons"][0]["picks"]["trace"]) == len(TRUTH)
    dup = client.post(f"/api/projects/{project['id']}/duplicate").json()
    dline = [d for d in client.get(f"/api/projects/{dup['id']}/datasets").json() if d["kind"] == "seismic"][0]
    dh = client.get(f"/api/datasets/{dline['id']}/seismic/horizons").json()
    assert len(dh) == 1 and dh[0]["picks"]["t_ms"] == r["picks"]["t_ms"] and dh[0]["id"] != h["id"]
    # rename, delete
    assert client.patch(f"/api/seismic/horizons/{h['id']}", json={"base_version": r["version"], "name": "Top R3"}).json()["name"] == "Top R3"
    assert client.delete(f"/api/seismic/horizons/{h['id']}").status_code == 204
    assert client.get(base).json() == []
