"""Declustering in grade statistics, change of support and octant search through the API, on the SYNTHETIC drillholes
of test_bhedit (composited to 4 m)."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology import kriging as K
from terraforge.geology import variography as V
from terraforge.processing.blockmodel import block_centres

from .test_bhedit import bh  # noqa: F401  (fixture)
from .test_blockmodel import _job

MODEL = {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}],
         "azimuth": 0, "dip": 0, "rake": 0}


@pytest.fixture
def setup(client, project, bh):  # noqa: F811
    job = _job(client, project, "borehole.composite", {"boreholes": bh["id"]},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    v = client.post(f"/api/projects/{project['id']}/variograms", json={
        "name": "Au", "dataset_id": bh["id"], "source": {"table": "comp_4m", "field": "Au_ppm"}, "model": MODEL,
        "experimental": {}, "fit": None}).json()
    return {"bh": bh, "variogram": v, "project": project}


def test_grade_stats_declustering(client, setup):
    ds = setup["bh"]["id"]
    base = client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "comp_4m", "field": "Au_ppm"}).json()
    assert base["groups"]["All"]["declustering"] is None
    r = client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "comp_4m", "field": "Au_ppm", "decluster": True,
                                                                 "decluster_cell": 100})
    assert r.status_code == 200, r.text
    g = r.json()["groups"]["All"]
    d = g["declustering"]
    assert d["cell_size"] == 100 and d["chosen"] == "given" and d["curve"] == []
    assert d["naive_mean"] == pytest.approx(base["groups"]["All"]["describe"]["mean"], rel=1e-12)
    assert g["describe"]["mean"] == pytest.approx(d["mean"], rel=1e-12)  # moments use the declustered weights
    s = client.get(f"/api/datasets/{ds}/boreholes/stats", params={"table": "comp_4m", "field": "Au_ppm", "decluster": True}).json()
    ds_ = s["groups"]["All"]["declustering"]
    assert ds_["chosen"] == "searched" and len(ds_["curve"]) == 24
    assert ds_["mean"] == pytest.approx(min(c["mean"] for c in ds_["curve"]), rel=1e-12)


def test_change_of_support(client, setup):
    v = setup["variogram"]
    body = {"block_size": [25, 25, 10], "discretisation": [4, 4, 2], "decluster": {"enabled": False}}
    m = client.post(f"/api/variograms/{v['id']}/change-of-support", json=body).json()["point_mean"]
    body["cutoffs"] = [0.0] + [round(f * m, 6) for f in (0.5, 1, 1.5, 2.2, 3)]
    r = client.post(f"/api/variograms/{v['id']}/change-of-support", json=body)
    assert r.status_code == 200, r.text
    c = r.json()
    model = V.Model.from_dict(MODEL)
    gbar = model.sill - K.block_variance(model, K.discretisation((25, 25, 10), (4, 4, 2)))
    assert c["gamma_bar_vv"] == pytest.approx(gbar, rel=1e-12)
    assert c["block_variance"] == pytest.approx(c["data_variance"] - gbar, rel=1e-9)
    assert 0 < c["r"] <= 1 and len(c["point"]) == len(c["block_dgm"]) == len(c["block_affine"])
    # at cut-off 0 everything is selected and metal = mean, on every support (grades are positive)
    for curve in ("point", "block_dgm", "block_affine"):
        row = c[curve][0]
        assert row["cutoff"] == 0.0
        assert row["tonnage"] == pytest.approx(1.0, abs=2e-3)
        assert row["metal"] == pytest.approx(c["point_mean"], rel=5e-3)
    # blocks are less variable: above a cut-off well above the mean their grade is lower than that of samples
    k = next(i for i, x in enumerate(c["point"]) if x["cutoff"] > 2 * c["point_mean"] and x["grade"])
    assert c["block_dgm"][k]["grade"] < c["point"][k]["grade"]
    tons = [x["tonnage"] for x in c["block_dgm"]]
    default = client.post(f"/api/variograms/{v['id']}/change-of-support", json={**body, "cutoffs": None}).json()
    assert 5 <= len(default["point"]) <= 15
    assert tons == sorted(tons, reverse=True)
    # declustered: weights change the mean; the sill option uses the model's sill in Krige's relation
    d = client.post(f"/api/variograms/{v['id']}/change-of-support", json={**body, "decluster": {"cell_size": 150}}).json()
    assert d["declustering"]["cell_size"] == 150 and d["point_mean"] == pytest.approx(d["declustering"]["mean"], rel=1e-9)
    s = client.post(f"/api/variograms/{v['id']}/change-of-support", json={**body, "variance": "sill", "decluster": {"enabled": False}}).json()
    assert s["variance_used"] == pytest.approx(model.sill) and s["block_variance"] == pytest.approx(model.sill - gbar, rel=1e-9)
    # blocks far larger than the ranges keep only C̄(V,V) (the nugget enters as C0/n_d): almost no variance, r → 0
    huge = client.post(f"/api/variograms/{v['id']}/change-of-support", json={**body, "block_size": [5000, 5000, 1000],
                                                                            "variance": "sill", "decluster": {"enabled": False}}).json()
    assert huge["variance_reduction"] < 0.05 and huge["r"] < 0.25


def test_block_model_octants_and_declustered_mean(client, setup):
    v, ds, project = setup["variogram"], setup["bh"]["id"], setup["project"]
    params = {"name": "Au oct", "variogram_id": v["id"], "block_size": [50, 50, 20], "padding": 100, "method": "sk",
              "decluster": True, "decluster_cell": 150, "cross_validation": False, "discretisation": [2, 2, 1],
              "search": {"min_samples": 3, "max_samples": 16, "max_per_hole": 4, "max_per_octant": 3, "min_octants": 3}}
    job = _job(client, project, "blockmodel.krige", {"boreholes": ds}, params)
    assert job["status"] == "succeeded", job
    bm = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    meta = bm["metadata"]["block_model"]
    st = meta["stats"]
    assert st["declustering"]["cell_size"] == 150 and st["sk_mean"] == pytest.approx(st["declustering"]["mean"])
    assert st["blocks_too_few_octants"] > 0  # the 100 m padding puts blocks outside the drilling
    assert meta["search"]["max_per_octant"] == 3 and meta["search"]["min_octants"] == 3
    est = np.frombuffer(client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": "estimate"}).content, dtype="<f4")
    s = client.get(f"/api/datasets/{bm['id']}/blockmodel/samples").json()
    xyz = np.column_stack([s["x"], s["y"], s["z"]])
    holes = {h: i for i, h in enumerate(sorted(set(s["hole"])))}
    hid = np.array([holes[h] for h in s["hole"]])
    centres = block_centres(meta["origin"], meta["block_size"], meta["shape"])
    sr = meta["search"]
    direct = K.krige(xyz, np.array(s["value"]), hid, centres, V.Model.from_dict(meta["variogram"]["model"]),
                     K.Search(tuple(sr["ranges"]), azimuth=sr["azimuth"], dip=sr["dip"], rake=sr["rake"], min_samples=sr["min_samples"],
                              max_samples=sr["max_samples"], max_per_hole=sr["max_per_hole"], max_per_octant=3, min_octants=3),
                     "sk", st["sk_mean"], tuple(meta["block_size"]), tuple(meta["discretisation"]))
    same = np.isfinite(direct.estimate)
    assert np.array_equal(same, np.isfinite(est))
    assert direct.estimate[same] == pytest.approx(est[same].astype(float), rel=1e-5)
    assert direct.too_few_octants == st["blocks_too_few_octants"]
