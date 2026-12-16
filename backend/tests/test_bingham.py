"""Bingham distribution: maximum-likelihood concentrations and eigenvector confidence regions.

References: the Mardia & Zemroch (1977) table of Bingham concentrations (as reproduced in PmagPy's `binglookup`), and a
Monte Carlo coverage test with samples drawn from Bingham distributions of known axes. Data are SYNTHETIC.
"""

import math

import numpy as np
import pytest

from terraforge.geology import orientation as ori

from .test_geology_api import imp

# (tau1, tau2) -> (k1, k2): Mardia & Zemroch (1977) table nodes, as in PmagPy binglookup
TABLE = {(0.02, 0.02): (-25.55, -25.55), (0.02, 0.04): (-25.56, -13.09), (0.02, 0.10): (-25.62, -5.76),
         (0.02, 0.20): (-25.64, -3.025), (0.12, 0.12): (-4.917, -4.917), (0.12, 0.16): (-4.868, -3.729),
         (0.12, 0.30): (-4.547, -1.481), (0.12, 0.44): (-3.992, 0.0)}


@pytest.mark.parametrize("taus,ks", TABLE.items())
def test_fit_matches_the_mardia_zemroch_table(taus, ks):
    k1, k2 = ori.bingham_fit(*taus)
    assert k1 == pytest.approx(ks[0], abs=0.006) and k2 == pytest.approx(ks[1], abs=0.006)


def test_moments_limits():
    c, m1, m2 = ori.bingham_moments(0.0, 0.0)
    assert c == pytest.approx(4 * math.pi) and m1 == pytest.approx(1 / 3) and m2 == pytest.approx(1 / 3)
    c, m1, m2 = ori.bingham_moments(-2000.0, -2000.0)  # concentrated at the x3 axis: E[x1²] -> 1 / (2 |k|)
    assert m1 == pytest.approx(1 / 4000, rel=2e-3) and m2 == pytest.approx(1 / 4000, rel=2e-3)


def _sample(k1, k2, n, rng):
    out = []
    while len(out) < n:  # rejection from the uniform sphere (independent of the estimator)
        x = rng.normal(size=(4000, 3))
        x /= np.linalg.norm(x, axis=1)[:, None]
        out.extend(x[rng.random(4000) < np.exp(k1 * x[:, 0] ** 2 + k2 * x[:, 1] ** 2)])
    return np.array(out[:n])


def _inside(st, i, true):
    el = st.ellipses[i]["semi_angles_deg"]
    vec = lambda tp: ori.lines_to_vectors(np.array([tp[0]]), np.array([tp[1]]))[0]  # noqa: E731
    c = vec(st.axes[i])
    a, b = [vec(st.axes[j]) for j in range(3) if j != i]
    t = true * np.sign(true @ c)
    return (math.atan2(t @ a, t @ c) / math.radians(el[0])) ** 2 + (math.atan2(t @ b, t @ c) / math.radians(el[1])) ** 2 <= 1


@pytest.mark.parametrize("k1,k2,axis,true", [(-20, -10, 2, (0, 0, 1.0)), (-20, -1, 0, (1.0, 0, 0))])
def test_confidence_regions_cover_the_true_axis_95_percent(k1, k2, axis, true):
    """Cluster (principal axis e3) and girdle (pole e1): 400 samples of 60 orientations; the 95 % region holds the
    true axis 95 % of the time (binomial standard error 1.1 %)."""
    rng = np.random.default_rng(1 if axis == 2 else 2)
    hits = [_inside(ori.bingham_stats(_sample(k1, k2, 60, rng)), axis, np.array(true)) for _ in range(400)]
    assert 0.92 < np.mean(hits) < 0.98
    st = ori.bingham_stats(_sample(k1, k2, 2000, rng))
    assert st.k[0] == pytest.approx(k1, rel=0.1) and st.k[1] == pytest.approx(k2, abs=max(0.5, 0.1 * abs(k2)))


def test_ellipse_geometry_and_undefined_axes():
    # boundary of an ellipse around the vertical with 10° toward north and 5° toward east
    tr, pl = ori.confidence_ellipse((0.0, 90.0), ((0.0, 0.0), (90.0, 0.0)), (10.0, 5.0), npts=9)
    assert 90 - pl[0] == pytest.approx(10.0, abs=1e-9) and 90 - pl[2] == pytest.approx(5.0, abs=1e-9)
    assert 90 - pl[4] == pytest.approx(10.0, abs=1e-9)
    # a perfect girdle: the two axes in the girdle plane are interchangeable, their regions undefined
    ang = np.linspace(0, 2 * np.pi, 200, endpoint=False)
    rng = np.random.default_rng(0)
    v = np.column_stack([np.cos(ang), np.sin(ang), 0.02 * rng.normal(size=200)])
    st = ori.bingham_stats(v)
    assert st.ellipses[0]["semi_angles_deg"] is not None and st.ellipses[0]["semi_angles_deg"][0] < 2
    assert st.ellipses[1]["semi_angles_deg"] is None and st.ellipses[2]["semi_angles_deg"] is None
    with pytest.raises(ori.OrientationError):
        ori.bingham_stats(v[:2])


def test_stereonet_reports_bingham(client, project):
    ds = imp(client, project, "structural_measurements")
    r = client.post(f"/api/datasets/{ds['id']}/structural/stereonet", json={
        "convention": "dip_direction/dip", "azimuth_field": "dip_direction", "inclination_field": "dip",
        "type_field": "structure_type", "types": ["foliation", "bedding"]})
    s = r.json()
    b = s["stats"]["bingham"]
    assert b["n"] == s["n_plotted"] and b["k"][0] <= b["k"][1] <= b["k"][2] == 0
    assert b["confidence"] == pytest.approx(0.95)
    # e3 (principal axis of the pole cluster) equals the eigen-analysis S1 axis
    e1t, e1p = s["stats"]["eigen"]["eigenvectors"][0]
    v1 = ori.line_to_vector(e1t, e1p)
    v3 = ori.line_to_vector(*b["axes"][2])
    assert abs(v1 @ v3) == pytest.approx(1.0, abs=1e-9)
    el = b["ellipses"][2]
    assert el["semi_angles_deg"] is not None and all(len(sg) > 1 for sg in el["segments"])
