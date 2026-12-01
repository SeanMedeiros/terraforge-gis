"""IGRF-14 synthesis: comparison with the IAGA/BGS reference Fortran program and internal consistency checks."""

from pathlib import Path

import numpy as np
import pytest

from terraforge.geophysics import igrf

REF = Path(__file__).parent / "data" / "igrf14_fortran_reference.csv"


def _reference():
    return np.genfromtxt(REF, delimiter=",", skip_header=5, names=True)


def test_coefficient_file_parsed():
    c = igrf.load_coefficients()
    assert c.nmax == 13
    assert c.epochs[0] == 1900.0 and c.epochs[-1] == 2025.0 and len(c.epochs) == 26
    # Spot values read straight from the IAGA file: g10 at 1900 and 2025, h11 SV.
    assert c.g[0, 1, 0] == -31543.0
    assert c.g[-1, 1, 0] == pytest.approx(-29350.0)
    assert c.sv_g[1, 0] == pytest.approx(12.6)
    # Degree > 10 is zero before 2000, the SV stops at degree 8.
    assert np.all(c.g[:20, 11:, :] == 0.0)
    assert np.any(c.g[20, 11:, :] != 0.0)
    assert np.all(c.sv_g[9:, :] == 0.0) and np.all(c.sv_h[9:, :] == 0.0)


def test_matches_reference_fortran_main_field_and_sv():
    ref = _reference()
    geodetic = ref["itype"] == 1
    for mask, geo in ((geodetic, True), (~geodetic, False)):
        r = ref[mask]
        args = (90.0 - r["colat_deg"], r["elong_deg"], r["alt_km"], r["date"])
        x, y, z, _ = igrf.components(*args, geodetic=geo)
        dx, dy, dz, _ = igrf.components(*args, geodetic=geo, sv=True)
        # The reference program uses single-precision REAL literals (6371.2, 0.017453292, the ellipsoid constants);
        # they account for differences of a few thousandths of a nT, far below the model's accuracy (~10 nT).
        np.testing.assert_allclose(x, r["x"], atol=0.02)
        np.testing.assert_allclose(y, r["y"], atol=0.02)
        np.testing.assert_allclose(z, r["z"], atol=0.02)
        np.testing.assert_allclose(np.sqrt(x * x + y * y + z * z), r["f"], atol=0.02)
        np.testing.assert_allclose(dx, r["dx"], atol=0.002)
        np.testing.assert_allclose(dy, r["dy"], atol=0.002)
        np.testing.assert_allclose(dz, r["dz"], atol=0.002)


def test_elements_match_reference_program_printout():
    # igrf14 interactive output, geodetic, 2024.54, 0.8 km, 19.92 S 43.94 W:
    # D = -23 deg 0 min, I = -38 deg 57 min, H = 18136, X = 16694, Y = -7087, Z = -14663, F = 23322 nT;
    # SV: D -2 min/yr, I -22 min/yr, H -100, X -96, Y 30, Z -113, F -7 nT/yr.
    r = igrf.field(-19.92, -43.94, 0.8, 2024.54)
    assert round(r.h[0]) == 18136 and round(r.x[0]) == 16694 and round(r.y[0]) == -7087
    assert round(r.z[0]) == -14663 and round(r.f[0]) == 23322
    assert abs(r.d[0] - (-23.0)) * 60 < 0.5
    assert abs(r.i[0] - (-(38 + 57 / 60))) * 60 < 0.5
    sv = igrf.secular_variation(-19.92, -43.94, 0.8, 2024.54)
    assert round(sv["d"][0]) == -2 and round(sv["i"][0]) == -22
    assert round(sv["h"][0]) == -100 and round(sv["f"][0]) == -7


def test_secular_variation_is_time_derivative():
    lat, lon, h = np.array([-19.9, 45.0, 70.0]), np.array([-43.9, 10.0, -100.0]), np.array([0.5, 2.0, 0.0])
    for t in (1962.3, 2012.7, 2027.1):
        dx, dy, dz, _ = igrf.components(lat, lon, h, t, sv=True)
        a = igrf.components(lat, lon, h, t - 0.01)
        b = igrf.components(lat, lon, h, t + 0.01)
        for k, d in enumerate((dx, dy, dz)):
            np.testing.assert_allclose((b[k] - a[k]) / 0.02, d, atol=1e-6)


