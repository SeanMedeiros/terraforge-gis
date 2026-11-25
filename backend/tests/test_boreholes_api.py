"""Drillhole import, conventions, validation, desurvey and derived layers (real PostGIS)."""

import io
import math
import zipfile

import numpy as np
import pandas as pd
import pytest

from .conftest import SAMPLES, upload

FILES = [SAMPLES / f"synthetic_dh_{n}.csv" for n in ("collar", "survey", "lithology", "assay")]


def _path(up, name):
    return next(i["path"] for i in up["items"] if i["file"] == name)


def body(up, **kw):
    b = {
        "name": "Synthetic drillholes", "crs": "EPSG:31983", "dip_convention": "negative_down",
        "collar": {"path": _path(up, "synthetic_dh_collar.csv"), "hole_id": "HOLE_ID", "x": "EAST", "y": "NORTH", "z": "RL",
                   "total_depth": "MAX_DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "survey": {"path": _path(up, "synthetic_dh_survey.csv"), "hole_id": "HOLE_ID", "depth": "DEPTH", "azimuth": "AZI", "dip": "DIP"},
        "intervals": [
            {"path": _path(up, "synthetic_dh_lithology.csv"), "table": "lithology", "hole_id": "HOLE_ID", "depth_from": "FROM", "depth_to": "TO", "full_coverage": True},
            {"path": _path(up, "synthetic_dh_assay.csv"), "table": "assay", "hole_id": "HOLE_ID", "depth_from": "FROM", "depth_to": "TO", "units": {"Au_ppm": "ppm", "Cu_ppm": "ppm"}},
        ],
    }
    b.update(kw)
    return b


@pytest.fixture
def imported(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=body(up))
    assert r.status_code == 201, r.text
    return r.json(), up


def _balanced_tangential(collar, surveys, td):
    """Independent reference: balanced tangential method (close to minimum curvature for gentle curves)."""
    p = np.array(collar, float)
    rows = sorted(surveys)
    if rows[-1][0] < td:
        rows.append((td, rows[-1][1], rows[-1][2]))
    for (m1, a1, d1), (m2, a2, d2) in zip(rows, rows[1:]):
        def t(a, d):
            a, d = math.radians(a), math.radians(d)
            return np.array([math.cos(d) * math.sin(a), math.cos(d) * math.cos(a), -math.sin(d)])
        p = p + (m2 - m1) / 2 * (t(a1, d1) + t(a2, d2))
    return p


def test_import_conventions_and_desurvey(client, imported):
    ds, _ = imported
    assert ds["kind"] == "boreholes" and ds["feature_count"] == 8
    conv = ds["metadata"]["conventions"]
    assert conv["dip_convention_source"] == "negative_down" and conv["stored_units"] == "m"
    c = pd.read_csv(SAMPLES / "synthetic_dh_collar.csv")
    s = pd.read_csv(SAMPLES / "synthetic_dh_survey.csv")
    for hid in ("SYN-DH-01", "SYN-DH-06"):
        h = client.get(f"/api/datasets/{ds['id']}/boreholes/holes/{hid}").json()
        row = c[c.HOLE_ID == hid].iloc[0]
        assert h["collar"]["z"] == pytest.approx(row.RL)
        # stored dip is positive downward (source -60 -> 60)
        assert all(sv["dip"] > 0 for sv in h["surveys"])
        trace = np.array(h["trace"]["xyz"])
        md = np.array(h["trace"]["md"])
        assert md[-1] == pytest.approx(row.MAX_DEPTH)
        assert trace[-1][2] < row.RL - 0.5 * row.MAX_DEPTH  # the hole goes DOWN
        # path length along the sampled trace ~ total depth (chords slightly shorter than the arc)
        assert np.linalg.norm(np.diff(trace, axis=0), axis=1).sum() == pytest.approx(row.MAX_DEPTH, rel=1e-4)
        # independent balanced-tangential reference within 0.2 m for these gentle curves
        sv = [(r.DEPTH, r.AZI, -r.DIP) for r in s[s.HOLE_ID == hid].itertuples()]
        ref = _balanced_tangential((row.EAST, row.NORTH, row.RL), sv, row.MAX_DEPTH)
        assert np.linalg.norm(trace[-1] - ref) < 0.2


def test_validation_reports_deliberate_issues(client, imported):
    ds, _ = imported
    v = client.get(f"/api/datasets/{ds['id']}/boreholes/validation").json()
    ov = [i for i in v["issues"] if i["rule"] == "overlap"]
    # the duplicate sample 51-53 m overlaps both 50-52 and 52-54 m
    assert len(ov) == 2 and {o["hole_id"] for o in ov} == {"SYN-DH-03"} and {o["table"] for o in ov} == {"assay"}
    gaps = [i for i in v["issues"] if i["rule"] == "gap" and i["table"] == "lithology"]
    assert [(g["hole_id"], g["from"], g["to"]) for g in gaps] == [("SYN-DH-05", 40.0, 45.0)]
    assert v["errors"] == 2  # the two overlapping pairs
    holes = client.get(f"/api/datasets/{ds['id']}/boreholes/holes").json()
    assert len(holes) == 8 and all(h["desurveyed"] for h in holes)
    assert next(h for h in holes if h["hole_id"] == "SYN-DH-03")["issues"]["error"] == 2


def test_derived_layers_and_provenance(client, imported):
    ds, _ = imported
    der = ds["metadata"]["derived"]
    col = client.get(f"/api/datasets/{der['collars']}").json()
    tr = client.get(f"/api/datasets/{der['traces']}").json()
    li = client.get(f"/api/datasets/{der['intervals']['lithology']}").json()
    asy = client.get(f"/api/datasets/{der['intervals']['assay']}").json()
    assert col["feature_count"] == 8 and col["geometry_type"] == "Point"
    assert tr["feature_count"] == 8 and tr["geometry_type"] == "LineString"
    assert li["feature_count"] == len(pd.read_csv(SAMPLES / "synthetic_dh_lithology.csv"))
    assert asy["feature_count"] == len(pd.read_csv(SAMPLES / "synthetic_dh_assay.csv"))
    lin = client.get(f"/api/datasets/{der['traces']}/lineage").json()
    ops = sorted(r["operation"] for r in lin["runs"])
    assert ops == ["borehole.desurvey", "import.boreholes"]
    dsr = next(r for r in lin["runs"] if r["operation"] == "borehole.desurvey")
    assert dsr["parameters"]["method"] == "minimum_curvature"
    # interval midpoints lie on the trace: depth check against the hole detail
    feats = client.get(f"/api/datasets/{der['intervals']['assay']}/features", params={"limit": 5}).json()["features"]
    f0 = feats[0]["properties"]
    h = client.get(f"/api/datasets/{ds['id']}/boreholes/holes/{f0['hole_id']}").json()
    tr_md = np.array(h["trace"]["md"])
    tr_xyz = np.array(h["trace"]["xyz"])
    mid = (f0["depth_from"] + f0["depth_to"]) / 2
    approx = np.array([np.interp(mid, tr_md, tr_xyz[:, k]) for k in range(3)])
    assert np.linalg.norm(approx - [f0["mid_x"], f0["mid_y"], f0["mid_z"]]) < 0.05


def test_depth_units_feet_and_conventions(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}",
                    json=body(up, depth_units="ft", intervals=[], survey=None))
    assert r.status_code == 201, r.text
    h = client.get(f"/api/datasets/{r.json()['id']}/boreholes/holes/SYN-DH-01").json()
    assert h["collar"]["total_depth"] == pytest.approx(240 * 0.3048)
    # no survey: collar azimuth/dip used, reported
    assert any("collar azimuth/dip" in i["message"] for i in h["issues"])


