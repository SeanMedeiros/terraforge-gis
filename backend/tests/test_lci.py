"""Laterally constrained 1-D EM inversion (LCI): the stacked simulation's derivatives, segmentation of lines, and the
effect of the lateral constraint on a SYNTHETIC noisy line (smoother and closer to the true model than independent
soundings fitted to the same misfit), then the operation on the synthetic TDEM sample.
"""

import warnings

import numpy as np
import pandas as pd
import pytest

from terraforge.geophysics import em1d
from terraforge.geophysics.em import EMError

from .conftest import SAMPLES
from .test_em1d import _tdem_reg
from .test_geophysics_api import import_csv, wait_job

T = np.logspace(-5, -2.3, 18)
A = 25.0


def _line(n=12, noise=0.08, seed=3):
    """Two-layer line (30 Ω·m cover over 300 Ω·m, cover 40 ± 20 m), central loop, Gaussian noise of ``noise``."""
    rng = np.random.default_rng(seed)
    x = np.arange(n) * 50.0
    th = 40 + 20 * np.sin(x / 300)
    layers = em1d.geometric_layers(2.0, 250.0, 20)
    sims, dobs, std, truth = [], [], [], []
    mid = np.r_[(layers.tops[:-1] + layers.tops[1:]) / 2, layers.tops[-1] + 10]
    for i in range(n):
        d = em1d.tdem_simulation(T, A, em1d.Layers(np.array([th[i]]))).dpred(np.log([1 / 30, 1 / 300]))
        dobs.append(d + rng.normal(0, noise * np.abs(d)))
        std.append(noise * np.abs(d))
        sims.append(em1d.tdem_simulation(T, A, layers))
        truth.append(np.where(mid < th[i], 1 / 30, 1 / 300))
    return x, layers, sims, dobs, std, np.array(truth)


def test_stacked_simulation_derivatives():
    from simpeg import maps
    from simpeg.meta import MetaSimulation

    x, layers, sims, *_ = _line(n=3)
    rng = np.random.default_rng(0)
    n = layers.n
    mp = [maps.Projection(3 * n, np.arange(n) * 3 + i) for i in range(3)]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ms = MetaSimulation(sims, mp)
    m = np.log(0.01) + 0.3 * rng.standard_normal(3 * n)
    v = rng.standard_normal(3 * n)
    h = 1e-4
    fd = (ms.dpred(m + h * v) - ms.dpred(m - h * v)) / (2 * h)
    jv = ms.Jvec(m, v)
    assert np.linalg.norm(fd - jv) < 1e-6 * np.linalg.norm(jv)
    w = rng.standard_normal(jv.size)
    assert w @ jv == pytest.approx(v @ ms.Jtvec(m, w), rel=1e-10)
    # layer j of sounding i is cell i + j·n of the line mesh — the projection used by invert_line
    assert np.allclose(ms.dpred(m)[: T.size], sims[0].dpred(m[np.arange(n) * 3]))
    mesh = em1d.line_mesh(x[:3], layers)
    assert mesh.shape_cells == (3, n) and np.allclose(mesh.cell_centers_x, x[:3])


def test_line_segments():
    d = np.array([0, 50, 100, 150, 600, 650, 700, 2000.0])
    segs = em1d.line_segments(d, 3.0)
    assert [s.tolist() for s in segs] == [[0, 1, 2, 3], [4, 5, 6], [7]]
    shuffled = np.array([100, 0, 50.0])
    assert [s.tolist() for s in em1d.line_segments(shuffled)] == [[1, 2, 0]]
    with pytest.raises(EMError, match="increasing"):
        em1d.line_mesh(np.array([0, 0, 50.0]), em1d.geometric_layers(2.0, 100.0, 5))


def test_lci_is_smoother_and_closer_to_the_truth():
    x, layers, sims, dobs, std, truth = _line()
    ind = np.array([em1d.invert_sounding(s, d, e, layers, 0.01, max_iter=25).sigma for s, d, e in zip(sims, dobs, std)])
    r = em1d.invert_line(sims, dobs, std, layers, x, 0.01, lateral=1.0)
    assert 0.8 < r.chi2_total < 1.2 and r.iterations < 15
    sel = layers.tops < 150
    err_ind = np.sqrt(np.mean(np.log(ind[:, sel] / truth[:, sel]) ** 2))
    err_lci = np.sqrt(np.mean(np.log(r.sigma[:, sel] / truth[:, sel]) ** 2))
    rough_ind = np.mean(np.abs(np.diff(np.log(ind[:, sel]), axis=0)))
    rough_lci = np.mean(np.abs(np.diff(np.log(r.sigma[:, sel]), axis=0)))
    print("rms ln error", err_ind, err_lci, "lateral roughness", rough_ind, rough_lci)
    assert err_lci < err_ind and rough_lci < 0.5 * rough_ind
    # the weight scales α_x; at a fixed target misfit a much larger weight lowers β, which also loosens the vertical
    # smoothing — on this line weights 0.3–3 give about the same model (documented), 10–30 a rougher one
    r3 = em1d.invert_line(sims, dobs, std, layers, x, 0.01, lateral=3.0)
    assert r3.lateral_alpha == pytest.approx(3 * r.lateral_alpha)
    assert np.mean(np.abs(np.diff(np.log(r3.sigma[:, sel]), axis=0))) < 0.5 * rough_ind


def _job(client, project, params, inputs):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "em.invert_1d", "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 900)
    assert j["status"] == "succeeded", j
    return j


def test_lci_on_the_tdem_sample(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_tdem_soundings_utm23s.csv")
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=_tdem_reg()).status_code == 200
    out = {}
    for mode in ("independent", "lci"):
        j = _job(client, project, {"mode": mode}, {"survey": ds["id"]})
        oid = j["output_dataset_ids"][0]
        out[mode] = (client.get(f"/api/datasets/{oid}").json()["metadata"]["em_model"], client.get(f"/api/datasets/{oid}/em/model").json())
    meta, m = out["lci"]
    st = meta["settings"]
    assert meta["n_inverted"] == 25 and st["inversion"].startswith("laterally constrained")
    assert st["lci"]["segments"] == 1 and st["lci"]["segment_sizes"] == [25] and 0.7 < st["lci"]["segment_chi2"][0] < 1.3
    assert set(m["segment"]) == {0}
    tops = np.array(m["tops"])
    mid = (tops[:-1] + tops[1:]) / 2
    truth = pd.read_csv(SAMPLES / "synthetic_tdem_model_truth.csv").set_index("STATION")

    def score(mm):
        s = np.log(np.array(mm["sigma"], float)[:, :-1])
        tr = np.array([np.where(mid < truth.loc[st_].regolith_thickness_m, truth.loc[st_].regolith_sigma_S_m, truth.loc[st_].bedrock_sigma_S_m)
                       for st_ in mm["station"]])
        sel = mid < 120
        return np.sqrt(np.mean((s[:, sel] - np.log(tr[:, sel])) ** 2)), np.mean(np.abs(np.diff(s[:, sel], axis=0)))

    e_ind, r_ind = score(out["independent"][1])
    e_lci, r_lci = score(m)
    print("independent", e_ind, r_ind, "lci", e_lci, r_lci)
    assert r_lci < r_ind and e_lci < 1.1 * e_ind
