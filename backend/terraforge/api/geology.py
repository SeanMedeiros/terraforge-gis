"""Geology API: attribute schemas, geological layers, QC, orientation tools, stereonets."""

from __future__ import annotations

import math
import uuid
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..db import get_db
from ..geology import chronostrat
from ..geology import orientation as ori
from ..geology import schemas as gs
from ..models import Dataset, GeoSchema, Project
from ..schemas import dataset_out
from ..services.crs_service import CRSError, describe, parse_crs
from ..services.provenance import record_completed_run
from .deps import get_dataset, get_project, parse_uuid

router = APIRouter(tags=["geology"])


# ------------------------------------------------------------------ schemas


def _custom_out(s: GeoSchema) -> dict:
    return {**s.definition, "id": str(s.id), "custom": True, "project_id": str(s.project_id)}


def resolve_schema(db: Session, schema_id: str, project_id: uuid.UUID | None = None) -> gs.SchemaDef:
    if schema_id in gs.BUILTIN:
        return gs.BUILTIN[schema_id]
    try:
        row = db.get(GeoSchema, uuid.UUID(schema_id))
    except ValueError:
        row = None
    if row is None or (project_id is not None and row.project_id != project_id):
        raise HTTPException(404, f"Schema {schema_id} not found")
    return gs.schema_from_dict({**row.definition, "id": str(row.id)})


@router.get("/api/projects/{project_id}/geology/schemas")
def list_schemas(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    custom = db.scalars(select(GeoSchema).where(GeoSchema.project_id == project.id).order_by(GeoSchema.name)).all()
    return [{**s, "custom": False} for s in gs.builtin_list()] + [_custom_out(s) for s in custom]


class SchemaIn(BaseModel):
    definition: dict


@router.post("/api/projects/{project_id}/geology/schemas", status_code=201)
def create_schema(body: SchemaIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    d = {**body.definition, "id": "pending"}
    try:
        sd = gs.schema_from_dict(d)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False).__repr__()) from exc
    row = GeoSchema(project_id=project.id, name=sd.name, definition=sd.model_dump(by_alias=True, exclude={"id"}))
    db.add(row)
    db.commit()
    db.refresh(row)
    return _custom_out(row)


@router.put("/api/projects/{project_id}/geology/schemas/{schema_id}")
def update_schema(schema_id: str, body: SchemaIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    row = db.get(GeoSchema, parse_uuid(schema_id))
    if row is None or row.project_id != project.id:
        raise HTTPException(404, "Custom schema not found (built-in schemas are read-only; create a copy)")
    try:
        sd = gs.schema_from_dict({**body.definition, "id": schema_id})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False).__repr__()) from exc
    sd.version = int(row.definition.get("version", 1)) + 1
    row.definition = sd.model_dump(by_alias=True, exclude={"id"})
    row.name = sd.name
    db.commit()
    return _custom_out(row)


# ------------------------------------------------------------------ geological layers


class GeoLayerIn(BaseModel):
    schema_id: str
    name: str = Field(..., min_length=1, max_length=255)
    crs: str | None = Field(None, description="CRS for stored coordinates; default: project CRS")


