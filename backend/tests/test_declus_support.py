"""Declustering, octant search and change of support — checked against exact or analytic answers.

All data are SYNTHETIC (fixed seeds).
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.special import ndtr

from terraforge.geology import kriging as K
from terraforge.geology import support as S
from terraforge.geology import variography as V
from terraforge.geology.declustering import cell_weights, decluster


# --- declustering ----------------------------------------------------------------------------------------------------

def _grid_with_cluster():
    """A 10 × 10 grid at 10 m spacing (value 1) and 21 more samples at the location of one grid node (value 10)."""
    gx, gy = np.meshgrid(np.arange(10) * 10.0, np.arange(10) * 10.0)
    grid = np.column_stack([gx.ravel(), gy.ravel(), np.zeros(100)])
    node = grid[55]
    xyz = np.vstack([grid, np.repeat(node[None], 21, axis=0)])
    z = np.concatenate([np.ones(100), np.full(21, 10.0)])
    return xyz, z


def test_cell_weights_exact_on_a_grid_with_a_cluster():
    xyz, z = _grid_with_cluster()
    # Cell = grid spacing: every cell holds one node, whatever the origin offset; the cluster shares its node's cell.
    w = cell_weights(xyz, 10.0, n_offsets=5)
    assert math.isclose(w.mean(), 1.0, rel_tol=1e-12)
    cluster_cell = np.r_[55, np.arange(100, 121)]
    others = np.setdiff1d(np.arange(121), cluster_cell)
    # 100 occupied cells; others carry 1/100 each, the 22 samples of the cluster cell 1/(100·22) each (×121 normalised)
    assert np.allclose(w[others], 121 / 100)
    assert np.allclose(w[cluster_cell], 121 / (100 * 22))
    mean = float((w * z).sum() / w.sum())
    assert math.isclose(mean, (99 * 1 + (1 + 21 * 10) / 22) / 100, rel_tol=1e-12)  # mean of the cell means


def test_decluster_search_finds_the_grid_spacing():
    xyz, z = _grid_with_cluster()
    r = decluster(xyz, z, min_size=2.0, max_size=40.0, n_sizes=39, criterion="min")
    naive = z.mean()
    assert math.isclose(r.naive_mean, naive)
    assert r.mean < naive and len(r.curve) == 39
    # cells up to the spacing isolate the cluster in one cell; the minimum is reached there
    assert r.mean == pytest.approx((99 + 211 / 22) / 100, rel=1e-9)
    assert 2.0 <= r.cell_size <= 10.0
    with pytest.raises(ValueError):
        decluster(xyz, z, criterion="median")


def test_declustering_combines_with_lengths():
    xyz = np.array([[0, 0, 0], [100, 0, 0], [100.5, 0, 0]], float)
    z = np.array([1.0, 3.0, 5.0])
    ln = np.array([2.0, 1.0, 3.0])
    r = decluster(xyz, z, lengths=ln, cell_size=10.0, n_offsets=1)
    # cells: {0} and {1, 2}: declustering weights 1/2, 1/4, 1/4 (×3); times lengths 2, 1, 3
    w = np.array([0.5, 0.25, 0.25]) * ln
    assert r.mean == pytest.approx(float((w * z).sum() / w.sum()), rel=1e-12)


# --- octant search ---------------------------------------------------------------------------------------------------

def test_octant_index():
    u = np.array([[1, 1, 1], [-1, 1, 1], [1, -1, 1], [-1, -1, -1], [0, 0, 0]], float)
    assert K.octants(u).tolist() == [7, 6, 5, 0, 7]


def _model():
    return V.Model(nugget=0.0, structures=[V.Structure("spherical", 1.0, (100.0, 100.0, 100.0))])


def test_octant_search_takes_samples_from_every_side():
    # Many samples just east of the target, one on each other side further away.
    rng = np.random.default_rng(3)
    east = np.column_stack([rng.uniform(1, 5, 30), rng.uniform(-2, 2, 30), rng.uniform(-2, 2, 30)])
    far = np.array([[-30, 0, 0], [0, -30, 0], [0, 30, 0], [0, 0, 30], [0, 0, -30], [-30, 30, 30]], float)
    xyz = np.vstack([east, far])
    z = np.r_[np.ones(30), np.full(6, 5.0)]
    t = np.zeros((1, 3))
    plain = K.krige(xyz, z, None, t, _model(), K.Search((80, 80, 80), min_samples=4, max_samples=12))
    octant = K.krige(xyz, z, None, t, _model(), K.Search((80, 80, 80), min_samples=4, max_samples=12, max_per_octant=2))
    assert plain.estimate[0] == pytest.approx(1.0, abs=1e-9)  # only the eastern cluster is used
    assert octant.estimate[0] > 1.05  # the far samples (5.0) now enter the system
    assert octant.n_samples[0] <= 12


def test_min_octants_leaves_extrapolated_blocks_unestimated():
    xyz = np.column_stack([np.linspace(0, 50, 20), np.zeros(20), np.zeros(20)])
    z = np.linspace(1, 2, 20)
    inside = np.array([[25.0, 0.0, 0.0]])
    outside = np.array([[-60.0, 40.0, 10.0]])  # every sample lies east, south and below it: one octant
    s = K.Search((100, 100, 100), min_samples=2, max_samples=12, max_per_octant=6, min_octants=2)
    assert np.isfinite(K.krige(xyz, z, None, inside, _model(), s).estimate[0])
    r = K.krige(xyz, z, None, outside, _model(), s)
    assert np.isnan(r.estimate[0]) and r.too_few_octants == 1
    with pytest.raises(ValueError):
        K.Search((1, 1, 1), min_samples=20, max_samples=24, max_per_octant=2).validate()


# --- change of support -----------------------------------------------------------------------------------------------

def test_hermite_polynomials_are_orthonormal():
    H = S.hermite(S.Y_GRID, 12)
    G = np.array([[np.trapezoid(H[i] * H[j] * S.G_GRID, S.Y_GRID) for j in range(12)] for i in range(12)])
    assert np.allclose(G, np.eye(12), atol=1e-9)


def test_lognormal_coefficients_and_permanence():
    """Z = m·exp(σY − σ²/2): φ_k = m σ^k/√k!, and block grades are lognormal with log-sd rσ.

    The data are the lognormal's quantiles at p = (i + ½)/n, so the empirical anamorphosis has no sampling noise
    (a random sample's few extreme values perturb the higher coefficients noticeably)."""
    from scipy.special import ndtri
    sigma, m, n = 0.8, 2.0, 400_000
    z = m * np.exp(sigma * ndtri((np.arange(n) + 0.5) / n) - sigma**2 / 2)
    an = S.anamorphosis(z, n_terms=60)
    analytic = np.array([m * sigma**k / math.sqrt(math.factorial(k)) for k in range(5)])
    assert np.allclose(an.coeffs[:5], analytic, atol=0.004)
    var = m**2 * (math.exp(sigma**2) - 1)
    r_true = 0.7
    bv = m**2 * (math.exp((r_true * sigma) ** 2) - 1)  # block variance of the lognormal with log-sd rσ
    res = S.change_of_support(z, np.ones_like(z), gamma_bar_vv=var - bv, cutoffs=[0.5, 1.0, 2.0, 3.0, 5.0],
                              point_variance=var, n_terms=60)
    assert res["r"] == pytest.approx(r_true, abs=0.01)
    sv = r_true * sigma
    for row in res["block_dgm"]:
        c = row["cutoff"]
        mu = math.log(m) - sv**2 / 2
        T = 1 - ndtr((math.log(c) - mu) / sv)
        Q = m * (1 - ndtr((math.log(c) - mu - sv**2) / sv))
        assert row["tonnage"] == pytest.approx(T, abs=0.005)
        assert row["metal"] == pytest.approx(Q, abs=0.01)
    assert res["block_dgm"][0]["metal"] < m  # metal above a positive cut-off is below the total
    assert res["variance_captured"] > 0.99 and not res["warnings"]


def test_gaussian_data_dgm_equals_affine():
    rng = np.random.default_rng(7)
    z = 10 + 2 * rng.standard_normal(200_000)
    res = S.change_of_support(z, np.ones_like(z), gamma_bar_vv=1.5, cutoffs=[8.0, 10.0, 11.0], n_terms=40)
    assert res["block_variance"] == pytest.approx(z.var() - 1.5, rel=1e-12)
    for a, b in zip(res["block_dgm"], res["block_affine"]):
        assert a["tonnage"] == pytest.approx(b["tonnage"], abs=0.004)
        assert a["grade"] == pytest.approx(b["grade"], abs=0.01)
    # mean preserved at cut-off below every value: metal = mean
    low = S.change_of_support(z, np.ones_like(z), 1.5, [-100.0], n_terms=40)
    assert low["block_dgm"][0]["metal"] == pytest.approx(z.mean(), abs=1e-3)
    assert low["block_dgm"][0]["tonnage"] == pytest.approx(1.0, abs=1e-6)


def test_block_variance_must_be_positive():
    z = np.random.default_rng(1).lognormal(size=1000)
    with pytest.raises(S.SupportError):
        S.change_of_support(z, np.ones_like(z), gamma_bar_vv=z.var() * 2, cutoffs=[1.0])


def test_block_variance_above_the_expansion_caps_r_with_a_warning():
    z = np.random.default_rng(5).lognormal(size=5000)
    res = S.change_of_support(z, np.ones_like(z), gamma_bar_vv=0.0, cutoffs=[1.0], point_variance=z.var() * 3)
    assert res["r"] == 1.0 and any("capped at 1" in w for w in res["warnings"])
