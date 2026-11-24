"""Resistivity/IP workflow on the SYNTHETIC line (forward-modelled with SimPEG from a known model)."""

import json

import numpy as np
import pytest

from .conftest import SAMPLES, upload
from .test_geophysics_api import job

INFO = json.loads((SAMPLES / "synthetic_ert_line.json").read_text())


def _import(client, project, **kw):
    up = upload(client, SAMPLES / "synthetic_ert_line.ohm")
    body = {"name": "ERT line (synthetic)", "path": up["items"][0]["path"], "format": "unified", "crs": INFO["crs"],
            "line_start": INFO["line_start"], "azimuth": INFO["azimuth_grid_deg"], "elevation": "file"} | kw
    return client.post(f"/api/projects/{project['id']}/ert/import?upload_id={up['upload_id']}", json=body)


def test_import_qc_pseudosection(client, project):
    r = _import(client, project, elevation="dem")
    assert r.status_code == 422  # dem requires dem_id
    r = _import(client, project, azimuth=None)
    assert r.status_code == 422  # azimuth or line_end required
    r = _import(client, project)
    assert r.status_code == 201, r.text
    ds = r.json()
    e = ds["metadata"]["ert"]
    assert ds["kind"] == "ert" and e["n_electrodes"] == 48 and e["spacing_m"] == pytest.approx(5.0) and e["has_ip"]
    assert e["arrays"] == {"dipole-dipole": e["n_data"]}
    # electrodes map layer, georeferenced along the given azimuth
    el = client.get(f"/api/datasets/{e['electrodes_layer']}").json()
    assert el["feature_count"] == 48
    qc = client.post(f"/api/datasets/{ds['id']}/ert/qc", json={}).json()
    assert qc["counts"]["negative_rhoa"] == 3
    assert qc["counts"]["reciprocal_error"] == 2  # the planted pair (both members flagged)
    assert qc["n_with_reciprocal"] >= 50 and qc["reciprocal_error_median_pct"] < 5
    ps = client.get(f"/api/datasets/{ds['id']}/ert/pseudosection").json()
    assert len(ps["x"]) == e["n_data"] and min(d for d in ps["depth"] if d) == pytest.approx(0.416 * 5, abs=0.01)
    assert sum(1 for f in ps["flags"] if f) == 5


def test_inversion_recovers_the_synthetic_model(client, project):
    ds = _import(client, project).json()
    client.post(f"/api/datasets/{ds['id']}/ert/qc", json={})
    j = job(client, project, "resistivity.invert", {"survey": ds["id"]}, {"max_iter": 12})
    assert any("excluded" in w for w in j["warnings"])
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert out["kind"] == "ert_model" and out["data_status"] == "processed"
    meta = out["metadata"]["ert_model"]
    assert meta["n_data_used"] == ds["metadata"]["ert"]["n_data"] - 5
    s = meta["settings"]
    assert s["final_chi2"] < 2.0 and s["homogeneous_modelling_error"] is None  # topography: analytic check not applicable
    m = client.get(f"/api/datasets/{out['id']}/ert/model").json()
    xn, zn = np.array(m["x_nodes"]), np.array(m["z_nodes"])
    rho = np.array([[np.nan if v is None else v for v in row] for row in m["rho"]])
    eta = np.array([[np.nan if v is None else v for v in row] for row in m["eta"]])
    xc, zc = (xn[:-1] + xn[1:]) / 2, (zn[:-1] + zn[1:]) / 2
    X, Z = np.meshgrid(xc, zc)
    ex, ez = np.array(m["electrodes"]["x"]), np.array(m["electrodes"]["z"])
    depth = np.interp(X, ex, ez) - Z
    fz = INFO["model"]["fault_zone"]
    xf = fz["x_at_surface_m"] + depth / np.tan(np.radians(fz["dip_deg"]))
    in_fault = (np.abs(X - xf) < 4) & (depth > 6) & (depth < 18)
    bedrock = (depth > 10) & (depth < 25) & ((X < 40) | ((X > 160) & (X < 220)))
    quartz = (X > 58) & (X < 72) & (depth > 10) & (depth < 18)
    r_f, r_b, r_q = np.nanmedian(rho[in_fault]), np.nanmedian(rho[bedrock]), np.nanmedian(rho[quartz])
    print("fault", r_f, "bedrock", r_b, "quartz", r_q)
    assert r_f < 0.4 * r_b  # conductive fault zone resolved
    assert r_q > 1.5 * r_b  # resistive block resolved
    assert 150 < r_b < 600  # bedrock 300 ohm.m within a factor of 2
    e_f, e_b = np.nanmedian(eta[in_fault]), np.nanmedian(eta[bedrock])
    print("eta fault", e_f, "bedrock", e_b)
    assert e_f > 3 * max(e_b, 1e-3)
    r = client.get(f"/api/datasets/{out['id']}/ert/model.csv")
    assert r.status_code == 200 and "resistivity_ohm_m" in r.text and "easting" in r.text
