"""Bulk edits of drillhole data and reverting holes to earlier revisions (SYNTHETIC drillholes of test_bhedit)."""

from __future__ import annotations

from .test_bhedit import _features, bh  # noqa: F401  (fixture)
from .test_blockmodel import _job


def _state(client, bh, hole):  # noqa: F811
    cur = client.get(f"/api/datasets/{bh['id']}/boreholes/edits", params={"hole_id": hole}).json()
    rev = max([e["revision"] for e in cur], default=0)
    r = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/{hole}/revisions/{rev}").json()
    return r["state"], rev


def _bulk(client, bh, body, reason="test"):  # noqa: F811
    url = f"/api/datasets/{bh['id']}/boreholes/bulk-edit"
    p = client.post(url + "/preview", json=body)
    assert p.status_code == 200, p.text
    p = p.json()
    r = client.post(url, json={**body, "reason": reason, "base_revisions": p["base_revisions"]})
    return p, r


def test_bulk_replace_a_code_in_every_hole(client, project, bh):  # noqa: F811
    holes = [h["hole_id"] for h in client.get(f"/api/datasets/{bh['id']}/boreholes/holes").json()]
    before = {h: _state(client, bh, h)[0]["intervals"]["lithology"] for h in holes}
    n_schist = sum(1 for rows in before.values() for r in rows if r["properties"].get("LITH") == "mica schist")
    holes_schist = sorted(h for h, rows in before.items() if any(r["properties"].get("LITH") == "mica schist" for r in rows))
    body = {"target": "intervals", "table": "lithology",
            "action": {"kind": "replace", "field": "LITH", "old": "mica schist", "value": "mica-schist"}}
    p, r = _bulk(client, bh, body, "Harmonise lithology codes with the logging dictionary")
    assert p["rows_changed"] == n_schist > 0 and p["holes_changed"] == len(holes_schist)
    assert sorted(p["base_revisions"]) == holes_schist
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["holes"] == holes_schist and out["rows_changed"] == n_schist
    for h in holes:
        rows = _state(client, bh, h)[0]["intervals"]["lithology"]
        assert not any(x["properties"].get("LITH") == "mica schist" for x in rows)
        assert len(rows) == len(before[h])  # nothing else changed
    # one history entry per hole, all from the same processing run; the map layer was updated
    hist = client.get(f"/api/datasets/{bh['id']}/boreholes/edits").json()
    runs = {e["run_id"] for e in hist if e["reason"].startswith("Bulk edit:")}
    assert len(runs) == 1 and sum(1 for e in hist if e["reason"].startswith("Bulk edit:")) == len(holes_schist)
    lay = bh["metadata"]["derived"]["intervals"]["lithology"]
    feats = _features(client, lay, holes_schist[0])
    assert any(f["properties"].get("LITH") == "mica-schist" for f in feats)
    assert not any(f["properties"].get("LITH") == "mica schist" for f in feats)
    run = client.get(f"/api/jobs/{runs.pop()}").json()
    assert run["operation"] == "borehole.bulk_edit" and run["parameters"]["rows_changed"] == n_schist


def test_bulk_scale_with_unit_change_and_filter(client, project, bh):  # noqa: F811
    h0 = "SYN-DH-01"
    rows0 = _state(client, bh, h0)[0]["intervals"]["assay"]
    body = {"target": "intervals", "table": "assay", "where": {"field": "Au_ppm", "op": "ge", "value": 0.1},
            "action": {"kind": "scale", "field": "Au_ppm", "factor": 1000, "unit": "ppb"}}
    p, r = _bulk(client, bh, body, "Lab reported ppb")
    assert r.status_code == 200, r.text
    rows1 = _state(client, bh, h0)[0]["intervals"]["assay"]
    for a, b in zip(rows0, rows1):
        v = a["properties"].get("Au_ppm")
        if isinstance(v, (int, float)) and v >= 0.1:
            assert abs(b["properties"]["Au_ppm"] - v * 1000) < 1e-9 * max(1, v * 1000)
        else:
            assert b["properties"].get("Au_ppm") == v
    ds = client.get(f"/api/datasets/{bh['id']}").json()
    au = next(f for f in ds["metadata"]["tables"]["assay"]["fields"] if f["name"] == "Au_ppm")
    assert au["unit"] == "ppb"


