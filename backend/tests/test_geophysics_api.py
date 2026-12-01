"""Magnetic workflow through the API: register survey, QC, profile, grid, potential-field operators (SYNTHETIC data)."""

import numpy as np
import pandas as pd
import pytest
import rasterio

from terraforge.geophysics import potential_field as pf
from terraforge.services.storage import abs_from_data

from .conftest import SAMPLES, upload, wait_job

FIELD = (-36.5, -22.0)


def import_csv(client, project, path, x="X", y="Y"):
    up = upload(client, path)
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                    json={"path": up["items"][0]["path"], "x_field": x, "y_field": y, "assign_crs": "EPSG:31983"})
    assert r.status_code == 201, r.text
    return r.json()


REG = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE", "order_field": "FID",
       "data_status": "corrected", "survey": {"platform": "airborne", "sensor_height_m": 100, "line_spacing_m": 200, "line_direction_deg": 90,
                                              "processing_applied": "SYNTHETIC: none needed"},
       "field": {"inclination": FIELD[0], "declination": FIELD[1], "intensity_nt": 23500, "model": "nominal (synthetic)"}}


def job(client, project, op, inputs, params):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": op, "inputs": inputs, "parameters": params})
    assert r.status_code in (200, 201, 202), r.text
    j = wait_job(client, r.json()["id"], 120)
    assert j["status"] == "succeeded", j
    return j


def test_register_qc_profile_and_grid_sample_survey(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_mag_survey_utm23s.csv")
    # validation of the registration
    bad = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"channel": "NOPE"})
    assert bad.status_code == 422
    bad = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"method": "seismic"})
    assert bad.status_code == 422 and "not a point-survey method" in bad.text
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG)
    assert r.status_code == 200, r.text
    assert r.json()["data_status"] == "corrected"
    # grid with exclude_flagged requires QC first
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "geophysics.grid", "inputs": {"survey": ds["id"]}, "parameters": {"cell_size": 50}})
    assert not r.json()["valid"]

    qc = client.post(f"/api/datasets/{ds['id']}/geophysics/qc", json={}).json()
    assert qc["counts"]["missing"] == 1  # the -99999 dummy
    assert qc["counts"]["gaps"] == 1
    df = pd.read_csv(SAMPLES / "synthetic_mag_survey_utm23s.csv")
    spikes = {s for lq in qc["lines"] for s in lq["spikes"]}
    from sqlalchemy import text

    from terraforge.db import get_engine

    with get_engine().connect() as c:
        rows = c.execute(text("SELECT id, (properties->>'LINE')::int, (properties->>'FID')::int FROM features WHERE dataset_id = :d"), {"d": ds["id"]}).all()
    by_line_fid = {(ln, fid): i for i, ln, fid in rows}
    planted = {by_line_fid[(1050, 120)], by_line_fid[(1130, 300)], by_line_fid[(1260, 77)]}
    assert spikes == planted, (spikes, planted)  # exactly the planted spikes, no false positives
    assert len(df) == qc["n_records"] and qc["n_lines"] == 37
    gap = next(lq for lq in qc["lines"] if lq["gaps"])
    assert gap["line"] == "1190" and gap["gaps"][0]["length_m"] == pytest.approx(420.0)

    prof = client.get(f"/api/datasets/{ds['id']}/geophysics/profile", params={"line": "1050"}).json()
    assert prof["distance"][0] == 0 and prof["distance"][1] == pytest.approx(20.0)
    assert by_line_fid[(1050, 120)] in prof["spikes"]
    lines = client.get(f"/api/datasets/{ds['id']}/geophysics/lines").json()
    assert len(lines) == 37 and lines[0]["median_spacing_m"] == pytest.approx(20.0)

    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "geophysics.grid", "inputs": {"survey": ds["id"]},
                    "parameters": {"cell_size": 50, "method": "minimum_curvature", "exclude_flagged": False}})
    assert r.json()["valid"] and any("will be INCLUDED" in w and "minimum curvature" in w for w in r.json()["warnings"])
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]}, {"cell_size": 50, "method": "cubic", "blank_distance": 250})
    assert any("excluded" in w for w in j["warnings"])
    g = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert g["kind"] == "raster" and g["data_status"] == "processed"
    assert g["metadata"]["geophysics"]["field"]["inclination"] == FIELD[0]
    with rasterio.open(abs_from_data(_storage(g["id"]))) as src:
        z = src.read(1)
        assert src.res == (50.0, 50.0)
        assert np.nanmin(z) > 23300 and np.nanmax(z) < 23700  # flagged dummy (-99999) and spikes excluded
    # RTP inherits the field direction from the grid metadata
    j2 = job(client, project, "magnetics.reduction_to_pole", {"grid": g["id"]}, {})
    assert any("amplitude" in w for w in j2["warnings"])
    lin = client.get(f"/api/datasets/{j2['output_dataset_ids'][0]}/lineage").json()
    ops = [r["operation"] for r in lin["runs"]]
    assert "magnetics.reduction_to_pole" in ops and "geophysics.grid" in ops


def _storage(ds_id):
    from terraforge.db import get_engine
    from sqlalchemy import text

    with get_engine().connect() as c:
        return c.execute(text("SELECT storage_path FROM datasets WHERE id = :i"), {"i": ds_id}).scalar()


