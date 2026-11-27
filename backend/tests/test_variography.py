"""3-D variography: rotation convention, models, directional experimental variograms (exact cases), variogram maps,
recovery of a known anisotropic model from simulated Gaussian fields, fitting, API and model versions."""

from __future__ import annotations

import math

import numpy as np
import pytest

from terraforge.geology import variography as V

from .conftest import wait_job
from .test_bhedit import bh  # noqa: F401  (fixture)


def test_rotation_convention():
    R = V.axes(0, 0, 0)
    assert np.allclose(R, [[0, 1, 0], [1, 0, 0], [0, 0, 1]])  # major north, semi east, minor up
    for a, d, r in [(30, 20, 10), (275, 65, -40), (0, 90, 0)]:
        R = V.axes(a, d, r)
        assert np.allclose(R @ R.T, np.eye(3), atol=1e-12)
        assert V.vector_to_direction(R[0]) == pytest.approx((a % 360, d), abs=1e-9) if d < 90 else True
    R = V.axes(0, 0, 30)  # positive rake: the semi axis (towards east) dips 30°
    assert V.vector_to_direction(R[1]) == pytest.approx((90, 30))
    R = V.axes(45, 30, 0)  # zero rake keeps the semi axis horizontal
    assert R[1][2] == pytest.approx(0) and V.vector_to_direction(R[1])[0] == pytest.approx(135)
    assert V.direction_vector(90, 0) == pytest.approx([1, 0, 0])
    assert V.direction_vector(0, 90) == pytest.approx([0, 0, -1], abs=1e-12)


def test_model_shapes_and_anisotropy():
    sph = V.Model(0.2, [V.Structure("spherical", 0.8, (100, 50, 10))], azimuth=30, dip=20, rake=10)
    R = sph.R
    for k, a in enumerate((100, 50, 10)):
        assert sph.gamma(a * R[k][None])[0] == pytest.approx(1.0)  # sill reached at the range on each axis
        assert sph.gamma(0.999 * a * R[k][None])[0] < 1.0
        assert sph.gamma(0.5 * a * R[k][None])[0] == pytest.approx(0.2 + 0.8 * (0.75 - 0.0625))
    assert sph.gamma(np.zeros((1, 3)))[0] == 0  # nugget only for h > 0
    assert sph.gamma(1e-6 * R[0][None])[0] == pytest.approx(0.2, abs=1e-6)
    ex = V.Model(0, [V.Structure("exponential", 1, (60, 60, 60))])
    assert ex.gamma_along(77, 13, np.array([60.0]))[0] == pytest.approx(1 - math.exp(-3))  # practical range: 95 %
    ga = V.Model(0, [V.Structure("gaussian", 1, (60, 60, 60))])
    assert ga.gamma_along(0, 0, np.array([60.0]))[0] == pytest.approx(1 - math.exp(-3))
    nested = V.Model(0.1, [V.Structure("spherical", 0.4, (20, 20, 20)), V.Structure("exponential", 0.5, (200, 100, 50))])
    assert nested.sill == pytest.approx(1.0)
    d = nested.to_dict()
    assert V.Model.from_dict(d).gamma_along(10, 5, np.array([33.0]))[0] == pytest.approx(nested.gamma_along(10, 5, np.array([33.0]))[0])
    assert set(d["axes"]) == {"major", "semi", "minor"}
    with pytest.raises(ValueError):
        V.Structure("cubic", 1, (1, 1, 1))


def _grid(n=8, s=10.0):
    g = np.arange(n) * s
    X, Y, Z = np.meshgrid(g, g, g, indexing="ij")
    return np.column_stack([X.ravel(), Y.ravel(), Z.ravel()])


