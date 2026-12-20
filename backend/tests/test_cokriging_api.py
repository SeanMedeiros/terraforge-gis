"""Coregionalisation and co-kriging through the API, on the SYNTHETIC drillholes of test_bhedit (Au and Cu composited
to 4 m; the two are generated independently, so their cross-correlation is close to zero)."""

from __future__ import annotations

import numpy as np
import pytest

from .test_bhedit import bh  # noqa: F401  (fixture)
from .test_blockmodel import _job

DIRS = [{"azimuth": 0, "dip": 0, "angle_tol": 90, "label": "omni"}]


@pytest.fixture
def setup(client, project, bh):  # noqa: F811
    job = _job(client, project, "borehole.composite", {"boreholes": bh["id"]},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}, {"name": "Cu_ppm"}], "length": 4})
    assert job["status"] == "succeeded", job
    src = {"table": "comp_4m", "field": "Au_ppm", "secondary_field": "Cu_ppm"}
    exp = client.post(f"/api/datasets/{bh['id']}/boreholes/coregionalisation/experimental",
                      json={**src, "directions": DIRS, "lag": 8, "n_lags": 12})
    assert exp.status_code == 200, exp.text
    return {"bh": bh, "project": project, "src": src, "exp": exp.json()}


def _fit(client, project, exp, ranges=(150, 150, 30)):
    r = client.post(f"/api/projects/{project['id']}/coregionalisation/fit", json={
        "variables": exp["variables"], "experimental": exp["variograms"],
        "structures": [{"type": "spherical", "ranges": list(ranges)}]})
    assert r.status_code == 200, r.text
    return r.json()


def test_experimental_fit_and_save(client, setup):
    exp, project, bh = setup["exp"], setup["project"], setup["bh"]
    d = exp["data"]
    assert exp["variables"] == ["Au_ppm", "Cu_ppm"] and set(exp["variograms"]) == {"0,0", "1,1", "0,1"}
    assert d["isotopic"] == d["primary"]["n"] == d["secondary"]["n"]  # every composite has both
    assert abs(d["correlation"]) < 0.3  # generated independently
    # the cross variogram's sill is about the covariance; each direct one about the variance
    g11 = [lg["gamma"] for lg in exp["variograms"]["0,0"][0]["lags"] if lg["gamma"] is not None]
    assert 0.2 * d["primary"]["variance"] < np.mean(g11) < 3 * d["primary"]["variance"]
    f = _fit(client, project, exp)
    m = f["model"]
    assert m["kind"] == "lmc" and m["variables"] == ["Au_ppm", "Cu_ppm"]
    for B in [m["nugget"]] + [s["sill"] for s in m["structures"]]:
        assert np.linalg.eigvalsh(np.array(B)).min() >= -1e-12
    assert set(f["curves"]) == {"0,0", "1,1", "0,1"}
    body = {"name": "Au–Cu LMC", "dataset_id": bh["id"], "source": setup["src"], "model": m, "experimental": exp,
            "fit": {"stats": f["stats"]}}
    r = client.post(f"/api/projects/{project['id']}/coregionalisations", json=body)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert saved["version"] == 1 and saved["source"]["kind"] == "coregionalisation"
    # invalid: a cross sill above √(product of the direct sills); variables in the wrong order
    bad = {**m, "structures": [{**m["structures"][0], "sill": [[1.0, 2.0], [2.0, 1.0]]}]}
    r = client.post(f"/api/projects/{project['id']}/coregionalisations", json={**body, "model": bad})
    assert r.status_code == 422 and "positive semi-definite" in r.text
    r = client.post(f"/api/projects/{project['id']}/coregionalisations", json={**body, "model": {**m, "variables": ["Cu_ppm", "Au_ppm"]}})
    assert r.status_code == 422 and "order" in r.text
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/coregionalisation/experimental",
                    json={**setup["src"], "secondary_field": "Au_ppm", "directions": DIRS})
    assert r.status_code == 422 and "differ" in r.text


def _lmc(client, setup, corr_sill=None):
    exp = setup["exp"]
    f = _fit(client, setup["project"], exp)
    m = f["model"]
    if corr_sill is not None:
        # A stated (not fitted) model: 60 % of each variance structured, correlation corr_sill in the structure and 0 in
        # the nugget. It is not proportional, so co-kriging differs from kriging even though every interval has both.
        v1, v2 = exp["data"]["primary"]["variance"], exp["data"]["secondary"]["variance"]
        c = corr_sill * 0.6 * np.sqrt(v1 * v2)
        m["structures"][0]["sill"] = [[0.6 * v1, c], [c, 0.6 * v2]]
        m["nugget"] = [[0.4 * v1, 0.0], [0.0, 0.4 * v2]]
    r = client.post(f"/api/projects/{setup['project']['id']}/coregionalisations", json={
        "name": f"LMC {corr_sill}", "dataset_id": setup["bh"]["id"], "source": setup["src"], "model": m,
        "experimental": exp, "fit": {"stats": f["stats"]}})
    assert r.status_code == 201, r.text
    return r.json()