def test_grid_and_operators_reproduce_analytic_fields(client, project, tmp_path):
    """Integration: line samples of an analytic dipole -> grid -> RTP / upward continuation vs analytic grids."""
    src = (605000.0, 7795000.0, -500.0)
    mom = pf.sphere_moment(250.0, 0.05, 23500.0)
    rows = []
    for li, y in enumerate(np.arange(7789000.0, 7801001.0, 100.0)):
        xs = np.arange(599000.0, 611001.0, 20.0)
        t = 23500 + pf.dipole_total_field_anomaly(xs, np.full_like(xs, y), 0.0, src, mom, FIELD, FIELD)
        rows += [{"LINE": li, "FID": k, "X": x, "Y": y, "TMI": v} for k, (x, v) in enumerate(zip(xs, t))]
    p = tmp_path / "synthetic_dipole_lines.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"survey": {"line_spacing_m": 100}}).status_code == 200
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]}, {"cell_size": 50, "method": "cubic", "exclude_flagged": False})
    gid = j["output_dataset_ids"][0]

    def read(i):
        with rasterio.open(abs_from_data(_storage(i))) as s:
            z = s.read(1).astype(float)
            X, Y = np.meshgrid(s.xy(0, np.arange(s.width))[0], np.array(s.xy(np.arange(s.height), 0)[1]))
            return z, X, Y

    z, X, Y = read(gid)
    inner = (np.abs(X - src[0]) < 3000) & (np.abs(Y - src[1]) < 3000)
    truth = 23500 + pf.dipole_total_field_anomaly(X, Y, 0.0, src, mom, FIELD, FIELD)
    amp = np.ptp(truth[inner])
    assert np.nanmax(np.abs(z - truth)[inner]) < 0.01 * amp

    rtp, *_ = read(job(client, project, "magnetics.reduction_to_pole", {"grid": gid}, {})["output_dataset_ids"][0])
    ref = pf.dipole_total_field_anomaly(X, Y, 0.0, src, mom, (90, 0), (90, 0))
    err = (rtp - np.nanmean(rtp)) - (ref - ref.mean())
    assert np.sqrt(np.nanmean(err[inner] ** 2)) / np.sqrt(np.mean(ref[inner] ** 2)) < 0.03

    up, *_ = read(job(client, project, "potential.upward_continuation", {"grid": gid}, {"height": 300})["output_dataset_ids"][0])
    ref = 23500 + pf.dipole_total_field_anomaly(X, Y, 300.0, src, mom, FIELD, FIELD)
    assert np.sqrt(np.nanmean((up - ref)[inner] ** 2)) / np.ptp(ref[inner]) < 0.01

    vd = client.get(f"/api/datasets/{job(client, project, 'potential.vertical_derivative', {'grid': gid}, {'order': 1})['output_dataset_ids'][0]}").json()
    assert vd["metadata"]["geophysics"]["units"] == "nT/m"
    assert [c["operation"] for c in vd["metadata"]["geophysics"]["chain"]] == ["potential.vertical_derivative"]

    # RTP without a field direction is refused (no IGRF guessing)
    client.put(f"/api/datasets/{ds['id']}/geophysics", json={k: v for k, v in REG.items() if k != "field"})
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]}, {"cell_size": 100, "exclude_flagged": False})
    r = client.post(f"/api/projects/{project['id']}/jobs/validate",
                    json={"operation": "magnetics.reduction_to_pole", "inputs": {"grid": j["output_dataset_ids"][0]}, "parameters": {}})
    assert not r.json()["valid"] and "IGRF" in " ".join(r.json()["errors"])


def test_minimum_curvature_grid_of_analytic_dipole(client, project, tmp_path):
    """Line samples of an analytic dipole gridded by minimum curvature: compared with the exact field, chained into RTP,
    parameters and solver details recorded in the grid metadata."""
    src = (605000.0, 7795000.0, -500.0)
    mom = pf.sphere_moment(250.0, 0.05, 23500.0)
    rows = []
    for li, y in enumerate(np.arange(7789000.0, 7801001.0, 200.0)):
        xs = np.arange(599000.0, 611001.0, 20.0)
        t = 23500 + pf.dipole_total_field_anomaly(xs, np.full_like(xs, y), 0.0, src, mom, FIELD, FIELD)
        rows += [{"LINE": li, "FID": k, "X": x, "Y": y, "TMI": v} for k, (x, v) in enumerate(zip(xs, t))]
    p = tmp_path / "synthetic_dipole_lines_200m.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"survey": {"line_spacing_m": 200}}).status_code == 200
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]},
            {"cell_size": 50, "method": "minimum_curvature", "tension": 0.25, "exclude_flagged": False, "blank_distance": 300})
    g = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    mc = g["metadata"]["geophysics"]["gridding"]["minimum_curvature"]
    assert mc["tension"] == 0.25 and mc["max_misfit"] < 1e-6 and mc["constraints"] > 1000
    with rasterio.open(abs_from_data(_storage(g["id"]))) as s:
        z = s.read(1, masked=True).filled(np.nan).astype(float)
        X, Y = np.meshgrid(s.xy(0, np.arange(s.width))[0], np.array(s.xy(np.arange(s.height), 0)[1]))
    inner = (np.abs(X - src[0]) < 3000) & (np.abs(Y - src[1]) < 3000)
    truth = 23500 + pf.dipole_total_field_anomaly(X, Y, 0.0, src, mom, FIELD, FIELD)
    amp = np.ptp(truth[inner])
    err = np.abs(z - truth)[inner]
    # Lines 200 m apart over a source 500 m deep: across-line sampling limits every method (Clough-Tocher: 3.0 % max,
    # 0.11 % rms of the amplitude on these data; minimum curvature T = 0.25: 3.1 %, 0.13 %).
    assert np.nanmax(err) < 0.04 * amp and np.sqrt(np.nanmean(err**2)) < 0.002 * amp
    rtp = job(client, project, "magnetics.reduction_to_pole", {"grid": g["id"]}, {})
    assert rtp["status"] == "succeeded"
