"""Vector features: attribute table, editing (with validation and audit log),
identification and spatial selection."""

from __future__ import annotations

import json
import re
from datetime import date

import shapely
from fastapi import APIRouter, Depends, HTTPException, Query
from geoalchemy2.shape import to_shape
from pyproj import CRS
from shapely.geometry import mapping, shape
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Dataset, Feature, FeatureEdit, Project, utcnow
from ..schemas import FeatureIn, FeaturePatch, FieldAdd, SpatialSelect
from ..services.crs_service import WGS84
from ..services.geometry import transform_geom, validate, wkb_native, wkb_wgs84
from ..services.storage import abs_from_data
from ..services.tiles import sample_raster
from .deps import get_dataset, get_project, parse_uuid

router = APIRouter(tags=["features"])

FILTER_OPS = {"eq", "ne", "lt", "le", "gt", "ge", "contains", "is_null", "not_null"}
COMPAT = {
    "Point": {"Point", "MultiPoint"},
    "MultiPoint": {"Point", "MultiPoint"},
    "LineString": {"LineString", "MultiLineString"},
    "MultiLineString": {"LineString", "MultiLineString"},
    "Polygon": {"Polygon", "MultiPolygon"},
    "MultiPolygon": {"Polygon", "MultiPolygon"},
}


def _require_vector(ds: Dataset) -> None:
    if ds.kind != "vector":
        raise HTTPException(400, "Not a vector dataset")


def _filter_sql(field: str | None, op: str | None, value: str | None, params: dict) -> str:
    if not field or not op:
        return ""
    if op not in FILTER_OPS:
        raise HTTPException(422, f"Unknown filter operator {op}")
    params["ff"] = field
    if op == "is_null":
        return " AND (properties->:ff IS NULL OR jsonb_typeof(properties->:ff)='null')"
    if op == "not_null":
        return " AND NOT (properties->:ff IS NULL OR jsonb_typeof(properties->:ff)='null')"
    if value is None:
        raise HTTPException(422, "Filter value required")
    params["fv"] = value
    if op == "contains":
        params["fv"] = f"%{value}%"
        return " AND (properties->>:ff) ILIKE :fv"
    sym = {"eq": "=", "ne": "<>", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}[op]
    try:
        params["fvn"] = float(value)
        return (
            f" AND ((jsonb_typeof(properties->:ff)='number' AND (properties->>:ff)::float8 {sym} :fvn)"
            f" OR (jsonb_typeof(properties->:ff)<>'number' AND (properties->>:ff) {sym} :fv))"
        )
    except ValueError:
        return f" AND (properties->>:ff) {sym} :fv"


@router.get("/api/datasets/{dataset_id}/features")
def list_features(
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=5000),
    sort: str | None = None,
    order: str = "asc",
    filter_field: str | None = None,
    filter_op: str | None = None,
    filter_value: str | None = None,
    ids: str | None = None,
    geometry: bool = False,
    bbox: str | None = Query(None, description="minlon,minlat,maxlon,maxlat (EPSG:4326)"),
    ds: Dataset = Depends(get_dataset),
    db: Session = Depends(get_db),
):
    _require_vector(ds)
    params: dict = {"d": str(ds.id), "lim": limit, "off": offset}
    where = "dataset_id=:d" + _filter_sql(filter_field, filter_op, filter_value, params)
    if bbox:
        try:
            b = [float(v) for v in bbox.split(",")]
            assert len(b) == 4
        except (ValueError, AssertionError) as exc:
            raise HTTPException(422, "bbox must be minlon,minlat,maxlon,maxlat") from exc
        params.update({"bx0": b[0], "by0": b[1], "bx1": b[2], "by1": b[3]})
        where += " AND geom_wgs84 && ST_MakeEnvelope(:bx0, :by0, :bx1, :by1, 4326)"
    if ids:
        try:
            params["ids"] = [int(x) for x in ids.split(",") if x]
        except ValueError as exc:
            raise HTTPException(422, "ids must be integers") from exc
        where += " AND id = ANY(:ids)"
    total = db.execute(text(f"SELECT count(*) FROM features WHERE {where}"), params).scalar()
    direction = "DESC" if order.lower() == "desc" else "ASC"
    if sort and sort != "id":
        params["sf"] = sort
        order_sql = f"properties->:sf {direction} NULLS LAST, id"
    else:
        order_sql = f"id {direction}"
    geom_sql = ", ST_AsGeoJSON(geom_wgs84, 9) AS g" if geometry else ", NULL AS g"
    rows = db.execute(
        text(
            f"SELECT id, properties, GeometryType(geom_native), ST_IsValid(geom_native){geom_sql} "
            f"FROM features WHERE {where} ORDER BY {order_sql} LIMIT :lim OFFSET :off"
        ),
        params,
    ).all()
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "fields": (ds.metadata_ or {}).get("fields", []),
        "features": [
            {"id": r[0], "properties": r[1], "geometry_type": r[2], "valid": r[3],
             "geometry": json.loads(r[4]) if r[4] else None}
            for r in rows
        ],
    }


