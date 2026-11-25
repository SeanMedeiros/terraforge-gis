"""Drillhole editing: corrections re-desurvey and revalidate the hole, update derived layers in place, keep history."""

from __future__ import annotations

import io
import json
import zipfile

import numpy as np
import pytest

from .conftest import upload
from .test_boreholes_api import FILES, body
from .test_welllogs import LAS


@pytest.fixture
def bh(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=body(up))
    assert r.status_code == 201, r.text
    return r.json()


def _features(client, ds_id, hole):
    feats, off = [], 0
    while True:
        page = client.get(f"/api/datasets/{ds_id}/features", params={"limit": 1000, "offset": off, "geometry": True}).json()
        feats += [f for f in page["features"] if f["properties"].get("hole_id") == hole]
        if len(page["features"]) < 1000:
            return feats
        off += 1000


def _hole(client, bh, h):
    return client.get(f"/api/datasets/{bh['id']}/boreholes/holes/{h}").json()


def test_collar_edit_redesurveys_and_updates_layers(client, project, bh):
    der = bh["metadata"]["derived"]
    before = _hole(client, bh, "SYN-DH-02")
    n_collars = client.get(f"/api/datasets/{der['collars']}").json()["feature_count"]
    c = before["collar"]
    r = client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-02", json={
        "reason": "RL re-surveyed with DGPS (+2.35 m)", "base_revision": 0,
        "collar": {**{k: c[k] for k in ("x", "y", "total_depth", "azimuth", "dip")}, "z": c["z"] + 2.35}})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["revision"] == 1 and res["data_status"] == "corrected" and set(res["updated_layers"]) >= {der["collars"], der["traces"]}
    after = _hole(client, bh, "SYN-DH-02")
    assert after["revision"] == 1
    # the whole trace moves up by exactly 2.35 m; plan position unchanged
    a, b = np.array(before["trace"]["xyz"]), np.array(after["trace"]["xyz"])
    assert np.allclose(b[:, 2] - a[:, 2], 2.35, atol=1e-3) and np.allclose(a[:, :2], b[:, :2], atol=1e-3)
    col = _features(client, der["collars"], "SYN-DH-02")
    assert len(col) == 1 and col[0]["properties"]["elevation"] == pytest.approx(c["z"] + 2.35)
    assert col[0]["properties"]["DRILL_TYPE"] == "DD"  # source attributes survive the edit
    assert client.get(f"/api/datasets/{der['collars']}").json()["feature_count"] == n_collars
    lith = _features(client, der["intervals"]["lithology"], "SYN-DH-02")
    assert lith and all("mid_z" in f["properties"] for f in lith)
    hist = client.get(f"/api/datasets/{bh['id']}/boreholes/edits", params={"hole_id": "SYN-DH-02"}).json()
    assert hist[0]["before"]["collar"]["z"] == pytest.approx(c["z"]) and hist[0]["after"]["collar"]["z"] == pytest.approx(c["z"] + 2.35)
    assert hist[0]["reason"].startswith("RL re-surveyed") and hist[0]["user"] == "local"
    run = client.get(f"/api/jobs/{res['run_id']}").json()
    assert run["operation"] == "borehole.edit" and der["collars"] in run["output_dataset_ids"]
    # stale revision -> conflict, nothing changed
    r = client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-02", json={"reason": "x again", "base_revision": 0, "collar": after["collar"]})
    assert r.status_code == 409


def test_interval_edits_fix_validation(client, project, bh):
    v0 = client.get(f"/api/datasets/{bh['id']}/boreholes/validation").json()
    assert any(i["hole_id"] == "SYN-DH-05" and i["rule"] == "gap" for i in v0["issues"])
    h5 = _hole(client, bh, "SYN-DH-05")
    lith = h5["intervals"]["lithology"]
    gap_to = next(r["from"] for r in lith if r["from"] > 40)
    rows = lith + [{"from": 40.0, "to": gap_to, "properties": {"LITH": "quartzite", "UNIT": "Pms", "note": "relogged core"}}]
    r = client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-05", json={
        "reason": "Core box 40-45 m relogged", "base_revision": 0, "intervals": {"lithology": rows}})
    assert r.status_code == 200, r.text
    v1 = client.get(f"/api/datasets/{bh['id']}/boreholes/validation").json()
    assert not any(i["hole_id"] == "SYN-DH-05" and i["rule"] == "gap" for i in v1["issues"])
    assert sum(1 for i in v1["issues"] if i["hole_id"] != "SYN-DH-05") == sum(1 for i in v0["issues"] if i["hole_id"] != "SYN-DH-05")
    feats = _features(client, bh["metadata"]["derived"]["intervals"]["lithology"], "SYN-DH-05")
    assert any(f["properties"]["depth_from"] == 40.0 and f["properties"].get("note") == "relogged core" for f in feats)
    h5e = client.get(f"/api/datasets/{bh['id']}/boreholes/edits", params={"hole_id": "SYN-DH-05"}).json()[0]
    assert set(h5e["before"]) == set(h5e["after"]) == {"intervals"}  # only what changed is recorded
    assert len(h5e["after"]["intervals"]["lithology"]) == len(h5e["before"]["intervals"]["lithology"]) + 1
    lay = client.get(f"/api/datasets/{bh['metadata']['derived']['intervals']['lithology']}").json()
    assert "note" in {f["name"] for f in lay["metadata"]["fields"]}

    # the deliberate duplicate assay in SYN-DH-03 overlaps the samples on both sides (two overlap errors)
    h3 = _hole(client, bh, "SYN-DH-03")
    keep = [r for r in h3["intervals"]["assay"] if r["properties"].get("SAMPLE") != "SYN-DH-03-DUP"]
    assert len(keep) == len(h3["intervals"]["assay"]) - 1
    r = client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-03", json={
        "reason": "Duplicate sample removed (lab QA/QC)", "base_revision": 0, "intervals": {"assay": keep}})
    assert r.status_code == 200
    v2 = client.get(f"/api/datasets/{bh['id']}/boreholes/validation").json()
    assert v1["errors"] == 2 and v2["errors"] == 0
    assert not any(i["hole_id"] == "SYN-DH-03" and i["rule"] == "overlap" for i in v2["issues"])

    # originals untouched: checksums still verify
    val = client.get(f"/api/projects/{project['id']}/validate", params={"verify_checksums": True}).json()
    assert not [i for i in val["issues"] if "hecksum" in i["message"]]


