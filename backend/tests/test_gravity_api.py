"""Gravity workflow through the API on the SYNTHETIC survey: drift, reductions, terrain correction, gridding."""

import json

import numpy as np
import pandas as pd
import pytest

from .conftest import SAMPLES, upload
from .test_geophysics_api import import_csv, job

BASE = json.loads((SAMPLES / "synthetic_gravity_base.json").read_text())


def _setup(client, project):
    ds = import_csv(client, project, SAMPLES / "synthetic_gravity_stations_utm23s.csv")
    up = upload(client, SAMPLES / "synthetic_dem_utm23s.tif")
    dem = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": up["items"][0]["path"]}).json()
    return ds, dem


REG = {"method": "gravity", "channel": "READING", "channel_kind": "relative_reading", "units": "meter units", "data_status": "raw",
       "survey": {"platform": "ground", "instrument": "synthetic relative meter"},
       "gravity": {"elevation_field": "ELEV", "height_type": "ellipsoidal", "station_field": "STATION", "time_field": "TIME_H",
                   "base_field": "BASE", "base_gravity_mgal": BASE["gravity_mgal"], "calibration_factor": BASE["calibration_factor"],
                   "datum": "synthetic base BASE-1"}}


def test_registration_rules(client, project):
    ds, _ = _setup(client, project)
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"channel_kind": "total_field"})
    assert r.status_code == 422
    g = dict(REG["gravity"])
    g.pop("base_gravity_mgal")
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"gravity": g})
    assert r.status_code == 422 and "drift" in r.text
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"gravity": REG["gravity"] | {"elevation_field": "NOPE"}})
    assert r.status_code == 422
    r = client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG | {"gravity": REG["gravity"] | {"height_type": "orthometric"}})
    assert r.status_code == 200 and any("geoidal" in w for w in r.json()["warnings"])


def test_reduction_recovers_the_synthetic_model(client, project):
    ds, dem = _setup(client, project)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG).status_code == 200
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"density": 2.67, "terrain_dem_id": dem["id"]})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    g = out["metadata"]["geophysics"]
    assert g["channel"] == "cba_mgal" and g["channel_kind"] == "bouguer_anomaly" and out["data_status"] == "processed"
    red = g["reduction"]
    assert red["drift_rates_per_time_unit"] and red["repeats"]["n_stations"] >= 5
    assert red["repeats"]["max_range_mgal"] < 0.1
    assert red["terrain"]["station_dem_misfit_m"]["max"] < 10
    feats = client.get(f"/api/datasets/{out['id']}/features", params={"limit": 1000}).json()["features"]
    df = pd.DataFrame([f["properties"] for f in feats])
    truth = pd.read_csv(SAMPLES / "synthetic_gravity_model_truth.csv")
    m = df[df.BASE == 0].merge(truth, on="STATION")
    assert len(m) == len(df[df.BASE == 0])
    err = m.cba_mgal - (m.geological_mgal + m.regional_mgal)
    print("CBA max error", float(np.abs(err).max()), "rms", float(np.sqrt((err**2).mean())))
    assert np.abs(err).max() < 0.05  # reading noise 0.01 mGal
    # base readings recover the base gravity exactly
    assert np.allclose(df[df.BASE == 1].g_obs_mgal, BASE["gravity_mgal"], atol=1e-3)
    # terms are internally consistent
    assert np.allclose(df.faa_mgal - df.bouguer_corr_mgal + df.tc_mgal, df.cba_mgal, atol=2e-3)
    assert (df.tc_mgal >= 0).all()
    # grid the anomaly and apply potential-field operators (RTP is refused for gravity)
    gj = job(client, project, "geophysics.grid", {"survey": out["id"]}, {"cell_size": 100, "method": "linear", "exclude_flagged": False})
    gid = gj["output_dataset_ids"][0]
    grid = client.get(f"/api/datasets/{gid}").json()
    assert grid["metadata"]["geophysics"]["units"] == "mGal"
    job(client, project, "potential.upward_continuation", {"grid": gid}, {"height": 500})
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "magnetics.reduction_to_pole", "inputs": {"grid": gid}, "parameters": {}})
    assert not r.json()["valid"] and "magnetic" in " ".join(r.json()["errors"])


def test_simple_bouguer_without_dem_and_wrong_input(client, project):
    ds, _ = _setup(client, project)
    r = client.post(f"/api/projects/{project['id']}/jobs/validate", json={"operation": "gravity.reduce", "inputs": {"survey": ds["id"]}, "parameters": {}})
    assert not r.json()["valid"]  # not registered as gravity
    client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG)
    j = job(client, project, "gravity.reduce", {"survey": ds["id"]}, {"atmospheric": False})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    assert out["metadata"]["geophysics"]["channel"] == "sba_mgal"
    names = {f["name"] for f in out["metadata"]["fields"]}
    assert {"faa_mgal", "sba_mgal", "gamma_mgal"} <= names and "tc_mgal" not in names
    f0 = client.get(f"/api/datasets/{out['id']}/features", params={"limit": 1}).json()["features"][0]["properties"]
    assert f0["atm_corr_mgal"] == 0
    assert f0["bouguer_corr_mgal"] == pytest.approx(2 * 3.141592653589793 * 6.6743e-11 * 1e8 * 2.67 * f0["h_used_m"], rel=1e-4)  # 0.041936 mGal/(g/cm3 m), CODATA 2018 G
