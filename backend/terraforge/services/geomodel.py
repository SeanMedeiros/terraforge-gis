"""3-D geological model: specification, collection of constraints from project data, outputs.

Every interface point and orientation fed to the engine carries its source (dataset/section, feature, rule), so the
model can be traced back to the observations. Nothing is inferred silently: units must be placed in the pile by
the user, the surface each orientation belongs to is stated, and points that cannot be used are counted in warnings.
"""

from __future__ import annotations

import json
import math
import uuid
from typing import Annotated, Literal, Union

import numpy as np
from pydantic import BaseModel, Field, model_validator
from pyproj import CRS
from shapely.geometry import LineString, MultiLineString
from shapely.ops import linemerge, unary_union
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..geology import model3d as m3
from ..geology.drillholes import DesurveyError, desurvey
from ..geology.sections import grid_azimuth_of_true_north, section_to_world
from ..models import BoreholeCollar, BoreholeInterval, BoreholeSurvey, Dataset, Project, Section
from .crs_service import transformer
from .export import dataset_gdf

UNIT_NAME = r"^[A-Za-z0-9_][A-Za-z0-9 _.\-]{0,62}$"


class SeriesDef(BaseModel):
    name: str = Field(..., pattern=UNIT_NAME, description="Name of the series")
    kind: Literal["stratigraphic", "fault"] = Field("stratigraphic", description="stratigraphic units, or a fault series")
    relation: Literal["erode", "onlap"] = Field("erode", description="erode: the series truncates older ones; onlap: it rests on them")
    units: list[Annotated[str, Field(pattern=UNIT_NAME)]] = Field(..., min_length=1, max_length=30,
                                                                    description="Youngest first; each unit's points mark its BASE")


class _Src(BaseModel):
    dataset_id: str = Field(..., description="Project dataset providing the constraints")
    label: str | None = Field(None, description="Name of the source in the model's provenance and uncertainty settings")


class MapUnitsSource(_Src):
    type: Literal["map_units"] = Field("map_units", description="Source kind: mapped unit polygons (their contacts)")
    unit_field: str = Field(..., description="Polygon attribute holding the unit name")
    spacing_m: float = Field(100.0, gt=1, le=5000, description="Spacing of interface points along the mapped contacts")


class LinesSource(_Src):
    type: Literal["contact_lines"] = Field("contact_lines", description="Source kind: contact lines")
    unit_field: str | None = Field(None, description="Attribute naming the unit whose base the line marks")
    unit: str | None = Field(None, description="Fixed unit name (instead of a field)")
    spacing_m: float = Field(100.0, gt=1, le=5000, description="Spacing of interface points along the lines (m)")


class PointsSource(_Src):
    type: Literal["points"] = Field("points", description="Source kind: interface points")
    unit_field: str | None = Field(None, description="Attribute naming the unit whose base the point marks")
    unit: str | None = Field(None, description="Fixed unit name (instead of a field)")
    z_field: str | None = Field(None, description="Elevation field (m); default: DEM elevation at the point")


class OrientationsSource(_Src):
    type: Literal["orientations"] = Field("orientations", description="Source kind: structural measurements of planes")
    unit: str = Field(..., description="Surface (unit base or fault) these planes constrain")
    convention: Literal["dip_direction", "strike_rhr"] = Field("dip_direction", description="Azimuth field holds the dip direction, or the strike (right-hand rule)")
    azimuth_field: str = Field(..., description="Field of the dip direction or strike (degrees)")
    dip_field: str = Field(..., description="Field of the dip (degrees)")
    azimuth_reference: Literal["true_north", "grid_north"] = Field("true_north", description="North the azimuths refer to (true is converted to grid)")
    filter_field: str | None = Field(None, description="Use only measurements whose field has one of filter_values")
    filter_values: list[str] = Field(default_factory=list, description="Accepted values of filter_field")
    overturned_field: str | None = Field(None, description="Boolean attribute: plane overturned (normal points down)")


class DrillholesSource(_Src):
    type: Literal["drillholes"] = Field("drillholes", description="Source kind: contacts along drillholes")
    table: str = Field(..., description="Interval table (e.g. lithology)")
    field: str = Field(..., description="Categorical field of the table")
    mapping: dict[str, str] = Field(..., description="Interval value → unit name; unmapped values (e.g. overburden) are skipped")


