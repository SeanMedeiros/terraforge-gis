"""Monte Carlo uncertainty of 3-D models: exact reference (Φ(Δz/σ) at a data column), zero-uncertainty and seed
reproducibility, perturbation statistics, and the processing job with its outputs."""

from __future__ import annotations

import math

import numpy as np
import pytest

from terraforge.geology import model3d as m3
from terraforge.geology import uncertainty as U

from .conftest import wait_job
from .test_geomodel_api import _spec, setup  # noqa: F401 — fixture reused

GRID = [225.0, 525.0, 825.0]  # cell centres of a 20-cell 1 km axis (25 + 50 i)
Z_TRUE = -200.0


def _flat_model(res=(20, 20, 40)):
    X, Y = np.meshgrid(GRID, GRID)
    pts = {"x": X.ravel(), "y": Y.ravel(), "z": np.full(9, Z_TRUE), "surface": ["B"] * 9}
    ori = {"x": [525.0], "y": [525.0], "z": [Z_TRUE], "gx": [0.0], "gy": [0.0], "gz": [1.0], "surface": ["B"]}
    mi = m3.ModelInput(extent=(0, 1000, 0, 1000, -500, 0), resolution=res, series=[m3.Series("S", "stratigraphic", "erode", ["B"])],
                       basement="D", points=pts, orientations=ori)
    return mi, ["drillhole H"] * 9, ["map"]


def _phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def test_probability_at_a_data_column_matches_the_normal_cdf():
    """The interpolation honours each interface point, so in the column through a point the contact is z_true + ε with
    ε ~ N(0, σ): P(unit above the contact at height Δz) = Φ(Δz/σ) exactly (up to Monte Carlo error)."""
    mi, ps, os_ = _flat_model()
    sigma, n = 20.0, 120
    r = U.run(mi, U.UncertaintySpec(n, 11, {"drillholes": (sigma, 0.0)}, {"*": 0.0}), ps, os_)
    assert r.stats["realizations"] == n and r.stats["failed"] == 0
    i = j = 10  # column through the point at (525, 525)
    checked = 0
    for k, zc in enumerate(r.z):
        dz = zc - Z_TRUE
        if abs(dz) > 2.2 * sigma:
            continue
        expected = _phi(dz / sigma)
        se = math.sqrt(max(expected * (1 - expected), 0.01) / n)
        assert r.probability[0, i, j, k] == pytest.approx(expected, abs=3.5 * se + 0.02), (dz, r.probability[0, i, j, k], expected)
        checked += 1
    assert checked >= 6
    # two units: entropy is the binary entropy of P, zero far from the contact
    p = r.probability[0]
    with np.errstate(divide="ignore", invalid="ignore"):
        hb = np.where((p > 0) & (p < 1), -(p * np.log2(p) + (1 - p) * np.log2(1 - p)), 0.0)
    assert np.allclose(r.entropy, hb, atol=1e-5)
    assert np.allclose(r.probability.sum(axis=0), 1.0)
    # inside the data area all realisations agree far from the contact; beyond the outermost points (model corners)
    # the extrapolated contact may swing further, which the entropy is meant to show
    far = np.abs(r.z - Z_TRUE) > 6 * sigma
    inside = (r.x >= GRID[0]) & (r.x <= GRID[-1])
    assert (r.entropy[np.ix_(inside, inside, far)] == 0).all()
    assert r.stats["max_entropy_bits"] == 1.0 and 0 < r.stats["mean_entropy_bits"] < 1
    # unit volumes: the mean thickness of B is unbiased (flat contact, symmetric noise)
    vb = r.stats["volumes_m3"]["B"]
    assert vb["mean"] == pytest.approx(vb["reference"], rel=0.03) and vb["p05"] < vb["reference"] < vb["p95"]


def test_zero_uncertainty_and_seed_reproducibility():
    mi, ps, os_ = _flat_model((10, 10, 20))
    r0 = U.run(mi, U.UncertaintySpec(3, 1, {"*": (0.0, 0.0)}, {"*": 0.0}), ps, os_)
    assert r0.stats["fraction_uncertain"] == 0 and r0.stats["reference_agreement"] == 1
    assert np.nanmax(r0.entropy) == 0 and set(np.unique(r0.probability)) <= {0.0, 1.0}
    a = U.run(mi, U.UncertaintySpec(5, 99, {"*": (15.0, 5.0)}, {"*": 3.0}), ps, os_)
    b = U.run(mi, U.UncertaintySpec(5, 99, {"*": (15.0, 5.0)}, {"*": 3.0}), ps, os_)
    assert np.array_equal(a.probability, b.probability)
    with pytest.raises(m3.ModelError):
        U.run(mi, U.UncertaintySpec(1, 1, {"*": (1.0, 0.0)}, {}), ps, os_)


