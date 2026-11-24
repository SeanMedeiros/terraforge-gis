"""Resistivity array maths against textbook closed forms."""

import math

import numpy as np
import pytest

from terraforge.geophysics import resistivity as rs

X = np.arange(0, 100.0, 5.0)  # 20 electrodes, 5 m


def test_geometric_factors_of_standard_arrays():
    a = 5.0
    # Wenner alpha: A M N B with spacing a -> k = 2 pi a
    assert rs.geometric_factor(X, [0], [3], [1], [2])[0] == pytest.approx(2 * math.pi * a)
    # dipole-dipole B A M N, dipole a, separation n a -> k = pi n (n+1)(n+2) a
    for n in (1, 2, 4):
        k = rs.geometric_factor(X, [1], [0], [1 + n], [2 + n])[0]
        assert abs(k) == pytest.approx(math.pi * n * (n + 1) * (n + 2) * a)
    # Schlumberger AB/2 = L, MN/2 = l -> k = pi (L^2 - l^2) / (2 l)
    k = rs.geometric_factor(X, [0], [18], [8], [10])[0]
    L, l = 45.0, 5.0
    assert k == pytest.approx(math.pi * (L**2 - l**2) / (2 * l))
    # pole-pole: k = 2 pi AM ; pole-dipole: k = 2 pi AM AN / MN
    assert rs.geometric_factor(X, [0], [-1], [3], [-1])[0] == pytest.approx(2 * math.pi * 15)
    assert abs(rs.geometric_factor(X, [0], [-1], [2], [3])[0]) == pytest.approx(2 * math.pi * 10 * 15 / 5)
    with pytest.raises(rs.ERTError):
        rs.geometric_factor(X, [0], [3], [0], [2])


def test_median_depth_edwards_table():
    a = 5.0
    assert rs.median_depth(X, [0], [3], [1], [2])[0] == pytest.approx(0.519 * a, abs=0.002 * a)  # Wenner
    assert rs.median_depth(X, [1], [0], [2], [3])[0] == pytest.approx(0.416 * a, abs=0.002 * a)  # dipole-dipole n=1
    assert rs.median_depth(X, [0], [-1], [1], [-1])[0] == pytest.approx(0.867 * a, abs=0.002 * a)  # pole-pole
    # deeper for larger separations
    d = rs.median_depth(X, [1, 1, 1], [0, 0, 0], [2, 3, 4], [3, 4, 5])
    assert np.all(np.diff(d) > 0)


def test_classify_and_pseudo_x():
    t = rs.classify(X, [0, 1, 0, 0, 0], [3, 0, 18, -1, -1], [1, 2, 8, 3, 2], [2, 3, 10, -1, 3])
    assert t == ["wenner", "dipole-dipole", "schlumberger", "pole-pole", "pole-dipole"]
    assert rs.pseudo_x(X, [0], [3], [1], [2])[0] == pytest.approx(7.5)


def test_qc_flags_and_reciprocals():
    a = [0, 1, 1, 0, 2]
    b = [3, 0, 0, 3, 5]
    m = [1, 2, 2, 1, 3]
    n = [2, 3, 3, 2, 4]
    # rows 0/3 and 1/2 are repeats; add a reciprocal of row 1: (M,N,A,B) = (2,3,1,0)
    a += [2]
    b += [3]
    m += [1]
    n += [0]
    r = np.array([2.0, 0.5, 0.5, 2.0, -1.0, 0.55])  # 10 % reciprocal error on rows 1/5, one negative
    k = rs.geometric_factor(X, a, b, m, n)
    q = rs.qc(a, b, m, n, r, k, max_recip_pct=5)
    assert "negative_rhoa" in q.flags[4]
    assert q.reciprocal_error[1] == pytest.approx(abs(0.5 - 0.55) / 0.525 * 100)
    assert "reciprocal_error" in q.flags[1] and "reciprocal_error" in q.flags[5]
    assert q.summary["n_repeats"] == 2 and q.summary["n_with_reciprocal"] >= 2


def test_unified_format_roundtrip(tmp_path):
    a, b, m, n = np.array([0, 1]), np.array([3, 0]), np.array([1, 2]), np.array([2, -1])
    p = tmp_path / "t.ohm"
    rs.write_unified(p, X, np.zeros_like(X), a, b, m, n, {"r": np.array([1.5, 2.5]), "ip": np.array([10.0, 12.0])})
    d = rs.parse_unified(p.read_text())
    assert d["electrodes"].shape == (20, 2)
    assert list(d["data"]["a"]) == [0, 1] and list(d["data"]["n"]) == [2, -1]
    assert np.allclose(d["data"]["r"], [1.5, 2.5])
    with pytest.raises(rs.ERTError):
        rs.parse_unified("3\n# x z\n0 0\n1 0\n2 0\n1\n# a b m n r\n1 2 3 9 1.0\n")