@router.get("/api/datasets/{dataset_id}/extent")
def extent_of(ids: str | None = None, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    params: dict = {"d": str(ds.id)}
    where = "dataset_id=:d"
    if ids:
        params["ids"] = [int(x) for x in ids.split(",") if x]
        where += " AND id = ANY(:ids)"
    r = db.execute(text(f"SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM (SELECT ST_Extent(geom_wgs84) e FROM features WHERE {where}) s"), params).one()
    return {"bounds_wgs84": None if r[0] is None else list(r)}


def _feature_out(f: Feature, ds: Dataset) -> dict:
    g_native = to_shape(f.geom_native) if f.geom_native is not None else None
    g_wgs = to_shape(f.geom_wgs84) if f.geom_wgs84 is not None else None
    return {
        "id": f.id,
        "properties": f.properties,
        "geometry": mapping(g_wgs) if g_wgs is not None else None,
        "geometry_native": mapping(g_native) if g_native is not None else None,
        "native_crs": ds.crs_name,
        "validity": validate(g_native) if g_native is not None else None,
        "measures": _measures(g_native, ds),
    }


def _measures(g, ds: Dataset) -> dict | None:
    if g is None:
        return None
    crs = CRS.from_wkt(ds.crs_wkt)
    if crs.is_geographic:
        from pyproj import Geod

        geod = Geod(ellps="WGS84") if crs.ellipsoid is None else crs.get_geod()
        area, perim = geod.geometry_area_perimeter(shapely.force_2d(g))
        return {"area_m2": abs(area), "length_m": perim, "method": "geodesic (ellipsoidal)"}
    unit = crs.axis_info[0].unit_name if crs.axis_info else "unit"
    return {"area": g.area, "length": g.length, "unit": unit, "method": f"planar in {crs.name}"}


def _get_feature(db: Session, ds: Dataset, fid: int) -> Feature:
    f = db.get(Feature, fid)
    if f is None or f.dataset_id != ds.id:
        raise HTTPException(404, "Feature not found")
    return f


@router.get("/api/datasets/{dataset_id}/features/{fid}")
def get_feature(fid: int, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    return _feature_out(_get_feature(db, ds, fid), ds)


def _coerce_props(ds: Dataset, props: dict) -> dict:
    """Validate attribute values against the dataset field schema."""
    schema = {f["name"]: f["type"] for f in (ds.metadata_ or {}).get("fields", [])}
    out = {}
    for k, v in props.items():
        if k not in schema:
            raise HTTPException(422, f"Unknown field '{k}'. Add the field first.")
        t = schema[k]
        if v is None or v == "":
            out[k] = None
            continue
        try:
            if t == "integer":
                if isinstance(v, float) and not v.is_integer():
                    raise ValueError
                out[k] = int(v)
            elif t == "real":
                out[k] = float(v)
            elif t == "boolean":
                if isinstance(v, str):
                    if v.lower() not in ("true", "false", "1", "0"):
                        raise ValueError
                    out[k] = v.lower() in ("true", "1")
                else:
                    out[k] = bool(v)
            elif t in ("date",):
                out[k] = date.fromisoformat(str(v)).isoformat()
            else:
                out[k] = v if isinstance(v, str) else str(v)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, f"Value {v!r} is not a valid {t} for field '{k}'") from exc
    _check_geology(ds, out)
    return out


def _check_geology(ds: Dataset, props: dict) -> None:
    """Enforce ranges/domains of a bound geological schema on edited values.

    Required and conditional rules are not enforced per edit (a feature is completed in
    several steps); they are reported by the QC endpoint."""
    g = (ds.metadata_ or {}).get("geology")
    if not g:
        return
    from ..geology.schemas import check_value, schema_from_dict

    schema = schema_from_dict(g["schema"])
    inv = {v: k for k, v in g.get("field_map", {}).items()}
    errs = []
    for col, v in props.items():
        sf = inv.get(col)
        fdef = schema.field(sf) if sf else None
        if fdef is not None:
            m = check_value(fdef, v)
            if m:
                errs.append(m)
    if errs:
        raise HTTPException(422, "; ".join(errs))


def _parse_geom(ds: Dataset, gj: dict | None):
    if gj is None:
        return None, None
    try:
        g = shape(gj)
    except Exception as exc:
        raise HTTPException(422, f"Invalid GeoJSON geometry: {exc}") from exc
    v = validate(g)
    if not v["valid"]:
        raise HTTPException(422, f"Invalid geometry: {v['reason']}")
    base = (ds.geometry_type or "").split(":")[0]
    if base in COMPAT and g.geom_type not in COMPAT[base]:
        raise HTTPException(422, f"Layer geometry type is {ds.geometry_type}; got {g.geom_type}")
    native = transform_geom(g, WGS84, CRS.from_wkt(ds.crs_wkt))
    return native, shapely.force_2d(g)


def _topology_warnings(db: Session, ds: Dataset, wgs, exclude_id: int | None) -> list[str]:
    if wgs is None or wgs.geom_type not in ("Polygon", "MultiPolygon"):
        return []
    rows = db.execute(
        text(
            "SELECT id FROM features WHERE dataset_id=:d AND (:x IS NULL OR id <> :x) "
            "AND geom_wgs84 && ST_GeomFromText(:w, 4326) AND ST_Relate(geom_wgs84, ST_GeomFromText(:w, 4326), 'T********') LIMIT 20"
        ),
        {"d": str(ds.id), "x": exclude_id, "w": wgs.wkt},
    ).all()
    return [f"Polygon interior overlaps feature {r[0]}" for r in rows]


def _snapshot(f: Feature) -> dict:
    return {
        "properties": f.properties,
        "geometry_wkt": to_shape(f.geom_native).wkt if f.geom_native is not None else None,
    }


def _touch_bounds(db: Session, ds: Dataset) -> None:
    r = db.execute(
        text("SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e), n FROM (SELECT ST_Extent(geom_wgs84) e, count(*) n FROM features WHERE dataset_id=:d) s"),
        {"d": str(ds.id)},
    ).one()
    ds.bounds_wgs84 = None if r[0] is None else [r[0], r[1], r[2], r[3]]
    ds.feature_count = r[4]
    ds.updated_at = utcnow()


@router.post("/api/datasets/{dataset_id}/features", status_code=201)
def create_feature(body: FeatureIn, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    native, wgs = _parse_geom(ds, body.geometry)
    props = _coerce_props(ds, body.properties)
    crs = CRS.from_wkt(ds.crs_wkt)
    if ds.geometry_type in (None, "None") and wgs is not None:
        ds.geometry_type = wgs.geom_type
    f = Feature(dataset_id=ds.id, properties=props, geom_native=wkb_native(native, crs), geom_wgs84=wkb_wgs84(wgs))
    db.add(f)
    db.flush()
    db.add(FeatureEdit(dataset_id=ds.id, feature_id=f.id, operation="insert", before=None, after=_snapshot(f)))
    warnings = _topology_warnings(db, ds, wgs, f.id)
    _touch_bounds(db, ds)
    db.commit()
    db.refresh(f)
    return _feature_out(f, ds) | {"warnings": warnings}


@router.patch("/api/datasets/{dataset_id}/features/{fid}")
def patch_feature(fid: int, body: FeaturePatch, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    f = _get_feature(db, ds, fid)
    before = _snapshot(f)
    warnings: list[str] = []
    if body.geometry is not None:
        native, wgs = _parse_geom(ds, body.geometry)
        crs = CRS.from_wkt(ds.crs_wkt)
        f.geom_native = wkb_native(native, crs)
        f.geom_wgs84 = wkb_wgs84(wgs)
        warnings = _topology_warnings(db, ds, wgs, f.id)
    if body.properties is not None:
        newp = _coerce_props(ds, body.properties)
        f.properties = newp if body.replace_properties else {**(f.properties or {}), **newp}
    db.flush()
    db.add(FeatureEdit(dataset_id=ds.id, feature_id=f.id, operation="update", before=before, after=_snapshot(f)))
    _touch_bounds(db, ds)
    db.commit()
    db.refresh(f)
    return _feature_out(f, ds) | {"warnings": warnings}


@router.delete("/api/datasets/{dataset_id}/features/{fid}")
def delete_feature(fid: int, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    f = _get_feature(db, ds, fid)
    snap = _feature_out(f, ds)
    db.add(FeatureEdit(dataset_id=ds.id, feature_id=f.id, operation="delete", before=_snapshot(f), after=None))
    db.delete(f)
    db.flush()
    _touch_bounds(db, ds)
    db.commit()
    # Returned so that the client can offer undo (re-create)
    return {"deleted": fid, "feature": {"geometry": snap["geometry"], "properties": snap["properties"]}}


@router.post("/api/datasets/{dataset_id}/fields", status_code=201)
def add_field(body: FieldAdd, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    meta = dict(ds.metadata_ or {})
    fields = list(meta.get("fields", []))
    if any(f["name"].lower() == body.name.lower() for f in fields):
        raise HTTPException(409, "Field already exists")
    fields.append({"name": body.name, "type": body.type, "added_by_user": True})
    meta["fields"] = fields
    ds.metadata_ = meta
    db.commit()
    return {"fields": fields}


@router.get("/api/datasets/{dataset_id}/edits")
def edit_log(limit: int = 200, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    rows = db.query(FeatureEdit).filter(FeatureEdit.dataset_id == ds.id).order_by(FeatureEdit.id.desc()).limit(min(limit, 2000)).all()
    return [
        {"id": r.id, "feature_id": r.feature_id, "operation": r.operation, "before": r.before, "after": r.after,
         "created_at": r.created_at.isoformat()}
        for r in rows
    ]


@router.post("/api/datasets/{dataset_id}/select")
def spatial_select(body: SpatialSelect, ds: Dataset = Depends(get_dataset), db: Session = Depends(get_db)):
    _require_vector(ds)
    try:
        g = shape(body.geometry)
    except Exception as exc:
        raise HTTPException(422, f"Invalid geometry: {exc}") from exc
    fn = {"intersects": "ST_Intersects", "within": "ST_Within", "contains": "ST_Contains"}[body.predicate]
    rows = db.execute(
        text(
            f"SELECT id FROM features WHERE dataset_id=:d AND geom_wgs84 && ST_GeomFromText(:w,4326) "
            f"AND {fn}(geom_wgs84, ST_GeomFromText(:w,4326)) ORDER BY id LIMIT 100000"
        ),
        {"d": str(ds.id), "w": g.wkt},
    ).all()
    return {"ids": [r[0] for r in rows]}


_IDS = re.compile(r"^[0-9a-fA-F-,]*$")


@router.get("/api/projects/{project_id}/identify")
def identify(
    lon: float = Query(..., ge=-180, le=180),
    lat: float = Query(..., ge=-90, le=90),
    tolerance_m: float = Query(5.0, ge=0, le=1e6),
    dataset_ids: str = "",
    project: Project = Depends(get_project),
    db: Session = Depends(get_db),
):
    if not _IDS.match(dataset_ids):
        raise HTTPException(422, "Invalid dataset ids")
    ids = [parse_uuid(x) for x in dataset_ids.split(",") if x]
    results = []
    for did in ids:
        ds = db.get(Dataset, did)
        if ds is None or ds.project_id != project.id:
            continue
        if ds.kind == "vector":
            rows = db.execute(
                text(
                    "SELECT id, properties, GeometryType(geom_wgs84), "
                    "ST_Distance(geom_wgs84::geography, ST_SetSRID(ST_MakePoint(:x,:y),4326)::geography) AS dist "
                    "FROM features WHERE dataset_id=:d AND geom_wgs84 IS NOT NULL "
                    "AND ST_DWithin(geom_wgs84::geography, ST_SetSRID(ST_MakePoint(:x,:y),4326)::geography, :tol) "
                    "ORDER BY dist LIMIT 20"
                ),
                {"x": lon, "y": lat, "d": str(did), "tol": tolerance_m},
            ).all()
            for r in rows:
                results.append({"dataset_id": str(did), "dataset_name": ds.name, "kind": "vector", "feature_id": r[0],
                                "properties": r[1], "geometry_type": r[2], "distance_m": r[3]})
        elif ds.kind == "raster" and ds.storage_path:
            s = sample_raster(abs_from_data(ds.storage_path), lon, lat)
            if s:
                results.append({"dataset_id": str(did), "dataset_name": ds.name, "kind": "raster", **s[0]})
    return {"lon": lon, "lat": lat, "results": results}
