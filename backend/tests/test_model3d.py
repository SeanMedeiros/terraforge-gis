"""3-D geological modelling adapter: analytic cases with known geometry (dipping planes, a faulted horizon, an
erosional unconformity), orientation conventions, refusals and exporters."""

import numpy as np
import pytest

from terraforge.geology import model3d as m3

RNG = np.random.default_rng(7)


def _plane(z0, x, slope=0.2):
    return z0 - slope * x


def _dipping_input(res=(30, 30, 30), topo=None):
    xs, ys = RNG.uniform(100, 900, 10), RNG.uniform(100, 900, 10)
    pts = {"x": np.r_[xs, xs], "y": np.r_[ys, ys], "z": np.r_[_plane(-100, xs), _plane(-250, xs)], "surface": ["B"] * 10 + ["C"] * 10}
    dd, dip = 90.0, np.degrees(np.arctan(0.2))  # dips east at atan(0.2)
    n = m3.orientation_normal([dd], [dip])
    ori = {"x": [500.0], "y": [500.0], "z": [_plane(-100, 500)], "gx": n[:, 0], "gy": n[:, 1], "gz": n[:, 2], "surface": ["B"]}
    return m3.ModelInput(extent=(0, 1000, 0, 1000, -500, 0), resolution=res, series=[m3.Series("Strat", "stratigraphic", "erode", ["B", "C"])],
                         basement="D", points=pts, orientations=ori, topography=topo)


def test_orientation_normal_conventions():
    n = m3.orientation_normal([90, 180, 0], [30, 45, 0])
    assert np.allclose(n[0], [0.5, 0, np.cos(np.radians(30))])  # dips east → normal tilts east
    assert np.allclose(n[1], [0, -np.sin(np.radians(45)), np.cos(np.radians(45))])  # dips south
    assert np.allclose(n[2], [0, 0, 1])
    assert np.allclose(m3.orientation_normal([90], [30], overturned=[True])[0], -n[0])
    assert np.allclose(np.linalg.norm(n, axis=1), 1)


def test_dipping_planes_recovered_by_surfaces_and_block():
    r = m3.compute(_dipping_input())
    assert r.unit_ids[1] == "B" and r.unit_ids[2] == "C" and r.unit_ids[3] == "D"
    surf = {s["name"]: s for s in r.surfaces}
    for name, z0 in (("B", -100), ("C", -250)):
        v = surf[name]["vertices"]
        assert np.abs(v[:, 2] - _plane(z0, v[:, 0])).max() < 0.05  # metres, on a 1 km model
        tri = v[surf[name]["faces"]]
        area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum()
        expected = (r.x[-1] - r.x[0]) * (r.y[-1] - r.y[0]) * np.sqrt(1 + 0.2 ** 2)  # plane over the cell-centre span
        assert area / expected == pytest.approx(1, abs=0.01)  # no holes
    # every block cell is on the correct side of the true planes (cells cut by a plane excepted)
    X, Y, Z = np.meshgrid(r.x, r.y, r.z, indexing="ij")
    dz = (r.z[1] - r.z[0]) / 2 + 0.2 * (r.x[1] - r.x[0]) / 2
    sure_b = Z > _plane(-100, X) + dz
    sure_c = (Z < _plane(-100, X) - dz) & (Z > _plane(-250, X) + dz)
    sure_d = Z < _plane(-250, X) - dz
    assert (r.lith[sure_b] == 1).all() and (r.lith[sure_c] == 2).all() and (r.lith[sure_d] == 3).all()


def test_topography_air_and_geological_map():
    tx, ty = np.linspace(0, 1000, 41), np.linspace(0, 1000, 41)
    TZ = np.full((41, 41), -150.0)  # flat ground at -150 m: B outcrops where the plane is above -150 (x < 250 m)
    r = m3.compute(_dipping_input(topo=(tx, ty, TZ)))
    assert (r.lith[:, :, r.z > -150] == 0).all() and (r.lith[:, :, r.z < -160] > 0).all()
    gm = r.geological_map  # (ny, nx)
    west, east = r.x < 200, r.x > 300
    assert (gm[:, west] == 2).all()  # below the base of B (plane at -100 - 0.2x > -150 for x < 250) → C crops out
    assert (gm[:, east] == 1).all()


