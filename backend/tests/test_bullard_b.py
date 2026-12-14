"""Spherical-cap Bouguer correction (slab + Bullard B) and terrain correction from the sphere. SYNTHETIC data only."""

import math

import numpy as np
import pytest

from terraforge.geophysics import gravity as gr
from tests.test_geophysics_api import job
from tests.test_gravity_api import REG, _setup


def test_complete_shell_matches_the_closed_form():
    """With the arc opened to the whole sphere the integral is a spherical shell, which attracts as a point mass."""
    r, h = gr.CAP_EARTH_RADIUS, 1000.0
    exact = gr.G * 1000.0 * (4 / 3) * math.pi * ((r + h) ** 3 - r ** 3) / (r + h) ** 2 * gr.SI_TO_MGAL
    assert gr._cap_unit(h, alpha=math.pi) == pytest.approx(exact, rel=1e-10)


def test_thin_cap_exceeds_the_slab_by_s_over_2r():
    """For a thin layer the parts of the cap at distance d lie d^2/2R below the station and pull down by
    G dm (d^2/2R)/d^3: integrated to the arc S this adds 2 pi G rho h S/2R to the slab."""
    for h in (0.1, 1.0):
        ratio = gr._cap_unit(h) / gr.bouguer_slab(h, 1.0) - 1
        assert ratio == pytest.approx(gr.CAP_ARC / (2 * gr.CAP_EARTH_RADIUS), rel=5e-4)


def test_bullard_b_values():
    b = gr.bullard_b(np.array([0.0, 1000.0, 2000.0, 4100.0, 4200.0, 5000.0]), 2.67)
    assert b[0] == 0
    # cap larger than slab below ~4150 m, smaller above (Argast et al. 2009); about 1.5 mGal at its largest
    assert b[1] > 0 and b[2] > 0 and b[3] > 0 and b[4] < 0 and b[5] < 0
    assert 1.4 < b[2] < 1.6 and abs(b[3]) < 0.1 and abs(b[4]) < 0.1
    hs = np.linspace(0, 6000, 601)
    bb = gr.bullard_b(hs, 2.67)
    zero = hs[np.nonzero(np.diff(np.sign(bb[1:])))[0][0] + 1]
    assert 4100 <= zero <= 4200, zero


def test_table_interpolation_matches_the_integral():
    rng = np.random.default_rng(1)
    h = rng.uniform(-300, 3500, 40)
    exact = np.array([gr._cap_unit(float(x)) for x in h]) * 2.67
    np.testing.assert_allclose(gr.bouguer_cap(h, 2.67), exact, atol=1e-6)
    assert np.isnan(gr.bouguer_cap(np.array([np.nan]), 2.67)[0])


def test_terrain_from_the_sphere():
    """Ground at the station height everywhere: nothing to correct when the Bouguer mass is a cap (the sphere
    reference), a small positive correction when it is a slab (ground below the tangent plane)."""
    cell, radius = 100.0, 20000.0
    n = int(2 * radius / cell) + 9
    dem = np.full((n, n), 500.0)
    c = n * cell / 2
    args = (dem, 0.0, n * cell, cell, np.array([c]), np.array([c]), np.array([500.0]), 2.67, 2000.0, radius)
    sphere, info = gr.terrain_correction(*args, reference="sphere")
    plane, _ = gr.terrain_correction(*args)
    assert sphere[0] == pytest.approx(0.0, abs=1e-12) and info["reference"] == "sphere"
    assert plane[0] == pytest.approx(9.2e-4, rel=0.05)
    # a hill: from the sphere, its column starts at the lowered ground under it
    dem2 = dem.copy()
    j = int((c + 15000.0) / cell)
    dem2[:, j:j + 10] += 600.0
    s2, _ = gr.terrain_correction(dem2, *args[1:], reference="sphere")
    p2, _ = gr.terrain_correction(dem2, *args[1:])
    assert 0 < s2[0] < p2[0]
    with pytest.raises(gr.GravityError):
        gr.terrain_correction(*args, reference="ellipsoid")


def test_reduction_with_the_spherical_cap(client, project):
    ds, dem = _setup(client, project)
    assert client.put(f"/api/datasets/{ds['id']}/geophysics", json=REG).status_code == 200
    base = {"density": 2.67, "terrain_dem_id": dem["id"]}
    slab = job(client, project, "gravity.reduce", {"survey": ds["id"]}, base)
    cap = job(client, project, "gravity.reduce", {"survey": ds["id"]}, base | {"bouguer_geometry": "spherical_cap"})

    def rows(j):
        out = client.get(f"/api/datasets/{j['output_dataset_ids'][0]}").json()
        feats = client.get(f"/api/datasets/{out['id']}/features", params={"limit": 1000}).json()["features"]
        return out, {f["properties"]["tf_fid"] if "tf_fid" in f["properties"] else i: f["properties"]
                     for i, f in enumerate(feats)}

    o1, a = rows(slab)
    o2, b = rows(cap)
    red = o2["metadata"]["geophysics"]["reduction"]
    assert red["bouguer"].startswith("spherical cap") and red["terrain"]["reference"] == "sphere"
    assert o1["metadata"]["geophysics"]["reduction"]["terrain"]["reference"] == "plane"
    for k in a:
        p, q = a[k], b[k]
        assert q["bullard_b_mgal"] == pytest.approx(q["bouguer_corr_mgal"] - p["bouguer_corr_mgal"], abs=2e-4)
        assert q["bullard_b_mgal"] == pytest.approx(gr.bullard_b(np.array([q["h_used_m"]]), 2.67)[0], abs=2e-4)
        assert q["cba_mgal"] == pytest.approx(q["faa_mgal"] - q["bouguer_corr_mgal"] + q["tc_mgal"], abs=3e-4)
        # within 5 km the sphere and the tangent plane differ by at most a few hundredths of a mGal here
        assert abs(q["tc_mgal"] - p["tc_mgal"]) < 0.02
    assert "bullard_b_mgal" not in next(iter(a.values()))