def test_continuous_at_model_epochs():
    for epoch in (1995.0, 2000.0, 2020.0, 2025.0):
        a = igrf.field(30.0, 120.0, 0.0, epoch - 1e-9)
        b = igrf.field(30.0, 120.0, 0.0, epoch)
        assert abs(a.f[0] - b.f[0]) < 1e-4


def test_internal_consistency_of_elements():
    r = igrf.field([0.0, -60.0, 89.999], [0.0, 300.0, 10.0], [0.0, 10.0, 0.1], 2010.0)
    np.testing.assert_allclose(r.h, np.hypot(r.x, r.y))
    np.testing.assert_allclose(r.f, np.sqrt(r.x ** 2 + r.y ** 2 + r.z ** 2))
    np.testing.assert_allclose(np.tan(np.radians(r.d)), r.y / r.x, rtol=1e-9)
    np.testing.assert_allclose(np.tan(np.radians(r.i)), r.z / r.h, rtol=1e-9)
    # Southern hemisphere at high latitude: field points up (I < 0); northern: down.
    assert r.i[1] < 0 < r.i[2]


def test_pole_limit_is_continuous():
    # At the geographic pole Y uses the analytic limit; the field must agree with a point a hair away.
    for lat in (90.0, -90.0):
        p = igrf.field(lat, 37.0, 0.0, 2020.0)
        q = igrf.field(lat - np.sign(lat) * 1e-7, 37.0, 0.0, 2020.0)
        assert abs(p.f[0] - q.f[0]) < 1e-3


def test_field_decreases_with_height():
    f = igrf.field(-20.0, -44.0, [0.0, 100.0, 1000.0], 2024.0).f
    assert f[0] > f[1] > f[2]


def test_dates_validated():
    with pytest.raises(ValueError, match="1900"):
        igrf.field(0, 0, 0, 1899.9)
    with pytest.raises(ValueError, match="2035"):
        igrf.field(0, 0, 0, 2035.1)
    assert igrf.field(0, 0, 0, 2029.0).warnings == []
    assert "2030" in igrf.field(0, 0, 0, 2031.0).warnings[0]
    with pytest.raises(ValueError, match="latitude"):
        igrf.field(91.0, 0, 0, 2000.0)
    assert igrf.is_definitive(1945.0) and igrf.is_definitive(2020.0) and not igrf.is_definitive(2024.0)


def test_decimal_year():
    assert igrf.decimal_year("2024-01-01") == 2024.0
    assert igrf.decimal_year("2024-07-02T00:00:00") == pytest.approx(2024 + 183 / 366)  # leap year
    assert igrf.decimal_year("2023-07-02T12:00:00+03:00") == pytest.approx(2023 + (182 + 9 / 24) / 365)


# --- through the API -------------------------------------------------------------------------------------------------

