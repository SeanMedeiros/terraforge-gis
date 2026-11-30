"""Block model by kriging: the job on the synthetic drillholes reproduces a direct kriging of the stored samples;
field arrays, swath plots, cut-off curves, downloads, domain lookup and validation."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geology import kriging as K
from terraforge.geology import variography as V
from terraforge.processing.blockmodel import block_centres, unit_at

from .conftest import wait_job
from .test_bhedit import bh  # noqa: F401  (fixture)


def test_block_centres_order_and_unit_lookup():
    c = block_centres([0, 0, 0], [10, 20, 5], [3, 2, 2])
    assert c[:4].tolist() == [[5, 10, 2.5], [15, 10, 2.5], [25, 10, 2.5], [5, 30, 2.5]]  # x fastest, then y, then z
    lith = np.zeros((4, 3, 2), dtype=np.int16)
    lith[2:, :, :] = 7
    npz = {"lith": lith, "x": np.array([5.0, 15, 25, 35]), "y": np.array([5.0, 15, 25]), "z": np.array([2.5, 7.5])}
    u = unit_at(npz, np.array([[4.0, 5, 2], [26.0, 10, 6], [100.0, 5, 2]]))
    assert u.tolist() == [0, 7, -1]  # nearest cell; outside the model extent → -1


def _job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code == 202, r.text
    return wait_job(client, r.json()["id"])


def test_kriging_job(client, project, bh):  # noqa: F811
    ds = bh["id"]
    job = _job(client, project, "borehole.composite", {"boreholes": ds},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    model = {"nugget": 0.0002, "structures": [{"type": "spherical", "sill": 0.0008, "ranges": [300, 300, 60]}], "azimuth": 0, "dip": 0, "rake": 0}
    spec = {"table": "comp_4m", "field": "Au_ppm"}
    v = client.post(f"/api/projects/{project['id']}/variograms", json={"name": "Au all", "dataset_id": ds, "source": spec, "model": model,
                                                                      "experimental": {}, "fit": None}).json()
    params = {"name": "Au block model", "variogram_id": v["id"], "block_size": [50, 50, 20], "padding": 0,
              "search": {"min_samples": 3, "max_samples": 16, "max_per_hole": 4}, "discretisation": [2, 2, 2]}
    # validation: unit restriction without a geological model; bad discretisation
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "blockmodel.krige", "inputs": {"boreholes": ds},
                                                                           "parameters": {**params, "units": [1]}}).json()
    assert not bad["valid"] and "geological model" in bad["errors"][0]
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "blockmodel.krige", "inputs": {"boreholes": ds},
                                                                           "parameters": {**params, "discretisation": [20, 1, 1]}}).json()
    assert not bad["valid"]
    job = _job(client, project, "blockmodel.krige", {"boreholes": ds}, params)
    assert job["status"] == "succeeded", job
    bm = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    assert bm["kind"] == "block_model"
    meta = bm["metadata"]["block_model"]
    st = meta["stats"]
    assert st["blocks_estimated"] > 50 and st["blocks_estimated"] + st["blocks_not_estimated"] == st["blocks_in_domain"]
    assert meta["variogram"]["id"] == v["id"] and meta["search"]["ranges"] == [300, 300, 60] and meta["unit"] == "ppm"
    cv = meta["cross_validation"]
    assert cv["n"] > 50 and cv["rmse"] > 0 and cv["mean_squared_standardised_error"] > 0
    nblk = int(np.prod(meta["shape"]))

    raw = client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": "estimate"}).content
    est = np.frombuffer(raw, dtype="<f4")
    assert est.size == nblk and int(np.isfinite(est).sum()) == st["blocks_estimated"]
    kv = np.frombuffer(client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": "kriging_variance"}).content, dtype="<f4")
    assert np.all(kv[np.isfinite(est)] >= 0)

    # the stored estimates equal a direct kriging of the stored samples with the recorded model/search/discretisation
    s = client.get(f"/api/datasets/{bm['id']}/blockmodel/samples").json()
    xyz = np.column_stack([s["x"], s["y"], s["z"]])
    holes = {h: i for i, h in enumerate(sorted(set(s["hole"])))}
    hid = np.array([holes[h] for h in s["hole"]])
    centres = block_centres(meta["origin"], meta["block_size"], meta["shape"])
    pick = np.flatnonzero(np.isfinite(est))[::max(1, st["blocks_estimated"] // 15)]
    sr = meta["search"]
    direct = K.krige(xyz, np.array(s["value"]), hid, centres[pick], V.Model.from_dict(meta["variogram"]["model"]),
                     K.Search(tuple(sr["ranges"]), azimuth=sr["azimuth"], dip=sr["dip"], rake=sr["rake"], min_samples=sr["min_samples"],
                              max_samples=sr["max_samples"], max_per_hole=sr["max_per_hole"]),
                     "ok", None, tuple(meta["block_size"]), tuple(meta["discretisation"]))
    assert direct.estimate == pytest.approx(est[pick].astype(float), rel=1e-5)
    assert direct.variance == pytest.approx(kv[pick].astype(float), rel=1e-4, abs=1e-12)

    sw = client.get(f"/api/datasets/{bm['id']}/blockmodel/swath", params={"axis": "x", "bands": 8}).json()
    assert sum(b["blocks"] for b in sw["bands"]) == st["blocks_estimated"] and sum(b["samples"] for b in sw["bands"]) == len(s["value"])
    cut = client.get(f"/api/datasets/{bm['id']}/blockmodel/cutoff", params={"n": 10}).json()
    vols = [r["volume"] for r in cut["rows"]]
    assert vols == sorted(vols, reverse=True) and cut["rows"][0]["blocks"] == st["blocks_estimated"]
    assert cut["block_volume"] == pytest.approx(50 * 50 * 20)
    csv = client.get(f"/api/datasets/{bm['id']}/blockmodel/download/blocks.csv").text.strip().splitlines()
    assert csv[1].startswith("i,j,k,x,y,z,estimate") and len(csv) == 2 + st["blocks_estimated"]
    vti = client.get(f"/api/datasets/{bm['id']}/blockmodel/download/blocks.vti").text
    assert 'Name="estimate"' in vti and 'Name="kriging_variance"' in vti
    assert client.get(f"/api/datasets/{bm['id']}/blockmodel/field.bin", params={"field": "nope"}).status_code == 422
    assert client.get(f"/api/datasets/{ds}/blockmodel/swath").status_code == 400  # not a block model
    lin = client.get(f"/api/datasets/{bm['id']}/lineage").json()
    assert "blockmodel.krige" in {r["operation"] for r in lin["runs"]}