def test_rejects_geographic_crs_and_wrong_columns(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=body(up, crs="EPSG:4326"))
    assert r.status_code == 422 and "projected" in r.text
    b = body(up)
    b["collar"]["x"] = "NOPE"
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=b)
    assert r.status_code == 422 and "NOPE" in r.text


def test_wrong_dip_convention_is_visible(client, project):
    """Declaring the wrong convention makes holes go UP: the hole's end elevation exposes the error."""
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}",
                    json=body(up, dip_convention="positive_down", intervals=[]))
    h = client.get(f"/api/datasets/{r.json()['id']}/boreholes/holes/SYN-DH-01").json()
    assert h["trace"]["xyz"][-1][2] > h["collar"]["z"]


def test_export_and_duplicate(client, project, imported):
    ds, _ = imported
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/datasets/{ds['id']}/boreholes/export").content))
    assert {"collar.csv", "survey.csv", "trace_desurveyed.csv", "lithology.csv", "assay.csv", "README.txt", "crs.wkt"} <= set(z.namelist())
    sv = pd.read_csv(z.open("survey.csv"))
    assert (sv.dip_pos_down > 0).all()
    dup = client.post(f"/api/projects/{project['id']}/duplicate").json()
    full = client.get(f"/api/projects/{dup['id']}").json()
    nb = next(d for d in full["datasets"] if d["kind"] == "boreholes")
    assert nb["id"] != ds["id"]
    holes = client.get(f"/api/datasets/{nb['id']}/boreholes/holes").json()
    assert len(holes) == 8
    h = client.get(f"/api/datasets/{nb['id']}/boreholes/holes/SYN-DH-02").json()
    assert len(h["intervals"]["assay"]) > 10
    cols = client.get(f"/api/datasets/{nb['metadata']['derived']['collars']}").json()
    assert cols["project_id"] == dup["id"]


def test_multi_table_source_checksum_validates(client, project, imported):
    """Regression: the combined checksum of collar/survey/interval tables must not be reported as a mismatch."""
    v = client.get(f"/api/projects/{project['id']}/validate", params={"verify_checksums": True}).json()
    assert not [i for i in v["issues"] if "hecksum" in i["message"]], v["issues"]
