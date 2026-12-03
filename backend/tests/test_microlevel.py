"""Micro-levelling (directional decorrugation, Minty 1991) on SYNTHETIC grids and through the API."""

import numpy as np
import pandas as pd
import pytest
import rasterio

from terraforge.geophysics import microlevel as ml
from terraforge.geophysics import potential_field as pf
from terraforge.services.storage import abs_from_data

DX = 25.0
SPACING = 200.0


def _geology(n=240):
    rows, xx = np.mgrid[0:n, 0:n] * DX
    yy = -rows  # grid rows run southward; yy is northing
    g = (300 * np.exp(-((xx - 3000) ** 2 + (yy + 2500) ** 2) / 700 ** 2)
         - 150 * np.exp(-((xx - 4200) ** 2 + (yy + 4000) ** 2) / 1000 ** 2) + 0.02 * xx)
    return g, xx, yy


def _corrugation(u, v, seed=1):
    """Line noise for lines at constant u (line spacing SPACING): an offset per line plus a slow drift along it,
    interpolated linearly between lines as gridding would."""
    rng = np.random.default_rng(seed)
    lines = np.arange(u.min() - SPACING, u.max() + 2 * SPACING, SPACING)
    off, drift = rng.normal(0, 4, len(lines)), rng.normal(0, 2, len(lines))
    return np.interp(u, lines, off) + np.interp(u, lines, drift) * np.sin(v / 3000)


def _band(a, az, dx=DX):
    """Part of a grid varying faster than 4 line spacings across the lines (the corrugation band)."""
    p = pf.prepare(a, dx, dx)
    _, kx = ml.directional_wavenumbers(p, az)
    return pf._back(p, ml.butterworth_hp(kx, 2 * np.pi / (4 * SPACING), 6), False)


@pytest.mark.parametrize("az", [90.0, 0.0, 30.0, 135.0])
def test_removes_corrugation_in_any_line_direction(az):
    g, xx, yy = _geology()
    a = np.radians(az)
    across = xx * np.cos(a) - yy * np.sin(a)  # distance across lines (lines run along azimuth az)
    along = xx * np.sin(a) + yy * np.cos(a)
    noise = _corrugation(across, along)
    r = ml.micro_level(g + noise, DX, DX, az, SPACING)
    m = slice(36, -36)  # interior: the padding of an FFT filter degrades the outer 15% for oblique lines
    before = np.std(_band(noise, az)[m, m])
    after = np.std(_band(r.levelled - g, az)[m, m])
    assert after < 0.25 * before, (az, before, after)
    if az == 90.0:  # E-W lines: line-to-line (row) differences fall back to those of the geology alone
        d = lambda z: np.std(np.diff(z, axis=0))  # noqa: E731
        assert d(r.levelled) < d(g) * 1.02 < d(g + noise)


def test_wrong_direction_does_little():
    g, xx, yy = _geology()
    noise = _corrugation(yy, xx)  # E-W lines (azimuth 90)
    right = ml.micro_level(g + noise, DX, DX, 90.0, SPACING)
    wrong = ml.micro_level(g + noise, DX, DX, 0.0, SPACING)
    assert np.std(_band(wrong.levelled - g, 90)) > 3 * np.std(_band(right.levelled - g, 90))


def test_clean_geology_barely_changed_and_clipping():
    g, *_ = _geology()
    r = ml.micro_level(g, DX, DX, 90.0, SPACING)
    assert np.std(r.error) < 0.002 * np.ptp(g)
    c = ml.micro_level(g, DX, DX, 90.0, SPACING, max_correction=0.2)
    assert np.abs(c.error).max() <= 0.2 + 1e-12 and c.n_clipped == int(np.sum(np.abs(c.raw_error) > 0.2))
    np.testing.assert_allclose(c.levelled, g - c.error)


def test_elongate_anomaly_parallel_to_lines_is_attenuated_and_clipping_limits_it():
    # The documented weakness: a narrow ridge parallel to E-W lines looks like line noise.
    g, xx, yy = _geology()
    ridge = 20 * np.exp(-((yy + 3000) ** 2) / 150 ** 2)
    r = ml.micro_level(g + ridge, DX, DX, 90.0, SPACING)
    assert np.max(np.abs(r.error)) > 5  # the ridge is (wrongly) taken for noise
    c = ml.micro_level(g + ridge, DX, DX, 90.0, SPACING, max_correction=2.0)
    assert np.max(np.abs(c.error)) <= 2.0 + 1e-12