class SectionSource(BaseModel):
    type: Literal["section"] = Field("section", description="Source kind: interpretation of a cross-section")
    section_id: str = Field(..., description="Cross-section whose interpretation is used")
    unit_property: str = Field("unit", description="Interpretation feature property naming the unit (or fault)")
    spacing_m: float = Field(50.0, gt=1, le=5000, description="Spacing of interface points along the interpreted lines (m)")


class FaultTracesSource(_Src):
    type: Literal["fault_traces"] = Field("fault_traces", description="Source kind: mapped fault traces")
    fault: str = Field(..., description="Fault surface name (a fault series unit)")
    filter_field: str | None = Field(None, description="Use only traces whose field has one of filter_values")
    filter_values: list[str] = Field(default_factory=list, description="Accepted values of filter_field")
    dip_direction: float | None = Field(None, ge=0, lt=360, description="Fixed dip direction of the fault (degrees)")
    dip: float | None = Field(None, gt=0, le=90, description="Fixed dip of the fault (degrees)")
    dip_direction_field: str | None = Field(None, description="Field of the dip direction (instead of a fixed value)")
    dip_field: str | None = Field(None, description="Field of the dip (instead of a fixed value)")
    azimuth_reference: Literal["true_north", "grid_north"] = Field("true_north", description="North the dip directions refer to")
    spacing_m: float = Field(100.0, gt=1, le=5000, description="Spacing of points along the traces (m)")

    @model_validator(mode="after")
    def _v(self):
        if (self.dip is None and not self.dip_field) or (self.dip_direction is None and not self.dip_direction_field):
            raise ValueError("Fault traces need a dip and a dip direction (fixed values or fields)")
        return self


Source = Annotated[Union[MapUnitsSource, LinesSource, PointsSource, OrientationsSource, DrillholesSource, SectionSource, FaultTracesSource],
                   Field(discriminator="type")]


class GeoModelSpec(BaseModel):
    name: str = Field(..., min_length=1, max_length=255, description="Name of the model")
    extent: list[float] = Field(..., min_length=6, max_length=6, description="xmin, xmax, ymin, ymax, zmin, zmax in the DEM CRS (m)")
    resolution: list[int] = Field(..., min_length=3, max_length=3, description="Number of cells along x, y and z")
    series: list[SeriesDef] = Field(..., min_length=1, max_length=20, description="Youngest first; fault series before the series they offset")
    basement: str = Field(..., pattern=UNIT_NAME, description="Unit below the oldest series")
    colors: dict[str, str] = Field(default_factory=dict, description="Display colour of each unit (#rrggbb); default: from the unit table or generated")
    sources: list[Source] = Field(..., min_length=1, max_length=40, description="Project data used as constraints: mapped contacts, structural data, drillholes, sections, fault traces")


class Constraints:
    def __init__(self):
        self.px, self.py, self.pz, self.ps, self.psrc = [], [], [], [], []
        self.ox, self.oy, self.oz, self.ogx, self.ogy, self.ogz, self.os, self.osrc = [], [], [], [], [], [], [], []
        self.warnings: list[str] = []
        self.inputs: set[str] = set()

    def point(self, x, y, z, surface, src):
        self.px.append(float(x)); self.py.append(float(y)); self.pz.append(float(z)); self.ps.append(surface); self.psrc.append(src)  # noqa: E702

    def orient(self, x, y, z, n, surface, src):
        self.ox.append(float(x)); self.oy.append(float(y)); self.oz.append(float(z))  # noqa: E702
        self.ogx.append(float(n[0])); self.ogy.append(float(n[1])); self.ogz.append(float(n[2])); self.os.append(surface); self.osrc.append(src)  # noqa: E702

    def as_input(self, spec: GeoModelSpec, topo) -> m3.ModelInput:
        return m3.ModelInput(
            extent=tuple(spec.extent), resolution=tuple(spec.resolution), basement=spec.basement,
            series=[m3.Series(s.name, s.kind, "fault" if s.kind == "fault" else s.relation, list(s.units)) for s in spec.series],
            points={"x": np.array(self.px), "y": np.array(self.py), "z": np.array(self.pz), "surface": list(self.ps)},
            orientations={"x": np.array(self.ox), "y": np.array(self.oy), "z": np.array(self.oz), "gx": np.array(self.ogx),
                          "gy": np.array(self.ogy), "gz": np.array(self.ogz), "surface": list(self.os)},
            topography=topo)

    def summary(self, spec: GeoModelSpec) -> dict:
        surf = np.array(self.ps, dtype=object)
        osurf = np.array(self.os, dtype=object)
        return {"points": {u: int((surf == u).sum()) for s in spec.series for u in s.units},
                "orientations": {u: int((osurf == u).sum()) for s in spec.series for u in s.units},
                "by_source": {k: int(v) for k, v in zip(*np.unique(np.array(self.psrc + self.osrc, dtype=object), return_counts=True))} if self.psrc or self.osrc else {}}

    def table(self) -> dict:
        return {"points": [{"x": round(x, 3), "y": round(y, 3), "z": round(z, 3), "surface": s, "source": r}
                           for x, y, z, s, r in zip(self.px, self.py, self.pz, self.ps, self.psrc)],
                "orientations": [{"x": round(x, 3), "y": round(y, 3), "z": round(z, 3), "gx": round(a, 6), "gy": round(b, 6), "gz": round(c, 6),
                                  "surface": s, "source": r}
                                 for x, y, z, a, b, c, s, r in zip(self.ox, self.oy, self.oz, self.ogx, self.ogy, self.ogz, self.os, self.osrc)]}


