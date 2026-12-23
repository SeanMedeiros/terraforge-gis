"""3-D resistivity inversion of four SYNTHETIC parallel lines (sample-data/synthetic_ert3d_*): a 15 Ω·m lens and a
500 Ω·m N–S dyke in a 120 Ω·m host, forward-modelled in 3-D on a finer mesh than the inversion's, 3 % noise."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from terraforge.geophysics import ert3d as e3
from terraforge.geophysics.ert_inversion import InversionError

from .conftest import upload, wait_job

SAMPLES = Path(__file__).resolve().parents[2] / "sample-data"
INFO = json.loads((SAMPLES / "synthetic_ert3d.json").read_text())


def _import(client, project, line):
    up = upload(client, SAMPLES / line["file"])
    r = client.post(f"/api/projects/{project['id']}/ert/import?upload_id={up['upload_id']}", json={
        "name": line["file"].replace(".ohm", " (synthetic)"), "path": up["items"][0]["path"], "format": "unified", "crs": INFO["crs"],
        "line_start": line["line_start"], "azimuth": line["azimuth_grid_deg"], "elevation": "file"})
    assert r.status_code == 201, r.text
    ds = r.json()
    client.post(f"/api/datasets/{ds['id']}/ert/qc", json={})
    return ds


def test_checks():
    el = np.column_stack([np.arange(10) * 5.0, np.zeros(10), np.zeros(10)])
    q = np.array([(i, i + 1, i + 2, i + 3) for i in range(7)] * 4)
    with pytest.raises(InversionError):  # too few data / one straight line
        e3.invert(el, *q.T, np.ones(len(q)))
    el2 = np.vstack([el, el + [0, 10, 0]])
    with pytest.raises(InversionError):
        e3.invert(el2, *np.vstack([q, q + 10]).T, np.r_[np.ones(28), np.full(28, np.nan)])


def test_api_invert3d(client, project):
    ids = [_import(client, project, ln)["id"] for ln in INFO["lines"]]
    url = f"/api/projects/{project['id']}/jobs"
    bad = client.post(f"{url}/validate", json={"operation": "resistivity.invert3d", "inputs": {"line1": ids[0], "line2": ids[0]}, "parameters": {}}).json()
    assert not bad["valid"] and "twice" in bad["errors"][0]
    r = client.post(url, json={"operation": "resistivity.invert3d", "inputs": {f"line{i + 1}": d for i, d in enumerate(ids)}, "parameters": {}})
    j = wait_job(client, r.json()["id"], 1800)
    assert j["status"] == "succeeded", j
    oid = j["output_dataset_ids"][0]
    ds = client.get(f"/api/datasets/{oid}").json()
    assert ds["kind"] == "ert_model3d"
    meta = ds["metadata"]["ert_model3d"]
    assert len(meta["lines"]) == 4 and meta["settings"]["final_chi2"] < 1.5
    m = client.get(f"/api/datasets/{oid}/ert3d/model").json()
    nx, ny, nz = m["shape"]
    o, s = m["origin"], m["size"]
    rho = np.array([np.nan if v is None else v for v in m["rho"]]).reshape(nz, ny, nx)
    zc, yc, xc = (o[2] + (np.arange(nz) + 0.5) * s[2], o[1] + (np.arange(ny) + 0.5) * s[1], o[0] + (np.arange(nx) + 0.5) * s[0])
    Z, Y, X = np.meshgrid(zc, yc, xc, indexing="ij")
    el = m["electrodes"]
    from scipy.interpolate import NearestNDInterpolator

    surf = NearestNDInterpolator(np.column_stack([el["e"], el["n"]]), el["z"])(X, Y)
    depth = surf - Z
    mod = INFO["model"]
    L, D = mod["lens"], mod["dyke"]
    ok = np.isfinite(rho)
    lens = ok & (X > L["E"][0] + 5) & (X < L["E"][1] - 5) & (Y > L["N"][0] + 5) & (Y < L["N"][1] - 5) & (depth > 5) & (depth < 11)
    dyke = ok & (X > D["E"][0]) & (X < D["E"][1]) & (depth > 3) & (depth < 12) & (Y > mod["origin"][1]) & (Y < mod["origin"][1] + 45)
    host = ok & (X < mod["origin"][0] + 30) & (depth > 1) & (depth < 15)
    lm, dm, hm = (float(np.median(rho[v])) for v in (lens, dyke, host))
    print("lens", lm, "dyke", dm, "host", hm)
    assert lm < 40 and dm > 200 and 80 < hm < 180  # true 15, 500, 120
    assert client.get(f"/api/datasets/{oid}/ert3d/model.vti").text.startswith("<?xml")
    assert "resistivity_ohm_m" in client.get(f"/api/datasets/{oid}/ert3d/model.csv").text.splitlines()[1]