def _get(client, bm_id, f):
    return np.frombuffer(client.get(f"/api/datasets/{bm_id}/blockmodel/field.bin", params={"field": f}).content, dtype="<f4").astype(float)


def test_cokriging_block_model(client, setup):
    bh, project = setup["bh"], setup["project"]
    lmc = _lmc(client, setup, corr_sill=0.8)
    base = {"block_size": [50, 50, 20], "padding": 20, "discretisation": [2, 2, 1],
            "search": {"min_samples": 3, "max_samples": 16, "max_per_hole": 4}, "secondary_max_samples": 16}
    job = _job(client, project, "blockmodel.cokrige", {"boreholes": bh["id"]},
               {**base, "name": "Au CoK", "coregionalisation_id": lmc["id"]})
    assert job["status"] == "succeeded", job
    bm = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    meta = bm["metadata"]["block_model"]
    assert meta["method"] == "ock" and meta["cokriging"]["secondary_field"] == "Cu_ppm"
    est, v, vo = (_get(client, bm["id"], f) for f in ("estimate", "cokriging_variance", "ok_variance"))
    ok = np.isfinite(est)
    assert ok.sum() == meta["stats"]["blocks_estimated"] > 0
    assert np.all(v[ok] <= vo[ok] * (1 + 1e-5) + 1e-9)  # traditional OCK: never above OK
    # every interval has both variables (isotopic): the gain is real but small — theory and a direct check give
    # below 1.5 % for such models — and the operation says so
    assert 1e-4 < meta["stats"]["variance_reduction_mean"] < 0.05 and meta["stats"]["secondary_weight_mean"] > 0  # (in Cu units)
    assert any("adds almost nothing" in w for w in meta["warnings"])
    names = [f["name"] for f in meta["fields"]]
    assert {"variance_reduction", "secondary_weight", "n_secondary"} <= set(names)
    # standardised co-kriging runs and gives a different, finite estimate
    job2 = _job(client, project, "blockmodel.cokrige", {"boreholes": bh["id"]},
                {**base, "name": "Au SCoK", "coregionalisation_id": lmc["id"], "method": "sock"})
    assert job2["status"] == "succeeded", job2
    est2 = _get(client, job2["output_dataset_ids"][0], "estimate")
    assert np.array_equal(np.isfinite(est2), ok) and not np.allclose(est2[ok], est[ok])
    # without secondary samples: no gain
    job3 = _job(client, project, "blockmodel.cokrige", {"boreholes": bh["id"]},
                {**base, "name": "Au no secondary", "coregionalisation_id": lmc["id"], "secondary_max_samples": 0})
    assert job3["status"] == "succeeded", job3
    vr = _get(client, job3["output_dataset_ids"][0], "variance_reduction")
    assert np.allclose(vr[np.isfinite(vr)], 0.0, atol=1e-6)


def test_fitted_model_on_uncorrelated_data_warns(client, setup):
    lmc = _lmc(client, setup)
    job = _job(client, setup["project"], "blockmodel.cokrige", {"boreholes": setup["bh"]["id"]},
               {"name": "Au CoK fitted", "coregionalisation_id": lmc["id"], "block_size": [50, 50, 20],
                "discretisation": [1, 1, 1], "search": {"min_samples": 3, "max_samples": 12}})
    assert job["status"] == "succeeded", job
    meta = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()["metadata"]["block_model"]
    assert any("correlation of the two variables" in w for w in meta["warnings"])


def test_guards(client, setup):
    bh, project = setup["bh"], setup["project"]
    lmc = _lmc(client, setup)
    j = _job(client, project, "blockmodel.krige", {"boreholes": bh["id"]},
             {"name": "x", "variogram_id": lmc["id"], "block_size": [50, 50, 20], "cross_validation": False})
    assert j["status"] == "failed" and "co-kriging" in j["error"]
    j = _job(client, project, "blockmodel.ik", {"boreholes": bh["id"]},
             {"name": "x", "variogram_ids": [lmc["id"]], "thresholds": [0.05], "block_size": [50, 50, 20]})
    assert j["status"] == "failed" and "coregionalisation" in j["error"]
    r = client.post(f"/api/variograms/{lmc['id']}/change-of-support", json={"block_size": [10, 10, 5]})
    assert r.status_code == 422 and "coregionalisation" in r.text
    plain = client.post(f"/api/projects/{project['id']}/variograms", json={
        "name": "Au", "dataset_id": bh["id"], "source": {"table": "comp_4m", "field": "Au_ppm"},
        "model": {"nugget": 0.0, "structures": [{"type": "spherical", "sill": 0.1, "ranges": [100, 100, 20]}]},
        "experimental": {}}).json()
    j = _job(client, project, "blockmodel.cokrige", {"boreholes": bh["id"]},
             {"name": "x", "coregionalisation_id": plain["id"], "block_size": [50, 50, 20]})
    assert j["status"] == "failed" and "not a coregionalisation" in j["error"]