def test_nan_and_validation():
    g, *_ = _geology(120)
    g[:10, :10] = np.nan
    r = ml.micro_level(g, DX, DX, 90.0, SPACING)
    assert np.isnan(r.levelled[:10, :10]).all() and np.isfinite(r.levelled[20:, 20:]).all()
    with pytest.raises(pf.PotentialFieldError):
        ml.micro_level(g, DX, DX, 90.0, 0.0)
    with pytest.raises(pf.PotentialFieldError):
        ml.micro_level(g, DX, DX, 90.0, SPACING, order=0)


# --- through the API -------------------------------------------------------------------------------------------------

def test_micro_level_operation(client, project, tmp_path):
    from tests.test_geophysics_api import REG, _storage, import_csv, job

    # SYNTHETIC line survey: analytic dipole + residual line levels after tie-line levelling (E-W lines, 200 m apart).
    # Source deep enough (4 line spacings) for its anomaly to lie outside the corrugation band; shallower compact
    # sources leak into the correction (see the docs), which test_clean_geology... bounds for a broad field.
    src = (605000.0, 7795000.0, -800.0)
    mom = pf.sphere_moment(250.0, 0.4, 23500.0)
    rng = np.random.default_rng(7)
    rows, ys = [], np.arange(7789000.0, 7801001.0, SPACING)
    for li, y in enumerate(ys):
        xs = np.arange(599000.0, 611001.0, 20.0)
        t = 23500 + pf.dipole_total_field_anomaly(xs, np.full_like(xs, y), 0.0, src, mom, (-36.5, -22), (-36.5, -22))
        level = rng.normal(0, 3) + rng.normal(0, 1.5) * np.sin((xs - 599000) / 4000)
        rows += [{"LINE": li, "FID": k, "X": x, "Y": y, "TMI": v, "TMI_TRUE": v - lv}
                 for k, (x, v, lv) in enumerate(zip(xs, t + level, level))]
    p = tmp_path / "synthetic_corrugated_lines.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    ds = import_csv(client, project, p)
    reg = REG | {"survey": {"line_spacing_m": SPACING, "line_direction_deg": 90}}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg).status_code == 200
    gid = job(client, project, "geophysics.grid", {"survey": ds["id"]},
              {"cell_size": 50, "method": "cubic", "exclude_flagged": False})["output_dataset_ids"][0]
    true_reg = reg | {"channel": "TMI_TRUE"}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=true_reg).status_code == 200
    tid = job(client, project, "geophysics.grid", {"survey": ds["id"]},
              {"cell_size": 50, "method": "cubic", "exclude_flagged": False})["output_dataset_ids"][0]

    # line geometry from the registration; warnings say so and that nothing is clipped
    v = client.post(f"/api/projects/{project['id']}/jobs/validate",
                    json={"operation": "geophysics.micro_level", "inputs": {"grid": gid}, "parameters": {}}).json()
    assert v["valid"], v
    assert any("survey registration" in w for w in v["warnings"]) and any("max_correction" in w for w in v["warnings"])
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate",
                      json={"operation": "geophysics.micro_level", "inputs": {"grid": gid}, "parameters": {"line_spacing": 80}}).json()
    assert not bad["valid"] and "half the line spacing" in " ".join(bad["errors"])

    j = job(client, project, "geophysics.micro_level", {"grid": gid}, {"max_correction": 15})
    out, corr = j["output_dataset_ids"]

    def read(i):
        with rasterio.open(abs_from_data(_storage(i))) as s:
            return s.read(1).astype(float)

    z, truth, lev, e = read(gid), read(tid), read(out), read(corr)
    ok = np.isfinite(z) & np.isfinite(truth)
    inner = np.zeros_like(ok)
    ny, nx = ok.shape
    inner[ny // 6: -ny // 6, nx // 6: -nx // 6] = True
    band = lambda a: _band(np.where(ok, a, np.nan), 90.0, 50.0)[ok & inner]  # noqa: E731
    before, after = np.std(band(z - truth)), np.std(band(lev - truth))
    assert after < 0.3 * before, (before, after)
    np.testing.assert_allclose(lev[ok], (z - e)[ok], atol=1e-3)  # float32 storage
    meta = client.get(f"/api/datasets/{out}").json()["metadata"]["geophysics"]
    link = meta["chain"][-1]
    assert link["operation"] == "geophysics.micro_level" and link["parameters"]["line_spacing"] == SPACING
    assert link["statistics"]["across_cutoff_m"] == 4 * SPACING and link["statistics"]["correction_rms"] > 0
    assert "micro-levelled" in meta["quantity"]
    v = client.post(f"/api/projects/{project['id']}/jobs/validate",
                    json={"operation": "geophysics.micro_level", "inputs": {"grid": out}, "parameters": {}}).json()
    assert any("already been micro-levelled" in w for w in v["warnings"])

    # back onto the line data: TMI_ML = TMI - correction sampled at each record
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg).status_code == 200  # back on TMI
    lj = job(client, project, "geophysics.micro_level_lines", {"survey": ds["id"], "correction": corr}, {})
    nd = client.get(f"/api/datasets/{lj['output_dataset_ids'][0]}").json()
    g = nd["metadata"]["geophysics"]
    assert g["channel"] == "TMI_ML" and g["corrections"][-1]["operation"] == "geophysics.micro_level_lines"
    assert g["corrections"][-1]["correction_grid"] == corr
    def _values(client, ds_id, field):
        out, off = {}, 0
        while True:
            page = client.get(f"/api/datasets/{ds_id}/features", params={"offset": off, "limit": 5000}).json()
            out.update({f["id"]: f["properties"].get(field) for f in page["features"]})
            off += 5000
            if off >= page["total"]:
                return out

    ml_v, corr_v, tmi, tru = (_values(client, nd["id"], f) for f in ("TMI_ML", "ML_CORR", "TMI", "TMI_TRUE"))
    lines = _values(client, nd["id"], "LINE")
    ids = [i for i in ml_v if ml_v[i] is not None]
    assert len(ids) > 0.9 * len(ml_v)
    for i in ids[:50]:
        assert ml_v[i] == pytest.approx(tmi[i] - corr_v[i], abs=2e-4)
    # line-to-line level differences (the corrugation) shrink: per-line mean error, differenced across lines
    df = pd.DataFrame({"line": [lines[i] for i in ids], "before": [tmi[i] - tru[i] for i in ids],
                       "after": [ml_v[i] - tru[i] for i in ids]}).groupby("line").mean().sort_index()
    d_before, d_after = np.std(np.diff(df["before"])), np.std(np.diff(df["after"]))
    assert d_after < 0.4 * d_before, (d_before, d_after)
    bad = client.post(f"/api/projects/{project['id']}/jobs/validate", json={
        "operation": "geophysics.micro_level_lines", "inputs": {"survey": ds["id"], "correction": out}, "parameters": {}}).json()
    assert not bad["valid"] and "correction grid" in " ".join(bad["errors"])


def test_sample_bilinear_is_exact_on_a_plane():
    from rasterio.transform import from_origin

    from terraforge.processing.microlevel import sample_bilinear

    t = from_origin(1000.0, 2000.0, 10.0, 10.0)  # nodes at cell centres
    rows, cols = np.mgrid[0:20, 0:30]
    xc, yc = 1000 + (cols + 0.5) * 10, 2000 - (rows + 0.5) * 10
    z = 3.0 + 0.2 * xc - 0.1 * yc
    rng = np.random.default_rng(3)
    x, y = rng.uniform(1005, 1295, 200), rng.uniform(1805, 1995, 200)
    np.testing.assert_allclose(sample_bilinear(z, t, x, y), 3.0 + 0.2 * x - 0.1 * y, atol=1e-9)
    assert np.isnan(sample_bilinear(z, t, np.array([990.0, 1400.0]), np.array([1900.0, 1900.0]))).all()
    z[5, 5] = np.nan
    assert np.isnan(sample_bilinear(z, t, np.array([1057.0]), np.array([1943.0])))[0]
