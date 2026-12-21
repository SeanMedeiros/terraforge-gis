"""LAS downhole logs: reader conventions, depth alignment with the lithology log, API, export, duplication."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from terraforge.geology.welllogs import LasError, inspect_las, match_hole, read_log, resample_regular

from .conftest import SAMPLES, upload
from .test_boreholes_api import FILES, body

LAS = {h: SAMPLES / f"synthetic_log_syn_dh_{h}.las" for h in ("01", "03", "04", "06")}
TRUTH = json.loads((SAMPLES / "synthetic_dh_logs_truth.json").read_text())["files"]
LITH = pd.read_csv(SAMPLES / "synthetic_dh_lithology.csv")
ASSAY = pd.read_csv(SAMPLES / "synthetic_dh_assay.csv")
# rock properties used by scripts/make_sample_data.py (GR API, log10 RES, DEN g/cm3, MAGSUS 1E-3 SI)
PETRO = {"soil": (40, 50, 1.80, 0.1), "quartzite": (25, 3000, 2.65, 0.02), "quartz schist": (45, 1500, 2.68, 0.05),
         "mica schist": (110, 400, 2.75, 0.3), "metabasalt": (20, 800, 2.95, 15.0), "chlorite schist": (35, 250, 2.85, 3.0),
         "biotite granite": (180, 2500, 2.63, 0.5), "aplite": (220, 4000, 2.60, 0.1)}
CURVE = {"GR": (0, 40.0), "DEN": (2, 0.06)}  # property index, minimum contrast used for picking contacts


def _contact_misfits(hole: str, md: np.ndarray, curves: dict) -> list[float]:
    """For each lithology contact with a clear contrast in GR or DEN, distance from the logged contact to the point
    where the curve crosses the mid value between the two rocks (a symmetric tool response crosses at the contact).
    Contacts within 3 m of sulphide (Au > 0.5 ppm) intervals are skipped: the alteration signal overprints them."""
    li = LITH[LITH.HOLE_ID == hole].sort_values("FROM").reset_index(drop=True)
    min_ = ASSAY[(ASSAY.HOLE_ID == hole) & (ASSAY.Au_ppm > 0.5)]
    out = []
    for k in range(1, len(li)):
        a, b = li.iloc[k - 1], li.iloc[k]
        c = b.FROM
        if a.TO != c or c < 3 or c > md[-1] - 3 or (b.TO - c) < 2 or (a.TO - a.FROM) < 2:
            continue
        if ((min_.FROM < c + 3) & (min_.TO > c - 3)).any():
            continue
        for name, (pi, contrast) in CURVE.items():
            pa, pb = PETRO[a.LITH][pi], PETRO[b.LITH][pi]
            if abs(pa - pb) < contrast:
                continue
            w = (md > c - 1.5) & (md < c + 1.5)
            x, v = md[w], np.convolve(curves[name][w], np.ones(5) / 5, mode="same")  # suppress noise
            mid = (pa + pb) / 2
            sg = np.sign(v[2:-2] - mid)
            idx = np.nonzero(np.diff(sg))[0]
            if idx.size:
                i = idx[np.argmin(np.abs(x[2:-2][idx] - c))] + 2
                out.append(abs(x[i] + (mid - v[i]) * (x[i + 1] - x[i]) / (v[i + 1] - v[i]) - c))
            break
    return out


# ------------------------------------------------------------------------------------------------- reader
def test_units_order_nulls_and_offset():
    md, c, s, w = read_log(LAS["04"], depth_unit=None, depth_offset_m=0)
    assert s.depth_unit == "ft" and any("upward" in x for x in w)
    assert np.all(np.diff(md) > 0)
    assert md[0] == pytest.approx(1.0, abs=1e-4) and md.size == TRUTH["synthetic_log_syn_dh_04.las"]["samples"]
    assert np.allclose(np.diff(md), 0.1, atol=1e-4)  # 0.328084 ft steps -> 0.1 m

    md, c, s, w = read_log(LAS["03"], depth_unit=None, depth_offset_m=0)
    nul = md[np.isnan(c["RES"])]
    assert nul[0] == pytest.approx(60.0) and nul[-1] == pytest.approx(62.5) and not np.isnan(c["GR"]).any()

    md6, *_ = read_log(LAS["06"], depth_unit=None, depth_offset_m=0.8)
    assert md6[0] == pytest.approx(1.0, abs=1e-6)
    # extra null values are honoured; common sentinels are not assumed
    md, c, *_ = read_log(LAS["01"], depth_unit=None, depth_offset_m=0, curves=["GR"], extra_nulls=[float(np.round(read_log(LAS["01"], depth_unit=None, depth_offset_m=0)[1]["GR"][0], 2))])
    assert set(c) == {"GR"} and np.isnan(c["GR"][0])


def test_reader_refusals(tmp_path):
    with pytest.raises(LasError, match="refusing to reinterpret"):
        read_log(LAS["04"], depth_unit="m", depth_offset_m=0)
    with pytest.raises(LasError, match="not in file"):
        read_log(LAS["01"], depth_unit=None, depth_offset_m=0, curves=["NOPE"])
    hdr = "~V\nVERS. 2.0 :\nWRAP. NO :\n~W\nSTRT.{u} 1 :\nSTOP.{u} 3 :\nSTEP.{u} 1 :\nNULL. -999.25 :\nWELL. X :\n~C\n{i}.{u} :\nGR.API :\n~A\n1 10\n2 -999.25\n3 30\n"
    tvd = tmp_path / "tvd.las"
    tvd.write_text(hdr.format(u="M", i="TVD"))
    with pytest.raises(LasError, match="not measured depth"):
        read_log(tvd, depth_unit=None, depth_offset_m=0)
    nounit = tmp_path / "nounit.las"
    nounit.write_text(hdr.format(u="", i="DEPT"))
    with pytest.raises(LasError, match="does not state a depth unit"):
        read_log(nounit, depth_unit=None, depth_offset_m=0)
    md, c, *_ = read_log(nounit, depth_unit="ft", depth_offset_m=0)
    assert md.tolist() == pytest.approx([0.3048, 0.6096, 0.9144]) and np.isnan(c["GR"][1])
    v3 = tmp_path / "v3.las"
    v3.write_text("~VERSION\nVERS. 3.0 :\nWRAP. NO :\nDLM. SPACE :\n")  # LAS 3.0 without any data section
    with pytest.raises(LasError, match="no data sections"):
        read_log(v3, depth_unit=None, depth_offset_m=0)
    junk = tmp_path / "junk.las"
    junk.write_bytes(b"\x00\x01binary")
    with pytest.raises(LasError):
        inspect_las(junk)
    md, *_, w = read_log(nounit, depth_unit="m", depth_offset_m=1.5)
    assert md.tolist() == pytest.approx([0.5, 1.5]) and any("above the collar" in x for x in w)


def test_hole_matching_and_resampling():
    holes = [f"SYN-DH-{i:02d}" for i in range(1, 9)]
    assert match_hole(inspect_las(LAS["04"]), holes)[0] == "SYN-DH-04"
    assert match_hole(inspect_las(LAS["06"]), holes)[0] == "SYN-DH-06"
    assert match_hole(inspect_las(LAS["06"]), ["OTHER"])[0] is None
    md = np.arange(0, 10, 0.1)
    v = md.copy()
    v[20:30] = np.nan
    x, m = resample_regular(md, v, 1.0)
    assert x[:3].tolist() == pytest.approx([0.5, 1.5, 2.5]) and np.isnan(m[2]) and m[5] == pytest.approx(5.45)


def test_depths_align_with_lithology_contacts():
    """Scientific check: GR contacts fall on the logged lithology contacts only with the correct depth handling."""
    for h, offset in (("01", 0.0), ("04", 0.0), ("06", 0.8)):
        hole = TRUTH[f"synthetic_log_syn_dh_{h}.las"]["hole_id"]
        md, c, *_ = read_log(LAS[h], depth_unit=None, depth_offset_m=offset)
        mis = _contact_misfits(hole, md, c)
        assert len(mis) >= 2, hole
        assert max(mis) < 0.15, (hole, mis)
    md, c, *_ = read_log(LAS["06"], depth_unit=None, depth_offset_m=0.0)  # wrong datum: 0.8 m shift appears
    mis = _contact_misfits("SYN-DH-06", md, c)
    assert np.median(mis) == pytest.approx(0.8, abs=0.15)


# ---------------------------------------------------------------------------------------------------- API
@pytest.fixture
def bh(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=body(up))
    assert r.status_code == 201, r.text
    return r.json()


def _import(client, bh, offsets=None, log_set="WL-2026-01", **kw):
    up = upload(client, *LAS.values())
    insp = client.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": up["upload_id"]})
    assert insp.status_code == 200, insp.text
    files = [{"path": f["path"], "hole_id": f["suggested_hole"], "depth_offset_m": (offsets or {}).get(f["suggested_hole"], 0.0)}
             for f in insp.json()["files"]]
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                    json={"log_set": log_set, "files": files, **kw})
    return insp.json(), r, up


def test_inspect_import_query_export(client, project, bh):
    insp, r, _ = _import(client, bh, offsets={"SYN-DH-06": 0.8})
    assert r.status_code == 201, r.text
    by = {f["file"]: f for f in insp["files"]}
    assert {f["suggested_hole"] for f in insp["files"]} == {"SYN-DH-01", "SYN-DH-03", "SYN-DH-04", "SYN-DH-06"}
    assert by["synthetic_log_syn_dh_06.las"]["depth_reference_hint"] == {"reference": "RF", "datum_minus_ground_m": 0.8}
    assert by["synthetic_log_syn_dh_04.las"]["depth_unit"] == "ft"
    res = r.json()
    f4 = next(f for f in res["files"] if f["hole_id"] == "SYN-DH-04")
    assert f4["depth_unit_source"] == "ft" and len(f4["sha256"]) == 64 and f4["md_range_m"][0] == pytest.approx(1.0, abs=1e-3)

    cat = client.get(f"/api/datasets/{bh['id']}/boreholes/logs").json()
    assert len(cat["curves"]) == 16 and set(cat["log_sets"]) == {"WL-2026-01"}
    logs = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-03/logs", params={"mnemonics": "RES"}).json()
    assert len(logs) == 1 and logs[0]["unit"] == "OHMM"
    i60 = logs[0]["md"].index(60.0)
    assert logs[0]["value"][i60] is None and logs[0]["value"][i60 - 1] is not None  # NaN -> null in JSON
    coarse = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-03/logs", params={"mnemonics": "GR", "step": 1}).json()[0]
    assert coarse["resampled_step_m"] == 1 and len(coarse["md"]) < len(logs[0]["md"]) / 8
    detail = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-06").json()
    assert {x["mnemonic"] for x in detail["logs"]} == {"GR", "RES", "DEN", "MAGSUS"}

    # provenance: run with the per-file depth handling and checksums
    run = client.get(f"/api/jobs/{res['run_id']}").json()
    stored = {f["hole_id"]: f for f in run["parameters"]["files_stored"]}
    assert run["operation"] == "import.las_logs" and stored["SYN-DH-06"]["depth_offset_m"] == 0.8

    # export: canonical CSV + LAS (metres from collar) and the untouched originals
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/datasets/{bh['id']}/boreholes/export").content))
    names = z.namelist()
    assert "logs/WL-2026-01/SYN-DH-04.csv" in names and "logs/WL-2026-01/original/synthetic_log_syn_dh_04.las" in names
    df = pd.read_csv(z.open("logs/WL-2026-01/SYN-DH-04.csv"))
    assert df.md_m.iloc[0] == pytest.approx(1.0, abs=1e-3) and set(df.columns) == {"md_m", "GR", "RES", "DEN", "MAGSUS"}
    import lasio

    exp = lasio.read(z.read("logs/WL-2026-01/SYN-DH-06.las").decode())
    assert exp.curves[0].unit == "M" and exp.index[0] == pytest.approx(1.0, abs=1e-3)
    assert z.read("logs/WL-2026-01/original/synthetic_log_syn_dh_06.las") == LAS["06"].read_bytes()


def test_import_rules(client, project, bh):
    _, r, _ = _import(client, bh)
    assert r.status_code == 201
    # a DH-06 offset of 0 contradicts the header: imported, but flagged
    f6 = next(f for f in r.json()["files"] if f["hole_id"] == "SYN-DH-06")
    assert any("0.8 m above ground" in w for w in f6["warnings"])
    _, r2, _ = _import(client, bh)
    assert r2.status_code == 422 and "already exists" in r2.text
    _, r3, _ = _import(client, bh, offsets={"SYN-DH-06": 0.8}, replace=True)
    assert r3.status_code == 201
    cat = client.get(f"/api/datasets/{bh['id']}/boreholes/logs").json()
    assert len(cat["curves"]) == 16  # replaced, not duplicated
    up = upload(client, LAS["01"])
    path = client.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": up["upload_id"]}).json()["files"][0]["path"]
    for bad, msg in (({"hole_id": "NOPE", "depth_offset_m": 0}, "not in this dataset"),
                     ({"hole_id": "SYN-DH-01", "depth_offset_m": 0, "depth_unit": "ft"}, "refusing to reinterpret"),
                     ({"hole_id": "SYN-DH-01"}, "")):
        r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                        json={"log_set": "x", "files": [{"path": path, **bad}]})
        assert r.status_code == 422 and msg in r.text, r.text  # depth_offset_m is required: no silent default
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                    json={"log_set": "../etc", "files": [{"path": path, "hole_id": "SYN-DH-01", "depth_offset_m": 0}]})
    assert r.status_code == 422
    # the general import wizard explains instead of failing obscurely
    item = next(i for i in up["items"] if i["file"] == "synthetic_log_syn_dh_01.las")
    assert item["kind"] == "welllog"
    r = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}", json={"path": item["path"]})
    assert r.status_code == 422 and "downhole log" in r.text
    # delete a set
    assert client.delete(f"/api/datasets/{bh['id']}/boreholes/logs/WL-2026-01").status_code == 204
    assert client.get(f"/api/datasets/{bh['id']}/boreholes/logs").json() == {"log_sets": {}, "curves": []}
    assert client.delete(f"/api/datasets/{bh['id']}/boreholes/logs/WL-2026-01").status_code == 404


def test_duplicate_project_copies_logs(client, project, bh):
    _import(client, bh, offsets={"SYN-DH-06": 0.8})
    dup = client.post(f"/api/projects/{project['id']}/duplicate").json()
    nb = next(d for d in client.get(f"/api/projects/{dup['id']}").json()["datasets"] if d["kind"] == "boreholes")
    cat = client.get(f"/api/datasets/{nb['id']}/boreholes/logs").json()
    assert len(cat["curves"]) == 16
    a = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-01/logs", params={"mnemonics": "GR"}).json()[0]
    b = client.get(f"/api/datasets/{nb['id']}/boreholes/holes/SYN-DH-01/logs", params={"mnemonics": "GR"}).json()[0]
    assert a["value"] == b["value"] and a["md"] == b["md"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/datasets/{nb['id']}/boreholes/export").content))
    assert "logs/WL-2026-01/original/synthetic_log_syn_dh_01.las" in z.namelist()


def test_sample_truth_is_consistent():
    for name, t in TRUTH.items():
        if "format" in t:  # LAS 3.0 / DLIS samples: tests/test_las3_dlis.py
            continue
        s = inspect_las(SAMPLES / name)
        assert s.n_samples == t["samples"] and s.depth_unit == t["depth_unit"]
        assert "SYNTHETIC" in s.other
    assert Path(LAS["01"]).exists()


def test_logs_in_cross_section(client, project, bh):
    """Log samples are placed along the desurveyed hole: every point lies on the projected trace at its MD."""
    _import(client, bh, offsets={"SYN-DH-06": 0.8})
    collar = pd.read_csv(SAMPLES / "synthetic_dh_collar.csv").set_index("HOLE_ID").loc["SYN-DH-03"]
    x0, y0 = float(collar.EAST), float(collar.NORTH)
    body_ = {"name": "logs", "crs": "EPSG:31983", "line_crs": "EPSG:31983", "line": [[x0 + 150, y0 - 150], [x0 - 250, y0 + 150]],
             "width": 150, "settings": {"borehole_dataset_ids": [bh["id"]], "log_curve": "RES"}}
    sec = client.post(f"/api/projects/{project['id']}/sections", json=body_)
    assert sec.status_code == 201, sec.text
    d = client.get(f"/api/sections/{sec.json()['id']}/data").json()
    h = next(x for x in d["boreholes"] if x["hole_id"] == "SYN-DH-03")
    lg = h["log"]
    assert lg["mnemonic"] == "RES" and lg["unit"] == "OHMM" and lg["step_m"] == 1.0
    pts = np.array(lg["points"])
    tr = np.array([[p[0], p[1]] for p in h["trace"]])
    md_tr = np.array(h["md"])
    for dd, z, v, md in pts[:: max(1, len(pts) // 25)]:
        assert dd == pytest.approx(np.interp(md, md_tr, tr[:, 0]), abs=0.6)
        assert z == pytest.approx(np.interp(md, md_tr, tr[:, 1]), abs=0.6)
    # the null interval 60-62.5 m has no 1 m block with data except the partly covered edges
    mds = pts[:, 3]
    assert not ((mds > 60.6) & (mds < 62.4)).any()
    assert np.all(pts[:, 3] <= h["total_depth"])
    # holes without the curve get no log; a curve that no hole has is reported
    assert all("log" not in x for x in d["boreholes"] if x["hole_id"] not in ("SYN-DH-01", "SYN-DH-03", "SYN-DH-04", "SYN-DH-06"))
    r = client.patch(f"/api/sections/{sec.json()['id']}", json={"settings": {**body_["settings"], "log_curve": "NOPE"}})
    assert r.status_code == 200
    d = client.get(f"/api/sections/{sec.json()['id']}/data").json()
    assert any("No drillhole in the corridor has a NOPE log" in w for w in d["warnings"])