# ------------------------------------------------------------------ helpers


def _model_crs(dem: Dataset) -> CRS:
    crs = CRS.from_wkt(dem.crs_wkt) if dem.crs_wkt else None
    if crs is None or not crs.is_projected:
        raise m3.ModelError("The DEM must be in a projected CRS (metres); the model is built in the DEM CRS")
    return crs


def _sample_lines(geom, spacing: float) -> list[tuple[float, float]]:
    out = []
    lines = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    for ln in lines:
        if not isinstance(ln, LineString) or ln.length == 0:
            continue
        n = max(2, int(math.ceil(ln.length / spacing)) + 1)
        for d in np.linspace(0, ln.length, n):
            p = ln.interpolate(d)
            out.append((p.x, p.y))
    return out


def _grid_az(crs: CRS, x, y) -> np.ndarray:
    """Grid azimuth of true north at model-CRS points."""
    to_ll = transformer(crs, CRS.from_epsg(4326))
    lon, lat = to_ll.transform(np.asarray(x, float), np.asarray(y, float))
    return grid_azimuth_of_true_north(transformer(CRS.from_epsg(4326), crs), lon, lat)


def _gdf(db: Session, project: Project, did: str, crs: CRS, kinds=("vector",)):
    ds = db.get(Dataset, uuid.UUID(did))
    if ds is None or ds.project_id != project.id or ds.kind not in kinds:
        raise m3.ModelError(f"Dataset {did} not found in the project (or wrong kind)")
    return ds, dataset_gdf(db, ds, crs)


def pile_order(spec: GeoModelSpec) -> dict[str, int]:
    """Age rank: 0 = youngest; basement oldest."""
    order = [u for s in spec.series if s.kind == "stratigraphic" for u in s.units] + [spec.basement]
    return {u: i for i, u in enumerate(order)}


