"""Blocky (IRLS) resistivity inversion and the depth-of-investigation index, on a SYNTHETIC dipole-dipole line
forward-modelled with SimPEG: 100 Ω·m over 1000 Ω·m below 10 m, with a 20 Ω·m block (x 60–90 m, 4–12 m deep),
2 % Gaussian noise."""

from __future__ import annotations

import numpy as np
import pytest

from terraforge.geophysics import ert_inversion as ei
from terraforge.geophysics.resistivity import geometric_factor

from .conftest import wait_job
from .test_ert_api import INFO, _import


def _rho(x, z):
    r = np.where(z > -10, 100.0, 1000.0)
    return np.where((x > 60) & (x < 90) & (z < -4) & (z > -12), 20.0, r)


@pytest.fixture(scope="module")
def line():
    ex = np.arange(32) * 5.0
    ez = np.zeros(32)
    q = [(i, i + a, i + a + n * a, i + 2 * a + n * a) for a in range(1, 4) for n in range(1, 7) for i in range(32) if i + 2 * a + n * a < 32]
    A, B, M, N = (np.array(c) for c in zip(*q))
    d = ei.forward(ex, ez, A, B, M, N, _rho)["r"]
    d = d * (1 + 0.02 * np.random.default_rng(3).standard_normal(len(d)))
    return ex, ez, A, B, M, N, d


def _misfit(res):
    xc, zc = (res.x_nodes[:-1] + res.x_nodes[1:]) / 2, (res.z_nodes[:-1] + res.z_nodes[1:]) / 2
    X, Z = np.meshgrid(xc, zc)
    ok = np.isfinite(res.values) & (Z > -18)
    return float(np.median(np.abs(np.log10(res.values[ok] / _rho(X, Z)[ok]))))


def test_blocky_is_closer_to_a_blocky_model_than_smooth(line):
    smooth, _ = ei.invert_dc(*line, rel_error=0.02, max_iter=15)
    blocky, _ = ei.invert_dc(*line, rel_error=0.02, max_iter=15, regularisation="blocky", max_irls=15)
    s_err, b_err = _misfit(smooth), _misfit(blocky)
    print("median |Δlog10 ρ|: smooth", s_err, "blocky", b_err)
    assert blocky.settings["regularisation"]["type"] == "blocky" and blocky.settings["regularisation"]["norms"]["x_gradient"] == 1
    assert smooth.settings["final_chi2"] < 1.3 and blocky.settings["final_chi2"] < 1.3  # both fit the data
    assert b_err < 0.85 * s_err  # measured: 0.204 vs 0.277
    with pytest.raises(ei.InversionError):
        ei.invert_dc(*line, regularisation="l0")


def test_doi_index(line):
    ex, _ez, A, B, M, N, d = line
    rho0 = float(np.exp(np.median(np.log(geometric_factor(ex, A, B, M, N) * d))))
    D = ei.doi_index(*line, factor=10.0, rho0=rho0, rel_error=0.02, max_iter=25)
    R = D["index"]
    zc = (D["z_nodes"][:-1] + D["z_nodes"][1:]) / 2
    xc = (D["x_nodes"][:-1] + D["x_nodes"][1:]) / 2
    mid = (xc > 40) & (xc < 120)
    shallow = np.nanmedian(np.abs(R[(zc > -6)][:, mid]))
    deep = np.nanmedian(R[(zc < -30)][:, mid])
    print("R shallow", shallow, "deep", deep)
    assert shallow < 0.1 and deep > 0.8  # constrained near the surface, reference-controlled at depth
    assert D["reference_rho"] == pytest.approx([rho0 / 10, rho0 * 10])
    depth = ei.doi_depth(D["z_nodes"], R, np.zeros(len(xc)), 0.1)
    assert 10 < np.nanmedian(depth[mid]) < 35
    with pytest.raises(ei.InversionError):
        ei.doi_index(*line, factor=1.0, rho0=rho0)


def test_doi_depth_columns():
    z = np.arange(-10.0, 1.0, 1.0)  # 10 cells, row 0 deepest
    R = np.full((10, 3), 0.02)
    R[:4, 0] = 0.5  # cells −10…−6 unconstrained → DOI 6 m below a surface at 0
    R[:, 1] = 0.5  # the whole column → DOI 0
    R[2, 2] = 0.5  # an isolated high value above a constrained base does not count
    R[9, 0] = np.nan  # above topography
    dd = ei.doi_depth(z, R, np.zeros(3), 0.1)
    assert dd[0] == pytest.approx(6.0) and dd[1] == 0.0 and np.isnan(dd[2])


def test_api_doi(client, project):
    ds = _import(client, project).json()
    client.post(f"/api/datasets/{ds['id']}/ert/qc", json={})
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "resistivity.invert", "inputs": {"survey": ds["id"]},
                                                                "parameters": {"max_iter": 10, "invert_ip": False, "doi": True, "doi_factor": 10}})
    j = wait_job(client, r.json()["id"], 1200)  # three inversions
    assert j["status"] == "succeeded", j
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()["metadata"]["ert_model"]
    doi = out["doi"]
    assert doi["factor"] == 10 and doi["cutoff"] == 0.1 and len(doi["chi2"]) == 2 and max(doi["chi2"]) < 2
    assert doi["alpha_s"] == pytest.approx(out["settings"]["regularisation"]["alpha_s"])
    assert doi["reference_rho"][1] == pytest.approx(100 * doi["reference_rho"][0])
    m = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}/ert/model").json()
    assert len(m["doi_index"]) == len(m["rho"]) and len(m["doi_depth"]) == len(m["x_nodes"]) - 1
    # the line is 235 m long with a maximum median depth near 40 m: the DOI lies within the model
    assert 8 < doi["depth_median"] < out["settings"]["mesh"]["depth"]  # measured 14 m
    assert "doi_index" in client.get(f"/api/datasets/{j['output_dataset_ids'][0]}/ert/model.csv").text.splitlines()[1]
    assert INFO["model"]["fault_zone"]  # same SYNTHETIC line as test_ert_api
