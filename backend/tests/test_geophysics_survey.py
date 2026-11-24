"""Line QC and gridding on SYNTHETIC magnetic line data (analytic sphere field)."""

import numpy as np
import pytest

from terraforge.geophysics import potential_field as pf
from terraforge.geophysics import survey as sv

SRC = (5000.0, 5000.0, -400.0)
MOM = pf.sphere_moment(200.0, 0.05, 23000.0)
FIELD = (-35.0, -22.0)


def lines(spacing=100.0, step=10.0, n_lines=41):
    xs, ys, ln, fid = [], [], [], []
    for i in range(n_lines):
        x = np.arange(3000.0, 7000.0 + 1e-9, step)
        xs.append(x)
        ys.append(np.full_like(x, 3000.0 + i * spacing))
        ln.append(np.full(x.shape, f"L{100 + i * 10}"))
        fid.append(np.arange(len(x)))
    x, y = np.concatenate(xs), np.concatenate(ys)
    v = 23000.0 + pf.dipole_total_field_anomaly(x, y, 0.0, SRC, MOM, FIELD, FIELD)
    return x, y, v, np.concatenate(ln), np.concatenate(fid)


def test_fourth_difference_kills_cubics_and_marks_spikes():
    t = np.linspace(0, 1, 50)
    assert np.allclose(sv.fourth_difference(3 * t**3 - 2 * t + 5)[2:-2], 0, atol=1e-12)
    v = np.zeros(20)
    v[10] = 16.0
    d4 = sv.fourth_difference(v)
    assert d4[10] == 6 and d4[9] == -4 and d4[8] == 1


def test_qc_flags_exactly_the_planted_problems():
    x, y, v, ln, fid = lines()
    rng = np.random.default_rng(1)
    v = v + rng.normal(0, 0.05, v.size)  # 0.05 nT noise
    ids = np.arange(v.size)
    v[123] += 5.0  # spike
    v[2000] = -99999.0  # dummy
    v[3000] = 99999.0  # out of range
    x2, y2 = x.copy(), y.copy()
    keep = np.ones(v.size, bool)
    keep[5010:5025] = False  # a 150 m hole in one line
    x2[4500] = np.nan  # bad coordinate
    r = sv.qc_lines(ids[keep], x2[keep], y2[keep], v[keep], ln[keep], fid[keep], dummies=(-99999.0,), vmin=20000, vmax=70000,
                    spike_k=8, spike_floor=0.2)
    c = r["counts"]
    assert c["missing"] == 1 and c["out_of_range"] == 1 and c["bad_coordinates"] == 1 and c["gaps"] >= 1
    assert r["n_lines"] == 41
    spikes = [i for lq in r["lines"] for i in lq["spikes"]]
    assert 123 in spikes
    assert set(spikes) - {123, 3000} == set()  # no false positives on the noisy smooth field
    assert {123, 2000, 3000, 4500} <= set(r["flagged_ids"])
    l0 = r["lines"][0]
    assert l0["median_spacing_m"] == pytest.approx(10.0) and l0["heading_deg"] == pytest.approx(90.0)
    gap_line = next(lq for lq in r["lines"] if lq["gaps"])
    assert gap_line["gaps"][0]["length_m"] == pytest.approx(160.0)


def test_gridding_matches_analytic_field_and_blanks():
    x, y, v, *_ = lines(spacing=50.0, step=10.0, n_lines=81)
    spec = sv.grid_spec(x, y, 25.0)
    assert spec.nx == 160 and spec.ny == 160
    GX, GY = np.meshgrid(spec.xs, spec.ys)
    truth = 23000.0 + pf.dipole_total_field_anomaly(GX, GY, 0.0, SRC, MOM, FIELD, FIELD)
    # 99th percentile of |error| as a fraction of the anomaly amplitude (78 nT): linear 0.28 %, cubic 0.02 % measured
    for method, tol in (("linear", 0.005), ("cubic", 0.001)):
        g = sv.grid_points(x, y, v, spec, method, blank_distance=60.0)
        inner = np.isfinite(g)
        assert inner.mean() > 0.95
        err = np.abs(g - truth)[inner]
        amp = np.ptp(truth)
        assert np.percentile(err, 99) < tol * amp, (method, np.percentile(err, 99), amp)
    # blanking: remove a 600 m wide band of lines -> NoData in the middle with a 60 m blanking distance
    keep = ~((y > 4700) & (y < 5300))
    g = sv.grid_points(x[keep], y[keep], v[keep], spec, "linear", blank_distance=60.0)
    row = np.argmin(np.abs(spec.ys - 5000.0))
    assert np.isnan(g[row]).all()
    with pytest.raises(sv.SurveyError):
        sv.grid_points(x, y, v, spec, "kriging")
    with pytest.raises(sv.SurveyError):
        sv.grid_spec(x, y, 0.001)
