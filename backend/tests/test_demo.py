"""The in-app demo project: POST /api/demo builds it (in a background thread that calls the API in-process with the
caller's session), GET /api/demo reports progress. Every dataset is SYNTHETIC (sample-data/)."""

from __future__ import annotations

import time

import pytest

import terraforge.api.demo as demo_api
from terraforge.demo import DEMO_NAME, STEPS, find_sample_data


def _wait(client, timeout=1200):  # the demo build takes 10–15 min on one core
    t0 = time.time()
    seen = set()
    while time.time() - t0 < timeout:
        st = client.get("/api/demo").json()
        if st["state"] == "running":
            seen.add(st["step"])
        else:
            return st, seen
        time.sleep(1)
    raise AssertionError("demo build timed out")


def test_demo_unavailable_without_sample_data(client, monkeypatch):
    monkeypatch.setattr(demo_api, "find_sample_data", lambda: None)
    assert client.get("/api/demo").json()["available"] is False
    r = client.post("/api/demo", json={})
    assert r.status_code == 404 and "sample data" in r.json()["detail"]


@pytest.mark.skipif(find_sample_data() is None, reason="sample-data not present")
def test_demo_build_through_the_api(client):
    st = client.get("/api/demo").json()
    assert st["available"] and st["steps"] == STEPS
    r = client.post("/api/demo", json={"replace": True})
    assert r.status_code == 202 and r.json()["state"] == "running"
    assert client.post("/api/demo", json={}).status_code == 409  # one build at a time per account
    st, seen = _wait(client)
    assert st["state"] == "succeeded", st
    assert st["step"] == len(STEPS) and len(seen) > 3  # progress was reported along the way
    pid = st["project_id"]

    p = client.get(f"/api/projects/{pid}").json()
    assert p["name"] == DEMO_NAME and "SYNTHETIC" in p["description"]
    ds = client.get(f"/api/projects/{pid}/datasets").json()
    names = {d["name"] for d in ds}
    assert all("synthetic" in n.lower() for n in names)  # nothing can be mistaken for real data
    for n in ("TMI kriged 50 m (synthetic)", "TMI kriged 50 m (synthetic) — kriging std",
              "Levelling block — tie-line levelled (synthetic)", "Levelled TMI, minimum curvature 50 m (synthetic)",
              "Complete Bouguer anomaly 100 m (synthetic)", "ERT/IP line — inverted model (synthetic)",
              "3-D model — metamorphic pile (synthetic)", "Lidar DTM 2 m (synthetic)"):
        assert n in names, n
    by = {d["name"]: d for d in ds}
    lev = by["Levelling block — tie-line levelled (synthetic)"]["metadata"]["geophysics"]["corrections"][-1]["crossings"]
    assert lev["after"]["rms"] < 0.1 < lev["before"]["rms"]  # levelling did its job on the synthetic offsets
    kr = by["TMI kriged 50 m (synthetic)"]["metadata"]["geophysics"]["gridding"]["kriging"]
    assert kr["model_source"] == "fitted" and kr["singular"] == 0

    # downhole logs from LAS 2.0, LAS 3.0 and DLIS; the depth-less and time-indexed data sets were refused, not imported
    logs = by["Drillholes (synthetic)"]["metadata"]["logs"]
    x = logs["WL-synthetic-LAS3-DLIS"]
    got = {(f["file"], f.get("data_set")) for f in x["files"]}
    assert got == {("synthetic_log_syn_dh_02_las3.las", "Log"), ("synthetic_log_syn_dh_02_las3.las", "Core"),
                   ("synthetic_log_syn_dh_05.dlis", "1:MAIN")}, got
    assert "WL-synthetic" in logs

    # processing history is genuine: the outputs were produced by recorded runs
    lin = client.get(f"/api/datasets/{by['TMI kriged 50 m (synthetic)']['id']}/lineage").json()
    assert "geophysics.grid" in {r["operation"] for r in lin["runs"]}

    # section interpretation (labelled), layout in the project state, fitted variogram with its notes
    secs = {s["name"]: s for s in client.get(f"/api/projects/{pid}/sections").json()}
    sec = secs["A–A′"]
    feats = client.get(f"/api/sections/{sec['id']}").json()["interpretation"]["features"]
    assert {f["role"] for f in feats} == {"fault", "contact"}
    assert all(f["properties"]["certainty"] == "inferred" and f["properties"]["basis"] for f in feats)
    fault = next(f for f in feats if f["role"] == "fault")
    (d0, z0), (d1, z1) = fault["coords"]
    assert z1 < z0 and d1 < d0  # dips towards A (apparent dip about -70° on this section)
    # a second, bent section and the fence diagram of both: they cross once
    assert len(secs["B–B′"]["line"]) == 3
    fence = client.get(f"/api/projects/{pid}/fence", params={"ids": f"{sec['id']},{secs['B–B′']['id']}"}).json()
    assert len(fence["ties"]) == 1 and len(fence["holes"]) >= 3
    assert p["state"]["layouts"][0]["name"] == "Geological map A3 (demo)"
    # seismic horizons: four reflectors tracked over the whole line (seeds on both sides of the fault), R3 exported as points
    line = next(d for d in ds if d["name"] == "Seismic line A–A′ (synthetic)")
    hzs = {h["name"]: h for h in client.get(f"/api/datasets/{line['id']}/seismic/horizons").json()}
    assert sorted(hzs) == ["R1 (synthetic reflector)", "R2 (synthetic reflector)", "R3 (synthetic reflector)", "R5 (synthetic reflector)"]
    assert all(h["n_picks"] == 409 for h in hzs.values()), {k: h["n_picks"] for k, h in hzs.items()}
    pts = next(d for d in ds if d["name"] == "Horizon R3 — two-way time (synthetic)")
    assert pts["data_status"] == "interpreted" and pts["feature_count"] == 409
    # the four horizons in depth with the SYN-S1 checkshot table (true v(z) = 1800 + 0.6·z m/s)
    dep = next(d for d in ds if d["name"] == "Horizons A–A′ — depth, checkshot SYN-S1 (synthetic)")
    assert dep["feature_count"] == 4 * 409 and dep["metadata"]["time_depth"]["model"] == "table"
    assert [h["name"][:2] for h in dep["metadata"]["seismic_horizons"]] == ["R1", "R2", "R3", "R5"]
    vgs = client.get(f"/api/projects/{pid}/variograms").json()
    lmc = [v for v in vgs if v["model"].get("kind") == "lmc"]
    assert len(lmc) == 1 and lmc[0]["source"]["secondary_field"] == "Cu_ppm" and "SYNTHETIC" in lmc[0]["notes"]
    assert abs(lmc[0]["experimental"]["data"]["correlation"]) < 0.3  # generated independently, and stated
    vgs = [v for v in vgs if v["model"].get("kind") != "lmc"]
    assert len(vgs) == 4
    vg = [v for v in vgs if v["source"].get("indicator_threshold") is None]
    assert "block model" in vg[0]["notes"] and "none is built" in vg[0]["notes"]  # says why
    assert 10 < vg[0]["model"]["structures"][0]["ranges"][0] < 60  # the along-hole range (about 25 m)
    ind = sorted((v for v in vgs if v["source"].get("indicator_threshold") is not None), key=lambda v: v["source"]["indicator_threshold"])
    assert [round(v["experimental"]["data"]["indicator"]["proportion_below"], 1) for v in ind] == [0.5, 0.8, 0.9]
    for v in ind:
        p_ = v["experimental"]["data"]["indicator"]["proportion_below"]
        assert "SYNTHETIC" in v["notes"] and v["model"]["sill"] == pytest.approx(p_ * (1 - p_), rel=0.35)
    # the median indicator has no structure at the 4 m spacing (stated); the ninth decile has one
    assert "No spatial structure" in ind[0]["notes"]
    assert "No spatial structure" not in ind[2]["notes"] and ind[2]["model"]["structures"][0]["sill"] > ind[2]["model"]["nugget"] * 0.3

    # rebuilding replaces the previous demo instead of piling up copies
    assert client.post("/api/demo", json={"replace": True}).status_code == 202
    st2, _ = _wait(client)
    assert st2["state"] == "succeeded" and st2["project_id"] != pid
    demos = [x for x in client.get("/api/projects").json() if x["name"].startswith("DEMO")]
    assert [x["id"] for x in demos] == [st2["project_id"]]