def test_edit_refusals(client, bh):
    h = _hole(client, bh, "SYN-DH-01")
    url = f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-01"
    for payload, code, msg in (
        ({"surveys": [{"depth": 0, "azimuth": 10, "dip": 60}, {"depth": 0, "azimuth": 12, "dip": 61}]}, 422, "Two survey stations"),
        ({"intervals": {"lithology": [{"from": 10, "to": 5, "properties": {}}]}}, 422, "invalid interval"),
        ({"intervals": {"nope": []}}, 422, "Unknown interval table"),
        ({"collar": {**h["collar"], "dip": 120}}, 422, ""),
        ({}, 422, "Nothing to change"),
    ):
        r = client.patch(url, json={"reason": "test", "base_revision": 0, **payload})
        assert r.status_code == code and msg in r.text, (payload, r.text)
    assert client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/NOPE", json={"reason": "x y", "base_revision": 0, "collar": h["collar"]}).status_code == 404
    assert client.patch(url, json={"base_revision": 0, "collar": h["collar"]}).status_code == 422  # a reason is required
    assert _hole(client, bh, "SYN-DH-01")["revision"] == 0  # refused edits leave no trace
    assert client.get(f"/api/datasets/{bh['id']}/boreholes/edits").json() == []


def test_create_and_delete_hole(client, project, bh):
    der = bh["metadata"]["derived"]
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/holes", json={
        "hole_id": "SYN-DH-09", "reason": "Infill hole drilled after the import",
        "collar": {"x": 604000, "y": 7795000, "z": 950, "total_depth": 120, "azimuth": 300, "dip": 60, "properties": {"DRILL_TYPE": "RC"}},
        "surveys": [{"depth": 0, "azimuth": 300, "dip": 60}, {"depth": 60, "azimuth": 302, "dip": 58}],
        "intervals": {"lithology": [{"from": 0, "to": 3, "properties": {"LITH": "soil"}}, {"from": 3, "to": 120, "properties": {"LITH": "mica schist"}}]}})
    assert r.status_code == 201, r.text
    assert r.json()["action"] == "create" and r.json()["revision"] == 1
    holes = {h["hole_id"] for h in client.get(f"/api/datasets/{bh['id']}/boreholes/holes").json()}
    assert "SYN-DH-09" in holes and len(holes) == 9
    assert len(_features(client, der["traces"], "SYN-DH-09")) == 1 and len(_features(client, der["intervals"]["lithology"], "SYN-DH-09")) == 2
    assert client.post(f"/api/datasets/{bh['id']}/boreholes/holes", json={
        "hole_id": "SYN-DH-09", "reason": "dup", "collar": {"x": 0, "y": 0, "z": 0, "total_depth": 1}}).status_code == 409

    # logs of a deleted hole go with it; the history keeps the full snapshot
    up = upload(client, LAS["01"])
    path = client.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": up["upload_id"]}).json()["files"][0]["path"]
    client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                json={"log_set": "wl", "files": [{"path": path, "hole_id": "SYN-DH-01", "depth_offset_m": 0}]}).raise_for_status()
    r = client.delete(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-01", params={"reason": "Duplicate collar entry", "base_revision": 1})
    assert r.status_code == 409
    r = client.delete(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-01", params={"reason": "Duplicate collar entry", "base_revision": 0})
    assert r.status_code == 200, r.text
    assert not _features(client, der["collars"], "SYN-DH-01") and not _features(client, der["traces"], "SYN-DH-01")
    assert client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-01").status_code == 404
    assert not [c for c in client.get(f"/api/datasets/{bh['id']}/boreholes/logs").json()["curves"] if c["hole_id"] == "SYN-DH-01"]
    hist = client.get(f"/api/datasets/{bh['id']}/boreholes/edits", params={"hole_id": "SYN-DH-01"}).json()[0]
    assert hist["action"] == "delete" and hist["before"]["logs_deleted"] == 4 and len(hist["before"]["surveys"]) > 1
    assert not any(i["hole_id"] == "SYN-DH-01" for i in client.get(f"/api/datasets/{bh['id']}/boreholes/validation").json()["issues"])

    # export carries the history; duplication too
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/datasets/{bh['id']}/boreholes/export").content))
    edits = json.loads(z.read("edits.json"))
    assert {e["action"] for e in edits} == {"create", "delete"}
    dup = client.post(f"/api/projects/{project['id']}/duplicate").json()
    nb = next(d for d in client.get(f"/api/projects/{dup['id']}").json()["datasets"] if d["kind"] == "boreholes")
    assert len(client.get(f"/api/datasets/{nb['id']}/boreholes/edits").json()) == 2
    assert nb["data_status"] == "corrected"