def test_point_endpoint(client):
    r = client.post("/api/geomag/igrf", json={"latitude": -19.92, "longitude": -43.94, "height_m": 800, "date": "2024.54"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["model"] == "IGRF-14" and b["definitive"] is False and b["warnings"] == []
    assert round(b["field"]["f"]) == 23322 and round(b["secular_variation"]["i"]) == -22
    r = client.post("/api/geomag/igrf", json={"latitude": -19.92, "longitude": -43.94, "height_m": 0, "date": "2024-07-16"})
    assert r.status_code == 200 and abs(r.json()["date"] - (2024 + 197 / 366)) < 1e-9
    assert client.post("/api/geomag/igrf", json={"latitude": 0, "longitude": 0, "height_m": 0, "date": "1850"}).status_code == 422
    bad = {"latitude": 0, "longitude": 0, "height_m": 0, "date": "yesterday"}
    assert client.post("/api/geomag/igrf", json=bad).status_code == 422


def test_igrf_anomaly_operation(client, project, tmp_path):
    import pandas as pd
    from pyproj import Transformer

    from tests.test_levelling import _import, _job, _values

    # Synthetic (labelled) survey in UTM 23S: TMI = IGRF F at each record + a known anomaly; one QC dummy.
    rng = np.random.default_rng(5)
    n = 400
    x = 600000 + rng.uniform(0, 20000, n)
    y = 7790000 + rng.uniform(0, 20000, n)
    times = pd.Timestamp("2024-08-14T10:00:00Z") + pd.to_timedelta(np.arange(n) * 900, unit="s")  # ~4 days
    lon, lat = Transformer.from_crs(31983, 4326, always_xy=True).transform(x, y)
    dec = np.array([igrf.decimal_year(t) for t in times])
    hgt = 900.0 + rng.uniform(0, 100, n)
    F = igrf.field(lat, lon, hgt / 1000, dec).f
    anomaly = 150 * np.exp(-((x - 610000) ** 2 + (y - 7800000) ** 2) / 3000 ** 2)
    tmi = F + anomaly
    tmi[7] = -99999.0
    df = pd.DataFrame({"LINE": 1, "FID": np.arange(n), "TIME": times.strftime("%Y-%m-%dT%H:%M:%SZ"), "X": x, "Y": y,
                       "H_ELL": hgt, "TMI": tmi})
    p = tmp_path / "synthetic_igrf_survey.csv"
    df.to_csv(p, index=False)
    ds = _import(client, project, p, {"x_field": "X", "y_field": "Y", "assign_crs": "EPSG:31983"})
    reg = {"method": "magnetics", "channel": "TMI", "channel_kind": "total_field", "units": "nT", "line_field": "LINE",
           "order_field": "FID", "survey": {"acquisition_date": "2024-08-14"}}
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=reg).status_code == 200
    assert client.post(f"/api/datasets/{ds['id']}/geophysics/qc", json={}).json()["counts"]["missing"] == 1

    # Height is required: no silent default.
    r = client.post(f"/api/projects/{project['id']}/jobs", json={"operation": "magnetics.igrf_anomaly",
                                                                  "inputs": {"survey": ds["id"]}, "parameters": {}})
    assert r.status_code == 422 and "height" in r.text

    j = _job(client, project, "magnetics.igrf_anomaly", {"survey": ds["id"]},
             {"date_source": "field", "date_field": "TIME", "height_source": "field", "height_field": "H_ELL"})
    out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    g = out["metadata"]["geophysics"]
    assert g["channel"] == "TMI_IGRF" and g["channel_kind"] == "anomaly"
    rec = g["corrections"][-1]
    assert rec["operation"] == "magnetics.igrf_anomaly" and rec["model"] == "IGRF-14" and rec["definitive"] is False
    assert g["field"]["model"].startswith("IGRF-14") and -45 < g["field"]["inclination"] < -30
    assert "TMI_IGRF" in g["qc_by_channel"]
    got = _values(client, out["id"], "TMI_IGRF")
    a = np.array([got[i] if got[i] is not None else np.nan for i in range(n)], dtype=float)
    assert np.isnan(a[7])
    ok = np.arange(n) != 7
    np.testing.assert_allclose(a[ok], anomaly[ok], atol=0.01)  # exact up to the 3-decimal rounding of the output

    # Constant date (the registered acquisition date) and height: differs from the exact anomaly by the secular
    # variation over 4 days and the height difference only (well under a few nT).
    j = _job(client, project, "magnetics.igrf_anomaly", {"survey": ds["id"]}, {"height_m": 950})
    out2 = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
    got2 = _values(client, out2["id"], "TMI_IGRF")
    b = np.array([got2[i] if got2[i] is not None else np.nan for i in range(n)], dtype=float)
    assert np.nanmax(np.abs(b - np.where(ok, anomaly, np.nan))) < 3.0
    assert "constant 2024-08-14" in out2["metadata"]["geophysics"]["corrections"][-1]["dates"]
