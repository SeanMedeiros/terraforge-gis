"""Coregionalisation: LMC validity, cross variograms, Goulard–Voltz fit, ordinary co-kriging (numerical checks on
SYNTHETIC fields simulated from a known LMC)."""

import numpy as np
import pytest

from terraforge.geology import coreg as CR
from terraforge.geology import kriging as K
from terraforge.geology import variography as V


def lmc_true():
    return CR.LMC(["Au", "Cu"], np.array([[0.2, 0.05], [0.05, 0.3]]), ["spherical", "exponential"],
                  [(60, 60, 60), (200, 200, 200)],
                  [np.array([[0.5, 0.4], [0.4, 0.6]]), np.array([[0.3, 0.1], [0.1, 0.4]])])


def test_psd_projection_and_validation():
    B = np.array([[1.0, 2.0], [2.0, 1.0]])  # eigenvalues 3, −1
    P = CR.psd_project(B)
    assert CR.is_psd(P) and not CR.is_psd(B)
    assert np.allclose(P, [[1.5, 1.5], [1.5, 1.5]])
    bad = lmc_true()
    bad.sills[0] = B
    assert any("positive semi-definite" in e for e in bad.validate())
    assert lmc_true().validate() == []
    d = lmc_true().to_dict()
    back = CR.LMC.from_dict(d)
    assert back.variables == ["Au", "Cu"] and np.allclose(back.sills[1], lmc_true().sills[1])


def test_lmc_direct_and_cross():
    m = lmc_true()
    h = np.array([[30.0, 0, 0], [0, 500.0, 0]])
    # direct model of Cu equals a single-variable model with the diagonal sills
    assert np.allclose(m.gamma(1, 1, h), m.direct(1).gamma(h))
    assert m.sill(0, 1) == pytest.approx(0.55) and m.cov(0, 1, np.zeros(3)) == pytest.approx(0.55)
    assert m.gamma(0, 1, h)[1] == pytest.approx(0.55, rel=1e-3)  # beyond the ranges (exponential: 3a practical)
    rho = m.correlation()
    assert rho[1]["rho"][0][1] == pytest.approx(0.4 / np.sqrt(0.5 * 0.6))


def test_cross_experimental_of_a_variable_with_itself_is_its_variogram():
    rng = np.random.default_rng(0)
    xyz = rng.uniform(0, 100, (200, 3))
    z = rng.normal(size=200)
    d = [V.Direction(0, 0, 90)]
    a = V.experimental(xyz, z, d, 10, 6)
    b = V.experimental(xyz, z, d, 10, 6, z2=z)
    assert [l["gamma"] for l in a[0]["lags"]] == pytest.approx([l["gamma"] for l in b[0]["lags"]])
    c = V.experimental(xyz, z, d, 10, 6, z2=-z)  # perfectly negatively correlated
    assert [l["gamma"] for l in c[0]["lags"]] == pytest.approx([-l["gamma"] for l in a[0]["lags"]])


def _exp_from_model(m, dirs, lag, n_lags):
    """Noise-free 'experimental' variograms computed from a model (to check the fit recovers it)."""
    out = {}
    for i in range(m.n):
        for j in range(i, m.n):
            ds = []
            for az, dip in dirs:
                u = V.direction_vector(az, dip)
                lags = [{"lag": (k + 1) * lag, "h": (k + 1) * lag, "pairs": 100 + 5 * k,
                         "gamma": float(m.gamma(i, j, (k + 1) * lag * u))} for k in range(n_lags)]
                ds.append({"azimuth": az, "dip": dip, "lags": lags})
            out[(i, j)] = ds
    return out


def test_goulard_voltz_recovers_the_sills_exactly():
    m = lmc_true()
    exp = _exp_from_model(m, [(0, 0), (90, 0)], 15, 20)
    fit, st = CR.fit_lmc(["Au", "Cu"], m.types, m.ranges, exp)
    assert np.allclose(fit.nugget, m.nugget, atol=1e-6)
    for a, b in zip(fit.sills, m.sills):
        assert np.allclose(a, b, atol=1e-6)
    assert max(st["weighted_rmse"].values()) < 1e-7 and fit.validate() == []


def test_goulard_voltz_keeps_the_model_valid_when_the_data_are_not():
    m = lmc_true()
    exp = _exp_from_model(m, [(0, 0)], 15, 20)
    for d in exp[(0, 1)]:  # cross variogram far above √(γ11 γ22): no valid model reproduces it
        for lg in d["lags"]:
            lg["gamma"] *= 3.0
    fit, st = CR.fit_lmc(["Au", "Cu"], m.types, m.ranges, exp)
    assert fit.validate() == []
    assert any("edge of validity" in w for w in st["warnings"])
    for B in [fit.nugget, *fit.sills]:
        assert B[0, 1] ** 2 <= B[0, 0] * B[1, 1] * (1 + 1e-9)