def test_faulted_horizon_offset_and_surfaces_do_not_bridge():
    xw, yw, xe, ye = RNG.uniform(50, 450, 6), RNG.uniform(50, 950, 6), RNG.uniform(550, 950, 6), RNG.uniform(50, 950, 6)
    fy = np.array([100, 500, 900, 100, 500, 900.0])
    fz = np.array([-100, -100, -100, -500, -500, -500.0])
    pts = {"x": np.r_[np.full(6, 500.0), xw, xe], "y": np.r_[fy, yw, ye], "z": np.r_[fz, np.full(6, -200.0), np.full(6, -300.0)],
           "surface": ["F1"] * 6 + ["A"] * 12}
    ori = {"x": [500.0, 200, 800], "y": [500.0, 500, 500], "z": [-300.0, -200, -300], "gx": [1.0, 0, 0], "gy": [0.0, 0, 0], "gz": [0.0, 1, 1],
           "surface": ["F1", "A", "A"]}
    mi = m3.ModelInput(extent=(0, 1000, 0, 1000, -600, 0), resolution=(40, 10, 60),
                       series=[m3.Series("Fault 1", "fault", "fault", ["F1"]), m3.Series("Strat", "stratigraphic", "erode", ["A"])],
                       basement="Base", points=pts, orientations=ori)
    r = m3.compute(mi)
    a = [k for k, v in r.unit_ids.items() if v == "A"][0]
    col = lambda x: r.lith[np.argmin(abs(r.x - x)), 5, :]  # noqa: E731
    zw = r.z[col(200) == a].min()
    ze = r.z[col(800) == a].min()
    assert zw == pytest.approx(-200, abs=10) and ze == pytest.approx(-300, abs=10)
    surf = {s["name"]: s for s in r.surfaces}
    va = surf["A"]["vertices"]
    assert np.abs(va[va[:, 0] < 450, 2] + 200).max() < 2 and np.abs(va[va[:, 0] > 550, 2] + 300).max() < 2
    tri = va[surf["A"]["faces"]]
    assert (np.ptp(tri[:, :, 2], axis=1) < 20).all()  # no triangle spans the 100 m throw
    assert np.abs(surf["F1"]["vertices"][:, 0] - 500).max() < 1


def test_erosional_unconformity_truncates_older_series():
    # young series: horizontal unconformity U at -150 that erodes an older series dipping east (B)
    xs, ys = RNG.uniform(100, 900, 10), RNG.uniform(100, 900, 10)
    pts = {"x": np.r_[xs, xs], "y": np.r_[ys, ys], "z": np.r_[np.full(10, -150.0), _plane(0, xs, 0.5)], "surface": ["U"] * 10 + ["B"] * 10}
    nb = m3.orientation_normal([90], [np.degrees(np.arctan(0.5))])[0]
    ori = {"x": [500.0, 500], "y": [500.0, 500], "z": [-150.0, -250], "gx": [0.0, nb[0]], "gy": [0.0, nb[1]], "gz": [1.0, nb[2]], "surface": ["U", "B"]}
    mi = m3.ModelInput(extent=(0, 1000, 0, 1000, -600, 0), resolution=(30, 6, 40),
                       series=[m3.Series("Cover", "stratigraphic", "erode", ["U"]), m3.Series("Old", "stratigraphic", "erode", ["B"])],
                       basement="Base", points=pts, orientations=ori)
    r = m3.compute(mi)
    ids = {v: k for k, v in r.unit_ids.items()}
    assert (r.lith[:, :, r.z > -140] == ids["U"]).all()  # cover above the unconformity everywhere
    vb = {s["name"]: s for s in r.surfaces}["B"]["vertices"]
    assert vb[:, 2].max() < -150 + (r.z[1] - r.z[0])  # older surface truncated at the unconformity
    assert np.abs(vb[:, 2] - _plane(0, vb[:, 0], 0.5)).max() < 1