def test_experimental_exact_on_a_linear_trend():
    xyz = _grid()
    z = xyz[:, 0].copy()  # z = x: gamma(h) = hx²/2 exactly
    dirs = [V.Direction(90, 0, 5, None, "E"), V.Direction(0, 0, 5, None, "N"), V.Direction(0, 90, 5, None, "down")]
    e = V.experimental(xyz, z, dirs, 10.0, 5)
    for lg in e[0]["lags"]:
        assert lg["gamma"] == pytest.approx(lg["lag"] ** 2 / 2) and lg["h"] == pytest.approx(lg["lag"])
    assert all(lg["gamma"] == pytest.approx(0) for lg in e[1]["lags"] + e[2]["lags"])
    # pair counts on a lattice: along E at lag k there are (n-k)·n·n pairs
    assert [lg["pairs"] for lg in e[0]["lags"]] == [(8 - k) * 64 for k in range(1, 6)]
    # angular tolerance: a 45° diagonal pair is excluded at 22.5° and included at 46°
    xy = np.array([[0.0, 0, 0], [10, 10, 0]])
    assert V.experimental(xy, np.array([0.0, 1]), [V.Direction(90, 0, 22.5)], 14.142, 1)[0]["lags"][0]["pairs"] == 0
    assert V.experimental(xy, np.array([0.0, 1]), [V.Direction(90, 0, 46)], 14.142, 1)[0]["lags"][0]["pairs"] == 1
    # bandwidth: the same pair is excluded when the perpendicular offset (10 m) exceeds it
    assert V.experimental(xy, np.array([0.0, 1]), [V.Direction(90, 0, 46, 5.0)], 14.142, 1)[0]["lags"][0]["pairs"] == 0
    # pair restriction by hole
    hole = (xyz[:, 0] // 10).astype(int)  # one "hole" per x column: E pairs are all between holes
    assert V.experimental(xyz, z, dirs[:1], 10.0, 2, hole=hole, pairs="within_holes")[0]["lags"][0]["pairs"] == 0


def test_variogram_map_exact():
    xyz = _grid()
    m = V.variogram_map(xyz, xyz[:, 0].copy(), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), 10.0, 4, 1.0)
    g = np.array([[np.nan if v is None else v for v in row] for row in m["gamma"]])
    c = 4
    for k in range(1, 5):
        assert g[c, c + k] == pytest.approx((10 * k) ** 2 / 2) and g[c, c - k] == pytest.approx((10 * k) ** 2 / 2)
        assert g[c + k, c] == pytest.approx(0)
    assert np.isnan(g[c, c])
    assert np.allclose(np.nan_to_num(g), np.nan_to_num(g[::-1, ::-1]))  # symmetric


def _simulate(model: V.Model, xyz: np.ndarray, n_real: int, seed: int) -> np.ndarray:
    d = xyz[:, None, :] - xyz[None, :, :]
    C = model.sill - model.gamma(d)
    L = np.linalg.cholesky(C + 1e-9 * np.eye(len(xyz)))
    return L @ np.random.default_rng(seed).standard_normal((len(xyz), n_real))


