"""Diurnal correction and tie-line levelling (SYNTHETIC surveys with known diurnal, offsets and drifts)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import levelling as lv

from .conftest import upload, wait_job


def synthetic_survey(seed=3, drift=True, tie_dc=2.0, trav_dc=8.0, alternate=True):
    """Traverse lines E-W every 200 m (6 km long), tie lines N-S every 1000 m extending past the outer traverse lines,
    7 m sampling, 0.1 s per sample. The aircraft deviates smoothly from each nominal line (two sinusoids, up to ~12 m;
    white position noise would look like spikes to QC). Known: field, per-line offsets and drifts, diurnal."""

    def wander(u):
        return 8 * np.sin(2 * np.pi * u / 2300 + rng.uniform(0, 6.3)) + 4 * np.sin(2 * np.pi * u / 700 + rng.uniform(0, 6.3))
    rng = np.random.default_rng(seed)

    def field(x, y):
        return 50 * np.exp(-((x - 3000) ** 2 + (y - 2500) ** 2) / (2 * 500**2)) + 0.004 * x

    rows, t0, offs = [], 0.0, {}
    for i, y0 in enumerate(np.arange(0, 5001, 200.0)):
        xs = np.arange(0, 6001, 7.0)
        xs = xs if (i % 2 == 0 or not alternate) else xs[::-1]
        yy = y0 + wander(xs)
        t = t0 + np.arange(xs.size) * 0.1
        t0 = t[-1] + 120
        offs[f"{100 + i}"] = (rng.normal(0, trav_dc), rng.normal(0, 0.002) if drift else 0.0)
        rows.append((f"{100 + i}", xs, yy, t))
    for j, x0 in enumerate(np.arange(500, 6001, 1000.0)):
        ys = np.arange(-150, 5151, 7.0)
        ys = ys if j % 2 == 0 else ys[::-1]
        xx = x0 + wander(ys)
        t = t0 + np.arange(ys.size) * 0.1
        t0 = t[-1] + 120
        offs[f"{900 + j}"] = (rng.normal(0, tie_dc), 0.0)
        rows.append((f"{900 + j}", xx, ys, t))
    line = np.concatenate([[n] * len(a) for n, a, _, _ in rows]).astype(object)
    x = np.concatenate([r[1] for r in rows])
    y = np.concatenate([r[2] for r in rows])
    t = np.concatenate([r[3] for r in rows])
    s = np.zeros_like(x)
    for n, *_ in rows:
        m = line == n
        s[m] = np.r_[0, np.cumsum(np.hypot(np.diff(x[m]), np.diff(y[m])))]
    lev_err = np.array([offs[n][0] for n in line]) + np.array([offs[n][1] for n in line]) * s
    diurnal = 15 * np.sin(2 * np.pi * t / 5400) + 5 * np.sin(2 * np.pi * t / 900)
    truth = field(x, y)
    return {"line": line, "x": x, "y": y, "t": t, "truth": truth, "lev_err": lev_err, "diurnal": diurnal,
            "obs": truth + lev_err + diurnal}


def _detrend_along_lines(e, x):
    """Residual after removing a constant and a gradient along the traverse direction (x): the part of the error the
    trend model can recover (the rest is the documented gauge)."""
    ok = np.isfinite(e)
    a = np.column_stack([np.ones(ok.sum()), x[ok]])
    coef = np.linalg.lstsq(a, e[ok], rcond=None)[0]
    out = np.full_like(e, np.nan)
    out[ok] = e[ok] - a @ coef
    return out, coef


def _level(sv, values, trend=True, **kw):
    lines = lv.build_lines(sv["line"], sv["t"], sv["x"], sv["y"], values, np.isfinite(values))
    ties = lv.classify_ties(lines, 90.0)
    cr, _ = lv.find_crossings(lines, ties, 50.0)
    res = lv.adjust(lines, ties, cr, trend=trend, **kw)
    out = np.full(len(values), np.nan)
    for ln in lines.values():
        out[ln.idx] = ln.v + res.correction(ln)
    return out, res, cr, lines, ties


# --- times and diurnal -----------------------------------------------------------------------------------------------

def test_parse_times():
    assert lv.parse_times([1.5, 2, "3"])[1] == "numeric"
    s, k = lv.parse_times(["10:00:00", "10:00:30", "10:01"])
    assert k == "time_of_day" and list(s) == [36000, 36030, 36060]
    s, k = lv.parse_times(["2024-05-01T10:00:00Z", "2024-05-01T10:00:02Z"])
    assert k == "datetime" and s[1] - s[0] == 2
    with pytest.raises(lv.LevellingError):
        lv.parse_times(["a", "b", "c"])
    for vals in ([1.0, 2.0], ["10:00:00", "10:00:01"], ["2024-05-01T10:00:00Z", "2024-05-01T10:00:01Z"]):
        arr, _ = lv.parse_times(vals)
        arr[0] = 0.0  # writable whatever the pandas version


def test_diurnal_is_removed_exactly_and_nothing_is_extrapolated():
    t = np.arange(0, 1000.0, 0.5)
    truth = 23500 + np.sin(t / 50)
    base_t = np.arange(10, 990, 1.0)  # starts after and ends before the survey
    base = 23400 + 7 * np.sin(2 * np.pi * base_t / 600)
    obs = truth + 7 * np.sin(2 * np.pi * t / 600)
    r = lv.diurnal_correct(t, obs, base_t, base, datum="value" if False else 23400.0)
    inside = (t >= 10) & (t <= 989)
    assert np.nanmax(np.abs(r.corrected[inside] - truth[inside])) < 0.01  # linear interpolation of a 600 s sine at 1 s
    assert np.isnan(r.corrected[~inside]).all() and r.n_outside == int((~inside).sum())
    gap_base = np.r_[base_t[:300], base_t[500:]]
    g = lv.diurnal_correct(t, obs, gap_base, np.r_[base[:300], base[500:]], max_gap=5.0)
    assert g.n_in_gaps > 0 and np.isnan(g.corrected[(t > 310) & (t < 509)]).all()
    m = lv.diurnal_correct(t, obs, base_t, base, datum="mean")
    assert m.datum == pytest.approx(np.mean(base[(base_t >= 10) & (base_t <= 989)]))
    with pytest.raises(lv.LevellingError, match="same time reference"):
        lv.diurnal_correct(t + 1e6, obs, base_t, base)


# --- crossings and adjustment ----------------------------------------------------------------------------------------

def test_crossing_position_and_values():
    line = np.array(["A"] * 3 + ["B"] * 3, dtype=object)
    x = np.array([0.0, 10, 20, 7, 7, 7])
    y = np.array([0.0, 0, 0, -10, 0, 10])
    v = np.array([0.0, 10, 20, 5, 6, 7])  # A: v = x ; B: v = 6 + y/10
    lines = lv.build_lines(line, np.arange(6.0), x, y, v, np.ones(6, bool))
    cr, _ = lv.find_crossings(lines, {"B"}, 20.0)
    assert len(cr) == 1
    c = cr[0]
    assert (c.x, c.y, c.v_traverse, c.v_tie, c.misfit) == pytest.approx((7.0, 0.0, 7.0, 6.0, 1.0))


def test_line_offsets_recovered_exactly():
    sv = synthetic_survey(drift=False)
    lev, res, cr, *_ = _level(sv, sv["obs"] - sv["diurnal"], trend=False)
    e = lev - sv["truth"]
    assert np.std(e) < 1e-3  # up to the common level, which levelling cannot fix
    assert lv.crossing_stats(cr, res, {})["after"]["rms"] < 1e-3


def test_offsets_and_drifts_recovered_jointly():
    """Constants and traverse-line slopes are estimated together; ties carry offsets too."""
    for seed in (3, 9):
        sv = synthetic_survey(seed=seed)
        lev, res, _cr, _lines, ties = _level(sv, sv["obs"] - sv["diurnal"])
        e, coef = _detrend_along_lines(lev - sv["truth"], sv["x"])
        assert np.nanstd(e) < 0.005 and res.dc_only == [] and res.unconnected == []  # amplitude ~74 nT
        # the gradient left is the tie lines' own: their true offsets' gradient along x (unobservable at crossings)
        tie_x = np.array([np.mean(sv["x"][sv["line"] == t]) for t in sorted(ties)])
        tie_off = np.array([np.mean(sv["lev_err"][sv["line"] == t]) for t in sorted(ties)])
        assert coef[1] == pytest.approx(np.polyfit(tie_x, tie_off, 1)[0], abs=2e-6)
        before = np.std(sv["obs"] - sv["diurnal"] - sv["truth"])
        assert before > 5
        dc_only, *_ = _level(sv, sv["obs"] - sv["diurnal"], trend=False)
        assert np.std(dc_only - sv["truth"]) > 1  # a constant per line cannot remove drift


def test_robust_adjustment_resists_a_bad_crossing():
    sv = synthetic_survey(drift=False)
    vals = sv["obs"] - sv["diurnal"]
    lines = lv.build_lines(sv["line"], sv["t"], sv["x"], sv["y"], vals, np.ones(len(vals), bool))
    ties = lv.classify_ties(lines, 90.0)
    cr, _ = lv.find_crossings(lines, ties, 50.0)
    cr[10].v_traverse += 500.0  # e.g. a spike exactly at a crossing
    robust = lv.adjust(lines, ties, cr, robust=True)
    plain = lv.adjust(lines, ties, cr, robust=False)
    def err(res):  # DC model: exact up to a constant
        out = np.concatenate([ln.v + res.correction(ln) - sv["truth"][ln.idx] for ln in lines.values()])
        return np.std(out)
    assert err(robust) < 0.01 < err(plain)


def test_tie_detection_and_reports():
    sv = synthetic_survey()
    lines = lv.build_lines(sv["line"], sv["t"], sv["x"], sv["y"], sv["obs"], np.ones(len(sv["x"]), bool))
    assert lv.classify_ties(lines, 90.0) == {f"{900 + j}" for j in range(6)}
    assert lv.classify_ties(lines, None) == {f"{900 + j}" for j in range(6)}  # from the longest line's direction
    # a short traverse line crossing a single tie gets a constant only, and is reported
    keep = ~((sv["line"] == "112") & (sv["x"] > 1200))
    sub = {k: v[keep] if isinstance(v, np.ndarray) else v for k, v in sv.items()}
    _, res, *_ = _level(sub, sub["obs"] - sub["diurnal"])
    assert res.dc_only == ["112"]


# --- through the API -------------------------------------------------------------------------------------------------

def _import(client, project, path, body):
    up = upload(client, path)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                    json={"path": up["items"][0]["path"]} | body)
    assert r.status_code == 201, r.text
    return r.json()


def _job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 180)
    assert j["status"] == "succeeded", j
    return j


def _values(client, ds_id, field):
    out, off = {}, 0
    while True:
        page = client.get(f"/api/datasets/{ds_id}/features", params={"offset": off, "limit": 5000}).json()
        for f in page["features"]:
            out[f["properties"]["FID"]] = f["properties"].get(field)
        off += 5000
        if off >= page["total"]:
            return out


def test_diurnal_then_tie_line_levelling_through_the_api(client, project, tmp_path):
    sv = synthetic_survey()
    n = len(sv["x"])
    df = pd.DataFrame({"LINE": sv["line"], "FID": np.round(sv["t"], 1), "X": 600000 + sv["x"], "Y": 7790000 + sv["y"],
                       "TMI": 23500 + sv["obs"]})
    df.loc[1234, "TMI"] = -99999.0  # a dummy, flagged by QC
    p = tmp_path / "synthetic_levelling_survey.csv"
    df.to_csv(p, index=False)
    tb = np.arange(-60, sv["t"].max() + 60, 1.0)
    base = pd.DataFrame({"TIME": tb, "BASEMAG": 23400 + 15 * np.sin(2 * np.pi * tb / 5400) + 5 * np.sin(2 * np.pi * tb / 900)})
    bp = tmp_path / "synthetic_base_station.csv"
    base.to_csv(bp, index=False)

    survey = _import(client, project, p, {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    base_ds = _import(client, project, bp, {"attribute_table": True})
    assert base_ds["geometry_type"] == "None" and base_ds["feature_count"] == len(tb) and base_ds["crs"]["origin"] == "attribute_table"
    reg = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
           "order_field": "FID", "data_status": "raw",
           "survey": {"platform": "airborne", "line_spacing_m": 200, "line_direction_deg": 90}}
    assert client.put(f"/api/datasets/{survey['id']}/geophysics", json=reg).status_code == 200
    qc = client.post(f"/api/datasets/{survey['id']}/geophysics/qc", json={}).json()
    assert qc["counts"]["missing"] == 1 and qc["counts"]["flagged"] <= 3  # the dummy (and nothing systematic)

    j = _job(client, project, "magnetics.diurnal", {"survey": survey["id"], "base": base_ds["id"]},
             {"base_time_field": "TIME", "base_value_field": "BASEMAG", "max_base_gap": 5})
    dc_ds = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    g = dc_ds["metadata"]["geophysics"]
    assert g["channel"] == "TMI_DC" and g["data_status"] == "corrected"
    assert g["corrections"][0]["operation"] == "magnetics.diurnal" and g["corrections"][0]["time_kind"] == "numeric"
    assert "TMI_DC" in g["qc_by_channel"] and len(g["qc_by_channel"]["TMI_DC"]["flagged_ids"]) == qc["counts"]["flagged"]
    vals = _values(client, dc_ds["id"], "TMI_DC")
    fid = np.round(sv["t"], 1)
    got = np.array([vals.get(f) for f in fid], dtype=float)
    expect = 23500 + sv["truth"] + sv["lev_err"]
    r = got - expect
    assert np.isnan(got[1234])  # the dummy stays blank
    assert np.nanstd(r) < 0.01  # diurnal removed up to the datum

    j = _job(client, project, "geophysics.tie_line_levelling", {"survey": dc_ds["id"]}, {"method": "dc_trend"})
    lev_ds, xing = (client.get(f"/api/datasets/{i}").json() for i in j["output_dataset_ids"])
    rec = lev_ds["metadata"]["geophysics"]["corrections"][-1]
    assert rec["tie_lines"] == [f"{900 + k}" for k in range(6)] and rec["constant_only_lines"] == []
    assert rec["crossings"]["after"]["rms"] < 0.01 < rec["crossings"]["before"]["rms"]
    assert [c["operation"] for c in lev_ds["metadata"]["geophysics"]["corrections"]] == ["magnetics.diurnal",
                                                                                           "geophysics.tie_line_levelling"]
    assert xing["feature_count"] == rec["crossings"]["n"] and xing["geometry_type"] == "Point"
    vals = _values(client, lev_ds["id"], "TMI_DC_LEV")
    got = np.array([vals.get(f) for f in fid], dtype=float)
    e, _ = _detrend_along_lines(got - (23500 + sv["truth"]), sv["x"])
    assert np.isnan(got[1234]) and np.nanstd(e) < 0.01  # the true field, up to a constant and the ties' gradient
    lin = client.get(f"/api/datasets/{lev_ds['id']}/lineage").json()
    assert {"magnetics.diurnal", "geophysics.tie_line_levelling"} <= {r["operation"] for r in lin["runs"]}

    # the levelled layer grids with the inherited QC flags excluded
    j = _job(client, project, "geophysics.grid", {"survey": lev_ds["id"]}, {"cell_size": 50, "method": "minimum_curvature",
                                                                             "blank_distance": 300})
    grid = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert grid["metadata"]["geophysics"]["gridding"]["exclude_flagged"] is True
    band = client.get(f"/api/datasets/{grid['id']}/stats").json()
    band = band["bands"][0] if "bands" in band else band[0]
    lo, hi = 23500 + sv["truth"].min(), 23500 + sv["truth"].max()
    assert lo - 25 < band["min"] and band["max"] < hi + 25  # no trace of the -99999 dummy; level within the offsets
    assert n > 20000


def test_datetime_order_field(client, project, tmp_path):
    """A survey registered with ISO date-times as its order field is ordered by time, not by storage order."""
    t = pd.Timestamp("2024-07-15T12:00:00Z") + pd.to_timedelta([3, 1, 2, 0], unit="s")
    df = pd.DataFrame({"LINE": [1, 1, 1, 1], "TIME": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "X": [30.0, 10, 20, 0],
                       "Y": [0.0, 0, 0, 0], "TMI": [23503.0, 23501, 23502, 23500]})
    p = tmp_path / "synthetic_unordered.csv"
    df.to_csv(p, index=False)
    ds = _import(client, project, p, {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    reg = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
           "order_field": "TIME"}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg).status_code == 200
    import uuid

    from terraforge.db import session_factory
    from terraforge.models import Dataset
    from terraforge.services.geophysics import survey_arrays

    with session_factory()() as db:
        a = survey_arrays(db, db.get(Dataset, uuid.UUID(ds["id"])))
    assert list(np.argsort(a["order"])) == [3, 1, 2, 0]