def test_bulk_collar_offset_and_delete_intervals(client, project, bh):  # noqa: F811
    holes = ["SYN-DH-01", "SYN-DH-03"]
    z0 = {h: _state(client, bh, h)[0]["collar"]["z"] for h in holes}
    other = _state(client, bh, "SYN-DH-02")[0]["collar"]["z"]
    p, r = _bulk(client, bh, {"target": "collars", "holes": holes, "action": {"kind": "offset", "field": "z", "value": 2.5}},
                 "Datum change: +2.5 m")
    assert r.status_code == 200, r.text
    assert p["holes_changed"] == 2
    for h in holes:
        assert abs(_state(client, bh, h)[0]["collar"]["z"] - (z0[h] + 2.5)) < 1e-9
        d = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/{h}").json()
        assert abs(d["trace"]["xyz"][0][2] - (z0[h] + 2.5)) < 1e-6  # desurveyed again from the new collar
    assert _state(client, bh, "SYN-DH-02")[0]["collar"]["z"] == other
    # delete the assay intervals of one hole that lie below 50 m
    rows = _state(client, bh, "SYN-DH-01")[0]["intervals"]["assay"]
    deep = sum(1 for x in rows if x["from"] >= 50)
    p, r = _bulk(client, bh, {"target": "intervals", "table": "assay", "holes": ["SYN-DH-01"],
                             "where": {"field": "from", "op": "ge", "value": 50}, "action": {"kind": "delete"}}, "Below the ore zone: not assayed")
    assert r.status_code == 200, r.text
    assert p["rows_deleted"] == deep > 0
    assert len(_state(client, bh, "SYN-DH-01")[0]["intervals"]["assay"]) == len(rows) - deep


def test_bulk_conflict_and_refusals(client, project, bh):  # noqa: F811
    url = f"/api/datasets/{bh['id']}/boreholes/bulk-edit"
    body = {"target": "intervals", "table": "lithology", "action": {"kind": "set", "field": "checked", "value": "yes"}}
    p = client.post(url + "/preview", json=body).json()
    # someone edits one hole after the preview: nothing is applied
    h = "SYN-DH-02"
    st, rev = _state(client, bh, h)
    assert client.patch(f"/api/datasets/{bh['id']}/boreholes/holes/{h}", json={"reason": "meanwhile", "base_revision": rev,
                                                                                 "collar": st["collar"] | {"z": st["collar"]["z"] + 1}}).status_code == 200
    r = client.post(url, json={**body, "reason": "flag", "base_revisions": p["base_revisions"]})
    assert r.status_code == 409 and h in r.text
    assert not any("checked" in x["properties"] for x in _state(client, bh, "SYN-DH-01")[0]["intervals"]["lithology"])
    assert client.post(url, json={**body, "reason": "flag"}).status_code == 422  # no preview
    assert client.post(url, json={**body, "reason": "", "base_revisions": p["base_revisions"]}).status_code == 422
    bad = [({"target": "collars", "action": {"kind": "delete"}}, 422),
           ({"target": "intervals", "table": "nope", "action": {"kind": "clear", "field": "LITH"}}, 422),
           ({"target": "intervals", "table": "lithology", "holes": ["NOPE"], "action": {"kind": "clear", "field": "LITH"}}, 422),
           ({"target": "intervals", "table": "assay", "action": {"kind": "scale", "field": "Au_ppm", "factor": 0}}, 422),
           ({"target": "collars", "action": {"kind": "set", "field": "z", "value": "high"}}, 422)]
    for b, code in bad:
        rr = client.post(url + "/preview", json=b)
        assert rr.status_code == code, (b, rr.text)
    job = _job(client, project, "borehole.composite", {"boreholes": bh["id"]},
               {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}], "length": 4})
    assert job["status"] == "succeeded"
    rr = client.post(url + "/preview", json={"target": "intervals", "table": "comp_4m", "action": {"kind": "clear", "field": "Au_ppm"}})
    assert rr.status_code == 422 and "derived" in rr.text


