"""Time-lapse resistivity inversion on SYNTHETIC data: a baseline and a monitor survey forward-modelled with SimPEG,
the monitor after a 40 % resistivity drop in a shallow zone; both carry the same 3 % error draw (errors that recur
in a repeat survey) plus 0.5 % independent noise."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from terraforge.geophysics import ert_inversion as ei

from .conftest import upload, wait_job

SAMPLES = Path(__file__).resolve().parents[2] / "sample-data"


def _base(x, z):
    r = np.where(z > -8, 150.0, 60.0)
    return np.where((x > 100) & (x < 120) & (z < -3) & (z > -10), 600.0, r)


def _mon(x, z):
    return np.where((x > 40) & (x < 70) & (z > -5), 0.6 * _base(x, z), _base(x, z))


@pytest.fixture(scope="module")
def pair():
    ex, ez = np.arange(32) * 5.0, np.zeros(32)
    q = [(i, i + a, i + a + n * a, i + 2 * a + n * a) for a in range(1, 4) for n in range(1, 7) for i in range(32) if i + 2 * a + n * a < 32]
    A, B, M, N = (np.array(c) for c in zip(*q))
    rng = np.random.default_rng(7)
    rec = 1 + 0.03 * rng.standard_normal(len(A))
    d0 = ei.forward(ex, ez, A, B, M, N, _base)["r"] * rec * (1 + 0.005 * rng.standard_normal(len(A)))
    dt = ei.forward(ex, ez, A, B, M, N, _mon)["r"] * rec * (1 + 0.005 * rng.standard_normal(len(A)))
    return ex, ez, A, B, M, N, d0, dt


def _scores(R):
    mo = R["monitor"]
    X, Z = np.meshgrid((mo.x_nodes[:-1] + mo.x_nodes[1:]) / 2, (mo.z_nodes[:-1] + mo.z_nodes[1:]) / 2)
    c = R["change"]
    ok = np.isfinite(c) & (Z > -15) & (X > 10) & (X < 145)
    inside = ok & (X > 44) & (X < 66) & (Z > -4)
    outside = ok & ~((X > 36) & (X < 74) & (Z > -8))
    return float(np.median(c[inside])), float(np.median(np.abs(c[outside])))


def test_difference_inversion_has_fewer_artefacts(pair):
    ind = ei.invert_timelapse(*pair, method="independent", rel_error=0.03, max_iter=15)
    dif = ei.invert_timelapse(*pair, method="difference", rel_error=0.03, change_rel_error=0.01, max_iter=15)
    zi, oi = _scores(ind)
    zd, od = _scores(dif)
    print("independent: zone", zi, "outside", oi, "| difference: zone", zd, "outside", od)
    assert -48 < zd < -32 and -48 < zi < -32  # true change −40 %
    assert od < 0.6 * oi  # measured 0.70 % vs 1.64 %
    assert dif["monitor"].settings["final_chi2"] < 1.3 and dif["baseline"].settings["final_chi2"] < 1.3
    # the baseline is the same in both
    assert np.allclose(ind["baseline"].values, dif["baseline"].values, equal_nan=True)


def test_timelapse_checks(pair):
    ex, ez, A, B, M, N, d0, dt = pair
    with pytest.raises(ei.InversionError):
        ei.invert_timelapse(ex, ez, A, B, M, N, d0, dt[:-1])
    with pytest.raises(ei.InversionError):
        ei.invert_timelapse(ex, ez, A, B, M, N, d0, dt, method="ratio")
    with pytest.raises(ei.InversionError):
        ei.invert_dc(ex, ez, A, B, M, N, d0, reference_model=np.zeros(3))


def _import(client, project, name, path):
    info = json.loads((SAMPLES / "synthetic_ert_line.json").read_text())
    up = upload(client, path)
    body = {"name": name, "path": up["items"][0]["path"], "format": "unified", "crs": info["crs"], "line_start": info["line_start"],
            "azimuth": info["azimuth_grid_deg"], "elevation": "file"}
    r = client.post(f"/api/projects/{project['id']}/ert/import?upload_id={up['upload_id']}", json=body)
    assert r.status_code == 201, r.text
    ds = r.json()
    client.post(f"/api/datasets/{ds['id']}/ert/qc", json={})
    return ds


def test_api_timelapse(client, project):
    b = _import(client, project, "ERT baseline (synthetic)", SAMPLES / "synthetic_ert_line.ohm")
    m = _import(client, project, "ERT monitor (synthetic)", SAMPLES / "synthetic_ert_line_monitor.ohm")
    url = f"/api/projects/{project['id']}/jobs"
    bad = client.post(f"{url}/validate", json={"operation": "resistivity.timelapse", "inputs": {"baseline": b["id"], "monitor": b["id"]}, "parameters": {}}).json()
    assert not bad["valid"] and "different" in bad["errors"][0]
    r = client.post(url, json={"operation": "resistivity.timelapse", "inputs": {"baseline": b["id"], "monitor": m["id"]}, "parameters": {"max_iter": 12}})
    j = wait_job(client, r.json()["id"], 1200)
    assert j["status"] == "succeeded", j
    oid = j["output_dataset_ids"][0]
    meta = client.get(f"/api/datasets/{oid}").json()["metadata"]["ert_model"]
    tl = meta["timelapse"]
    # quadripoles flagged by QC in either survey (same order in both files) are left out
    fb, fm = (client.get(f"/api/datasets/{d['id']}/ert/pseudosection").json()["flags"] for d in (b, m))
    assert tl["method"] == "difference" and tl["n_common"] == sum(1 for x, y in zip(fb, fm) if not x and not y)
    assert sum(1 for x in fb if x) == 5 and tl["n_common"] < len(fb) - 5
    assert any("left out" in w for w in j["warnings"])
    mod = client.get(f"/api/datasets/{oid}/ert/model").json()
    xc = np.array([(x0 + x1) / 2 for x0, x1 in zip(mod["x_nodes"][:-1], mod["x_nodes"][1:])])
    zc = np.array([(z0 + z1) / 2 for z0, z1 in zip(mod["z_nodes"][:-1], mod["z_nodes"][1:])])
    ch = np.array([[np.nan if v is None else v for v in row] for row in mod["change"]])
    surf = np.interp(xc, mod["electrodes"]["x"], mod["electrodes"]["z"])
    depth = surf[None, :] - zc[:, None]
    zone = (xc[None, :] > 155) & (xc[None, :] < 180) & (depth > 0) & (depth < 4)
    far = (xc[None, :] > 20) & (xc[None, :] < 100) & (depth > 0) & (depth < 20)
    zmed, fmed = np.nanmedian(ch[zone]), np.nanmedian(np.abs(ch[far]))
    print("zone", zmed, "far", fmed)
    assert zmed < -30 and fmed < 3  # true: −60 % in the zone, 0 far from it
    csv = next(x for x in client.get(f"/api/datasets/{oid}/ert/model.csv").text.splitlines() if not x.startswith("#"))
    assert "change_pct" in csv and "baseline_resistivity_ohm_m" in csv