def collect(db: Session, project: Project, dem: Dataset, spec: GeoModelSpec, progress=lambda f, m: None) -> tuple[Constraints, tuple]:
    from .sections import sample_dem

    crs = _model_crs(dem)
    c = Constraints()
    c.inputs.add(str(dem.id))
    x0, x1, y0, y1, z0, z1 = spec.extent
    rank = pile_order(spec)
    faults = {s.units[0] for s in spec.series if s.kind == "fault"}
    surfaces = set(rank) - {spec.basement} | faults

    def dem_z(xs, ys):
        if not len(xs):
            return np.array([])
        z, _ = sample_dem(dem, crs, np.asarray(xs, float), np.asarray(ys, float))
        return z

    def inside(x, y, z=None):
        ok = (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)
        if z is not None:
            ok &= (z >= z0) & (z <= z1)
        return ok

    for k, src in enumerate(spec.sources):
        progress(0.02 + 0.1 * k / len(spec.sources), f"Collecting constraints ({src.type})")
        if src.type == "section":
            sec = db.get(Section, uuid.UUID(src.section_id))
            if sec is None or sec.project_id != project.id:
                raise m3.ModelError(f"Section {src.section_id} not found")
            from .sections import _line

            scrs = CRS.from_wkt(sec.crs_wkt)
            tr = None if scrs == crs else transformer(scrs, crs)
            line = _line(sec)
            n_used = n_skip = 0
            for f in (sec.interpretation or {}).get("features", []):
                name = (f.get("properties") or {}).get(src.unit_property)
                if f.get("kind") != "line" or f.get("role") not in ("contact", "horizon", "fault") or name not in surfaces:
                    n_skip += 1
                    continue
                xyz = np.array(section_to_world(line, f["coords"]), float)
                ls = LineString(xyz[:, :2])
                dd = np.linspace(0, ls.length, max(2, int(math.ceil(ls.length / src.spacing_m)) + 1)) if ls.length else [0.0]
                cum = np.concatenate([[0], np.cumsum(np.hypot(np.diff(xyz[:, 0]), np.diff(xyz[:, 1])))])
                for d in dd:
                    X, Y, Z = np.interp(d, cum, xyz[:, 0]), np.interp(d, cum, xyz[:, 1]), np.interp(d, cum, xyz[:, 2])
                    if tr is not None:
                        X, Y = tr.transform(X, Y)
                    if inside(np.array([X]), np.array([Y]), np.array([Z]))[0]:
                        c.point(X, Y, Z, name, f"section {sec.name}")
                n_used += 1
            if n_skip:
                c.warnings.append(f"Section {sec.name}: {n_skip} interpretation feature(s) without a '{src.unit_property}' naming a model surface were not used.")
            c.inputs.add(f"section:{sec.id}")
            continue
        if src.type == "drillholes":
            ds = db.get(Dataset, uuid.UUID(src.dataset_id))
            if ds is None or ds.project_id != project.id or ds.kind != "boreholes":
                raise m3.ModelError(f"Drillhole set {src.dataset_id} not found")
            c.inputs.add(str(ds.id))
            bad_units = sorted({u for u in src.mapping.values() if u not in rank})
            if bad_units:
                raise m3.ModelError(f"Drillhole mapping uses units not in the pile: {', '.join(bad_units)}")
            dcrs = CRS.from_wkt(ds.crs_wkt)
            tr = None if dcrs == crs else transformer(dcrs, crs)
            collars = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id)).all()
            n_contacts = n_inverted = 0
            for col in collars:
                sv = db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id == col.id).order_by(BoreholeSurvey.depth)).all()
                ivs = db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id == col.id, BoreholeInterval.table_name == src.table)
                                 .order_by(BoreholeInterval.depth_from)).all()
                try:
                    dv = desurvey((col.x, col.y, col.z), [(s.depth, s.azimuth, s.dip) for s in sv], col.total_depth,
                                  default_orientation=(col.azimuth, col.dip) if col.azimuth is not None and col.dip is not None else None)
                except DesurveyError as exc:
                    c.warnings.append(f"{col.hole_id}: not desurveyed ({exc}); skipped.")
                    continue
                seq = [(iv.depth_from, iv.depth_to, src.mapping.get(str(iv.properties.get(src.field)))) for iv in ivs]
                seq = [s for s in seq if s[2] is not None]
                for (f1, t1, ua), (f2, _t2, ub) in zip(seq, seq[1:]):
                    if ua == ub:
                        continue
                    depth = t1 if abs(f2 - t1) < 1e-6 else (t1 + f2) / 2
                    if abs(f2 - t1) > 1e-6:
                        c.warnings.append(f"{col.hole_id}: contact {ua}/{ub} placed mid-gap at {depth:g} m (log gap {t1:g}–{f2:g} m).")
                    younger = ua if rank[ua] < rank[ub] else ub
                    if younger == ub:
                        n_inverted += 1
                    p = dv.positions_at(np.array([depth]))[0]
                    X, Y = (p[0], p[1]) if tr is None else tr.transform(p[0], p[1])
                    if inside(np.array([X]), np.array([Y]), np.array([p[2]]))[0] and younger != spec.basement:
                        c.point(X, Y, p[2], younger, f"drillhole {col.hole_id}")
                        n_contacts += 1
            if n_inverted:
                c.warnings.append(f"{ds.name}: {n_inverted} downhole contact(s) with the older unit above the younger (overturned or faulted?).")
            if n_contacts == 0:
                c.warnings.append(f"{ds.name}: no downhole contact between mapped units (each hole stays in one unit).")
            continue
        ds, gdf = _gdf(db, project, src.dataset_id, crs)
        c.inputs.add(str(ds.id))
        lab = src.label or ds.name
        if getattr(src, "filter_field", None) and src.filter_values:
            gdf = gdf[gdf[src.filter_field].astype(str).isin(src.filter_values)]
        if src.type == "map_units":
            if src.unit_field not in gdf.columns:
                raise m3.ModelError(f"{ds.name}: field '{src.unit_field}' not found")
            polys = {str(u): unary_union(list(g.geometry)) for u, g in gdf.groupby(gdf[src.unit_field].astype(str))}
            unknown = sorted(u for u in polys if u not in rank)
            if unknown:
                c.warnings.append(f"{ds.name}: units not in the pile ignored: {', '.join(unknown)} (their contacts are not used).")
            names = sorted(u for u in polys if u in rank)
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    inter = polys[a].boundary.intersection(polys[b].boundary)
                    lines = [g for g in getattr(inter, "geoms", [inter]) if g.geom_type in ("LineString", "MultiLineString")]
                    if not lines:
                        continue
                    parts = [ln for g in lines for ln in getattr(g, "geoms", [g]) if not ln.is_empty and ln.length > 0]
                    if not parts:
                        continue
                    merged = linemerge(MultiLineString(parts))
                    younger = a if rank[a] < rank[b] else b
                    pts = np.array(_sample_lines(merged, src.spacing_m))
                    if not len(pts):
                        continue
                    z = dem_z(pts[:, 0], pts[:, 1])
                    ok = inside(pts[:, 0], pts[:, 1], z) & np.isfinite(z)
                    for (X, Y), Z in zip(pts[ok], z[ok]):
                        c.point(X, Y, Z, younger, f"{lab}: contact {a}/{b}")
            continue
        if src.type in ("contact_lines", "points"):
            if not (src.unit or src.unit_field):
                raise m3.ModelError(f"{ds.name}: give the unit (fixed or a field)")
            for _, row in gdf.iterrows():
                unit = src.unit or str(row.get(src.unit_field))
                if unit not in surfaces:
                    c.warnings.append(f"{ds.name}: feature with unit '{unit}' not in the model; skipped.")
                    continue
                geom = row.geometry
                if geom is None:
                    continue
                if src.type == "contact_lines":
                    pts = np.array(_sample_lines(geom, src.spacing_m))
                    if not len(pts):
                        continue
                    z = dem_z(pts[:, 0], pts[:, 1])
                else:
                    pts = np.array([[geom.x, geom.y]])
                    z = np.array([float(row[src.z_field])]) if src.z_field else dem_z(pts[:, 0], pts[:, 1])
                ok = inside(pts[:, 0], pts[:, 1], z) & np.isfinite(z)
                for (X, Y), Z in zip(pts[ok], z[ok]):
                    c.point(X, Y, Z, unit, lab)
            continue
        if src.type == "orientations":
            if src.unit not in surfaces:
                raise m3.ModelError(f"Orientations of {ds.name} are assigned to '{src.unit}', which is not a model surface")
            for f in (src.azimuth_field, src.dip_field):
                if f not in gdf.columns:
                    raise m3.ModelError(f"{ds.name}: field '{f}' not found")
            gdf = gdf[gdf.geometry.notna()]
            az = np.asarray(gdf[src.azimuth_field], float)
            dip = np.asarray(gdf[src.dip_field], float)
            x, y = gdf.geometry.x.to_numpy(), gdf.geometry.y.to_numpy()
            ok = np.isfinite(az) & np.isfinite(dip) & (dip >= 0) & (dip <= 90)
            if (~ok).any():
                c.warnings.append(f"{ds.name}: {int((~ok).sum())} record(s) without a valid azimuth/dip skipped.")
            dd = az + 90.0 if src.convention == "strike_rhr" else az
            if src.azimuth_reference == "true_north":
                dd = dd + _grid_az(crs, x, y)
            ov = np.asarray(gdf[src.overturned_field], bool) if src.overturned_field else None
            n = m3.orientation_normal(np.mod(dd, 360), dip, ov)
            z = dem_z(x, y)
            ok &= inside(x, y, z) & np.isfinite(z)
            for i in np.where(ok)[0]:
                c.orient(x[i], y[i], z[i], n[i], src.unit, lab)
            continue
        if src.type == "fault_traces":
            if src.fault not in faults:
                raise m3.ModelError(f"'{src.fault}' is not a fault series surface")
            for _, row in gdf.iterrows():
                geom = row.geometry
                pts = np.array(_sample_lines(geom, src.spacing_m)) if geom is not None else np.empty((0, 2))
                if not len(pts):
                    continue
                z = dem_z(pts[:, 0], pts[:, 1])
                ok = inside(pts[:, 0], pts[:, 1], z) & np.isfinite(z)
                if not ok.any():
                    continue
                for (X, Y), Z in zip(pts[ok], z[ok]):
                    c.point(X, Y, Z, src.fault, lab)
                ddir = float(row[src.dip_direction_field]) if src.dip_direction_field else src.dip_direction
                dp = float(row[src.dip_field]) if src.dip_field else src.dip
                if not (np.isfinite(ddir) and np.isfinite(dp)):
                    c.warnings.append(f"{ds.name}: a fault trace without dip/dip direction gave points but no orientation.")
                    continue
                sel = np.where(ok)[0][:: max(1, int(len(pts) / 3))]
                g = _grid_az(crs, pts[sel, 0], pts[sel, 1]) if src.azimuth_reference == "true_north" else np.zeros(len(sel))
                for i, gi in zip(sel, g):
                    c.orient(pts[i, 0], pts[i, 1], z[i], m3.orientation_normal([(ddir + gi) % 360], [dp])[0], src.fault, lab)
            continue
    topo = topography(dem, crs, spec)
    return c, topo