def test_known_anisotropic_model_is_recovered():
    truth = V.Model(0.1, [V.Structure("spherical", 0.9, (70.0, 35.0, 20.0))], azimuth=0, dip=0, rake=0)
    xyz = _grid(11, 8.0)  # 80 m cube, 1331 points
    Z = _simulate(truth, xyz, 40, 3)
    dirs = [V.Direction(0, 0, 10, 4.0, "major N"), V.Direction(90, 0, 10, 4.0, "semi E"), V.Direction(0, 90, 10, 4.0, "minor vertical")]
    # pool the experimental variograms of all realisations (sums of squared differences and pair counts)
    acc = None
    for r in range(Z.shape[1]):
        e = V.experimental(xyz, Z[:, r] - Z[:, r].mean(), dirs, 8.0, 7)
        if acc is None:
            acc = e
            for d in acc:
                for lg in d["lags"]:
                    lg["sum"] = (lg["gamma"] or 0) * lg["pairs"]
        else:
            for d0, d in zip(acc, e):
                for a, b in zip(d0["lags"], d["lags"]):
                    a["sum"] += (b["gamma"] or 0) * b["pairs"]
    for d in acc:
        for lg in d["lags"]:
            lg["gamma"] = lg["sum"] / lg["pairs"] / Z.shape[1]
    # the pooled experimental variograms follow the true model (finite-domain bias: within 0.1 of the unit sill)
    for d in acc:
        for lg in d["lags"]:
            assert lg["gamma"] == pytest.approx(float(truth.gamma_along(d["azimuth"], d["dip"], np.array([lg["h"]]))[0]), abs=0.1)
    start = V.Model(0.3, [V.Structure("spherical", 0.5, (40.0, 40.0, 40.0))])
    f = V.fit(start, acc, V.FitSpec())
    m = f["model"]
    r = m["structures"][0]["ranges"]
    assert m["nugget"] == pytest.approx(0.1, abs=0.07)
    assert m["sill"] == pytest.approx(1.0, abs=0.15)
    assert r[0] == pytest.approx(70, rel=0.25) and r[1] == pytest.approx(35, rel=0.25) and r[2] == pytest.approx(20, rel=0.25)
    assert f["relative_rmse"] < 0.05 and f["warnings"] == [] and f["ranges_fitted"] == ["major", "semi-major", "minor"]
    # with only the major direction the other ranges are not identifiable: they are kept and reported
    f1 = V.fit(start, acc[:1], V.FitSpec(), data_variance=1.0)
    assert f1["model"]["structures"][0]["ranges"][1:] == [40.0, 40.0] and f1["ranges_fitted"] == ["major"]
    assert "semi-major, minor axis" in f1["warnings"][0]
    # a variogram that never levels off: the range runs to its bound and the sill is far from the variance
    lin = [{"azimuth": 0, "dip": 0, "lags": [{"lag": h, "h": h, "pairs": 50, "gamma": 0.01 * h} for h in range(1, 11)]}]
    f3 = V.fit(V.Model(0, [V.Structure("spherical", 0.05, (5.0, 5.0, 5.0))]), lin, V.FitSpec(), data_variance=0.05)
    assert any("upper bound" in w for w in f3["warnings"]) and any("data variance" in w for w in f3["warnings"])
    # fixed parameters stay fixed; Cressie weighting runs
    f2 = V.fit(start, acc, V.FitSpec(fix_nugget=True, weighting="cressie"))
    assert f2["model"]["nugget"] == 0.3
    with pytest.raises(ValueError):
        V.fit(start, acc, V.FitSpec(fix_nugget=True, fix_sills=True, fix_ranges=True))


def test_rotated_model_fit_with_known_angles():
    """Fit along the axes of a rotated ellipsoid with the rotation given (as in practice)."""
    truth = V.Model(0.0, [V.Structure("exponential", 1.0, (90.0, 40.0, 25.0))], azimuth=40, dip=25, rake=15)
    R = truth.R
    exp = []
    for k in range(3):
        az, dip = V.vector_to_direction(R[k])
        hs = np.arange(1, 9) * 10.0
        g = truth.gamma_along(az, dip, hs)
        exp.append({"azimuth": az, "dip": dip, "lags": [{"lag": h, "h": h, "pairs": 100, "gamma": float(x)} for h, x in zip(hs, g)]})
    f = V.fit(V.Model(0.2, [V.Structure("exponential", 0.6, (50.0, 50.0, 50.0))], 40, 25, 15), exp, V.FitSpec())
    assert f["model"]["structures"][0]["ranges"] == pytest.approx([90, 40, 25], rel=1e-3)
    assert f["model"]["nugget"] == pytest.approx(0, abs=1e-3) and f["relative_rmse"] < 1e-4