def _simulate(m, P1, P2, seed):
    """Joint Gaussian simulation of Z1 at P1 and Z2 at P2 from the LMC covariances (Cholesky)."""
    P = np.vstack([P1, P2])
    v = np.r_[np.zeros(len(P1), int), np.ones(len(P2), int)]
    D = P[:, None, :] - P[None, :, :]
    C = np.empty((len(P), len(P)))
    for a in (0, 1):
        for b in (0, 1):
            ia, ib = np.where(v == a)[0], np.where(v == b)[0]
            C[np.ix_(ia, ib)] = m.cov(a, b, D[np.ix_(ia, ib)])
    L = np.linalg.cholesky(C + 1e-10 * np.eye(len(P)))
    z = L @ np.random.default_rng(seed).normal(size=len(P))
    return z[: len(P1)] + 5.0, z[len(P1):] + 40.0  # means 5 and 40


def test_ock_without_cross_correlation_is_ordinary_kriging():
    m = lmc_true()
    m.nugget[0, 1] = m.nugget[1, 0] = 0.0
    for B in m.sills:
        B[0, 1] = B[1, 0] = 0.0
    rng = np.random.default_rng(1)
    P1, P2 = rng.uniform(0, 300, (40, 3)), rng.uniform(0, 300, (120, 3))
    z1, z2 = _simulate(lmc_true(), P1, P2, 2)
    s = K.Search((400, 400, 400), min_samples=2, max_samples=40)
    tg = rng.uniform(50, 250, (10, 3))
    ck = CR.cokrige(P1, z1, None, P2, z2, None, tg, m, s, block_size=(10, 10, 10), nd=(2, 2, 2))
    ok = K.krige(P1, z1, None, tg, m.direct(0), s, block_size=(10, 10, 10), nd=(2, 2, 2))
    assert np.allclose(ck.estimate, ok.estimate, rtol=1e-8)
    assert np.allclose(ck.variance, ok.variance, rtol=1e-7, atol=1e-10)
    assert np.allclose(ck.weight_secondary, 0, atol=1e-8)


def test_ock_is_exact_at_primary_data_and_never_worse_than_ok():
    m = lmc_true()
    m.nugget = np.zeros((2, 2))
    rng = np.random.default_rng(3)
    P1, P2 = rng.uniform(0, 300, (30, 3)), rng.uniform(0, 300, (90, 3))
    z1, z2 = _simulate(m, P1, P2, 4)
    s = K.Search((500, 500, 500), min_samples=2, max_samples=30)
    r = CR.cokrige(P1, z1, None, P2, z2, None, P1[:5], m, s)
    assert np.allclose(r.estimate, z1[:5], atol=1e-6) and np.allclose(r.variance, 0, atol=1e-8)
    tg = rng.uniform(0, 300, (25, 3))
    r = CR.cokrige(P1, z1, None, P2, z2, None, tg, m, s)
    assert np.all(r.variance <= r.ok_variance + 1e-9)
    assert np.mean(r.variance) < 0.97 * np.mean(r.ok_variance)  # the correlated secondary helps


def test_cokriging_reduces_the_error_on_a_simulated_field():
    m = lmc_true()
    rng = np.random.default_rng(7)
    P1 = rng.uniform(0, 400, (45, 3))
    P2 = rng.uniform(0, 400, (220, 3))
    T = rng.uniform(40, 360, (120, 3))
    errs = {"ok": [], "ock": [], "sock": []}
    for seed in range(6):
        z1all, z2 = _simulate(m, np.vstack([P1, T]), P2, 100 + seed)
        z1, truth = z1all[:45], z1all[45:]
        s = K.Search((600, 600, 600), min_samples=3, max_samples=24)
        ok = K.krige(P1, z1, None, T, m.direct(0), s)
        o = CR.cokrige(P1, z1, None, P2, z2, None, T, m, s)
        so = CR.cokrige(P1, z1, None, P2, z2, None, T, m, s, method="sock", means=(z1.mean(), z2.mean()))
        errs["ok"].append(np.mean((ok.estimate - truth) ** 2))
        errs["ock"].append(np.mean((o.estimate - truth) ** 2))
        errs["sock"].append(np.mean((so.estimate - truth) ** 2))
    assert np.mean(errs["ock"]) < np.mean(errs["ok"])
    assert np.mean(errs["sock"]) < np.mean(errs["ok"])


def test_guards():
    m = lmc_true()
    with pytest.raises(CR.CoregError):
        CR.cokrige(np.zeros((3, 3)), np.zeros(3), None, np.zeros((3, 3)), np.zeros(3), None, np.zeros((1, 3)), m,
                   K.Search((10, 10, 10)), method="sock")
    with pytest.raises(CR.CoregError):
        CR.fit_lmc(["a", "b"], ["spherical"], [(10, 10, 10)], {(0, 0): []})