def topography(dem: Dataset, crs: CRS, spec: GeoModelSpec):
    """DEM resampled on a grid twice as fine as the model cells (bilinear; NoData kept as NaN)."""
    from .sections import sample_dem

    x0, x1, y0, y1 = spec.extent[:4]
    nx, ny = (min(400, 2 * spec.resolution[0] + 1), min(400, 2 * spec.resolution[1] + 1))
    tx, ty = np.linspace(x0, x1, nx), np.linspace(y0, y1, ny)
    XX, YY = np.meshgrid(tx, ty)
    z, _ = sample_dem(dem, crs, XX.ravel(), YY.ravel())
    tz = z.reshape(ny, nx)
    if not np.isfinite(tz).any():
        raise m3.ModelError("The DEM does not cover the model extent")
    return tx, ty, tz


def default_colors(spec: GeoModelSpec) -> dict[str, str]:
    pal = ["#e8d9a8", "#b8c9a1", "#7fa58a", "#e79b9b", "#9fb7d6", "#d6b49f", "#c4a7d6", "#a7d6c9", "#d6d0a7", "#b0b0b0"]
    names = [u for s in spec.series if s.kind == "stratigraphic" for u in s.units] + [spec.basement]
    return {u: spec.colors.get(u) or pal[i % len(pal)] for i, u in enumerate(names)} | {
        s.units[0]: spec.colors.get(s.units[0]) or "#c92a2a" for s in spec.series if s.kind == "fault"}


