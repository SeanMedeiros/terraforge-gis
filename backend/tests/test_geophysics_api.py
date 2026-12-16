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


def _dipole_lines(client, project, tmp_path, spacing=200.0):
    src = (605000.0, 7795000.0, -500.0)
    mom = pf.sphere_moment(250.0, 0.05, 23500.0)
    rows = []
    for li, y in enumerate(np.arange(7789000.0, 7801001.0, spacing)):
        xs = np.arange(599000.0, 611001.0, 20.0)
        t = 23500 + pf.dipole_total_field_anomaly(xs, np.full_like(xs, y), 0.0, src, mom, FIELD, FIELD)
        rows += [{"LINE": li, "FID": k, "X": x, "Y": y, "TMI": v} for k, (x, v) in enumerate(zip(xs, t))]
    p = tmp_path / f"synthetic_dipole_lines_{spacing:g}m.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"survey": {"line_spacing_m": spacing}}).status_code == 200

    def truth(X, Y):
        return 23500 + pf.dipole_total_field_anomaly(X, Y, 0.0, src, mom, FIELD, FIELD)
    return ds, src, truth


def _read(g):
    with rasterio.open(abs_from_data(_storage(g["id"]))) as s:
        z = s.read(1, masked=True).filled(np.nan).astype(float)
        X, Y = np.meshgrid(s.xy(0, np.arange(s.width))[0], np.array(s.xy(np.arange(s.height), 0)[1]))
    return z, X, Y


def test_ordinary_kriging_grid_of_analytic_dipole(client, project, tmp_path):
    """Kriging of line samples of an analytic dipole: variogram fitted through the API, estimate compared with the exact
    field, kriging standard deviation small on the lines and larger between them; model entered by hand."""
    ds, src, truth = _dipole_lines(client, project, tmp_path)
    vg = client.post(f"/api/datasets/{ds['id']}/geophysics/variogram", json={"cell_size": 50, "exclude_flagged": False})
    assert vg.status_code == 200, vg.text
    vg = vg.json()
    assert vg["block_means"] > 1000 and len(vg["curves"]) == 3 and vg["chosen"]["type"] in ("spherical", "exponential", "gaussian")
    assert all(lg["pairs"] > 0 for lg in vg["experimental"])
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]},
            {"cell_size": 50, "method": "ordinary_kriging", "exclude_flagged": False, "blank_distance": 300})
    est_id, std_id = j["output_dataset_ids"]
    g = client.get(f"/api/datasets/{est_id}").json()
    s = client.get(f"/api/datasets/{std_id}").json()
    kr = g["metadata"]["geophysics"]["gridding"]["kriging"]
    assert kr["model_source"] == "fitted" and kr["variogram_fit"]["chosen"]["type"] == vg["chosen"]["type"]
    assert s["metadata"]["geophysics"]["channel_kind"] == "kriging_std" and s["metadata"]["geophysics"]["units"] == "nT"
    z, X, Y = _read(g)
    sd, _, _ = _read(s)
    inner = (np.abs(X - src[0]) < 3000) & (np.abs(Y - src[1]) < 3000)
    t = truth(X, Y)
    amp = np.ptp(t[inner])
    err = np.abs(z - t)[inner]
    assert np.nanmax(err) < 0.06 * amp and np.sqrt(np.nanmean(err**2)) < 0.004 * amp
    assert np.array_equal(np.isnan(z), np.isnan(sd)) and np.nanmin(sd) >= 0
    on_line = np.isclose((Y - 7789000.0) % 200.0, 25.0) | np.isclose((Y - 7789000.0) % 200.0, 175.0)  # 25 m from a line
    mid = np.isclose((Y - 7789000.0) % 200.0, 75.0) | np.isclose((Y - 7789000.0) % 200.0, 125.0)  # 75 m from a line
    assert np.nanmedian(sd[on_line & inner]) < np.nanmedian(sd[mid & inner])
    # provenance: the second output records the same operation
    h = client.get(f"/api/datasets/{std_id}/lineage")
    assert h.status_code == 200 and "geophysics.grid" in h.text
    # model entered by hand
    c = vg["chosen"]
    j2 = job(client, project, "geophysics.grid", {"survey": ds["id"]},
             {"cell_size": 50, "method": "ordinary_kriging", "exclude_flagged": False, "variogram_type": c["type"],
              "nugget": c["nugget"], "sill": c["sill"], "range_major": c["range"], "neighbours": 24})
    g2 = client.get(f"/api/datasets/{j2['output_dataset_ids'][0]}").json()
    assert g2["metadata"]["geophysics"]["gridding"]["kriging"]["model_source"] == "entered"
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "geophysics.grid", "inputs": {"survey": ds["id"]},
        "parameters": {"cell_size": 50, "method": "ordinary_kriging", "exclude_flagged": False, "sill": 10.0}}).json()
    assert not bad["valid"] and "variogram_type, sill and range_major" in " ".join(bad["errors"])


def test_tiled_minimum_curvature_through_the_api(client, project, tmp_path, monkeypatch):
    """Grids above the exact-solver limit (lowered here) are solved in tiles: tiling and self-check recorded, and the
    result agrees with the exact grid."""
    import terraforge.geophysics.mincurv as mcv

    ds, src, truth = _dipole_lines(client, project, tmp_path)
    params = {"cell_size": 50, "method": "minimum_curvature", "exclude_flagged": False, "blank_distance": 300}
    exact = client.get(f"/api/datasets/{job(client, project, 'geophysics.grid', {'survey': ds['id']}, params)['output_dataset_ids'][0]}").json()
    monkeypatch.setattr(mcv, "MAX_NODES", 10_000)
    monkeypatch.setattr(mcv, "TILE_CORE", 100)
    monkeypatch.setattr(mcv, "TILE_OVERLAP", 32)
    j = job(client, project, "geophysics.grid", {"survey": ds["id"]}, params)
    g = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    mc = g["metadata"]["geophysics"]["gridding"]["minimum_curvature"]
    assert "tiles" in mc["solver"] and mc["tiling"]["tiles"] == 9 and mc["tiling"]["empty"] == 0
    za, _, _ = _read(exact)
    zb, _, _ = _read(g)
    amp = np.nanmax(za) - np.nanmin(za)
    assert np.nanmax(np.abs(za - zb)) < 1e-3 * amp
    assert mc["tiling"]["max_tile_spread_relative"] < 1e-2