def test_refusals_and_warnings():
    mi = _dipping_input()
    mi.orientations = {k: [] for k in ("x", "y", "z", "gx", "gy", "gz", "surface")}
    with pytest.raises(m3.ModelError, match="no orientation"):
        m3.check_input(mi)
    mi = _dipping_input()
    mi.points = {"x": mi.points["x"][:11], "y": mi.points["y"][:11], "z": mi.points["z"][:11], "surface": mi.points["surface"][:11]}
    with pytest.raises(m3.ModelError, match="'C' has 1 interface point"):
        m3.check_input(mi)
    mi = _dipping_input(res=(200, 200, 200))
    with pytest.raises(m3.ModelError, match="Resolution"):
        m3.check_input(mi)
    mi = _dipping_input()
    mi.series = [m3.Series("Strat", "stratigraphic", "erode", ["B", "C"]), m3.Series("F", "fault", "fault", ["F1"])]
    with pytest.raises(m3.ModelError, match="must come before"):
        m3.check_input(mi)
    mi = _dipping_input()
    mi.points["x"][10:] = 500.0  # C points collinear (all on x = 500)
    assert any("collinear" in w for w in m3.check_input(mi))


def test_exporters(tmp_path):
    r = m3.compute(_dipping_input(res=(8, 6, 5)))
    m3.write_vti(tmp_path / "m.vti", r)
    txt = (tmp_path / "m.vti").read_text()
    assert 'WholeExtent="0 8 0 6 0 5"' in txt
    vals = [int(v) for v in txt.split('format="ascii">')[1].split("</DataArray>")[0].split()]
    assert len(vals) == 240 and vals[:8] == list(r.lith[:, 0, 0])  # x varies fastest
    m3.write_obj(tmp_path / "s.obj", r.surfaces)
    lines = (tmp_path / "s.obj").read_text().splitlines()
    nv = sum(len(s["vertices"]) for s in r.surfaces)
    assert sum(ln.startswith("v ") for ln in lines) == nv and max(int(i) for ln in lines if ln.startswith("f ") for i in ln.split()[1:]) == nv


def test_steep_surface_is_complete():
    """A 63°-dipping interface (x = 400 − 0.5 z): the extracted surface must cover the model without holes."""
    zs, ys = RNG.uniform(-450, -50, 12), RNG.uniform(50, 950, 12)
    pts = {"x": 400 - 0.5 * zs, "y": ys, "z": zs, "surface": ["B"] * 12}
    n = np.array([1.0, 0.0, 0.5]) / np.sqrt(1.25)
    ori = {"x": [525.0], "y": [500.0], "z": [-250.0], "gx": [n[0]], "gy": [0.0], "gz": [n[2]], "surface": ["B"]}
    mi = m3.ModelInput(extent=(0, 1000, 0, 1000, -500, 0), resolution=(40, 20, 40), series=[m3.Series("S", "stratigraphic", "erode", ["B"])],
                       basement="A", points=pts, orientations=ori)
    r = m3.compute(mi)
    s = r.surfaces[0]
    v = s["vertices"]
    assert np.abs(v[:, 0] - (400 - 0.5 * v[:, 2])).max() < 0.5
    tri = v[s["faces"]]
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1).sum()
    assert area / ((r.y[-1] - r.y[0]) * (r.z[-1] - r.z[0]) * np.sqrt(1.25)) == pytest.approx(1, abs=0.01)


def test_gempy_weight_cache_is_private(tmp_path, monkeypatch):
    """GemPy writes its interpolation weights as pickle files; they must go to a private folder of the data directory
    (0700), not to the shared <tmp>/gempy_cache (other users' failures, readable files), and are never read back from
    disk (IN_MEMORY_CACHE)."""
    import os
    import stat
    import tempfile

    from gempy_engine.modules.weights_cache.weights_cache_interface import WeightCache

    shared = tmp_path / "shared-tmp"
    shared.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(shared))  # what <tmp> would be for gempy's default
    private = m3._private_gempy_cache()
    sol = m3.solve(_dipping_input(res=(12, 12, 12)))
    assert sol.lith.size == 12 ** 3
    assert WeightCache.disk_cache_dir == private and not (shared / "gempy_cache").exists()
    assert stat.S_IMODE(os.stat(private).st_mode) == 0o700
    assert any(f.endswith(".pkl") for f in os.listdir(private))  # the cache really lands there