def test_perturbation_statistics():
    rng = np.random.default_rng(5)
    n = 20000
    dd, dip = 120.0, 40.0
    G = np.tile(m3.orientation_normal([dd], [dip]), (n, 1))
    mi = m3.ModelInput(extent=(0, 1, 0, 1, 0, 1), resolution=(2, 2, 2), series=[], basement="x",
                       points={"x": np.zeros(4), "y": np.zeros(4), "z": np.zeros(4), "surface": ["a"] * 4},
                       orientations={"x": np.zeros(n), "y": np.zeros(n), "z": np.zeros(n), "gx": G[:, 0], "gy": G[:, 1], "gz": G[:, 2], "surface": ["a"] * n})
    spec = U.UncertaintySpec(10, 0, {"drillholes": (10.0, 0.0), "*": (0.0, 0.0)}, {"*": 5.0})
    p_src = ["drillhole A", "drillhole B", "Map units", "section X"]
    zs = np.array([U.perturb(mi, spec, rng, p_src, ["s"] * n).points["z"] for _ in range(300)])
    assert zs[:, :2].std() == pytest.approx(10, rel=0.08) and (zs[:, 2:] == 0).all()  # σ per source class
    gp = U.perturb(mi, spec, rng, p_src, ["s"] * n).orientations
    Gp = np.column_stack([gp["gx"], gp["gy"], gp["gz"]])
    assert np.allclose(np.linalg.norm(Gp, axis=1), 1)
    ang = np.degrees(np.arccos(np.clip(Gp @ G[0], -1, 1)))
    assert np.sqrt(np.mean(ang ** 2)) == pytest.approx(5 * math.sqrt(2), rel=0.05)  # Rayleigh: RMS = σ√2
    pdip = np.degrees(np.arccos(Gp[:, 2]))
    assert pdip.mean() == pytest.approx(dip, abs=0.3) and pdip.std() == pytest.approx(5, rel=0.08)  # dip SD ≈ σ
    assert U.source_class("drillhole DH-1") == "drillholes" and U.source_class("section A-A'") == "sections"
    assert U.source_class("Geological units: contact Pms/Pmv") == "Geological units"


def test_uncertainty_job_outputs(client, project, setup):  # noqa: F811
    dem, units, struct, holes = setup
    d = client.get(f"/api/projects/{project['id']}/geomodels/defaults", params={"dem_id": dem["id"]}).json()
    extent = d["extent"][:4] + [0.0, 1200.0]
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "geomodel.compute", "inputs": {"dem": dem["id"]},
                                                                "parameters": _spec(units, struct, holes, extent, res=(20, 16, 12))})
    j = wait_job(client, r.json()["id"], 300)
    assert j["status"] == "succeeded", j
    mid = j["output_dataset_ids"][0]
    src = client.get(f"/api/datasets/{mid}/geomodel/sources").json()
    assert "drillholes" in src["points"] and src["orientations"]

    base = {"operation": "geomodel.uncertainty", "inputs": {"model": mid}}
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={**base, "parameters": {"points": [{"source": "*", "sigma_z": 0}],
                                                                                                  "orientations": [{"source": "*", "sigma_deg": 0}]}}).json()
    assert not bad["valid"] and "zero" in str(bad["errors"])
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={**base, "parameters": {"points": [{"source": "nope", "sigma_z": 5}]}}).json()
    assert not bad["valid"] and "nope" in str(bad["errors"])
    params = {"n_realizations": 6, "seed": 42, "points": [{"source": "drillholes", "sigma_z": 2}, {"source": "*", "sigma_z": 25}],
              "orientations": [{"source": "*", "sigma_deg": 4}]}
    r = client.post(f"/api/projects/{project['id']}/jobs", json={**base, "parameters": params})
    j = wait_job(client, r.json()["id"], 600)
    assert j["status"] == "succeeded", j
    unc = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    surf = client.get(f"/api/datasets/{j['output_dataset_ids'][1]}").json()
    assert unc["kind"] == "geomodel_uncertainty" and surf["kind"] == "raster" and surf["metadata"]["value_units"] == "bits"
    u = unc["metadata"]["uncertainty"]
    st = u["stats"]
    assert u["model_id"] == mid and u["seed"] == 42 and st["realizations"] == 6
    assert st["reference_matches_stored_model"] > 0.995  # stored constraints (rounded to 1 mm) reproduce the model
    assert 0 < st["fraction_uncertain"] < 1 and st["max_entropy_bits"] == pytest.approx(math.log2(3))
    assert set(st["volumes_m3"]) == {"Pmv", "Pms", "Pmq"}
    nx, ny, nz = 20, 16, 12
    for field in ("entropy", "most_probable", "reference", "p:1"):
        b = client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty.bin", params={"field": field}).content
        assert len(b) == nx * ny * nz
    ent = np.frombuffer(client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty.bin", params={"field": "entropy"}).content, np.uint8)
    ref = np.frombuffer(client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty.bin", params={"field": "reference"}).content, np.uint8)
    assert ((ent == 0) == (ref == 0)).all() and ent.max() > 1  # air is 0; some cells uncertain
    p = [np.frombuffer(client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty.bin", params={"field": f"p:{k}"}).content, np.uint8).astype(float)
         for k in (1, 2, 3)]
    solid = ref > 0
    assert np.allclose(sum((x[solid] - 1) / 254 for x in p), 1, atol=0.02)  # probabilities sum to 1
    assert client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty.bin", params={"field": "p:9"}).status_code == 404
    vti = client.get(f"/api/datasets/{unc['id']}/geomodel/uncertainty/download/uncertainty.vti").text
    assert 'Name="entropy"' in vti and 'Name="P_Pms"' in vti
    lin = client.get(f"/api/datasets/{unc['id']}/lineage").json()
    assert any(rr["operation"] == "geomodel.uncertainty" for rr in lin["runs"])
