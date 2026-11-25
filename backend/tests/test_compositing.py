"""Downhole compositing: hand-computed cases, residual rules, detection limits, capping, density weighting, domains,
conservation of accumulation (grade × length) and the API workflow on the synthetic drillholes."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from terraforge.geology import compositing as C

from .conftest import SAMPLES, wait_job
from .test_bhedit import _features, _hole, bh  # noqa: F401  (fixture)


def _samples(rows, opt, density=None):
    out, raw = [], []
    for i, (f, t, v) in enumerate(rows):
        props = {"g": v}
        out.append(C.Sample(f, t, {"g": C.parse_value(v, opt, opt.top_cut.get("g"))}, None if density is None else density[i]))
        raw.append(props)
    return out, raw


def _run(rows, domains=None, density=None, td=None, **kw):
    opt = C.Options(fields=["g"], **kw)
    s, raw = _samples(rows, opt, density)
    st = {"g": C.FieldStats()}
    res = C.composite_hole("H", s, raw, domains, opt, td, st)
    return res, C.summarize(st)["g"]


def test_parse_values():
    o = C.Options(fields=["g"])
    assert C.parse_value("<0.01", o, None).value == pytest.approx(0.005)
    assert C.parse_value("<0.01", o, None).raw_flag == "bdl"
    assert C.parse_value(-0.02, o, None).value == pytest.approx(0.01)
    assert C.parse_value("1,25", o, None).value == pytest.approx(1.25)  # decimal comma
    assert C.parse_value(">100", o, None).raw_flag == "above" and C.parse_value(">100", o, None).value == 100
    assert C.parse_value("abc", o, None).raw_flag == "invalid" and C.parse_value("abc", o, None).value is None
    assert C.parse_value("", o, None).value is None and C.parse_value(None, o, None).raw_flag == "missing"
    assert C.parse_value(float("nan"), o, None).value is None
    assert C.parse_value("<0.01", C.Options(fields=["g"], bdl="dl"), None).value == pytest.approx(0.01)
    assert C.parse_value("<0.01", C.Options(fields=["g"], bdl="zero"), None).value == 0
    assert C.parse_value("<0.01", C.Options(fields=["g"], bdl="missing"), None).value is None
    assert C.parse_value(-0.02, C.Options(fields=["g"], negative_is_bdl=False), None).value == -0.02
    cap = C.parse_value(12.0, o, 5.0)
    assert cap.value == 5.0 and cap.capped


def test_residual_rules():
    def b(R, **kw):
        return C.split_run(0.0, R, C.Options(fields=[], length=2.0, **kw))
    assert b(6.6, residual="merge_short")[0] == [(0, 2), (2, 4), (4, 6.6)]
    assert b(6.6, residual="keep")[0][-1] == pytest.approx((6.0, 6.6))
    out, lost = b(6.6, residual="discard_short")
    assert out == [(0, 2), (2, 4), (4, 6)] and lost == pytest.approx(0.6)
    out, _ = b(7.0, residual="discard_short")  # residual 1.0 = 0.5·L is not short
    assert out[-1] == pytest.approx((6.0, 7.0))
    out, _ = b(6.6, residual="best_fit")
    assert len(out) == 3 and all(t - f == pytest.approx(2.2) for f, t in out) and out[-1][1] == 6.6
    out, _ = b(0.6, residual="merge_short")  # a run shorter than L is one composite
    assert out == [(0, 0.6)]
    assert b(6.0, residual="merge_short")[0] == [(0, 2), (2, 4), (4, 6)]
    assert C.split_run(3.0, 9.0, C.Options(fields=[], method="domain"))[0] == [(3.0, 9.0)]


ROWS = [(0, 1, 1.0), (1, 3, 4.0), (3, 3.5, "<0.1"), (3.5, 5, None), (5, 6, 10.0)]


def test_hand_computed_length_composites():
    res, s = _run(ROWS, length=2.0, residual="keep")
    c = res.composites
    assert [(r["from"], r["to"]) for r in c] == [(0, 2), (2, 4), (4, 6)]
    assert c[0]["g"] == pytest.approx(2.5)                       # (1·1 + 4·1)/2
    assert c[1]["g"] == pytest.approx((4 * 1 + 0.05 * 0.5) / 1.5)  # BDL as DL/2; 3.5–4 unsampled is missing
    assert c[1]["g_cov"] == pytest.approx(0.75)
    assert c[2]["g"] == pytest.approx(10.0) and c[2]["g_cov"] == pytest.approx(0.5)
    assert [r["n_samples"] for r in c] == [2, 3, 2]  # sample intervals touched, including the unassayed one
    # conservation of accumulation (grade × length)
    assert s["sample_accumulation"] == pytest.approx(1 + 8 + 0.025 + 10)
    assert s["composite_accumulation"] == pytest.approx(s["sample_accumulation"])
    assert s["accumulation_not_in_composites"] == pytest.approx(0, abs=1e-12)
    assert s["below_detection"] == 1 and s["samples"] == 5


def test_unsampled_as_zero_and_coverage_threshold():
    res, _ = _run(ROWS, length=2.0, residual="keep", unsampled="zero")
    c = res.composites
    assert c[1]["g"] == pytest.approx(4.025 / 2) and c[2]["g"] == pytest.approx(10 / 2)
    assert c[1]["g_cov"] == 1.0
    res, s = _run(ROWS, length=2.0, residual="keep", min_coverage=0.6)
    assert res.composites[2]["g"] is None and s["composites_low_coverage"] == 1
    assert s["accumulation_not_in_composites"] == pytest.approx(10.0)  # the rejected composite's accumulation


def test_capping_and_discarded_residual_in_balance():
    res, s = _run(ROWS, length=2.0, residual="keep", top_cut={"g": 5.0})
    assert res.composites[2]["g"] == pytest.approx(5.0)
    assert s["capped"] == 1 and s["capped_accumulation"] == pytest.approx(5.0)
    res, s = _run([(0, 2, 1.0), (2, 4, 2.0), (4, 4.5, 8.0)], length=2.0, residual="discard_short")
    assert len(res.composites) == 2 and res.discarded_length == pytest.approx(0.5)
    assert s["accumulation_not_in_composites"] == pytest.approx(4.0)  # 8 × 0.5 m discarded


def test_density_weighting():
    res, _ = _run([(0, 1, 2.0), (1, 2, 4.0)], density=[2.0, 3.0], length=2.0, weighting="length_density")
    assert res.composites[0]["g"] == pytest.approx((2 * 2 + 4 * 3) / 5)  # mass-weighted 3.2, not 3.0
    res, _ = _run([(0, 1, 2.0), (1, 2, 4.0)], length=2.0)
    assert res.composites[0]["g"] == pytest.approx(3.0)


def test_domains_are_never_crossed():
    rows = [(i, i + 1, float(i)) for i in range(8)]
    dom = [(0, 2.5, "A"), (2.5, 6, "B"), (6, 8, "B")]  # contiguous B intervals merge into one run
    res, s = _run(rows, domains=dom, length=2.0, residual="merge_short")
    got = [(r["from"], r["to"], r["domain"]) for r in res.composites]
    assert got == [(0, 2.5, "A"), (2.5, 4.5, "B"), (4.5, 6.5, "B"), (6.5, 8, "B")]
    a = res.composites[0]
    assert a["g"] == pytest.approx((0 + 1 + 2 * 0.5) / 2.5)
    assert s["accumulation_not_in_composites"] == pytest.approx(0, abs=1e-12)
    res, _ = _run(rows, domains=dom, method="domain")
    assert [(r["from"], r["to"]) for r in res.composites] == [(0, 2.5), (2.5, 8)]
    assert res.composites[1]["g"] == pytest.approx((2 * 0.5 + 3 + 4 + 5 + 6 + 7) / 5.5)
    # domains are clipped to the sampled extent: no empty composites above the first sample
    res, _ = _run([(2, 3, 1.0), (3, 5, 2.0)], domains=[(0, 4, "A"), (4, 9, "B")], method="domain")
    assert [(r["from"], r["to"]) for r in res.composites] == [(2, 4), (4, 5)]
    res, _ = _run(rows, domains=dom, method="domain", domain_values=["A"])
    assert len(res.composites) == 1 and res.composites[0]["domain"] == "A"


def test_overlapping_samples_refused():
    with pytest.raises(C.CompositeError):
        _run([(0, 2, 1.0), (1.5, 3, 1.0)], length=2.0)


def test_random_conservation_and_tiling():
    rng = np.random.default_rng(3)
    for trial in range(40):
        edges = np.cumsum(rng.uniform(0.3, 3.0, 30)) + rng.uniform(0, 5)
        rows = []
        for f, t in zip(edges, edges[1:]):
            u = rng.uniform()
            v = None if u < 0.1 else (f"<{rng.uniform(0.01, 0.1):.3f}" if u < 0.2 else float(rng.lognormal(0, 1)))
            if rng.uniform() > 0.1:  # leave some gaps
                rows.append((float(f), float(t), v))
        for residual in ("keep", "merge_short", "best_fit"):
            res, s = _run(rows, length=float(rng.uniform(1, 5)), residual=residual, min_coverage=0.0)
            c = res.composites
            # composites tile the sampled extent exactly
            assert c[0]["from"] == pytest.approx(rows[0][0]) and c[-1]["to"] == pytest.approx(rows[-1][1])
            assert all(a["to"] == pytest.approx(b["from"]) for a, b in zip(c, c[1:]))
            # accumulation is conserved (no value is dropped at min_coverage 0, except fully unsampled composites)
            lost = sum(1 for r in c if r["g"] is None and r["g_cov"] > 0)
            assert lost == 0
            assert s["composite_accumulation"] == pytest.approx(s["sample_accumulation"], rel=1e-10)


# ------------------------------------------------------------------ API on the synthetic drillholes

def _job(client, project, params, ds_id):
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "borehole.composite",
                                                                  "inputs": {"boreholes": ds_id}, "parameters": params})
    assert r.status_code == 202, r.text
    return wait_job(client, r.json()["id"])


def _expected(hole: str, L: float) -> list[tuple[float, float, float]]:
    """Independent pandas reference: 4 m length composites inside the UNIT domain (merge_short, cov 0.5)."""
    a = pd.read_csv(SAMPLES / "synthetic_dh_assay.csv")
    a = a[a.HOLE_ID == hole].sort_values("FROM")
    lt = pd.read_csv(SAMPLES / "synthetic_dh_lithology.csv")
    lt = lt[lt.HOLE_ID == hole].sort_values("FROM")
    runs = []
    for r in lt.itertuples():
        if runs and runs[-1][2] == r.UNIT and abs(runs[-1][1] - r.FROM) < 1e-6:
            runs[-1][1] = r.TO
        else:
            runs.append([r.FROM, r.TO, r.UNIT])
    lo, hi = a.FROM.min(), a.TO.max()
    runs = [[max(f, lo), min(t, hi), u] for f, t, u in runs if min(t, hi) - max(f, lo) > 1e-9]
    out = []
    for f0, t0, _u in runs:
        n = int(math.floor((t0 - f0) / L + 1e-9))
        b = [(f0 + i * L, f0 + (i + 1) * L) for i in range(n)]
        rem = t0 - (f0 + n * L)
        if rem > 1e-6:
            if rem < 0.5 * L and b:
                b[-1] = (b[-1][0], t0)
            else:
                b.append((f0 + n * L, t0))
        elif b:
            b[-1] = (b[-1][0], t0)
        for c0, c1 in b:
            ov = (np.minimum(c1, a.TO) - np.maximum(c0, a.FROM)).clip(lower=0)
            if ov.sum() / (c1 - c0) >= 0.5 - 1e-9:
                out.append((c0, c1, float((a.Au_ppm * ov).sum() / ov.sum())))
            else:
                out.append((c0, c1, None))
    return out


def test_composite_job(client, project, bh):  # noqa: F811
    ds = bh["id"]
    params = {"table": "assay", "output_table": "comp_4m", "fields": [{"name": "Au_ppm"}, {"name": "Cu_ppm", "top_cut": 100}],
              "length": 4, "domain_table": "lithology", "domain_field": "UNIT"}
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "borehole.composite", "inputs": {"boreholes": ds},
        "parameters": {**params, "fields": [{"name": "Zn_ppm"}]}}).json()
    assert not bad["valid"] and "Zn_ppm" in " ".join(bad["errors"])
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "borehole.composite", "inputs": {"boreholes": ds}, "parameters": {**params, "output_table": "lithology"}}).json()
    assert not bad["valid"]
    job = _job(client, project, params, ds)
    assert job["status"] == "succeeded", job
    layer = client.get(f"/api/datasets/{job['output_dataset_ids'][0]}").json()
    assert layer["metadata"]["derived_table"] and layer["metadata"]["table"] == "comp_4m"
    meta = client.get(f"/api/datasets/{ds}").json()["metadata"]
    t = meta["tables"]["comp_4m"]
    assert t["derived"]["source_table"] == "assay" and t["derived"]["run_id"] == job["id"] and t["derived"]["stale_holes"] == []
    assert {f["name"]: f["unit"] for f in t["fields"]}["Au_ppm"] == "ppm"
    summ = meta["composites"]["comp_4m"]["summary"]
    for f in ("Au_ppm", "Cu_ppm"):  # nothing is lost apart from low-coverage composites
        s = summ[f]
        assert s["composite_accumulation"] <= s["sample_accumulation"] + 1e-6
        if s["composites_low_coverage"] == 0:
            assert s["accumulation_balance_relative"] == pytest.approx(0, abs=1e-9)
    assert summ["Cu_ppm"]["capped"] >= 1
    # SYN-DH-03 carries a deliberately overlapping sample (synthetic QC case): it is skipped, not silently composited
    skipped = meta["composites"]["comp_4m"]["skipped_holes"]
    assert len(skipped) == 1 and skipped[0].startswith("SYN-DH-03: overlapping samples")
    assert any("overlapping samples" in w for w in job["warnings"])
    assert "comp_4m" not in _hole(client, bh, "SYN-DH-03")["intervals"]
    # independent reference for one hole
    h = _hole(client, bh, "SYN-DH-02")
    got = [(r["from"], r["to"], r["properties"]["Au_ppm"]) for r in h["intervals"]["comp_4m"]]
    exp = _expected("SYN-DH-02", 4.0)
    assert len(got) == len(exp)
    for (f, t_, g), (ef, et, eg) in zip(got, exp):
        assert f == pytest.approx(ef) and t_ == pytest.approx(et)
        assert (g is None and eg is None) or g == pytest.approx(eg, rel=1e-9)
    assert any(g is not None for _, _, g in got)
    feats = _features(client, layer["id"], "SYN-DH-02")
    assert len(feats) == len(got) and all("mid_z" in f["properties"] for f in feats)

    # the derived table is read-only; editing its source marks the hole stale
    r = client.patch(f"/api/datasets/{ds}/boreholes/holes/SYN-DH-02", json={
        "reason": "try to edit composites", "base_revision": 0, "intervals": {"comp_4m": []}})
    assert r.status_code == 422 and "derived table" in r.text
    rows = [{"from": i["from"], "to": i["to"], "properties": i["properties"]} for i in h["intervals"]["assay"]]
    rows[0]["properties"] = {**rows[0]["properties"], "Au_ppm": 9.99}
    r = client.patch(f"/api/datasets/{ds}/boreholes/holes/SYN-DH-02", json={
        "reason": "re-assay of the first sample", "base_revision": 0, "intervals": {"assay": rows}})
    assert r.status_code == 200, r.text
    t = client.get(f"/api/datasets/{ds}").json()["metadata"]["tables"]["comp_4m"]
    assert t["derived"]["stale_holes"] == ["SYN-DH-02"]

    # rerun: refused without replace, then replaced in place (same layer id) and no longer stale
    assert not client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "borehole.composite", "inputs": {"boreholes": ds}, "parameters": params}).json()["valid"]
    job2 = _job(client, project, {**params, "replace": True}, ds)
    assert job2["status"] == "succeeded", job2
    assert job2["output_dataset_ids"] == [layer["id"]]
    meta = client.get(f"/api/datasets/{ds}").json()["metadata"]
    assert meta["tables"]["comp_4m"]["derived"]["stale_holes"] == [] and meta["tables"]["comp_4m"]["derived"]["run_id"] == job2["id"]
    h2 = _hole(client, bh, "SYN-DH-02")
    assert len(h2["intervals"]["comp_4m"]) == len(got)
    assert h2["intervals"]["comp_4m"][0]["properties"]["Au_ppm"] != got[0][2] or got[0][2] is None
    assert client.get(f"/api/datasets/{layer['id']}").json()["feature_count"] == layer["feature_count"]
    # lineage
    lin = client.get(f"/api/datasets/{layer['id']}/lineage").json()
    assert "borehole.composite" in {r["operation"] for r in lin["runs"]}
