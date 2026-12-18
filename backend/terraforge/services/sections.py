"""Assembly of cross-section data from project datasets.

Everything returned by :func:`section_data` is *observed or derived data projected onto the
section*; interpretation is stored separately on the section (see geology/sections.py).
The assembly is recomputed on request from the current datasets and returns a provenance
block (inputs, parameters, software version) plus explicit warnings and assumptions.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

import numpy as np
import rasterio
from geoalchemy2.shape import to_shape
from pydantic import BaseModel, Field
from pyproj import CRS, Geod
from rasterio.enums import Resampling
from rasterio.windows import Window
from shapely import wkb
from shapely.geometry import LineString, Point, mapping
import shapely
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from typing import Literal

from .. import __version__
from ..geology import orientation as ori
from ..geology import sections as sx
from ..geology.drillholes import DesurveyError, desurvey
from ..models import BoreholeCollar, BoreholeInterval, BoreholeLog, BoreholeSurvey, Dataset, Section
from .crs_service import WGS84, CRSError, parse_crs, transformer
from .storage import abs_from_data

AZ_REFS = ("true_north", "grid_north", "magnetic_north")
MAX_DEM_WINDOW_PX = 16_000_000
LOG_STEP_M = 1.0  # downhole logs are block-averaged to 1 m for section display
HOLE_STEP_M = 2.0


class SectionSettings(BaseModel):
    dem_id: str | None = None
    layer_ids: list[str] = Field(default_factory=list, max_length=50)
    borehole_dataset_ids: list[str] = Field(default_factory=list, max_length=20)
    interval_table: str | None = None
    interval_field: str | None = None
    profile_step: float | None = Field(None, gt=0, le=10000, description="Topographic sampling step (m); default: DEM pixel size")
    azimuth_reference_default: Literal["true_north", "grid_north", "magnetic_north"] = Field(
        "true_north", description="Reference of structural azimuths for records without a per-record reference field")
    use_declination_field: bool = True
    profile_raster_ids: list[str] = Field(default_factory=list, max_length=6, description="Grids sampled along the line (e.g. magnetics) and drawn above the section")
    log_curve: str | None = Field(None, max_length=64, description="Downhole log mnemonic drawn beside the drillholes (e.g. GR)")
    log_set: str | None = Field(None, max_length=64, description="Restrict the log curve to one log set")


class SectionDisplay(BaseModel):
    ve: float = Field(1.0, gt=0, le=100, description="Vertical exaggeration (display only)")
    z_min: float | None = None
    z_max: float | None = None
    model_config = {"extra": "allow"}


def section_crs(value: str) -> CRS:
    crs = parse_crs(value)
    if not crs.is_projected:
        raise CRSError("A section needs a projected CRS (distances in metres); choose e.g. a UTM zone")
    ai = crs.axis_info[0] if crs.axis_info else None
    if ai is None or abs((ai.unit_conversion_factor or 0) - 1.0) > 1e-12:
        raise CRSError(f"Section CRS units must be metres (got {ai.unit_name if ai else 'unknown'})")
    return crs


def _line(sec: Section) -> sx.SectionLine:
    return sx.SectionLine(np.asarray(sec.line, dtype=float))


def line_to_wgs84(line: sx.SectionLine, crs: CRS) -> LineString:
    n = max(2, min(500, int(line.length / 25.0) + 2))
    d = np.unique(np.concatenate([np.linspace(0, line.length, n), line.chainage]))
    xy = line.point_at(d)
    lon, lat = transformer(crs, WGS84).transform(xy[:, 0], xy[:, 1], errcheck=True)
    return LineString(list(zip(lon, lat)))


def _reproj(geom, tr):
    """Reproject a 2-D shapely geometry with a pyproj transformer (x/y order)."""
    return shapely.transform(geom, lambda x, y: tr.transform(x, y), interleaved=False)


def corridor_wgs84(line: sx.SectionLine, crs: CRS, width: float):
    ls = LineString(line.xy)
    poly = ls.buffer(width, cap_style="flat", join_style="mitre", mitre_limit=10.0)
    poly = poly.segmentize(max(line.length / 100.0, 1.0))
    return _reproj(poly, transformer(crs, WGS84))


# ------------------------------------------------------------------ DEM


def sample_dem(ds: Dataset, crs: CRS, xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, dict]:
    """Bilinear DEM elevations at section-CRS points (NaN where NoData or outside)."""
    info: dict = {"method": "bilinear", "band": 1, "decimation": 1}
    xs = np.asarray(xs, dtype=float)
    ys = np.asarray(ys, dtype=float)
    if len(xs) == 0:
        return np.array([]), info
    with rasterio.open(abs_from_data(ds.storage_path)) as src:
        dcrs = CRS.from_wkt(src.crs.to_wkt()) if src.crs else None
        if dcrs is None:
            raise CRSError("DEM has no CRS")
        if dcrs != crs:
            X, Y = transformer(crs, dcrs).transform(xs, ys)
            X, Y = np.asarray(X), np.asarray(Y)
        else:
            X, Y = xs, ys
        inv = ~src.transform
        cols = inv.a * np.asarray(X) + inv.b * np.asarray(Y) + inv.c
        rows = inv.d * np.asarray(X) + inv.e * np.asarray(Y) + inv.f
        cols = np.asarray(cols) - 0.5
        rows = np.asarray(rows) - 0.5
        info["pixel_size"] = [abs(src.transform.a), abs(src.transform.e)]
        info["count"] = src.count
        fin = np.isfinite(cols) & np.isfinite(rows)
        if not fin.any():
            return np.full(len(xs), np.nan), info
        c0 = max(0, int(math.floor(np.nanmin(cols[fin]))) - 1)
        r0 = max(0, int(math.floor(np.nanmin(rows[fin]))) - 1)
        c1 = min(src.width, int(math.ceil(np.nanmax(cols[fin]))) + 2)
        r1 = min(src.height, int(math.ceil(np.nanmax(rows[fin]))) + 2)
        if c1 <= c0 or r1 <= r0:
            return np.full(len(xs), np.nan), info
        ww, wh = c1 - c0, r1 - r0
        f = 1
        if ww * wh > MAX_DEM_WINDOW_PX:
            f = int(math.ceil(math.sqrt(ww * wh / MAX_DEM_WINDOW_PX)))
            info["decimation"] = f
        oh, ow = int(math.ceil(wh / f)), int(math.ceil(ww / f))
        arr = src.read(1, window=Window(c0, r0, ww, wh), out_shape=(oh, ow), masked=True,
                       resampling=Resampling.average if f > 1 else Resampling.nearest)
        data = np.asarray(arr.filled(np.nan), dtype=float)
        valid = ~np.ma.getmaskarray(arr) & np.isfinite(data)
        sx_ = ww / ow
        sy_ = wh / oh
        lc = (cols - c0 + 0.5) / sx_ - 0.5
        lr = (rows - r0 + 0.5) / sy_ - 0.5
        # points outside the full raster are NaN, not edge-clamped
        outside = (cols < -0.5) | (cols > src.width - 0.5) | (rows < -0.5) | (rows > src.height - 0.5)
        z = sx.bilinear(data, valid, lc, lr)
        z[outside] = np.nan
    return z, info


# ------------------------------------------------------------------ helpers


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def _r(v, nd: int = 3):
    if v is None:
        return None
    v = float(v)
    return round(v, nd) if math.isfinite(v) else None


def _label_fields(ds: Dataset) -> dict:
    from ..api.geology import _role_field  # local import: avoid circular import at module load

    names = {f["name"].lower(): f["name"] for f in (ds.metadata_ or {}).get("fields", [])}
    pick = lambda role, *c: _role_field(ds, role) or next((names[x] for x in c if x in names), None)  # noqa: E731
    return {
        "unit": pick("unit_code", "unit_code", "unit", "code", "formation"),
        "name": pick("unit_name", "unit_name", "name", "label"),
        "color": pick("color", "color", "colour"),
        "lithology": pick("lithology", "lithology", "lith"),
        "type": pick("structure_type", "structure_type", "type", "fault_type", "contact_type"),
    }


class AzimuthResolver:
    """Rotate azimuths of a dataset (true/grid/magnetic north) to the section grid."""

    def __init__(self, ds: Dataset, sec_crs: CRS, settings: SectionSettings, fields: dict):
        self.sec_to_ll = transformer(WGS84, sec_crs)
        ds_crs = CRS.from_wkt(ds.crs_wkt) if ds.crs_wkt else None
        self.ds_to_ll = transformer(WGS84, ds_crs) if ds_crs is not None and ds_crs.is_projected else None
        self.default = settings.azimuth_reference_default
        self.ref_f = fields.get("azimuth_reference")
        self.dec_f = fields.get("declination") if settings.use_declination_field else None
        self.uncorrected = 0
        self.grid_without_crs = 0

    def to_section_grid(self, az: float, props: dict, lon: float, lat: float) -> tuple[float, str, bool]:
        ref = props.get(self.ref_f) if self.ref_f else None
        ref = ref if ref in AZ_REFS else self.default
        flagged = False
        if ref == "magnetic_north":
            dec = _num(props.get(self.dec_f)) if self.dec_f else None
            if dec is None:
                self.uncorrected += 1
                flagged = True
                true_az = az
            else:
                true_az = az + dec
        elif ref == "grid_north":
            if self.ds_to_ll is None:
                self.grid_without_crs += 1
                true_az = az
            else:
                true_az = az - float(sx.grid_azimuth_of_true_north(self.ds_to_ll, lon, lat)[0])
        else:
            true_az = az
        g = float(sx.grid_azimuth_of_true_north(self.sec_to_ll, lon, lat)[0])
        return ori.norm_az(true_az + g), ref, flagged


def _orientation(props: dict, sf: dict) -> tuple[str, float, float] | None:
    """('planar', dd, dip) or ('linear', trend, plunge) from structural fields; None if absent."""
    pl = sf.get("planar", {})
    ln = sf.get("linear", {})
    dd, dip = _num(props.get(pl.get("dip_direction"))) if pl.get("dip_direction") else None, _num(props.get(pl.get("dip"))) if pl.get("dip") else None
    if dd is None and pl.get("strike_rhr"):
        s = _num(props.get(pl["strike_rhr"]))
        if s is not None:
            dd = ori.strike_rhr_to_dip_direction(ori.check_azimuth(s, "strike"))
    if dd is not None and dip is not None:
        return "planar", ori.check_azimuth(dd, "dip_direction"), ori.check_inclination(dip, "dip")
    tr = _num(props.get(ln.get("trend"))) if ln.get("trend") else None
    pp = _num(props.get(ln.get("plunge"))) if ln.get("plunge") else None
    if tr is not None and pp is not None:
        return "linear", ori.check_azimuth(tr, "trend"), ori.check_inclination(pp, "plunge")
    return None


def _acute_angle(az1: float, az2: float) -> float:
    a = abs(az1 - az2) % 180.0
    return min(a, 180.0 - a)


def _trace_azimuth_near(geom, pt: Point) -> float | None:
    best, best_az = math.inf, None
    parts = geom.geoms if hasattr(geom, "geoms") else [geom]
    for part in parts:
        c = np.asarray(part.coords)[:, :2]
        for a, b in zip(c[:-1], c[1:]):
            seg = LineString([a, b])
            dist = seg.distance(pt)
            if dist < best and seg.length > 0:
                best = dist
                best_az = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360.0
    return best_az


# ------------------------------------------------------------------ main assembly


def section_data(db: Session, sec: Section) -> dict:
    crs = CRS.from_wkt(sec.crs_wkt)
    line = _line(sec)
    st = SectionSettings(**(sec.settings or {}))
    width = float(sec.width)
    warnings: list[str] = []
    assumptions = [
        "Data are projected orthogonally onto the nearest section segment; elevations are unchanged. "
        "Offsets are positive to the left of A→A′ (behind the section plane as viewed).",
        f"Structural azimuths without a per-record reference are taken as {st.azimuth_reference_default.replace('_', ' ')}; "
        "they are rotated to the section grid (meridian convergence) before apparent dips are computed.",
    ]
    inputs: list[str] = []
    ls = LineString(line.xy)
    to_ll = transformer(crs, WGS84)
    out: dict = {
        "section": section_out(sec), "length": _r(line.length), "crs_name": sec.crs_name, "width": width,
        "segments": [{"d0": _r(line.chainage[i]), "d1": _r(line.chainage[i + 1]), "azimuth_grid": _r(line.azimuth[i], 2)}
                     for i in range(line.n_segments)],
        "vertices": [{"d": _r(d), "x": _r(x), "y": _r(y)} for d, (x, y) in zip(line.chainage, line.xy)],
        "topography": None, "surface_units": [], "line_crossings": [], "structures": [], "points": [], "boreholes": [],
    }
    dem = None
    if st.dem_id:
        dem = db.get(Dataset, uuid.UUID(st.dem_id))
        if dem is None or dem.project_id != sec.project_id or dem.kind != "raster":
            warnings.append("Selected DEM no longer exists; topography omitted.")
            dem = None

    def dem_at(xs, ys):
        if dem is None:
            return np.full(len(xs), np.nan)
        z, _ = sample_dem(dem, crs, np.asarray(xs), np.asarray(ys))
        return z

    # ---------- topography
    if dem is not None:
        inputs.append(str(dem.id))
        try:
            with rasterio.open(abs_from_data(dem.storage_path)) as src:
                px = abs(src.transform.a)
                dem_crs = CRS.from_wkt(src.crs.to_wkt())
            step = st.profile_step or (px if dem_crs.is_projected else max(1.0, line.length / 1000.0))
            d = line.sample_chainages(step)
            xy = line.point_at(d)
            z, info = sample_dem(dem, crs, xy[:, 0], xy[:, 1])
            if info.get("count", 1) > 1:
                warnings.append(f"DEM '{dem.name}' has {info['count']} bands; band 1 used.")
            if info["decimation"] > 1:
                warnings.append(f"Topography sampled from DEM averaged by a factor {info['decimation']} (very long section).")
            nnan = int(np.isnan(z).sum())
            if nnan:
                warnings.append(f"{nnan} of {len(z)} topographic samples fall on NoData or outside the DEM (gaps shown, not filled).")
            out["topography"] = {"dem_id": str(dem.id), "dem_name": dem.name, "step": _r(float(d[1] - d[0]) if len(d) > 1 else step),
                                 "method": "bilinear", "d": [_r(v) for v in d], "z": [_r(v) for v in z], "decimation": info["decimation"]}
        except (rasterio.errors.RasterioError, CRSError) as exc:
            warnings.append(f"Topography failed: {exc}")
            dem = None

    # ---------- grid profiles (geophysics or any raster), sampled like the topography
    out["profiles"] = []
    for rid in st.profile_raster_ids:
        r = db.get(Dataset, uuid.UUID(rid))
        if r is None or r.project_id != sec.project_id or r.kind != "raster":
            warnings.append(f"Profile grid {rid} not found; skipped.")
            continue
        inputs.append(str(r.id))
        try:
            with rasterio.open(abs_from_data(r.storage_path)) as src:
                px = abs(src.transform.a)
                rcrs = CRS.from_wkt(src.crs.to_wkt())
            step = st.profile_step or (px if rcrs.is_projected else max(1.0, line.length / 1000.0))
            dd = line.sample_chainages(min(step, line.length / 50.0))
            xy = line.point_at(dd)
            vv, info = sample_dem(r, crs, xy[:, 0], xy[:, 1])
        except (rasterio.errors.RasterioError, CRSError) as exc:
            warnings.append(f"Profile of {r.name} failed: {exc}")
            continue
        g = (r.metadata_ or {}).get("geophysics") or {}
        out["profiles"].append({"dataset_id": str(r.id), "name": r.name, "quantity": g.get("quantity") or (r.metadata_ or {}).get("descriptions", [None])[0],
                                "units": g.get("units"), "data_status": r.data_status, "method": "bilinear",
                                "d": [_r(v) for v in dd], "v": [_r(v, 6) for v in vv]})

    # ---------- vector layers
    corridor = corridor_wgs84(line, crs, width)
    from ..api.geology import structural_fields  # local import

    for lid in st.layer_ids:
        ds = db.get(Dataset, uuid.UUID(lid))
        if ds is None or ds.project_id != sec.project_id or ds.kind != "vector":
            warnings.append(f"Layer {lid} not found or not a vector layer; skipped.")
            continue
        inputs.append(str(ds.id))
        ds_crs = CRS.from_wkt(ds.crs_wkt) if ds.crs_wkt else None
        native = ds_crs is not None and ds_crs == crs
        rows = db.execute(text(
            "SELECT id, properties, ST_AsBinary(geom_wgs84), ST_AsBinary(geom_native) FROM features "
            "WHERE dataset_id = :d AND geom_wgs84 IS NOT NULL AND ST_Intersects(geom_wgs84, ST_GeomFromText(:p, 4326)) ORDER BY id"),
            {"d": str(ds.id), "p": corridor.wkt}).all()
        lf = _label_fields(ds)
        sf = structural_fields(ds)
        az = AzimuthResolver(ds, crs, st, sf)
        bad = 0
        for fid, props, gw, gn in rows:
            props = props or {}
            g84 = wkb.loads(bytes(gw))
            g3 = wkb.loads(bytes(gn)) if (native and gn is not None) else None
            g = g3 if g3 is not None else _reproj(g84, transformer(WGS84, crs))
            gt = g.geom_type
            base = {"dataset_id": str(ds.id), "layer": ds.name, "feature_id": int(fid),
                    "label": props.get(lf["unit"]) or props.get(lf["name"]) or props.get(lf["type"]),
                    "properties": props}
            if gt in ("Point", "MultiPoint"):
                pts = list(g.geoms) if gt == "MultiPoint" else [g]
                for p in pts:
                    loc = line.locate([p.x], [p.y])
                    if not loc.inside_ends[0] or abs(loc.offset[0]) > width:
                        continue
                    seg = int(loc.segment[0])
                    zsrc, z = None, None
                    if p.has_z and math.isfinite(p.z):
                        z, zsrc = float(p.z), "geometry"
                    elif dem is not None:
                        zz = float(dem_at([p.x], [p.y])[0])
                        if math.isfinite(zz):
                            z, zsrc = zz, "dem"
                    item = base | {"d": _r(loc.d[0]), "offset": _r(loc.offset[0]), "z": _r(z), "z_source": zsrc}
                    try:
                        o = _orientation(props, sf)
                    except ori.OrientationError as exc:
                        bad += 1
                        item["orientation_error"] = str(exc)
                        o = None
                    if o is None:
                        out["points"].append(item)
                        continue
                    lon, lat = to_ll.transform(p.x, p.y)
                    a_grid, ref, flagged = az.to_section_grid(o[1], props, lon, lat)
                    sa = float(line.azimuth[seg])
                    if o[0] == "planar":
                        item |= {"kind": "planar", "dip_direction": _r(o[1], 2), "dip": _r(o[2], 2), "azimuth_reference": ref,
                                 "dip_direction_section_grid": _r(a_grid, 2),
                                 "apparent_dip": _r(sx.apparent_dip(a_grid, o[2], sa), 2),
                                 "strike_section_angle": _r(sx.strike_section_angle(a_grid, sa), 2)}
                    else:
                        app, obl = sx.apparent_plunge(a_grid, o[2], sa)
                        item |= {"kind": "linear", "trend": _r(o[1], 2), "plunge": _r(o[2], 2), "azimuth_reference": ref,
                                 "trend_section_grid": _r(a_grid, 2), "apparent_plunge": _r(app, 2), "angle_to_section": _r(obl, 2)}
                    if flagged:
                        item["azimuth_uncorrected"] = True
                    out["structures"].append(item)
            elif gt in ("LineString", "MultiLineString", "LinearRing"):
                inter = g.intersection(ls)
                if inter.is_empty:
                    continue
                cand = []
                for part in getattr(inter, "geoms", [inter]):
                    if part.geom_type == "Point":
                        cand.append((part, False))
                    elif part.geom_type == "LineString":
                        c = list(part.coords)
                        cand += [(Point(c[0]), True), (Point(c[-1]), True)]
                for p, coincident in cand:
                    dd = float(ls.project(p))
                    seg = line.segment_at(dd)
                    sa = float(line.azimuth[seg])
                    taz = _trace_azimuth_near(g, p)
                    z = float(dem_at([p.x], [p.y])[0]) if dem is not None else math.nan
                    item = base | {"d": _r(dd), "z_surface": _r(z), "x": _r(p.x), "y": _r(p.y), "coincident": coincident,
                                   "trace_section_angle": _r(_acute_angle(taz, sa), 2) if taz is not None else None}
                    try:
                        o = _orientation(props, sf)
                    except ori.OrientationError as exc:
                        bad += 1
                        o = None
                        item["orientation_error"] = str(exc)
                    if o is not None and o[0] == "planar":
                        lon, lat = to_ll.transform(p.x, p.y)
                        a_grid, ref, flagged = az.to_section_grid(o[1], props, lon, lat)
                        item |= {"dip_direction": _r(o[1], 2), "dip": _r(o[2], 2), "azimuth_reference": ref,
                                 "apparent_dip": _r(sx.apparent_dip(a_grid, o[2], sa), 2)}
                        if flagged:
                            item["azimuth_uncorrected"] = True
                    out["line_crossings"].append(item)
            elif gt in ("Polygon", "MultiPolygon"):
                inter = g.intersection(ls)
                pieces = []
                for part in getattr(inter, "geoms", [inter]):
                    if part.geom_type == "LineString" and part.length > 0:
                        pieces.append(part)
                    elif part.geom_type == "MultiLineString":
                        pieces += list(part.geoms)
                for pc in pieces:
                    a, b = float(ls.project(Point(pc.coords[0]))), float(ls.project(Point(pc.coords[-1])))
                    out["surface_units"].append(base | {"d0": _r(min(a, b)), "d1": _r(max(a, b)),
                                                        "unit": props.get(lf["unit"]), "color": props.get(lf["color"]),
                                                        "lithology": props.get(lf["lithology"])})
        if bad:
            warnings.append(f"{ds.name}: {bad} record(s) with invalid orientation values were not used for apparent dips.")
        if az.uncorrected:
            warnings.append(f"{ds.name}: {az.uncorrected} azimuth(s) referenced to magnetic north without declination; used uncorrected.")
        if az.grid_without_crs:
            warnings.append(f"{ds.name}: {az.grid_without_crs} grid-north azimuth(s) in a geographic CRS treated as true north.")
    out["surface_units"].sort(key=lambda u: (u["d0"], u["layer"]))
    out["line_crossings"].sort(key=lambda u: u["d"])

    # ---------- drillholes
    tables_seen: set[str] = set()
    for bid in st.borehole_dataset_ids:
        ds = db.get(Dataset, uuid.UUID(bid))
        if ds is None or ds.project_id != sec.project_id or ds.kind != "boreholes":
            warnings.append(f"Drillhole set {bid} not found; skipped.")
            continue
        inputs.append(str(ds.id))
        tables_seen.update((ds.metadata_ or {}).get("tables", {}).keys())
        ds_crs = CRS.from_wkt(ds.crs_wkt)
        tr = None if ds_crs == crs else transformer(ds_crs, crs)
        if tr is not None:
            warnings.append(f"{ds.name}: drillhole positions transformed horizontally from {ds.crs_name}; elevations unchanged.")
        collars = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id).order_by(BoreholeCollar.hole_id)).all()
        if not collars:
            continue
        # quick prefilter on collar distance (a hole cannot reach the corridor if TD < distance - width)
        cxy = np.array([[c.x, c.y] for c in collars])
        if tr is not None:
            X, Y = tr.transform(cxy[:, 0], cxy[:, 1])
            cxy = np.column_stack([X, Y])
        cl = line.locate(cxy[:, 0], cxy[:, 1])
        surveys: dict[int, list] = {}
        cand = [c for k, c in enumerate(collars) if abs(cl.offset[k]) <= width + c.total_depth + 1.0]
        if cand:
            for s in db.scalars(select(BoreholeSurvey).where(BoreholeSurvey.collar_id.in_([c.id for c in cand])).order_by(BoreholeSurvey.depth)).all():
                surveys.setdefault(s.collar_id, []).append((s.depth, s.azimuth, s.dip))
        ivs: dict[int, list] = {}
        if st.interval_table and cand:
            for r in db.scalars(select(BoreholeInterval).where(BoreholeInterval.collar_id.in_([c.id for c in cand]),
                                                               BoreholeInterval.table_name == st.interval_table)
                                .order_by(BoreholeInterval.depth_from)).all():
                ivs.setdefault(r.collar_id, []).append(r)
        for c in cand:
            try:
                dv = desurvey((c.x, c.y, c.z), surveys.get(c.id, []), c.total_depth,
                              default_orientation=(c.azimuth, c.dip) if c.azimuth is not None and c.dip is not None else None)
            except DesurveyError as exc:
                warnings.append(f"{c.hole_id}: not desurveyed ({exc}); not shown.")
                continue
            mds, xyz = dv.trace(HOLE_STEP_M)

            def proj(xyz_):
                X, Y = (xyz_[:, 0], xyz_[:, 1]) if tr is None else tr.transform(xyz_[:, 0], xyz_[:, 1])
                return line.locate(np.asarray(X), np.asarray(Y))

            loc = proj(xyz)
            inside = loc.inside_ends & (np.abs(loc.offset) <= width)
            if not inside.any():
                continue
            hole = {"dataset_id": str(ds.id), "hole_id": c.hole_id, "total_depth": c.total_depth,
                    "collar": {"d": _r(loc.d[0]), "z": _r(c.z), "offset": _r(loc.offset[0])},
                    "trace": [[_r(d_), _r(p[2]), _r(o_), bool(i_)] for d_, p, o_, i_ in zip(loc.d, xyz, loc.offset, inside)],
                    "md": [_r(m) for m in mds],
                    "min_abs_offset": _r(float(np.min(np.abs(loc.offset)))), "max_abs_offset": _r(float(np.max(np.abs(loc.offset)))),
                    "fraction_in_corridor": _r(float(inside.mean()), 3), "intervals": []}
            # true positions (section CRS), for 3-D views such as fence diagrams
            X, Y = (xyz[:, 0], xyz[:, 1]) if tr is None else tr.transform(xyz[:, 0], xyz[:, 1])
            hole["xyz"] = [[_r(a), _r(b), _r(c)] for a, b, c in zip(X, Y, xyz[:, 2])]
            for r in ivs.get(c.id, []):
                f, t = r.depth_from, min(r.depth_to, c.total_depth)
                if not (math.isfinite(f) and math.isfinite(t)) or t <= f:
                    continue
                n = max(2, int(math.ceil((t - f) / HOLE_STEP_M)) + 1)
                m = np.linspace(f, t, n)
                pxyz = dv.positions_at(m)
                li = proj(pxyz)
                val = r.properties.get(st.interval_field) if st.interval_field else None
                IX, IY = (pxyz[:, 0], pxyz[:, 1]) if tr is None else tr.transform(pxyz[:, 0], pxyz[:, 1])
                hole["intervals"].append({"from": f, "to": r.depth_to, "value": val, "path": [[_r(a), _r(b)] for a, b in zip(li.d, pxyz[:, 2])],
                                          "xyz": [[_r(a), _r(b), _r(c)] for a, b, c in zip(IX, IY, pxyz[:, 2])],
                                          "offset_mean": _r(float(np.mean(li.offset))), "properties": r.properties})
            if st.log_curve:
                q = select(BoreholeLog).where(BoreholeLog.collar_id == c.id, BoreholeLog.mnemonic == st.log_curve)
                if st.log_set:
                    q = q.where(BoreholeLog.log_set == st.log_set)
                lg = db.scalars(q.order_by(BoreholeLog.log_set)).first()
                if lg is not None:
                    from ..geology.welllogs import resample_regular

                    lmd, lv = resample_regular(np.asarray(lg.depth, float), np.asarray(lg.value, float), LOG_STEP_M)
                    ok = (lmd <= c.total_depth) & np.isfinite(lv)
                    if ok.any():
                        pxyz = dv.positions_at(lmd[ok])
                        li = proj(pxyz)
                        hole["log"] = {"mnemonic": lg.mnemonic, "unit": lg.unit, "log_set": lg.log_set, "step_m": LOG_STEP_M,
                                       "points": [[_r(a), _r(b), _r(float(v), 5), _r(float(m))] for a, b, v, m in zip(li.d, pxyz[:, 2], lv[ok], lmd[ok])]}
                        n_sets = db.scalar(select(func.count()).select_from(BoreholeLog).where(
                            BoreholeLog.collar_id == c.id, BoreholeLog.mnemonic == st.log_curve)) or 0
                        if n_sets > 1 and not st.log_set:
                            warnings.append(f"{c.hole_id}: {st.log_curve} exists in {n_sets} log sets; showing {lg.log_set}.")
            out["boreholes"].append(hole)
    if st.log_curve and out["boreholes"] and not any("log" in h for h in out["boreholes"]):
        warnings.append(f"No drillhole in the corridor has a {st.log_curve} log.")
    if st.interval_table and st.borehole_dataset_ids and st.interval_table not in tables_seen:
        warnings.append(f"Interval table '{st.interval_table}' not present in the selected drillhole sets.")
    if dem is not None and out["boreholes"]:
        assumptions.append("DEM elevations and drillhole collar elevations are assumed to share the same vertical datum and unit (m).")
        # Report collar-vs-DEM misfit, a useful QC on vertical datum consistency
        mis = []
        for h in out["boreholes"]:
            ds = db.get(Dataset, uuid.UUID(h["dataset_id"]))
            c = db.scalars(select(BoreholeCollar).where(BoreholeCollar.dataset_id == ds.id, BoreholeCollar.hole_id == h["hole_id"])).first()
            x, y = (c.x, c.y)
            if ds.crs_wkt and CRS.from_wkt(ds.crs_wkt) != crs:
                x, y = transformer(CRS.from_wkt(ds.crs_wkt), crs).transform(x, y)
            zd = float(dem_at([x], [y])[0])
            h["collar"]["dem_z"] = _r(zd)
            if math.isfinite(zd):
                mis.append(abs(c.z - zd))
        if mis and max(mis) > 5.0:
            warnings.append(f"Collar elevations differ from the DEM by up to {max(mis):.1f} m — check vertical datums.")

    # ---------- extent
    zs = []
    if out["topography"]:
        zs += [v for v in out["topography"]["z"] if v is not None]
    for h in out["boreholes"]:
        zs += [p[1] for p in h["trace"] if p[1] is not None]
    zs += [s["z"] for s in out["structures"] + out["points"] if s.get("z") is not None]
    for f in (sec.interpretation or {}).get("features", []):
        zs += [c[1] for c in f.get("coords", [])]
    if zs:
        lo, hi = min(zs), max(zs)
        pad = max(10.0, 0.08 * (hi - lo))
        out["auto_z"] = [_r(lo - pad), _r(hi + pad)]
    else:
        out["auto_z"] = [-100.0, 100.0]
    out["interval_tables"] = sorted(tables_seen)
    out["warnings"] = warnings
    out["assumptions"] = assumptions
    out["provenance"] = {"software": f"terraforge-gis {__version__}", "computed_at": datetime.now(timezone.utc).isoformat(),
                         "operation": "section.assemble", "operation_version": "1.0", "inputs": inputs,
                         "parameters": {"width": width, **st.model_dump()}, "desurvey": "minimum curvature (recomputed)",
                         "dem_sampling": "bilinear, NoData not filled"}
    return out


TIE_DENSIFY_M = 25.0
_GEOD = Geod(ellps="WGS84")


def _geodesic_azimuth(line: sx.SectionLine, crs: CRS, d: float) -> float:
    """Geodesic azimuth (degrees from true north) of the section line at chainage d (A -> A')."""
    h = min(1.0, line.length / 4)
    p = line.point_at([max(0.0, d - h), min(line.length, d + h)])
    lon, lat = transformer(crs, WGS84).transform(p[:, 0], p[:, 1], errcheck=True)
    return float(_GEOD.inv(lon[0], lat[0], lon[1], lat[1])[0]) % 360.0



def _densify(line: sx.SectionLine, step: float = TIE_DENSIFY_M, max_pts: int = 4000) -> np.ndarray:
    n = max(2, min(max_pts, int(line.length / step) + 2))
    d = np.unique(np.concatenate([np.linspace(0, line.length, n), line.chainage]))
    return line.point_at(d)


def section_ties(sections: list[Section]) -> dict:
    """Crossings ("ties") between pairs of sections and the mis-ties of their interpretations there.

    Each pair is intersected in the CRS of the first section of the pair. When the two sections use
    different CRSs, the second line is densified (every 25 m) before it is transformed, because a
    straight segment in one projected CRS is curved in another. The chainage on each section is
    computed in that section's own CRS.
    """
    lines = [(_line(s), CRS.from_wkt(s.crs_wkt)) for s in sections]
    ties: list[dict] = []
    overlaps: list[dict] = []
    warnings: list[str] = []
    for i in range(len(sections)):
        la, ca = lines[i]
        for j in range(i + 1, len(sections)):
            lb, cb = lines[j]
            same = ca.equals(cb)
            if same:
                b_in_a = lb.xy
            else:
                dense = _densify(lb)
                bx, by = transformer(cb, ca).transform(dense[:, 0], dense[:, 1], errcheck=True)
                b_in_a = np.column_stack([bx, by])
            pts, overlap = sx.line_intersections(la.xy, b_in_a)
            A, B = sections[i], sections[j]
            if overlap:
                overlaps.append({"a": str(A.id), "b": str(B.id)})
                warnings.append(f"{A.name} and {B.name} share a stretch of line: no single tie point is defined there.")
            for x, y in pts:
                d_a = float(la.locate(x, y).d[0])
                if same:
                    xb, yb = x, y
                else:
                    xb, yb = transformer(ca, cb).transform(x, y, errcheck=True)
                d_b = float(lb.locate(xb, yb).d[0])
                # angle between the lines at the tie, on the ellipsoid (geodesic azimuths), so that it does not
                # depend on whether either CRS is conformal
                ang = _acute_angle(_geodesic_azimuth(la, ca, d_a), _geodesic_azimuth(lb, cb, d_b))
                lon, lat = transformer(ca, WGS84).transform(x, y, errcheck=True)
                fa = (A.interpretation or {}).get("features") or []
                fb = (B.interpretation or {}).get("features") or []
                ties.append({
                    "a": str(A.id), "b": str(B.id), "a_name": A.name, "b_name": B.name,
                    "d_a": _r(d_a), "d_b": _r(d_b), "x": _r(x), "y": _r(y), "crs": A.crs_name,
                    "lon": _r(float(lon), 8), "lat": _r(float(lat), 8), "angle": _r(ang, 2),
                    "misties": [{**m, "z_a": [_r(v) for v in m["z_a"]], "z_b": [_r(v) for v in m["z_b"]],
                                 "dz": None if m["dz"] is None else _r(m["dz"])} for m in sx.misties(fa, fb, d_a, d_b)],
                })
                if ang < 15:
                    warnings.append(f"{A.name} and {B.name} cross at {ang:.1f}°: with lines this close to parallel the tie "
                                    "position along each section is sensitive to small changes of the lines.")
    return {"ties": ties, "overlaps": overlaps, "warnings": warnings,
            "notes": ["Interpreted lines are compared by role and name (label, else unit code); unnamed lines and "
                      "polygons are not compared. dz = z(B) - z(A) in true metres, at the vertical shared by both sections."]}


def section_out(sec: Section) -> dict:
    return {
        "id": str(sec.id), "project_id": str(sec.project_id), "name": sec.name, "crs": f"EPSG:{sec.crs_epsg}" if sec.crs_epsg else None,
        "crs_name": sec.crs_name, "line": sec.line, "width": sec.width,
        "line_wgs84": mapping(to_shape(sec.line_wgs84))["coordinates"] if sec.line_wgs84 is not None else None,
        "settings": sec.settings or {}, "display": sec.display or {}, "interpretation": sec.interpretation or {"features": []},
        "interpretation_version": sec.interpretation_version,
        "length": float(sx.SectionLine(np.asarray(sec.line)).length),
        "corridor_wgs84": _corridor_coords(sec),
        "created_at": sec.created_at.isoformat() if sec.created_at else None,
        "updated_at": sec.updated_at.isoformat() if sec.updated_at else None,
    }


def _corridor_coords(sec: Section):
    try:
        poly = corridor_wgs84(_line(sec), CRS.from_wkt(sec.crs_wkt), float(sec.width))
        return mapping(poly)["coordinates"] if poly.geom_type == "Polygon" else None
    except Exception:  # noqa: BLE001 - display helper only
        return None


def interpretation_geojson(sec: Section) -> dict:
    """Interpretation as 3-D GeoJSON in the section CRS (coordinates x, y, z)."""
    line = _line(sec)
    feats = []
    for f in (sec.interpretation or {}).get("features", []):
        xyz = sx.section_to_world(line, f["coords"])
        if f["kind"] == "polygon":
            ring = xyz + [xyz[0]] if xyz[0] != xyz[-1] else xyz
            geom = {"type": "Polygon", "coordinates": [ring]}
        else:
            geom = {"type": "LineString", "coordinates": xyz}
        feats.append({"type": "Feature", "id": f["id"], "geometry": geom,
                      "properties": {"role": f["role"], "kind": f["kind"], "data_status": "interpreted", "section": sec.name,
                                     **(f.get("properties") or {})}})
    return {"type": "FeatureCollection", "name": f"{sec.name} interpretation",
            "crs": {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{sec.crs_epsg}"}} if sec.crs_epsg else None,
            "terraforge": {"section_id": str(sec.id), "interpretation_version": sec.interpretation_version, "crs_wkt": sec.crs_wkt,
                           "note": "Interpreted geometry drawn on a vertical section; coordinates are x, y (section CRS) and elevation z."},
            "features": feats}

