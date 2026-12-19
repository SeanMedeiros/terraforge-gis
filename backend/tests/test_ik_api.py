"""Indicator variograms and block models by indicator kriging through the API, on the SYNTHETIC drillholes of
test_bhedit (composited to 4 m)."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology import indicator as I
from terraforge.geology import kriging as K
from terraforge.geology import variography as V
from terraforge.processing.blockmodel import block_centres

from .test_bhedit import bh  # noqa: F401  (fixture)
from .test_blockmodel import _job


def _model(sill, a):
    return {"nugget": 0.2 * sill, "structures": [{"type": "spherical", "sill": 0.8 * sill, "ranges": [a, a, 0.2 * a]}],
            "azimuth": 0, "dip": 0, "rake": 0}


@pytest.fixture
def setup(client, project, bh):  # noqa: F811
    job = _job(client, project, "borehole.composite", {"boreholes": bh["id"]},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    src = {"table": "comp_4m", "field": "Au_ppm"}
    exp = client.post(f"/api/datasets/{bh['id']}/boreholes/variogram/experimental", json={
        **src, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90}], "lag": 25, "n_lags": 8}).json()
    assert exp["data"]["n"] > 50
    d = client.get(f"/api/datasets/{bh['id']}/boreholes/stats", params=src).json()["groups"]["All"]["describe"]
    t = [float(f"{d[k]:.4g}") for k in ("p25", "p50", "p75")]  # near the quartiles of the composites
    vids = []
    for k, tk in enumerate(t):
        p = 0.25 + 0.25 * k
        v = client.post(f"/api/projects/{project['id']}/variograms", json={
            "name": f"Au ind {k + 1}", "dataset_id": bh["id"], "source": {**src, "indicator_threshold": tk},
            "model": _model(p * (1 - p), 250 - 50 * k), "experimental": {}, "fit": None}).json()
        vids.append(v["id"])
    grade = client.post(f"/api/projects/{project['id']}/variograms", json={
        "name": "Au grade", "dataset_id": bh["id"], "source": src, "model": _model(0.001, 300), "experimental": {},
        "fit": None}).json()
    return {"bh": bh, "project": project, "t": t, "vids": vids, "grade": grade, "src": src}


def test_indicator_experimental_variogram(client, setup):
    bh, src, t = setup["bh"], setup["src"], setup["t"]
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/variogram/experimental", json={
        **src, "indicator_threshold": t[1], "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90}], "lag": 25, "n_lags": 8})
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    p = d["indicator"]["proportion_below"]
    assert 0.3 < p < 0.7 and d["mean"] == pytest.approx(p) and d["variance"] == pytest.approx(p * (1 - p))
    g = [lg["gamma"] for lg in r.json()["directions"][0]["lags"] if lg["gamma"] is not None]
    assert len(g) >= 3 and all(0 <= x <= 0.5 for x in g)  # each pair contributes (i − j)²/2 ∈ {0, ½}
    bad = client.post(f"/api/datasets/{bh['id']}/boreholes/variogram/experimental", json={
        **src, "indicator_threshold": 1e9, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90}]})
    assert bad.status_code == 422 and "constant" in bad.text


def test_mik_block_model(client, setup):
    bh, project, t = setup["bh"], setup["project"], setup["t"]
    params = {"name": "Au MIK", "variogram_ids": list(reversed(setup["vids"])), "block_size": [50, 50, 20], "padding": 20,
              "discretisation": [2, 2, 1], "search": {"min_samples": 3, "max_samples": 16, "max_per_hole": 4}}
    job = _job(client, project, "blockmodel.ik", {"boreholes": bh["id"]}, params)
    assert job["status"] == "succeeded", job
    bm = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    meta = bm["metadata"]["block_model"]
    ind = meta["indicator"]
    assert ind["variant"] == "multiple" and ind["thresholds"] == sorted(t)  # thresholds from the variograms, sorted
    assert [v["threshold"] for v in meta["variograms"]] == sorted(t)
    names = [f["name"] for f in meta["fields"]]
    assert names[:5] == ["estimate", "local_variance", "p_above_1", "p_above_2", "p_above_3"]
    get = lambda f: np.frombuffer(client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": f}).content, dtype="<f4").astype(float)
    est, P = get("estimate"), np.column_stack([get(f"p_above_{k}") for k in (1, 2, 3)])
    ok = np.isfinite(est)
    assert ok.sum() == meta["stats"]["blocks_estimated"] > 0
    assert np.all(np.diff(P[ok], axis=1) <= 1e-6) and np.all((P[ok] >= -1e-6) & (P[ok] <= 1 + 1e-6))
    cm = np.array(ind["class_means"])
    assert np.all((est[ok] >= cm.min() - 1e-6) & (est[ok] <= cm.max() + 1e-6))
    # same as a direct computation from the stored samples
    s = client.get(f"/api/datasets/{bm['id']}/blockmodel/samples").json()
    xyz = np.column_stack([s["x"], s["y"], s["z"]])
    holes = {h: i for i, h in enumerate(sorted(set(s["hole"])))}
    hid = np.array([holes[h] for h in s["hole"]])
    sr = meta["search"]
    search = K.Search(tuple(sr["ranges"]), min_samples=3, max_samples=16, max_per_hole=4)
    centres = block_centres(meta["origin"], meta["block_size"], meta["shape"])
    models = [V.Model.from_dict(v["model"]) for v in meta["variograms"]]
    r = I.ik(xyz, np.array(s["value"]), hid, centres, ind["thresholds"], models, search, "ok",
             block_size=tuple(meta["block_size"]), nd=(2, 2, 1))
    e, _ = I.etype(np.nan_to_num(r.cdf), cm, np.array(ind["class_variances"]))
    assert np.array_equal(np.isfinite(r.cdf).all(axis=1), ok)
    assert e[ok] == pytest.approx(est[ok], rel=1e-5)
    # the cut-off curve is that of the proportions; CSV holds the indicator fields
    c = client.get(f"/api/datasets/{bm['id']}/blockmodel/cutoff").json()
    assert c["indicator"] and [x["cutoff"] for x in c["rows"]] == sorted(t)
    fr = [x["fraction"] for x in c["rows"]]
    assert fr == sorted(fr, reverse=True) and fr[0] == pytest.approx(P[ok, 0].mean(), rel=1e-5)
    csv = client.get(f"/api/datasets/{bm['id']}/blockmodel/download/blocks.csv").text.splitlines()
    assert "p_above_3" in csv[1] and "cdf_correction" in csv[1]
    assert client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": "nope"}).status_code == 422


def test_median_ik_with_grade_variogram_and_guards(client, setup):
    bh, project, t = setup["bh"], setup["project"], setup["t"]
    base = {"block_size": [50, 50, 20], "padding": 0, "discretisation": [1, 1, 1], "method": "sk", "decluster": True,
            "decluster_cell": 150, "search": {"min_samples": 3, "max_samples": 12}}
    job = _job(client, project, "blockmodel.ik", {"boreholes": bh["id"]},
               {**base, "name": "Au median IK", "variogram_ids": [setup["grade"]["id"]], "thresholds": t})
    assert job["status"] == "succeeded", job
    meta = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()["metadata"]["block_model"]
    assert meta["indicator"]["variant"] == "median" and meta["method"] == "ik_sk"
    assert meta["stats"]["declustering"]["cell_size"] == 150
    assert any("not of indicators" in w for w in meta["warnings"])
    # thresholds at the quartiles leave a quarter of the data, with a long tail, in the top class: flagged
    assert any("upper tail" in w for w in meta["warnings"])
    # thresholds are needed with a single variogram; counts must match
    v = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "blockmodel.ik", "inputs": {"boreholes": bh["id"]},
        "parameters": {**base, "name": "x", "variogram_ids": setup["vids"][:2], "thresholds": t}}).json()
    assert not v["valid"] and "one variogram per threshold" in " ".join(v["errors"])
    j = _job(client, project, "blockmodel.ik", {"boreholes": bh["id"]}, {**base, "name": "x", "variogram_ids": [setup["vids"][0]]})
    assert j["status"] == "failed" and "thresholds" in j["error"]
    # an indicator variogram is refused by ordinary kriging and by the change of support
    j = _job(client, project, "blockmodel.krige", {"boreholes": bh["id"]},
             {"name": "x", "variogram_id": setup["vids"][0], "block_size": [50, 50, 20], "cross_validation": False})
    assert j["status"] == "failed" and "indicator" in j["error"]
    r = client.post(f"/api/variograms/{setup['vids'][0]}/change-of-support", json={"block_size": [10, 10, 5]})
    assert r.status_code == 422 and "indicator" in r.text
