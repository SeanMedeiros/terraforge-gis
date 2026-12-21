"""LAS 3.0 and DLIS (RP66 v1) downhole logs: parsers, cross-check against dlisio, depth placement on the SYNTHETIC
samples, and import through the API."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from terraforge.geology import dlis as D
from terraforge.geology import las3 as L3
from terraforge.geology.welllogs import LasError, depth_offset_hint, inspect_file, read_log

from .conftest import SAMPLES, upload
from .test_boreholes_api import FILES, body
from .test_welllogs import TRUTH, _contact_misfits

LAS3 = SAMPLES / "synthetic_log_syn_dh_02_las3.las"


def _generated_md(hole: str) -> np.ndarray:
    """Depths at which scripts/make_sample_data.py generated the samples (every 0.1 m from 1 m to TD − 2 m)."""
    td = float(pd.read_csv(SAMPLES / "synthetic_dh_collar.csv").set_index("HOLE_ID").loc[hole, "MAX_DEPTH"])
    return np.round(np.arange(1.0, td - 2.0 + 1e-9, 0.1), 3)


def _check_placement(hole: str, md: np.ndarray, curves: dict) -> None:
    exp = _generated_md(hole)
    assert md.size == exp.size and np.abs(md - exp).max() < 1e-4  # every sample at its generated depth
    mis = _contact_misfits(hole, md, curves)  # and the logged contacts at the lithology contacts (noise: 5 % GR)
    assert mis and np.median(mis) < 0.1 and max(mis) < 0.25, mis
DLIS = SAMPLES / "synthetic_log_syn_dh_05.dlis"


# ------------------------------------------------------------------------------------------------ LAS 3.0


def test_las3_sample_data_sets_and_depths():
    t = TRUTH[LAS3.name]["data_sets"]
    sets = {s.data_set: s for s in inspect_file(LAS3)}
    assert set(sets) == {"Log", "Core", "Tops"}
    assert sets["Tops"].refused and "not a measured-depth index" in sets["Tops"].refused
    assert sets["Log"].refused is None and [c.mnemonic for c in sets["Log"].curves] == t["Log"]["curves"]
    assert any("LITH" in w and "text" in w for w in sets["Log"].warnings)
    assert sets["Log"].well["DATE"] == "2026-11-25 10:30"  # a value with a colon
    md, c, *_ = read_log(LAS3, depth_unit=None, depth_offset_m=0, data_set="Log")
    assert md.size == t["Log"]["samples"] and set(c) == set(t["Log"]["curves"])
    _check_placement("SYN-DH-02", md, c)
    md, c, *_ = read_log(LAS3, depth_unit=None, depth_offset_m=0, data_set="Core")
    assert md.size == t["Core"]["samples"] and set(c) == {"CPOR", "CDEN"}
    with pytest.raises(LasError, match="choose a data set"):
        read_log(LAS3, depth_unit=None, depth_offset_m=0)  # two importable data sets
    with pytest.raises(LasError, match="not a measured-depth index"):
        read_log(LAS3, depth_unit=None, depth_offset_m=0, data_set="Tops")


def test_las3_line_syntax():
    it = L3.parse_item("TIME .   12:30:05 : Start of logging {T} | Log_Definition")
    assert (it.mnemonic, it.unit, it.value, it.description, it.format, it.association) == ("TIME", "", "12:30:05", "Start of logging", "T", "Log_Definition")
    it = L3.parse_item("DEPT.M   : Depth {F}")
    assert (it.mnemonic, it.unit, it.value, it.description, it.format) == ("DEPT", "M", "", "Depth", "F")
    it = L3.parse_item("NULL.  -999.25 :")
    assert it.value == "-999.25" and it.unit == ""


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "x.las"
    p.write_text(text)
    return p


HEAD = "~Version\nVERS. 3.0 :\nWRAP. NO :\nDLM. {dlm} :\n~Well\nNULL. -999.25 :\nWELL. A-1 :\n"


def test_las3_delimiters_quotes_runs_and_arrays(tmp_path):
    space = HEAD.format(dlm="SPACE") + ('~Log_Definition\nDEPT.FT : {F}\nNAME. : {S}\nARR[1].ms : {F}\nARR[2].ms : {F}\n'
                                        '~Log_Data | Log_Definition\n10 "a b" 1 2\n11 "c" 3 -999.25\n12 "d" 5 6\n'
                                        '~Log_Definition[2]\nDEPT.FT : {F}\nX.u : {F}\n~Log_Data[2] | Log_Definition[2]\n20 7\n21 8\n')
    p = _write(tmp_path, space)
    sets = {s.data_set: s for s in inspect_file(p)}
    assert set(sets) == {"Log", "Log[2]"}
    md, c, *_ = read_log(p, depth_unit=None, depth_offset_m=0, data_set="Log")
    assert md.tolist() == pytest.approx([3.048, 3.3528, 3.6576]) and np.isnan(c["ARR[2]"][1]) and "NAME" not in c
    _, c2, *_ = read_log(p, depth_unit=None, depth_offset_m=0, data_set="Log[2]")
    assert c2["X"].tolist() == [7.0, 8.0]
    tab = HEAD.format(dlm="TAB") + "~Log_Definition\nDEPT.M : {F}\nGR.API : {F}\n~Log_Data | Log_Definition\n1\t10\n2\t20\n"
    md, c, *_ = read_log(_write(tmp_path, tab), depth_unit=None, depth_offset_m=0)  # one importable data set: no choice needed
    assert c["GR"].tolist() == [10.0, 20.0]
    comma = HEAD.format(dlm="COMMA") + '~Curve\nDEPT.M : {F}\nNOTE. : {S}\nGR.API : {F}\n~ASCII\n1,"x, y",10\n2,z,20\n'
    md, c, *_ = read_log(_write(tmp_path, comma), depth_unit=None, depth_offset_m=0)  # LAS 2 section names in a 3.0 file
    assert c["GR"].tolist() == [10.0, 20.0]


def test_las3_refusals(tmp_path):
    bad_row = HEAD.format(dlm="COMMA") + "~Log_Definition\nDEPT.M : {F}\nGR.API : {F}\n~Log_Data | Log_Definition\n1,10\n2\n"
    with pytest.raises(LasError, match="row of 1 values for 2 channels"):
        inspect_file(_write(tmp_path, bad_row))
    wrap = HEAD.format(dlm="SPACE").replace("WRAP. NO", "WRAP. YES") + "~Log_Definition\nDEPT.M : {F}\n~Log_Data | Log_Definition\n1\n"
    with pytest.raises(LasError, match="wrapped"):
        inspect_file(_write(tmp_path, wrap))
    nodef = HEAD.format(dlm="SPACE") + "~Core_Data | Core_Definition\n1 2\n"
    with pytest.raises(LasError, match="no definition"):
        inspect_file(_write(tmp_path, nodef))
    nounit = HEAD.format(dlm="SPACE") + "~Log_Definition\nDEPT. : {F}\nGR.API : {F}\n~Log_Data | Log_Definition\n1 10\n2 20\n"
    p = _write(tmp_path, nounit)
    with pytest.raises(LasError, match="does not state a depth unit"):
        read_log(p, depth_unit=None, depth_offset_m=0)
    md, *_ = read_log(p, depth_unit="ft", depth_offset_m=0)
    assert md.tolist() == pytest.approx([0.3048, 0.6096])


# ------------------------------------------------------------------------------------------------ DLIS


def test_float_conversions_match_the_worked_values():
    u2 = np.array([0x4C88, 0xB388], dtype=np.uint16)  # FSHORT ±153
    assert D.fshort(u2).tolist() == [153.0, -153.0]
    u4 = np.array([0x42990000, 0xC276A000, 0x42640000], dtype=np.uint32)  # IBM 153, −118.625, 100
    assert D.ibm32(u4).tolist() == [153.0, -118.625, 100.0]
    vax = np.frombuffer(bytes([0x80, 0x40, 0, 0, 0x19, 0xC4, 0, 0]), dtype=">u4")  # VAX F 1.0 and −153.0 as stored
    assert D.vax32(vax).tolist() == [1.0, -153.0]


def test_dlis_sample_frames_parameters_and_depths():
    t = TRUTH[DLIS.name]["data_sets"]
    sets = {s.data_set: s for s in inspect_file(DLIS)}
    assert set(sets) == {"1:MAIN", "1:TENSION"}
    assert sets["1:TENSION"].refused and "TIME" in sets["1:TENSION"].refused
    m = sets["1:MAIN"]
    assert m.format == "DLIS" and m.index_unit == "0.1 in" and m.depth_factor == pytest.approx(0.00254)
    assert [c.mnemonic for c in m.curves] == t["1:MAIN"]["curves"] and any("IMG" in w for w in m.warnings)
    assert m.well["WELL"] == "SYN-DH-05"
    assert depth_offset_hint(m) == {"reference": "RF", "datum_minus_ground_m": pytest.approx(1.2)}
    md, c, *_ = read_log(DLIS, depth_unit=None, depth_offset_m=1.2, data_set="1:MAIN")
    assert md.size == t["1:MAIN"]["samples"]  # depth stored as float32 in 0.1 in, rig floor 1.20 m above the collar
    _check_placement("SYN-DH-05", md, c)
    md0, c0, *_ = read_log(DLIS, depth_unit=None, depth_offset_m=0, data_set="1:MAIN")  # rig floor ignored
    assert min(_contact_misfits("SYN-DH-05", md0, c0)) > 1.0
    with pytest.raises(LasError, match="refusing to reinterpret"):
        read_log(DLIS, depth_unit="m", depth_offset_m=0, data_set="1:MAIN")


def _make(path: Path):
    dw = pytest.importorskip("dliswriter")
    f = dw.DLISFile()
    lf = f.add_logical_file()
    lf.add_origin("O", well_name="W-1")
    n = 300
    d = 100.0 + 0.5 * np.arange(n)
    ch = [lf.add_channel("DEPTH", data=d, units="ft", cast_dtype=np.float64)]
    for k, dt in enumerate([np.int8, np.int16, np.int32, np.uint8, np.uint16, np.uint32, np.float32, np.float64]):
        v = (np.arange(n) % 100 - (50 if np.issubdtype(dt, np.signedinteger) else 0)).astype(dt)
        ch.append(lf.add_channel(f"C{k}", data=v, units="u", cast_dtype=dt))
    ch.append(lf.add_channel("A3", data=np.column_stack([d, -d, d / 2]), dimension=3, units="v", cast_dtype=np.float32))
    lf.add_frame("F", channels=tuple(ch), index_type="BOREHOLE-DEPTH")
    lf2 = f.add_logical_file(fh_identifier="1", fh_sequence_number=2)
    lf2.add_origin("O2", well_name="W-1")
    lf2.add_frame("G", channels=(lf2.add_channel("MD", data=np.arange(50.0), units="m"),
                                  lf2.add_channel("X", data=np.linspace(0, 1, 50), units="")), index_type="BOREHOLE-DEPTH")
    f.write(path, show_progress=False)


def _tif(raw: bytes, chunk: int = 4000) -> bytes:
    out, pos, prev = bytearray(), 0, 0
    while pos < len(raw):
        part = raw[pos: pos + chunk]
        start = len(out)
        out += struct.pack("<III", 0, prev, start + 12 + len(part)) + part
        prev, pos = start, pos + chunk
    start = len(out)
    out += struct.pack("<III", 1, prev, start + 12)
    return bytes(out)


def test_dlis_reader_agrees_with_dlisio(tmp_path):
    dlisio = pytest.importorskip("dlisio")
    from dlisio import dlis

    p = tmp_path / "t.dlis"
    _make(p)
    pt = tmp_path / "t_tif.dlis"
    pt.write_bytes(_tif(p.read_bytes()))
    for path in (p, pt):
        mine = D.read_dlis(path)
        ref = {}
        with dlis.load(str(p)) as files:
            for k, lf in enumerate(files, start=1):
                for fr in lf.frames:
                    cur = fr.curves()
                    ref[f"{k}:{fr.name}"] = (fr.index_type, [(c.name, c.units, c.reprc, list(c.dimension)) for c in fr.channels],
                                             {c.name: np.asarray(cur[c.name], dtype=float) for c in fr.channels})
        assert {f.id for f in mine.frames} == set(ref)
        for f in mine.frames:
            it, chans, vals = ref[f.id]
            assert f.index_type == it and [(c.name, c.units, c.code, c.dimension) for c in f.channels] == chans
            got = D.frame_values(f)
            for name, v in vals.items():
                assert np.array_equal(got[name], v), (f.id, name)
    assert dlisio.__version__


def test_dlis_refusals_and_import_choices(tmp_path):
    with pytest.raises(LasError):
        inspect_file(_write(tmp_path, "not a dlis at all " * 10).rename(tmp_path / "x.dlis"))
    with pytest.raises(LasError, match="TIME"):
        read_log(DLIS, depth_unit=None, depth_offset_m=0, data_set="1:TENSION")
    with pytest.raises(LasError, match="no data set"):
        read_log(DLIS, depth_unit=None, depth_offset_m=0, data_set="9:NOPE")


# ------------------------------------------------------------------------------------------------ API


@pytest.fixture
def bh(client, project):
    up = upload(client, *FILES)
    r = client.post(f"/api/projects/{project['id']}/boreholes/import?upload_id={up['upload_id']}", json=body(up))
    assert r.status_code == 201, r.text
    return r.json()


def test_import_las3_and_dlis_through_the_api(client, project, bh):
    up = upload(client, LAS3, DLIS)
    insp = client.get(f"/api/datasets/{bh['id']}/boreholes/logs/inspect", params={"upload_id": up["upload_id"]})
    assert insp.status_code == 200, insp.text
    files = {f["key"]: f for f in insp.json()["files"]}
    keys = {k.split("/")[-1] for k in files}
    assert keys == {f"{LAS3.name}#Log", f"{LAS3.name}#Core", f"{LAS3.name}#Tops", f"{DLIS.name}#1:MAIN", f"{DLIS.name}#1:TENSION"}
    ok = [f for f in files.values() if f["importable"]]
    assert {f["data_set"] for f in ok} == {"Log", "Core", "1:MAIN"}
    assert all(f["suggested_hole"] == ("SYN-DH-02" if f["format"] == "LAS3" else "SYN-DH-05") for f in ok)
    dl = next(f for f in ok if f["format"] == "DLIS")
    assert dl["depth_reference_hint"]["datum_minus_ground_m"] == pytest.approx(1.2)
    req = [{"path": f["path"], "data_set": f["data_set"], "hole_id": f["suggested_hole"],
            "depth_offset_m": 1.2 if f["format"] == "DLIS" else 0.0} for f in ok]
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                    json={"log_set": "LAS3-DLIS", "files": req})
    assert r.status_code == 201, r.text
    stored = {(m["file"], m["data_set"]): m for m in r.json()["files"]}
    assert stored[(DLIS.name, "1:MAIN")]["curves"] == ["GR", "RES", "DEN", "MAGSUS"]
    assert set(stored[(LAS3.name, "Core")]["curves"]) == {"CPOR", "CDEN"}
    cur = client.get(f"/api/datasets/{bh['id']}/boreholes/holes/SYN-DH-05/logs", params={"mnemonics": "GR"}).json()
    assert cur and cur[0]["mnemonic"] == "GR" and cur[0]["md"][0] == pytest.approx(1.0, abs=1e-4)
    # the same curve twice for one hole in one log set is refused
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                    json={"log_set": "dup", "files": [{**req[0], "hole_id": "SYN-DH-02"},
                                                      {"path": dl["path"], "data_set": "1:MAIN", "hole_id": "SYN-DH-02", "depth_offset_m": 1.2}]}
                    if req[0]["data_set"] == "Log" else
                    {"log_set": "dup", "files": [{"path": dl["path"], "data_set": "1:MAIN", "hole_id": "SYN-DH-02", "depth_offset_m": 1.2},
                                                 {**next(x for x in req if x["data_set"] == "Log")}]})
    assert r.status_code == 422 and "comes from both" in r.text
    # a refused data set cannot be imported
    tens = next(f for f in files.values() if f["data_set"] == "1:TENSION")
    r = client.post(f"/api/datasets/{bh['id']}/boreholes/logs/import", params={"upload_id": up["upload_id"]},
                    json={"log_set": "t", "files": [{"path": tens["path"], "data_set": "1:TENSION", "hole_id": "SYN-DH-05", "depth_offset_m": 0}]})
    assert r.status_code == 422 and "TIME" in r.text
    # a .dlis file uploaded through "Add data" is recognised as a downhole log
    i = client.get(f"/api/uploads/{up['upload_id']}/inspect", params={"path": dl["path"]})
    assert i.status_code == 200 and i.json()["kind"] == "welllog" and "DLIS" in i.json()["driver"]