def surfaces_json(res: m3.ModelResult) -> list[dict]:
    return [{"name": s["name"], "series": s["series"], "kind": s["kind"],
             "vertices": np.round(s["vertices"], 2).ravel().tolist(), "faces": s["faces"].ravel().tolist()} for s in res.surfaces]


def dumps(o) -> str:
    return json.dumps(o, separators=(",", ":"))


# ------------------------------------------------------------------ stored model → model input (for re-computation)


def stored_input(ds: Dataset) -> tuple[m3.ModelInput, list[str], list[str]]:
    """Rebuild the exact constraints a model was computed from (inputs.json) with its topography on the model grid.

    Returns (model input, source label per interface point, source label per orientation)."""
    from .storage import abs_from_data

    if ds.kind != "geomodel":
        raise m3.ModelError("Not a 3-D geological model")
    d = abs_from_data(ds.storage_path).parent
    inp = json.loads((d / "inputs.json").read_text())
    spec = GeoModelSpec.model_validate(inp["spec"])
    npz = np.load(d / "model.npz")
    topo = None
    if npz["topo"].size:
        topo = (np.asarray(npz["x"], float), np.asarray(npz["y"], float), np.asarray(npz["topo"], float))
    P, O = inp["points"], inp["orientations"]
    mi = m3.ModelInput(
        extent=tuple(spec.extent), resolution=tuple(spec.resolution), basement=spec.basement,
        series=[m3.Series(s.name, s.kind, "fault" if s.kind == "fault" else s.relation, list(s.units)) for s in spec.series],
        points={"x": np.array([p["x"] for p in P], float), "y": np.array([p["y"] for p in P], float), "z": np.array([p["z"] for p in P], float),
                "surface": [p["surface"] for p in P]},
        orientations={"x": np.array([o["x"] for o in O], float), "y": np.array([o["y"] for o in O], float), "z": np.array([o["z"] for o in O], float),
                      "gx": np.array([o["gx"] for o in O], float), "gy": np.array([o["gy"] for o in O], float), "gz": np.array([o["gz"] for o in O], float),
                      "surface": [o["surface"] for o in O]},
        topography=topo)
    return mi, [p["source"] for p in P], [o["source"] for o in O]
