"""Implicit 3-D geological modelling: adapter around GemPy (pure functions, no database).

Method: GemPy's universal co-kriging of a scalar potential field per structural series (Lajaunie et al. 1997;
de la Varga et al. 2019). Interface points of one surface share a scalar value; orientations constrain the
gradient. Series are stacked youngest first; an *erode* series truncates older ones, an *onlap* series is truncated
by the older surface it rests on, and *fault* series offset every younger-than-basement stratigraphic series.

TerraForge conventions (stated in the model metadata):
* A unit's interface points mark the **base** of that unit (GemPy convention: the volume above a surface takes the
  surface's name). The last unit of the pile below every surface is the basement.
* Orientations are geological planes given as dip direction / dip in **grid** azimuths after convergence correction;
  the gradient is the upward normal n = (sin δ sin θ, sin δ cos θ, cos δ), i.e. layers are assumed upright unless
  the source is marked overturned (normal reversed).
* Lithology ids: 0 = above topography (air), 1..n = units in pile order, then basement.
* Surfaces are extracted by marching cubes (Lewiner et al. 2003, scikit-image) on the computed scalar fields at the
  interface values, separately inside every fault block and only where the unit actually lies on an older unit in the
  computed block: triangles are kept only where their centroid cell holds that unit or an older one, so no triangle
  bridges a fault, crosses an unconformity or rises above the topography.

References
----------
Lajaunie, C., Courrioux, G., Manuel, L. (1997). Foliation fields and 3D cartography in geology. Mathematical Geology 29(4), 571-584.
de la Varga, M., Schaaf, A., Wellmann, F. (2019). GemPy 1.0: open-source stochastic geological modeling and inversion.
    Geoscientific Model Development 12, 1-32.
Lewiner, T. et al. (2003). Efficient implementation of Marching Cubes' cases with topological guarantees. J. Graphics Tools 8(2), 1-15.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


class ModelError(ValueError):
    pass


MAX_CELLS = 1_500_000
MAX_AXIS = 160


def orientation_normal(dip_direction_grid_deg, dip_deg, overturned=None) -> np.ndarray:
    """Upward unit normal (gx, gy, gz) of planes with grid dip direction θ and dip δ (degrees)."""
    th = np.radians(np.asarray(dip_direction_grid_deg, float))
    de = np.radians(np.asarray(dip_deg, float))
    n = np.column_stack([np.sin(de) * np.sin(th), np.sin(de) * np.cos(th), np.cos(de)])
    if overturned is not None:
        n[np.asarray(overturned, bool)] *= -1
    return n


@dataclass
class Series:
    name: str
    kind: str  # "stratigraphic" | "fault"
    relation: str  # "erode" | "onlap" (stratigraphic); "fault"
    units: list[str]  # youngest first; each name is the surface at the BASE of that unit


@dataclass
class ModelInput:
    extent: tuple[float, float, float, float, float, float]
    resolution: tuple[int, int, int]
    series: list[Series]
    basement: str
    points: dict  # {"x","y","z": arrays, "surface": list[str]}
    orientations: dict  # {"x","y","z","gx","gy","gz": arrays, "surface": list[str]}
    topography: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None  # 1-D x, 1-D y, z(ny, nx)
    nugget_points: float | None = None


@dataclass
class ModelResult:
    lith: np.ndarray  # (nx, ny, nz) int16, 0 = air
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    unit_ids: dict[int, str]
    surfaces: list[dict]
    geological_map: np.ndarray | None  # (ny, nx) on the model xy cell centres
    topo_on_grid: np.ndarray | None  # (ny, nx)
    scalar_fields: dict[str, np.ndarray]
    warnings: list[str] = field(default_factory=list)
    versions: dict = field(default_factory=dict)


def check_input(mi: ModelInput) -> list[str]:
    """Refuse models GemPy cannot or should not compute; return warnings for weak constraints."""
    x0, x1, y0, y1, z0, z1 = mi.extent
    if not (x1 > x0 and y1 > y0 and z1 > z0):
        raise ModelError("Model extent must have xmax > xmin, ymax > ymin and zmax > zmin")
    nx, ny, nz = mi.resolution
    if min(nx, ny, nz) < 2 or max(nx, ny, nz) > MAX_AXIS:
        raise ModelError(f"Resolution must be between 2 and {MAX_AXIS} cells per axis")
    if nx * ny * nz > MAX_CELLS:
        raise ModelError(f"{nx * ny * nz:,} cells exceed the limit of {MAX_CELLS:,}")
    if not mi.series:
        raise ModelError("Define at least one series")
    names = [u for s in mi.series for u in s.units]
    if len(set(names)) != len(names) or mi.basement in names:
        raise ModelError("Unit and fault names must be unique and differ from the basement")
    if not any(s.kind == "stratigraphic" for s in mi.series):
        raise ModelError("At least one stratigraphic series is needed")
    seen_strat = False
    for s in mi.series:
        if s.kind == "fault":
            if seen_strat:
                raise ModelError(f"Fault series '{s.name}' must come before (be younger in the pile than) the stratigraphic series it offsets")
            if len(s.units) != 1:
                raise ModelError(f"Fault series '{s.name}' must contain exactly one fault surface")
        else:
            seen_strat = True
            if not s.units:
                raise ModelError(f"Series '{s.name}' has no units")
    surf = np.asarray(mi.points["surface"], dtype=object)
    osurf = np.asarray(mi.orientations["surface"], dtype=object)
    w = []
    for s in mi.series:
        n_or = int(np.isin(osurf, s.units).sum())
        if n_or == 0:
            raise ModelError(f"Series '{s.name}' has no orientation measurement: give at least one (structural data, fault dip, or a section)")
        for u in s.units:
            n = int((surf == u).sum())
            if n < 2:
                raise ModelError(f"Surface '{u}' has {n} interface point(s); at least 2 are needed")
            if n < 5:
                w.append(f"Surface '{u}' has only {n} interface points: its shape is controlled mostly by the orientations.")
            pts = np.column_stack([np.asarray(mi.points["x"])[surf == u], np.asarray(mi.points["y"])[surf == u]])
            if n >= 3:
                sv = np.linalg.svd(pts - pts.mean(0), compute_uv=False)
                if sv[1] < 1e-3 * max(sv[0], 1e-9):
                    w.append(f"Surface '{u}': interface points are collinear in map view; its strike is not constrained by points.")
        if n_or < 3 and s.kind == "stratigraphic":
            w.append(f"Series '{s.name}' has only {n_or} orientation(s).")
    return w


def _frame(mi: ModelInput, gp):
    from gempy.core.data import StructuralGroup
    from gempy_engine.core.data.stack_relation_type import StackRelationType

    p, o = mi.points, mi.orientations
    sp = gp.data.SurfacePointsTable.from_arrays(x=np.asarray(p["x"], float), y=np.asarray(p["y"], float), z=np.asarray(p["z"], float),
                                                names=list(p["surface"]),
                                                nugget=None if mi.nugget_points is None else np.full(len(p["x"]), mi.nugget_points))
    ori = gp.data.OrientationsTable.from_arrays(x=np.asarray(o["x"], float), y=np.asarray(o["y"], float), z=np.asarray(o["z"], float),
                                                G_x=np.asarray(o["gx"], float), G_y=np.asarray(o["gy"], float), G_z=np.asarray(o["gz"], float),
                                                names=list(o["surface"]))
    tmp = gp.data.StructuralFrame.from_data_tables(sp, ori)
    els = {e.name: e for e in tmp.structural_elements}
    rel = {"erode": StackRelationType.ERODE, "onlap": StackRelationType.ONLAP, "fault": StackRelationType.FAULT}
    groups = [StructuralGroup(name=s.name, elements=[els[u] for u in s.units], structural_relation=rel[s.relation if s.kind == "stratigraphic" else "fault"])
              for s in mi.series]
    return gp.data.StructuralFrame(structural_groups=groups, color_gen=gp.data.ColorsGenerator())


@dataclass
class Solution:
    lith: np.ndarray
    x: np.ndarray
    y: np.ndarray
    z: np.ndarray
    unit_ids: dict[int, str]
    geological_map: np.ndarray | None
    topo_on_grid: np.ndarray | None
    raw: object
    faults: list[str]


_GEMPY_CACHE_LOCK = __import__("threading").Lock()


def _private_gempy_cache() -> str:
    """Keep GemPy's weight cache out of the shared temporary directory.

    gempy_engine writes the interpolation weights of every computation as pickle files to <tmp>/gempy_cache and resets
    that location at each compute_model call. On a computer with several users the folder belongs to whoever created
    it first, so the others' computations fail (PermissionError), and the files are readable by everyone. Here the
    location is a folder of this installation's data directory with permissions 0700 (Settings.data_dir/cache/gempy),
    made the default of WeightCache.initialize_cache_dir for this process. The cache mode is pinned to IN_MEMORY_CACHE
    by the caller, so the pickles are never read back from disk (loading a pickle written by someone else would run
    their code)."""
    import os
    import tempfile

    from gempy_engine.modules.weights_cache.weights_cache_interface import WeightCache

    with _GEMPY_CACHE_LOCK:
        if getattr(WeightCache, "_terraforge_dir", None):
            return WeightCache._terraforge_dir
        try:
            from ..config import get_settings

            d = get_settings().data_dir / "cache" / "gempy"
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
            path = str(d)
        except OSError:  # no usable data directory (library use): a private temporary folder for this process
            path = tempfile.mkdtemp(prefix="terraforge-gempy-")
        original = WeightCache.initialize_cache_dir

        def initialize_cache_dir(disk_cache_dir=None):
            original(disk_cache_dir or path)

        WeightCache.initialize_cache_dir = staticmethod(initialize_cache_dir)
        WeightCache._terraforge_dir = path
        WeightCache.initialize_cache_dir()
        return path


def solve(mi: ModelInput, progress=lambda f, m: None, check: bool = True) -> Solution:
    """Interpolate the model and classify the grid (lithology ids; 0 = air above the topography)."""
    import gempy as gp
    from gempy.core.data.options import InterpolationOptionsType

    if check:
        check_input(mi)
    frame = _frame(mi, gp)
    nx, ny, nz = mi.resolution
    model = gp.create_geomodel(project_name="terraforge", extent=list(mi.extent), resolution=[nx, ny, nz], structural_frame=frame,
                               intpolation_options_tye=InterpolationOptionsType.DENSE_GRID)
    faults = [s.name for s in mi.series if s.kind == "fault"]
    if faults:
        gp.set_is_fault(model.structural_frame, faults)
    from gempy_engine.core.data.options.interpolation_options import InterpolationOptions

    _private_gempy_cache()
    model.interpolation_options.cache_mode = InterpolationOptions.CacheMode.IN_MEMORY_CACHE  # never read pickles back
    progress(0.2, "Interpolating scalar fields (GemPy)")
    sol = gp.compute_model(model)
    ra = sol.raw_arrays
    g = model.grid.dense_grid.values if getattr(model.grid, "dense_grid", None) is not None else model.grid.regular_grid.values
    xs, ys, zs = np.unique(g[:, 0]), np.unique(g[:, 1]), np.unique(g[:, 2])
    if (len(xs), len(ys), len(zs)) != (nx, ny, nz):
        raise ModelError("Unexpected grid layout returned by the engine")
    elements = [str(n) for n in model.structural_frame.elements_names]  # includes faults, then basement
    lith = np.asarray(ra.lith_block).reshape(nx, ny, nz).astype(np.int16)
    unit_ids = {i + 1: (mi.basement if (i == len(elements) - 1 and n == "basement") else n) for i, n in enumerate(elements)}
    # topography: cells whose centre is above the DEM become air (0)
    gmap = topo_grid = None
    if mi.topography is not None:
        tx, ty, tz = mi.topography
        from scipy.interpolate import RegularGridInterpolator

        f = RegularGridInterpolator((ty, tx), tz, bounds_error=False, fill_value=np.nan)
        YY, XX = np.meshgrid(ys, xs, indexing="ij")
        topo_grid = f(np.column_stack([YY.ravel(), XX.ravel()])).reshape(ny, nx)
        air = zs[None, None, :] > topo_grid.T[:, :, None]
        lith = np.where(air & np.isfinite(topo_grid.T)[:, :, None], 0, lith).astype(np.int16)
        # geological map: unit of the highest solid cell (cell centre below the topography) in every column
        solid = lith > 0
        has = solid.any(axis=2)
        top_idx = nz - 1 - np.argmax(solid[:, :, ::-1], axis=2)
        gmap = np.where(has, np.take_along_axis(lith, top_idx[:, :, None], axis=2)[:, :, 0], 0).T.astype(np.int16)
    return Solution(lith, xs, ys, zs, unit_ids, gmap, topo_grid, ra, faults)


def compute(mi: ModelInput, progress=lambda f, m: None) -> ModelResult:
    import gempy_engine
    from skimage.measure import marching_cubes

    warnings = check_input(mi)
    S = solve(mi, progress, check=False)
    nx, ny, nz = mi.resolution
    lith, xs, ys, zs, unit_ids, gmap, topo_grid, ra, faults = S.lith, S.x, S.y, S.z, S.unit_ids, S.geological_map, S.topo_on_grid, S.raw, S.faults
    progress(0.7, "Extracting surfaces")
    from scipy.ndimage import binary_dilation

    surfaces = []
    sf = np.asarray(ra.scalar_field_matrix)
    levels = list(ra.scalar_field_at_surface_points)
    fblock = np.asarray(ra.fault_block).reshape(nx, ny, nz) if faults and getattr(ra, "fault_block", None) is not None else None
    spacing = (xs[1] - xs[0], ys[1] - ys[0], zs[1] - zs[0])
    origin = np.array([xs[0], ys[0], zs[0]])
    name_id = {v: k for k, v in unit_ids.items()}
    cube = np.ones((3, 3, 3), bool)
    dil = lambda a: binary_dilation(a, structure=cube, iterations=2)  # noqa: E731
    solid = dil(lith > 0)
    scalar_fields = {}
    for k, s in enumerate(mi.series):
        F = sf[k].reshape(nx, ny, nz)
        scalar_fields[s.name] = F.astype(np.float32)
        blocks = [None] if (fblock is None or s.kind == "fault") else list(np.unique(fblock))
        for u, lev in zip(s.units, np.atleast_1d(levels[k])):
            if s.kind == "fault":
                region = solid
            else:  # base of unit u: where u lies directly on an older unit (ids grow with age)
                uid = name_id[u]
                region = dil(lith == uid) & dil(lith > uid)
            verts_all, faces_all, off = [], [], 0
            for b in blocks:
                m = region if b is None else (region & (fblock == b))
                if m.sum() < 8 or not (np.nanmin(F[m]) < lev < np.nanmax(F[m])):
                    continue
                try:
                    v, fcs, _n, _val = marching_cubes(F, level=float(lev), spacing=spacing, mask=m)
                except (ValueError, RuntimeError):
                    continue
                if not len(fcs):
                    continue
                v = v + origin
                # keep triangles whose centroid cell is the unit or older (faults: not air): the surface stops at
                # unconformities, faults and the topography; the wide mask above only guarantees coverage
                cen = v[fcs].mean(axis=1)
                ijk = np.clip(np.rint((cen - origin) / spacing).astype(int), 0, np.array([nx - 1, ny - 1, nz - 1]))
                lv = lith[ijk[:, 0], ijk[:, 1], ijk[:, 2]]
                keep = (lv > 0) if s.kind == "fault" else (lv >= name_id[u])
                fcs = fcs[keep]
                if not len(fcs):
                    continue
                used, inv = np.unique(fcs.ravel(), return_inverse=True)
                v, fcs = v[used], inv.reshape(-1, 3)
                verts_all.append(v)
                faces_all.append(fcs + off)
                off += len(v)
            if not verts_all:
                warnings.append(f"Surface '{u}' does not appear in the model volume (no contact of '{u}' on older units).")
                continue
            V, Fc = np.vstack(verts_all), np.vstack(faces_all)
            surfaces.append({"name": u, "series": s.name, "kind": "fault" if s.kind == "fault" else "interface",
                             "vertices": V.astype(np.float64), "faces": Fc.astype(np.int32)})
    try:
        import importlib.metadata as im

        versions = {"gempy": im.version("gempy"), "gempy_engine": im.version("gempy_engine"), "scikit-image": im.version("scikit-image")}
    except Exception:  # noqa: BLE001
        versions = {"gempy_engine": getattr(gempy_engine, "__version__", "?")}
    return ModelResult(lith=lith, x=xs, y=ys, z=zs, unit_ids=unit_ids, surfaces=surfaces, geological_map=gmap, topo_on_grid=topo_grid,
                       scalar_fields=scalar_fields, warnings=warnings, versions=versions)


# ------------------------------------------------------------------ exporters


def write_vti(path, res: ModelResult) -> None:
    """VTK XML ImageData (ParaView) with cell data 'lithology' (ids) — ASCII, no extra dependency."""
    nx, ny, nz = res.lith.shape
    dx, dy, dz = res.x[1] - res.x[0], res.y[1] - res.y[0], res.z[1] - res.z[0]
    o = (res.x[0] - dx / 2, res.y[0] - dy / 2, res.z[0] - dz / 2)
    data = res.lith.transpose(2, 1, 0).ravel()  # VTK: x fastest
    with open(path, "w") as f:
        f.write('<?xml version="1.0"?>\n<VTKFile type="ImageData" version="0.1" byte_order="LittleEndian">\n')
        f.write(f'<ImageData WholeExtent="0 {nx} 0 {ny} 0 {nz}" Origin="{o[0]} {o[1]} {o[2]}" Spacing="{dx} {dy} {dz}">\n')
        f.write(f'<Piece Extent="0 {nx} 0 {ny} 0 {nz}">\n<CellData Scalars="lithology">\n')
        f.write('<DataArray type="Int16" Name="lithology" format="ascii">\n')
        for i in range(0, len(data), 40):
            f.write(" ".join(str(int(v)) for v in data[i:i + 40]) + "\n")
        f.write("</DataArray>\n</CellData>\n</Piece>\n</ImageData>\n</VTKFile>\n")


def write_obj(path, surfaces: list[dict]) -> None:
    """Wavefront OBJ with one object per surface, in model CRS coordinates (x, y, z)."""
    with open(path, "w") as f:
        f.write("# TerraForge GIS geological model surfaces (model CRS, metres)\n")
        base = 1
        for s in surfaces:
            f.write(f"o {s['name'].replace(' ', '_')}\n")
            for v in s["vertices"]:
                f.write(f"v {v[0]:.3f} {v[1]:.3f} {v[2]:.3f}\n")
            for t in s["faces"]:
                f.write(f"f {t[0] + base} {t[1] + base} {t[2] + base}\n")
            base += len(s["vertices"])