def test_revert_updates_deletion_and_creation(client, project, bh):  # noqa: F811
    h = "SYN-DH-03"
    orig, rev0 = _state(client, bh, h)
    assert rev0 == 0
    url = f"/api/datasets/{bh['id']}/boreholes/holes/{h}"
    assert client.patch(url, json={"reason": "RL fix", "base_revision": 0, "collar": orig["collar"] | {"z": orig["collar"]["z"] + 3}}).status_code == 200
    lith = orig["intervals"]["lithology"]
    assert client.patch(url, json={"reason": "relog", "base_revision": 1, "intervals": {"lithology": lith[1:], "assay": []}}).status_code == 200
    s1 = client.get(url + "/revisions/1").json()["state"]
    assert s1["collar"]["z"] == orig["collar"]["z"] + 3 and s1["intervals"]["lithology"] == lith  # revision 1: only the collar
    # revert to the import state, recorded as revision 3
    r = client.post(url + "/revert", json={"revision": 0, "reason": "Corrections were wrong", "base_revision": 2})
    assert r.status_code == 200, r.text
    assert r.json()["revision"] == 3
    now, rev = _state(client, bh, h)
    assert rev == 3 and now == orig
    hist = client.get(f"/api/datasets/{bh['id']}/boreholes/edits", params={"hole_id": h}).json()
    assert hist[0]["reason"].startswith("Reverted to revision 0:") and len(hist) == 3  # history kept
    # only what differed was written: collar and the two interval tables, not the unchanged surveys
    assert set(hist[0]["after"]) == {"collar", "intervals"} and set(hist[0]["after"]["intervals"]) <= {"lithology", "assay"}
    # reverting to the current revision is refused
    r = client.post(url + "/revert", json={"revision": 3, "reason": "no-op", "base_revision": 3})
    assert r.status_code == 422
    assert client.post(url + "/revert", json={"revision": 0, "reason": "again", "base_revision": 2}).status_code == 409
    # deleted, then reverted: the hole comes back as it was
    assert client.delete(url, params={"reason": "duplicate?", "base_revision": 3}).status_code == 200
    assert client.get(url).status_code == 404
    r = client.post(url + "/revert", json={"revision": 3, "reason": "It was not a duplicate", "base_revision": 4})
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "create"
    assert _state(client, bh, h) == (orig, 5)
    assert any(f["properties"].get("hole_id") == h for f in _features(client, bh["metadata"]["derived"]["collars"], h))
    # a hole created in the app, reverted to revision 0, is deleted
    new = {"hole_id": "NEW-1", "reason": "infill hole", "collar": {"x": orig["collar"]["x"] + 50, "y": orig["collar"]["y"],
                                                                   "z": 100, "total_depth": 30, "azimuth": 0, "dip": 90}}
    assert client.post(f"/api/datasets/{bh['id']}/boreholes/holes", json=new).status_code == 201
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/holes/NEW-1/revert", json={"revision": 0, "reason": "entered by mistake", "base_revision": 1})
    assert r.status_code == 200, r.text
    assert r.json()["action"] == "delete"
    assert client.get(f"/api/datasets/{bh['id']}/boreholes/holes/NEW-1").status_code == 404
    assert client.get(f"/api/datasets/{bh['id']}/boreholes/holes/NEW-1/revisions/0").json()["state"] is None