@router.post("/api/projects/{project_id}/geology/layers", status_code=201)
def create_geological_layer(body: GeoLayerIn, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    schema = resolve_schema(db, body.schema_id, project.id)
    try:
        crs = parse_crs(body.crs or project.crs)
    except CRSError as exc:
        raise HTTPException(422, str(exc)) from exc
    ds = Dataset(
        id=uuid.uuid4(), project_id=project.id, name=body.name, kind="vector", data_status="interpreted"
        if schema.object_type in ("geological_unit", "geological_contact", "fault", "fold_axis", "shear_zone", "alteration_zone")
        else "raw",
        source_format="created", crs_wkt=crs.to_wkt(), crs_epsg=crs.to_epsg(min_confidence=90), crs_name=crs.name,
        crs_origin="user_assigned", geometry_type=schema.geometry, feature_count=0,
        metadata_={
            "fields": [{"name": f.name, "type": f.type, "source_dtype": "schema"} for f in schema.fields],
            "validation": {"invalid_count": 0, "invalid": []},
            "geology": {"schema_id": schema.id, "schema_version": schema.version, "schema": gs.snapshot(schema),
                        "field_map": {f.name: f.name for f in schema.fields}},
            "source_crs": describe(crs).to_dict(),
        },
    )
    db.add(ds)
    db.flush()
    run = record_completed_run(
        db, project_id=project.id, operation="create.geological_layer", operation_version="1.0",
        parameters={"schema_id": schema.id, "schema_version": schema.version, "name": body.name, "crs": crs.to_string()},
        inputs=[], outputs=[str(ds.id)], message=f"Created empty {schema.name} layer",
    )
    ds.produced_by_run_id = run.id
    db.commit()
    db.refresh(ds)
    return dataset_out(ds)


class BindIn(BaseModel):
    schema_id: str
    field_map: dict[str, str] | None = None


@router.put("/api/datasets/{dataset_id}/geology")
def bind_schema(body: BindIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    if ds.kind != "vector":
        raise HTTPException(400, "Schemas apply to vector datasets")
    schema = resolve_schema(db, body.schema_id, ds.project_id)
    dfields = {f["name"]: f["type"] for f in (ds.metadata_ or {}).get("fields", [])}
    fmap = body.field_map if body.field_map is not None else gs.auto_field_map(schema, list((ds.metadata_ or {}).get("fields", [])))
    problems = []
    for sf, df in fmap.items():
        fdef = schema.field(sf)
        if fdef is None:
            problems.append(f"Schema has no field {sf}")
        elif df not in dfields:
            problems.append(f"Dataset has no field {df}")
        elif not gs.compatible(fdef.type, dfields[df]):
            problems.append(f"{df} ({dfields[df]}) cannot hold schema field {sf} ({fdef.type})")
    if problems:
        raise HTTPException(422, "; ".join(problems))
    base = ds.geometry_type or ""
    warnings = []
    if schema.geometry not in base:
        warnings.append(f"Dataset geometry {base} differs from schema geometry {schema.geometry}")
    unmapped_required = [f.name for f in schema.fields if f.required and f.name not in fmap]
    if unmapped_required:
        warnings.append(f"Required schema fields not mapped: {', '.join(unmapped_required)}")
    meta = dict(ds.metadata_ or {})
    meta["geology"] = {"schema_id": schema.id, "schema_version": schema.version, "schema": gs.snapshot(schema), "field_map": fmap}
    ds.metadata_ = meta
    db.commit()
    db.refresh(ds)
    return dataset_out(ds) | {"warnings": warnings}


@router.delete("/api/datasets/{dataset_id}/geology")
def unbind_schema(ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    meta = dict(ds.metadata_ or {})
    meta.pop("geology", None)
    ds.metadata_ = meta
    db.commit()
    return dataset_out(ds)


def bound_schema(ds: Dataset) -> tuple[gs.SchemaDef, dict[str, str]] | None:
    g = (ds.metadata_ or {}).get("geology")
    if not g:
        return None
    return gs.schema_from_dict(g["schema"]), g.get("field_map", {})


@router.get("/api/datasets/{dataset_id}/geology/qc")
def qc_report(limit: int = 500, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    b = bound_schema(ds)
    if b is None:
        raise HTTPException(400, "Dataset is not bound to a geological schema")
    schema, fmap = b
    rows = db.execute(
        text(
            "SELECT id, properties, geom_native IS NULL, CASE WHEN geom_native IS NULL THEN true ELSE ST_IsValid(geom_native) END, "
            "GeometryType(geom_native) FROM features WHERE dataset_id=:d ORDER BY id"
        ),
        {"d": str(ds.id)},
    ).all()
    issues: list[dict] = []
    counts: dict[str, int] = {}
    bad_ids: set[int] = set()
    for fid, props, null_geom, valid, gtype in rows:
        errs = gs.validate_record(schema, fmap, props or {})
        if null_geom:
            errs.append({"rule": "geometry", "field": None, "message": "Missing geometry"})
        elif not valid:
            errs.append({"rule": "geometry", "field": None, "message": "Invalid geometry"})
        elif gtype and schema.geometry.upper() not in gtype.upper():
            errs.append({"rule": "geometry", "field": None, "message": f"Geometry {gtype} does not match schema {schema.geometry}"})
        for e in errs:
            counts[e["rule"]] = counts.get(e["rule"], 0) + 1
            bad_ids.add(fid)
            if len(issues) < limit:
                issues.append({"feature_id": fid, **e})
    return {
        "dataset_id": str(ds.id), "schema_id": schema.id, "schema_name": schema.name, "feature_count": len(rows),
        "features_with_issues": len(bad_ids), "issue_counts": counts, "issues": issues, "truncated": sum(counts.values()) > len(issues),
        "unmapped_fields": [f.name for f in schema.fields if f.name not in fmap],
    }


# ------------------------------------------------------------------ orientation conversion


def quadrant(az: float) -> str:
    az = ori.norm_az(az)
    if az <= 90:
        return f"N{az:g}E"
    if az < 180:
        return f"S{180 - az:g}E"
    if az <= 270:
        return f"S{az - 180:g}W"
    return f"N{360 - az:g}W"


def dip_quadrant(dd: float) -> str:
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int(((ori.norm_az(dd) + 22.5) % 360) // 45)]


class ConvertIn(BaseModel):
    text: str | None = Field(None, description="Plane notation, e.g. 'N30E 45SE', '030/45SE', 'dd:120/45', 'rhr:030/45'")
    kind: Literal["plane", "line"] | None = None
    convention: Literal["dip_direction/dip", "strike_rhr/dip", "trend/plunge"] | None = None
    azimuth: float | None = None
    inclination: float | None = None
    rake: float | None = Field(None, description="Optional rake (0-180) of a line on the plane, from RHR strike")


def _r(x: float, nd: int = 4) -> float:
    return round(float(x), nd)


def plane_report(dd: float, dip: float) -> dict:
    strike = ori.dip_direction_to_strike_rhr(dd)
    pt, pp = ori.pole_of_plane(dd, dip)
    return {
        "dip_direction": _r(dd), "dip": _r(dip), "strike_rhr": _r(strike),
        "quadrant": f"{quadrant(strike)} {dip:g}{dip_quadrant(dd)}",
        "notation_dd": f"{dd:05.1f}/{dip:04.1f}", "notation_rhr": f"{strike:05.1f}/{dip:04.1f}",
        "pole": {"trend": _r(pt), "plunge": _r(pp)},
    }


class ChronoMatchIn(BaseModel):
    values: list[str] = Field(..., max_length=2000)


@router.get("/api/geology/chronostratigraphy")
def chronostratigraphy():
    """ICS chart units with CGMW colours (bundled table)."""
    return {"version": chronostrat.VERSION, "source": chronostrat.SOURCE, "units": chronostrat.units()}


@router.post("/api/geology/chronostratigraphy/match")
def chronostratigraphy_match(body: ChronoMatchIn):
    """ICS unit (with colour) for each value, or null when the value is not an ICS unit name or CCGM notation."""
    return {"version": chronostrat.VERSION, "source": chronostrat.SOURCE,
            "matches": {v: chronostrat.match(v) for v in body.values}}


@router.post("/api/geology/orientation/convert")
def convert(body: ConvertIn):
    try:
        if body.text:
            dd, dip = ori.parse_plane(body.text)
            out = {"input": body.text, "kind": "plane", "plane": plane_report(dd, dip)}
        elif body.kind == "plane" and body.convention in ("dip_direction/dip", "strike_rhr/dip"):
            az = ori.check_azimuth(body.azimuth, "azimuth")
            dip = ori.check_inclination(body.inclination, "dip")
            dd = az if body.convention == "dip_direction/dip" else ori.strike_rhr_to_dip_direction(az)
            out = {"kind": "plane", "convention": body.convention, "plane": plane_report(dd, dip)}
        elif body.kind == "line" and body.convention == "trend/plunge":
            t = ori.check_azimuth(body.azimuth, "trend")
            p = ori.check_inclination(body.inclination, "plunge")
            return {"kind": "line", "line": {"trend": _r(t), "plunge": _r(p), "quadrant": quadrant(t),
                                             "normal_plane": plane_report(*ori.plane_from_pole(t, p))}}
        else:
            raise HTTPException(422, "Give 'text', or kind+convention+azimuth+inclination (convention must match kind)")
        if body.rake is not None:
            t, p = ori.line_from_rake(out["plane"]["dip_direction"], out["plane"]["dip"], body.rake)
            out["line_from_rake"] = {"rake": body.rake, "trend": _r(t), "plunge": _r(p)}
        return out
    except ori.OrientationError as exc:
        raise HTTPException(422, str(exc)) from exc


class IntersectIn(BaseModel):
    plane1: tuple[float, float]  # dip direction, dip
    plane2: tuple[float, float]


@router.post("/api/geology/orientation/intersection")
def intersection(body: IntersectIn):
    try:
        t, p = ori.plane_intersection(*body.plane1, *body.plane2)
    except ori.OrientationError as exc:
        raise HTTPException(422, str(exc)) from exc
    n1, n2 = ori.plane_normal(*body.plane1), ori.plane_normal(*body.plane2)
    ang = math.degrees(math.acos(min(1.0, abs(float(n1 @ n2)))))
    return {"trend": _r(t), "plunge": _r(p), "angle_between_planes": _r(ang)}


# ------------------------------------------------------------------ structural analysis


MIN_CONTOUR_N = 25  # below this, Kamb densities are dominated by single measurements


class StereonetIn(BaseModel):
    convention: Literal["dip_direction/dip", "strike_rhr/dip", "trend/plunge"]
    azimuth_field: str
    inclination_field: str
    type_field: str | None = None
    types: list[str] | None = None
    ids: list[int] | None = Field(None, max_length=200000)
    projection: Literal["equal_area", "equal_angle"] = "equal_area"
    great_circles: bool = False
    declination: Literal["none", "field"] = Field("none", description="'field': add the declination field (role) to magnetic azimuths")
    rose_bin: float = 10.0
    contours: Literal["none", "kamb", "exponential_kamb"] = "none"
    contour_sigma: float = Field(3.0, ge=1.0, le=5.0, description="Expected density of uniform data, in σ (Kamb: 3)")
    contour_units: Literal["sigma", "mud"] = Field("sigma", description="σ (Kamb) or multiples of uniform density")
    contour_levels: list[float] | None = Field(None, max_length=30, description="Default: 2σ steps, or 1, 2, 3 … MUD")


def _role_field(ds: Dataset, role: str) -> str | None:
    b = bound_schema(ds)
    if b is None:
        return None
    schema, fmap = b
    f = schema.by_role(role)
    return fmap.get(f.name) if f else None


@router.get("/api/datasets/{dataset_id}/structural/fields")
def structural_fields(ds: Dataset = Depends(get_dataset)):
    """Suggest fields/conventions from schema roles or field names (never assumed silently: the UI shows them)."""
    names = {f["name"].lower(): f["name"] for f in (ds.metadata_ or {}).get("fields", [])}
    pick = lambda role, *cands: _role_field(ds, role) or next((names[c] for c in cands if c in names), None)  # noqa: E731
    return {
        "planar": {"dip_direction": pick("dip_direction", "dip_direction", "dipdir", "dip_dir", "dd", "azimuth"),
                   "dip": pick("dip", "dip", "dip_angle", "inclination"),
                   "strike_rhr": pick("strike_rhr", "strike_rhr", "strike")},
        "linear": {"trend": pick("trend", "trend", "plunge_direction"), "plunge": pick("plunge", "plunge")},
        "type_field": pick("structure_type", "structure_type", "type", "struct_type", "feature"),
        "azimuth_reference": _role_field(ds, "azimuth_reference"),
        "declination": _role_field(ds, "declination"),
        "schema_bound": bound_schema(ds) is not None,
    }


@router.post("/api/datasets/{dataset_id}/structural/stereonet")
def stereonet(body: StereonetIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    if ds.kind != "vector":
        raise HTTPException(400, "Not a vector dataset")
    params: dict = {"d": str(ds.id)}
    where = "dataset_id=:d"
    if body.ids is not None:
        params["ids"] = body.ids
        where += " AND id = ANY(:ids)"
    rows = db.execute(text(f"SELECT id, properties FROM features WHERE {where} ORDER BY id"), params).all()
    ref_f = _role_field(ds, "azimuth_reference")
    dec_f = _role_field(ds, "declination")
    planar = body.convention != "trend/plunge"
    items, skipped = [], []
    magnetic_uncorrected = 0
    for fid, props in rows:
        props = props or {}
        if body.type_field and body.types is not None and str(props.get(body.type_field)) not in body.types:
            continue
        az, inc = props.get(body.azimuth_field), props.get(body.inclination_field)
        try:
            if not isinstance(az, (int, float)) or not isinstance(inc, (int, float)) or isinstance(az, bool):
                raise ori.OrientationError("missing or non-numeric orientation")
            az = ori.check_azimuth(float(az), body.azimuth_field)
            inc = ori.check_inclination(float(inc), body.inclination_field)
            if ref_f and props.get(ref_f) == "magnetic_north":
                if body.declination == "field" and dec_f and isinstance(props.get(dec_f), (int, float)):
                    az = ori.norm_az(az + float(props[dec_f]))
                else:
                    magnetic_uncorrected += 1
            if planar:
                dd = az if body.convention == "dip_direction/dip" else ori.strike_rhr_to_dip_direction(az)
                pt, pp = ori.pole_of_plane(dd, inc)
                items.append({"id": fid, "dip_direction": dd, "dip": inc, "strike_rhr": ori.dip_direction_to_strike_rhr(dd),
                              "trend": pt, "plunge": pp, "type": props.get(body.type_field) if body.type_field else None})
            else:
                items.append({"id": fid, "trend": az, "plunge": inc, "type": props.get(body.type_field) if body.type_field else None})
        except ori.OrientationError as exc:
            skipped.append({"id": fid, "reason": str(exc)})
    warnings = []
    if magnetic_uncorrected:
        warnings.append(f"{magnetic_uncorrected} measurement(s) are referenced to magnetic north and were plotted without declination correction.")
    if skipped:
        warnings.append(f"{len(skipped)} record(s) skipped (missing or out-of-range values).")
    out: dict = {"n_records": len(rows), "n_plotted": len(items), "kind": "poles_to_planes" if planar else "lines",
                 "projection": body.projection, "convention": body.convention, "skipped": skipped[:500], "warnings": warnings}
    if not items:
        out.update(items=[], stats=None, rose=None)
        return out
    tr = np.array([i["trend"] for i in items])
    pl = np.array([i["plunge"] for i in items])
    xy = ori.project(tr, pl, body.projection)
    for i, p in zip(items, xy):
        i["xy"] = [round(float(p[0]), 6), round(float(p[1]), 6)]
    if body.great_circles and planar:
        for i in items[:1000]:
            gc = ori.plane_great_circle(i["dip_direction"], i["dip"], 61)
            i["great_circle"] = np.round(ori.project(gc[:, 0], gc[:, 1], body.projection), 5).tolist()
    vecs = ori.lines_to_vectors(tr, pl)
    stats: dict = {}
    f = ori.fisher_stats(vecs, axial=True)
    stats["fisher"] = f.to_dict()
    stats["fisher"]["xy"] = ori.project([f.mean_trend], [f.mean_plunge], body.projection)[0].round(6).tolist()
    if f.alpha95 and f.alpha95 > 0 and math.isfinite(f.alpha95):
        stats["fisher"]["cone"] = _small_circle(f.mean_trend, f.mean_plunge, f.alpha95, body.projection)
    if planar:
        stats["fisher"]["mean_plane"] = dict(zip(("dip_direction", "dip"), ori.plane_from_pole(f.mean_trend, f.mean_plunge)))
    if len(items) >= 2:
        e = ori.orientation_tensor(vecs)
        ed = e.to_dict()
        ed["xy"] = [ori.project([t], [p], body.projection)[0].round(6).tolist() for t, p in e.eigenvectors]
        if planar:
            # Best-fit (cylindrical) girdle of the poles: its pole e3 is the pi-axis (fold axis estimate)
            t3, p3 = e.eigenvectors[2]
            gdd, gdip = ori.plane_from_pole(t3, p3)
            gc = ori.plane_great_circle(gdd, gdip, 91)
            ed["pi_axis"] = {"trend": t3, "plunge": p3}
            ed["girdle"] = {"dip_direction": gdd, "dip": gdip, "xy": np.round(ori.project(gc[:, 0], gc[:, 1], body.projection), 5).tolist()}
        stats["eigen"] = ed
    if len(items) >= 3:
        try:
            b = ori.bingham_stats(vecs)
        except ori.OrientationError:
            b = None
        if b is not None:
            bd = b.to_dict()
            bd["xy"] = [ori.project([t], [p], body.projection)[0].round(6).tolist() for t, p in b.axes]
            for i, el in enumerate(bd["ellipses"]):
                if el["semi_angles_deg"] is None:
                    continue
                others = [j for j in range(3) if j != i]
                tr_, pl_ = ori.confidence_ellipse(b.axes[i], (b.axes[others[0]], b.axes[others[1]]), tuple(el["semi_angles_deg"]))
                xy = ori.project(tr_, pl_, body.projection)
                # split where the boundary crosses the primitive circle (the point is reflected to the lower hemisphere)
                segs, cur = [], [xy[0].round(6).tolist()]
                for a_, b_ in zip(xy[:-1], xy[1:]):
                    if float(np.hypot(*(b_ - a_))) > 0.5:
                        segs.append(cur)
                        cur = []
                    cur.append(b_.round(6).tolist())
                segs.append(cur)
                el["segments"] = [sg for sg in segs if len(sg) > 1]
            stats["bingham"] = bd
    if body.contours != "none":
        stats["density"] = _density(vecs, body)
        if len(items) < MIN_CONTOUR_N:
            warnings.append(f"Density contours of {len(items)} measurement(s) are not statistically meaningful "
                            f"(at least {MIN_CONTOUR_N} recommended); read them as a smoothed picture of the points only.")
    out["stats"] = stats
    rose_az = np.array([i["strike_rhr"] for i in items]) if planar else tr
    out["rose"] = ori.rose_counts(rose_az, body.rose_bin, axial=True)
    out["rose"]["quantity"] = "strike" if planar else "trend"
    if planar:
        dr = ori.rose_counts(np.array([i["dip_direction"] for i in items]), body.rose_bin, axial=False)
        out["rose_dip_direction"] = dr
    out["items"] = items
    return _json_safe(out)


def _density(vecs: np.ndarray, body: StereonetIn) -> dict:
    """Kamb / exponential-Kamb density grid and contour lines in the plot's projection (see orientation.kamb_density)."""
    ax, d = ori.density_grid(vecs, body.projection, body.contours, body.contour_sigma)
    vals = d.values if body.contour_units == "sigma" else d.values / d.sigma  # MUD: 1 = uniform
    expected = d.sigma if body.contour_units == "sigma" else 1.0
    inside = np.hypot(*np.meshgrid(ax, ax)) <= 1.0
    vmax = float(vals[inside].max())
    iy, ix = np.unravel_index(np.argmax(np.where(inside, vals, -np.inf)), vals.shape)
    mt, mp = ori.unproject(np.array([ax[ix]]), np.array([ax[iy]]), body.projection)
    if body.contour_levels:
        levels = sorted({float(v) for v in body.contour_levels if v > 0})
    else:
        step = 2.0 if body.contour_units == "sigma" else 1.0
        levels = [step * k for k in range(1, 31) if step * k < vmax]
    contours = [{"level": lv, "paths": ori.contour_lines(ax, vals, lv)} for lv in levels]
    return {
        "method": d.method, "units": body.contour_units, "sigma": d.sigma, "n": d.n, "expected_uniform": expected,
        "counting_angle_deg": d.counting_angle_deg,
        "counting_area_percent": None if d.counting_angle_deg is None else 100.0 * (1 - math.cos(math.radians(d.counting_angle_deg))),
        "max": vmax, "max_trend": float(mt[0]), "max_plunge": float(mp[0]),
        "levels": levels, "contours": contours,
        "grid": {"min": float(ax[0]), "max": float(ax[-1]), "size": int(ax.size),
                 "values": np.round(vals, 3).tolist()},
        "note": (f"Densities in {'σ: uniform data average ' + format(d.sigma, 'g') + 'σ with SD 1σ' if body.contour_units == 'sigma' else 'multiples of uniform density (MUD)'}"
                 "; values are per-node and not corrected for multiple comparisons."),
    }


def _json_safe(o):
    """Replace non-finite floats (e.g. kappa = inf for identical vectors) with None for JSON."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    return o


def _small_circle(trend: float, plunge: float, radius_deg: float, kind: str, n: int = 73) -> list[list[float]]:
    """Projected small circle (cone) around an axis; points falling in the upper hemisphere are reflected."""
    axis = ori.line_to_vector(trend, plunge)
    a = np.array([0.0, 0.0, 1.0]) if abs(axis[2]) < 0.9 else np.array([1.0, 0, 0])
    u = np.cross(axis, a)
    u /= np.linalg.norm(u)
    w = np.cross(axis, u)
    r = math.radians(radius_deg)
    pts = []
    for th in np.linspace(0, 2 * math.pi, n):
        v = math.cos(r) * axis + math.sin(r) * (math.cos(th) * u + math.sin(th) * w)
        t, p = ori.vector_to_line(v)
        pts.append(ori.project([t], [p], kind)[0].round(6).tolist())
    return pts