def test_variography_api(client, project, bh):  # noqa: F811
    ds = bh["id"]
    spec = {"table": "assay", "field": "Au_ppm", "domain_table": "lithology", "domain_field": "UNIT", "domain_value": "Pms"}
    r = client.post(f"/api/datasets/{ds}/boreholes/variogram/experimental", json={
        **spec, "directions": [{"azimuth": 0, "dip": 0, "angle_tol": 90, "label": "omni-horizontal"},
                               {"azimuth": 300, "dip": 60, "angle_tol": 20, "label": "down hole"}], "n_lags": 10})
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["lag_default"] and e["lag"] == pytest.approx(2.0) and e["data"]["n"] > 100 and e["data"]["unit"] == "ppm"
    assert sum(lg["pairs"] for lg in e["directions"][1]["lags"]) > 100
    assert e["counts"]["located"] == e["data"]["n"]
    m = client.post(f"/api/datasets/{ds}/boreholes/variogram/map", json={**spec, "plane": "vertical_ew", "n_cells": 6}).json()
    assert len(m["gamma"]) == 13 and len(m["gamma"][0]) == 13 and m["plane"] == "vertical_ew"
    assert client.post(f"/api/datasets/{ds}/boreholes/variogram/experimental", json={**spec, "field": "nope", "directions": [{"azimuth": 0, "dip": 0}]}).status_code == 422
    model = {"nugget": 0.001, "structures": [{"type": "spherical", "sill": 0.1, "ranges": [50, 50, 20]}], "azimuth": 300, "dip": 60, "rake": 0}
    f = client.post(f"/api/projects/{project['id']}/variograms/fit", json={"experimental": e["directions"], "model": model, "min_pairs": 5})
    assert f.status_code == 200, f.text
    f = f.json()
    assert len(f["curves"]) == 2 and f["model"]["sill"] > 0 and "weighted_rmse" in f
    ev = client.post(f"/api/projects/{project['id']}/variograms/fit", json={"experimental": e["directions"], "model": model, "evaluate_only": True}).json()
    assert ev["model"]["nugget"] == 0.001 and len(ev["curves"][0]["h"]) == 80
    bad = {**model, "structures": [{"type": "spherical", "sill": 1, "ranges": [0, 1, 1]}]}
    assert client.post(f"/api/projects/{project['id']}/variograms/fit", json={"experimental": e["directions"], "model": bad}).status_code == 422

    # versioned storage
    body = {"name": "Au Pms", "dataset_id": ds, "source": spec, "model": f["model"], "experimental": {"directions": e["directions"], "lag": e["lag"]},
            "fit": {"settings": f["settings"], "weighted_rmse": f["weighted_rmse"]}, "notes": "first fit"}
    v1 = client.post(f"/api/projects/{project['id']}/variograms", json=body)
    assert v1.status_code == 201, v1.text
    v1 = v1.json()
    assert v1["version"] == 1 and v1["source"]["dataset_name"] and v1["model"]["axes"]["major"]["dip"] == pytest.approx(60)
    v2 = client.post(f"/api/projects/{project['id']}/variograms", json={**body, "notes": "refit"}).json()
    assert v2["version"] == 2 and v2["id"] != v1["id"]
    lst = client.get(f"/api/projects/{project['id']}/variograms").json()
    assert len(lst) == 1 and lst[0]["version"] == 2 and lst[0]["versions"] == 2
    assert [x["version"] for x in client.get(f"/api/variograms/{v1['id']}/versions").json()] == [2, 1]
    assert client.get(f"/api/variograms/{v1['id']}").json()["notes"] == "first fit"  # earlier versions are unchanged
    assert client.delete(f"/api/variograms/{v2['id']}").status_code == 204
    assert client.get(f"/api/projects/{project['id']}/variograms").json()[0]["version"] == 1
    assert client.post(f"/api/projects/{project['id']}/variograms", json={**body, "dataset_id": "00000000-0000-0000-0000-000000000000"}).status_code == 422
