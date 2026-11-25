"""Kamb and exponential-Kamb density contouring: statistical calibration, exact counts, Fisher reference, API."""

from __future__ import annotations

import math

import numpy as np
import pytest

from terraforge.geology import orientation as o

from .conftest import SAMPLES, upload


def _uniform(rng, n):
    v = rng.normal(size=(n, 3))
    return v / np.linalg.norm(v, axis=1)[:, None]


def _fisher(rng, n, kappa, trend, plunge):
    """Fisher-distributed unit vectors around (trend, plunge) (Wood 1994 for the angle; uniform azimuth)."""
    u = rng.random(n)
    w = 1 + np.log(u + (1 - u) * np.exp(-2 * kappa)) / kappa  # cos of the angle to the mean
    phi = rng.random(n) * 2 * math.pi
    s = np.sqrt(1 - w * w)
    local = np.column_stack([s * np.cos(phi), s * np.sin(phi), w])
    m = o.line_to_vector(trend, plunge)
    a = np.array([1.0, 0, 0]) if abs(m[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = np.cross(m, a)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(m, e1)
    return local[:, :1] * e1 + local[:, 1:2] * e2 + local[:, 2:] * m


@pytest.mark.parametrize("method", ["kamb", "exponential_kamb"])
def test_uniform_data_give_3_sigma_with_unit_spread(method):
    """By construction randomly oriented axes have density 3σ ± 1σ at every node (Kamb 1959; Vollmer 1995)."""
    rng = np.random.default_rng(42)
    nodes = o.lines_to_vectors(np.array([0.0, 123.0, 250.0]), np.array([90.0, 40.0, 5.0]))
    vals = np.array([o.kamb_density(_uniform(rng, 250), nodes, method).values for _ in range(600)])
    assert np.allclose(vals.mean(axis=0), 3.0, atol=0.12)
    assert np.allclose(vals.std(axis=0), 1.0, atol=0.08)
    # other significance multiplier: the expectation follows it
    vals4 = np.array([o.kamb_density(_uniform(rng, 250), nodes[:1], method, sigma=4.0).values for _ in range(300)])
    assert vals4.mean() == pytest.approx(4.0, abs=0.15) and vals4.std() == pytest.approx(1.0, abs=0.1)


def test_classic_kamb_counting_cone_is_exact():
    n = 100
    d = o.kamb_density(np.tile([[0, 0, -1.0]], (n, 1)), o.lines_to_vectors(np.array([0.0]), np.array([90.0])), "kamb")
    assert d.counting_angle_deg == pytest.approx(math.degrees(math.acos(100 / 109)))  # A = 9/(n+9)
    # 10 axes at the node (one stored as the antipode), 90 far away
    node = o.line_to_vector(45, 30)
    far = o.line_to_vector(225 - 90, 0)
    v = np.vstack([np.tile(node, (9, 1)), -node, np.tile(far, (90, 1))])
    d = o.kamb_density(v, node[None, :], "kamb")
    a = 9 / 109
    assert d.values[0] == pytest.approx(10 / math.sqrt(100 * a * (1 - a)))


def test_fisher_cluster_peak_and_count():
    """Peak at the true mean; count in the Kamb cone at the mean as predicted by the Fisher distribution."""
    rng = np.random.default_rng(7)
    n, kappa = 2000, 50.0
    v = _fisher(rng, n, kappa, 40.0, 30.0)
    d = o.kamb_density(v, o.line_to_vector(40, 30)[None, :], "kamb")
    theta = math.radians(d.counting_angle_deg)
    expected = n * (math.exp(kappa) - math.exp(kappa * math.cos(theta))) / (math.exp(kappa) - math.exp(-kappa))
    a = 9 / (n + 9)
    count = d.values[0] * math.sqrt(n * a * (1 - a))
    assert count == pytest.approx(expected, abs=4 * math.sqrt(expected))
    for method in ("kamb", "exponential_kamb"):
        ax, g = o.density_grid(v, "equal_area", method)
        inside = np.hypot(*np.meshgrid(ax, ax)) <= 1
        iy, ix = np.unravel_index(np.argmax(np.where(inside, g.values, -np.inf)), g.values.shape)
        t, p = o.unproject(np.array([ax[ix]]), np.array([ax[iy]]))
        assert o.angle_between_lines(float(t[0]), float(p[0]), 40, 30) < 2.5, method


def test_contours_lie_on_their_level_and_rim_is_continuous():
    rng = np.random.default_rng(3)
    v = _fisher(rng, 400, 20.0, 90.0, 2.0)  # near-horizontal cluster: straddles the primitive circle
    ax, g = o.density_grid(v, "equal_area", "exponential_kamb")
    for level in (4.0, 8.0):
        paths = o.contour_lines(ax, g.values, level)
        assert paths
        pts = np.array([p for path in paths for p in path])
        t, pl = o.unproject(pts[:, 0], pts[:, 1])
        dens = o.kamb_density(v, o.lines_to_vectors(t, pl), "exponential_kamb").values
        assert np.median(np.abs(dens - level)) < 0.05 * level  # grid interpolation only
    # antipodal points on the rim have the same density (axial data)
    east = o.kamb_density(v, o.lines_to_vectors(np.array([90.0]), np.array([0.0])), "exponential_kamb").values[0]
    t, pl = o.unproject(np.array([-1.0]), np.array([0.0]))
    west = o.kamb_density(v, o.lines_to_vectors(t, pl), "exponential_kamb").values[0]
    assert west == pytest.approx(east, rel=1e-9)
    # round trip of the inverse projection, both nets
    tt, pp = rng.uniform(0, 360, 200), rng.uniform(0, 90, 200)
    for kind in ("equal_area", "equal_angle"):
        t2, p2 = o.unproject(*o.project(tt, pp, kind).T, kind)
        assert np.allclose(p2, pp, atol=1e-9) and np.allclose(np.cos(np.radians(t2 - tt))[pp < 89.9], 1, atol=1e-9)


def test_stereonet_api_contours(client, project):
    up = upload(client, SAMPLES / "synthetic_geology_utm23s.gpkg")
    item = up["items"][0]
    ds = client.post(f"/api/projects/{project['id']}/datasets/import?upload_id={up['upload_id']}",
                     json={"path": item["path"], "layer": "structural_measurements"}).json()
    f = client.get(f"/api/datasets/{ds['id']}/structural/fields").json()["planar"]
    base = {"convention": "dip_direction/dip", "azimuth_field": f["dip_direction"], "inclination_field": f["dip"]}
    r = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={**base, "contours": "kamb"}).json()
    d = r["stats"]["density"]
    n = r["n_plotted"]
    assert d["method"] == "kamb" and d["n"] == n and d["expected_uniform"] == 3
    assert d["counting_area_percent"] == pytest.approx(100 * 9 / (n + 9))
    assert d["levels"][:2] == [2.0, 4.0] and all(lv < d["max"] for lv in d["levels"])
    assert len(d["grid"]["values"]) == d["grid"]["size"] == 101
    # the density maximum is close to the Fisher mean pole of this unimodal synthetic set
    fm = r["stats"]["fisher"]
    assert o.angle_between_lines(d["max_trend"], d["max_plunge"], fm["mean_trend"], fm["mean_plunge"]) < 15
    m = client.post(f"/api/datasets/{ds['id']}/structural/stereonet",
                    json={**base, "contours": "exponential_kamb", "contour_units": "mud", "contour_levels": [1, 3, 0, -2]}).json()
    dm = m["stats"]["density"]
    assert dm["units"] == "mud" and dm["expected_uniform"] == 1 and dm["levels"] == [1.0, 3.0]
    e = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={**base, "contours": "exponential_kamb"}).json()
    assert dm["max"] == pytest.approx(e["stats"]["density"]["max"] / 3, rel=1e-9)
    assert "density" not in client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json=base).json()["stats"]
    assert not any("not statistically meaningful" in w for w in e["warnings"])
    ids = [i["id"] for i in r["items"][:5]]
    few = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={**base, "contours": "kamb", "ids": ids}).json()
    assert few["n_plotted"] == 5 and any("not statistically meaningful" in w for w in few["warnings"])
