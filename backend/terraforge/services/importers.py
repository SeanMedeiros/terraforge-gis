"""Dataset import: vector (OGR via pyogrio), delimited tables, rasters (GDAL via rasterio).

Guarantees
----------
* The uploaded original is copied byte-for-byte into the dataset's ``source``
  directory and checksummed; it is never modified.
* A missing CRS is never guessed.  The caller must pass ``assign_crs``, and the
  dataset records ``crs_origin = "user_assigned"``.
* A CRS supplied by the source cannot be overridden by ``assign_crs`` (that
  would be re-labelling coordinates).  Use a *reprojection* operation instead.
* Geometry validity is checked and reported; invalid geometries are imported
  unchanged (not silently "fixed") and flagged in metadata.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import rasterio.shutil
from pyproj import CRS
from rasterio.warp import transform_bounds
from sqlalchemy import insert
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Dataset, Feature, Project
from .crs_service import WGS84, describe, parse_crs
from .geometry import to_wgs84_2d, validate, wkb_native, wkb_wgs84
from .inspect import classify, json_safe, upload_dir
from .provenance import record_completed_run
from .storage import StorageError, rel_to_data, resolve_inside, sha256_paths

IMPORT_VERSION = "1.0"


class ImportErrorTF(ValueError):
    pass


def _dataset_dir(dataset_id: uuid.UUID) -> Path:
    d = resolve_inside(get_settings().datasets_dir, str(dataset_id))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _source_group(path: Path) -> list[Path]:
    """All files belonging to the same logical source (shapefile sidecars etc.)."""
    if path.suffix.lower() == ".shp":
        return sorted(p for p in path.parent.iterdir() if p.is_file() and p.stem == path.stem)
    group = [path]
    for ext in (".aux.xml", ".tfw", ".prj", ".ovr"):
        side = path.with_name(path.name + ext) if ext == ".aux.xml" else path.with_suffix(ext)
        if side.exists() and side != path:
            group.append(side)
    return group


def _preserve_original(path: Path, dataset_id: uuid.UUID) -> tuple[Path, str]:
    group = _source_group(path)
    dest = _dataset_dir(dataset_id) / "source"
    dest.mkdir(exist_ok=True)
    for p in group:
        shutil.copy2(p, dest / p.name)
    return dest / path.name, sha256_paths(group)


def _resolve_crs(source_crs: CRS | None, assign_crs: str | None) -> tuple[CRS, str]:
    if source_crs is not None:
        if assign_crs:
            a = parse_crs(assign_crs)
            if not a.equals(source_crs):
                raise ImportErrorTF(
                    "The source already defines a CRS "
                    f"({source_crs.name}). Assigning a different CRS would re-label coordinates "
                    "without transforming them. Import with the source CRS and run a reprojection instead."
                )
        return source_crs, "source"
    if not assign_crs:
        raise ImportErrorTF("The source has no CRS. Specify the CRS of the coordinates (assign_crs).")
    return parse_crs(assign_crs), "user_assigned"


def _insert_features(db: Session, ds: Dataset, gdf: gpd.GeoDataFrame, crs: CRS) -> dict:
    prop_cols = [c for c in gdf.columns if c != gdf.geometry.name]
    invalid = []
    rows = []
    minx = miny = np.inf
    maxx = maxy = -np.inf
    for idx, (geom, props) in enumerate(zip(gdf.geometry.values, gdf[prop_cols].to_dict(orient="records"))):
        g = None if geom is None or geom.is_empty else geom
        if g is not None:
            v = validate(g)
            if not v["valid"] and len(invalid) < 100:
                invalid.append({"row": idx, "reason": v["reason"]})
            elif not v["valid"]:
                invalid.append({"row": idx, "reason": v["reason"]})
        w = to_wgs84_2d(g, crs) if g is not None else None
        if w is not None and not w.is_empty:
            bx = w.bounds
            minx, miny, maxx, maxy = min(minx, bx[0]), min(miny, bx[1]), max(maxx, bx[2]), max(maxy, bx[3])
        rows.append(
            {
                "dataset_id": ds.id,
                "properties": {k: json_safe(v) for k, v in props.items()},
                "geom_native": wkb_native(g, crs),
                "geom_wgs84": wkb_wgs84(w),
            }
        )
    for i in range(0, len(rows), 2000):
        db.execute(insert(Feature.__table__), rows[i : i + 2000])
    bounds_wgs84 = None if not np.isfinite(minx) else [float(minx), float(miny), float(maxx), float(maxy)]
    return {"invalid": invalid, "bounds_wgs84": bounds_wgs84}


def _fields_schema(gdf: gpd.GeoDataFrame) -> list[dict]:
    out = []
    for c in gdf.columns:
        if c == gdf.geometry.name:
            continue
        dt = gdf[c].dtype
        if pd.api.types.is_integer_dtype(dt):
            t = "integer"
        elif pd.api.types.is_float_dtype(dt):
            t = "real"
        elif pd.api.types.is_bool_dtype(dt):
            t = "boolean"
        elif pd.api.types.is_datetime64_any_dtype(dt):
            t = "datetime"
        else:
            t = "string"
        out.append({"name": str(c), "type": t, "source_dtype": str(dt)})
    return out


def _finish_vector(
    db: Session,
    project: Project,
    ds: Dataset,
    gdf: gpd.GeoDataFrame,
    crs: CRS,
    crs_origin: str,
    params: dict,
    extra_meta: dict,
) -> Dataset:
    ds.crs_wkt = crs.to_wkt()
    ds.crs_epsg = crs.to_epsg(min_confidence=90)
    ds.crs_name = crs.name
    ds.crs_origin = crs_origin
    gtypes = sorted({g.geom_type for g in gdf.geometry.values if g is not None and not g.is_empty})
    ds.geometry_type = gtypes[0] if len(gtypes) == 1 else ("Mixed:" + ",".join(gtypes) if gtypes else "None")
    ds.feature_count = int(len(gdf))
    tb = gdf.total_bounds
    ds.bounds_native = [float(x) for x in tb] if np.all(np.isfinite(tb)) else None
    db.add(ds)
    db.flush()
    stats = _insert_features(db, ds, gdf, crs)
    ds.bounds_wgs84 = stats["bounds_wgs84"]
    warnings = []
    if stats["invalid"]:
        warnings.append(f"{len(stats['invalid'])} invalid geometries imported unchanged (see metadata.validation).")
    if crs_origin == "user_assigned":
        warnings.append(f"CRS was not present in the source and was assigned by the user: {crs.name}.")
    ds.metadata_ = {
        **extra_meta,
        "fields": _fields_schema(gdf),
        "validation": {"invalid_count": len(stats["invalid"]), "invalid": stats["invalid"][:100]},
        "has_z": bool(gdf.geometry.has_z.any()) if len(gdf) else False,
    }
    run = record_completed_run(
        db,
        project_id=project.id,
        operation="import.vector",
        operation_version=IMPORT_VERSION,
        parameters=params,
        inputs=[],
        outputs=[str(ds.id)],
        warnings=warnings,
        message=f"Imported {ds.feature_count} features from {ds.source_filename}",
    )
    ds.produced_by_run_id = run.id
    db.commit()
    db.refresh(ds)
    return ds


def _finish_vector_derived(
    db: Session,
    project: Project,
    ds: Dataset,
    gdf: gpd.GeoDataFrame,
    crs: CRS,
    crs_origin: str,
    run_id: uuid.UUID,
    extra_meta: dict,
) -> Dataset:
    """Store a vector dataset produced by a processing run (provenance = that run)."""
    ds.crs_wkt = crs.to_wkt()
    ds.crs_epsg = crs.to_epsg(min_confidence=90)
    ds.crs_name = crs.name
    ds.crs_origin = crs_origin
    gtypes = sorted({g.geom_type for g in gdf.geometry.values if g is not None and not g.is_empty})
    ds.geometry_type = gtypes[0] if len(gtypes) == 1 else ("Mixed:" + ",".join(gtypes) if gtypes else "None")
    ds.feature_count = int(len(gdf))
    tb = gdf.total_bounds
    ds.bounds_native = [float(x) for x in tb] if len(gdf) and np.all(np.isfinite(tb)) else None
    ds.produced_by_run_id = run_id
    db.add(ds)
    db.flush()
    stats = _insert_features(db, ds, gdf, crs)
    ds.bounds_wgs84 = stats["bounds_wgs84"]
    fields = extra_meta.pop("source_fields", None) or _fields_schema(gdf)
    ds.metadata_ = {
        **extra_meta,
        "fields": fields,
        "validation": {"invalid_count": len(stats["invalid"]), "invalid": stats["invalid"][:100]},
        "has_z": bool(gdf.geometry.has_z.any()) if len(gdf) else False,
    }
    db.commit()
    db.refresh(ds)
    return ds


def import_vector(
    db: Session,
    project: Project,
    path: Path,
    *,
    name: str | None,
    layer: str | None,
    assign_crs: str | None,
    upload_id: str,
    service: dict | None = None,
) -> Dataset:
    """`service`, for data downloaded from a web service, records the request in provenance."""
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw")
    try:
        gdf = gpd.read_file(path, layer=layer, engine="pyogrio")
    except Exception as exc:
        raise ImportErrorTF(f"Could not read vector data: {exc}") from exc
    crs, origin = _resolve_crs(gdf.crs, assign_crs)
    if gdf.crs is None:
        gdf = gdf.set_crs(crs)  # declaring (not transforming) — recorded as user_assigned
    src_copy, sha = _preserve_original(path, ds.id)
    ds.name = name or (layer or path.stem)
    ds.source_filename = path.name
    ds.source_layer = layer
    ds.source_format = path.suffix.lower().lstrip(".")
    ds.source_sha256 = sha
    ds.source_path = rel_to_data(src_copy)
    params = {"upload_id": upload_id, "file": path.name, "layer": layer, "assign_crs": assign_crs, "crs_origin": origin}
    if service:
        params["service"] = service
    return _finish_vector(db, project, ds, gdf, crs, origin, params, {"source_crs": describe(crs).to_dict()})


def import_table(
    db: Session,
    project: Project,
    path: Path,
    *,
    name: str | None,
    x_field: str,
    y_field: str,
    z_field: str | None,
    assign_crs: str | None,
    delimiter: str | None,
    upload_id: str,
) -> Dataset:
    if not assign_crs:
        raise ImportErrorTF("Delimited text has no CRS. Specify the CRS of the coordinate columns.")
    crs = parse_crs(assign_crs)
    sep = delimiter or (r"\s+" if path.suffix.lower() == ".xyz" else None)
    try:
        df = pd.read_csv(path, sep=sep, engine="python")
    except Exception as exc:
        raise ImportErrorTF(f"Could not read table: {exc}") from exc
    for f in [x_field, y_field] + ([z_field] if z_field else []):
        if f not in df.columns:
            raise ImportErrorTF(f"Column {f!r} not found")
    x = pd.to_numeric(df[x_field], errors="coerce")
    y = pd.to_numeric(df[y_field], errors="coerce")
    bad = (x.isna() | y.isna()).to_numpy()
    if z_field:
        z = pd.to_numeric(df[z_field], errors="coerce")
        geoms = gpd.points_from_xy(x, y, z)
    else:
        geoms = gpd.points_from_xy(x, y)
    geoms = np.array(geoms, dtype=object)
    geoms[bad] = None
    gdf = gpd.GeoDataFrame(df, geometry=list(geoms), crs=crs)
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw")
    src_copy, sha = _preserve_original(path, ds.id)
    ds.name = name or path.stem
    ds.source_filename = path.name
    ds.source_format = path.suffix.lower().lstrip(".")
    ds.source_sha256 = sha
    ds.source_path = rel_to_data(src_copy)
    params = {
        "upload_id": upload_id,
        "file": path.name,
        "x_field": x_field,
        "y_field": y_field,
        "z_field": z_field,
        "delimiter": delimiter,
        "assign_crs": assign_crs,
        "crs_origin": "user_assigned",
    }
    meta = {"rows_without_coordinates": int(bad.sum()), "coordinate_fields": {"x": x_field, "y": y_field, "z": z_field}}
    return _finish_vector(db, project, ds, gdf, crs, "user_assigned", params, meta)


def _band_stats(src: rasterio.io.DatasetReader, max_px: int = 2_000_000) -> list[dict]:
    """Band statistics; computed on a decimated read for large rasters (flagged as approximate)."""
    scale = max(1.0, np.sqrt(src.width * src.height / max_px))
    h, w = max(1, int(src.height / scale)), max(1, int(src.width / scale))
    out = []
    for i in range(1, src.count + 1):
        a = src.read(i, out_shape=(h, w), masked=True).astype("float64")
        valid = a.compressed()
        valid = valid[np.isfinite(valid)]
        if valid.size == 0:
            out.append({"band": i, "valid_count": 0, "approximate": scale > 1})
            continue
        p = np.percentile(valid, [2, 98])
        out.append(
            {
                "band": i,
                "min": float(valid.min()),
                "max": float(valid.max()),
                "mean": float(valid.mean()),
                "std": float(valid.std()),
                "p2": float(p[0]),
                "p98": float(p[1]),
                "valid_count": int(valid.size),
                "nodata_count": int(a.mask.sum()) if np.ndim(a.mask) else 0,
                "approximate": scale > 1,
            }
        )
    return out


def register_raster(
    db: Session,
    project: Project,
    ds: Dataset,
    working: Path,
    *,
    operation: str,
    params: dict,
    inputs: list[str],
    warnings: list[str] | None = None,
    extra_meta: dict | None = None,
    run_id: uuid.UUID | None = None,
) -> Dataset:
    """Populate metadata of a raster dataset whose working COG already exists."""
    with rasterio.open(working) as src:
        crs = CRS.from_wkt(src.crs.to_wkt())
        ds.crs_wkt = crs.to_wkt()
        ds.crs_epsg = crs.to_epsg(min_confidence=90)
        ds.crs_name = crs.name
        ds.bounds_native = list(src.bounds)
        ds.bounds_wgs84 = list(transform_bounds(src.crs, "EPSG:4326", *src.bounds, densify_pts=21))
        ds.storage_path = rel_to_data(working)
        ds.metadata_ = {
            **(extra_meta or {}),
            "width": src.width,
            "height": src.height,
            "count": src.count,
            "dtypes": list(src.dtypes),
            "nodata": [json_safe(v) for v in src.nodatavals],
            "descriptions": list(src.descriptions),
            "units": list(src.units) if src.units else None,
            "resolution": list(src.res),
            "transform": list(src.transform)[:6],
            "crs_units": describe(crs).units,
            "crs_is_geographic": crs.is_geographic,
            "overviews": src.overviews(1),
            "stats": _band_stats(src),
        }
    db.add(ds)
    db.flush()
    if run_id is None:
        run = record_completed_run(
            db,
            project_id=project.id,
            operation=operation,
            operation_version=IMPORT_VERSION,
            parameters=params,
            inputs=inputs,
            outputs=[str(ds.id)],
            warnings=warnings,
            message=f"Raster {ds.name} registered",
        )
        ds.produced_by_run_id = run.id
    else:
        ds.produced_by_run_id = run_id
    db.commit()
    db.refresh(ds)
    return ds


def write_cog(src_path: Path, dst: Path, assign_crs: CRS | None = None) -> None:
    """Write a Cloud Optimized GeoTIFF working copy (overviews included)."""
    with rasterio.open(src_path) as src:
        profile_crs = src.crs
        if assign_crs is not None:
            # Declare CRS on a temporary VRT-like in-memory copy
            tmp = dst.with_suffix(".tmp.tif")
            prof = src.profile.copy()
            prof.update(driver="GTiff", crs=assign_crs.to_wkt())
            with rasterio.open(tmp, "w", **prof) as t:
                for i in range(1, src.count + 1):
                    t.write(src.read(i), i)
                t.descriptions = src.descriptions
            rasterio.shutil.copy(tmp, dst, driver="COG", compress="DEFLATE", BLOCKSIZE=256, predictor=2 if "float" not in src.dtypes[0] else 3, BIGTIFF="IF_SAFER")
            tmp.unlink()
            return
        _ = profile_crs
        rasterio.shutil.copy(
            src, dst, driver="COG", compress="DEFLATE", BLOCKSIZE=256,
            predictor=3 if "float" in src.dtypes[0] else 2, BIGTIFF="IF_SAFER",
        )


def import_attribute_table(db: Session, project: Project, path: Path, *, name: str | None, delimiter: str | None,
                           upload_id: str) -> Dataset:
    """Delimited text without coordinates, as a vector dataset whose rows have no geometry. The dataset carries the
    project CRS only so that geometry added later by editing has one; with no coordinates nothing is assumed about them
    (crs_origin "attribute_table")."""
    sep = delimiter or (r"\s+" if path.suffix.lower() == ".xyz" else None)
    try:
        df = pd.read_csv(path, sep=sep, engine="python")
    except Exception as exc:
        raise ImportErrorTF(f"Could not read table: {exc}") from exc
    if df.empty:
        raise ImportErrorTF("The table has no rows")
    crs = parse_crs(project.crs)
    gdf = gpd.GeoDataFrame(df, geometry=[None] * len(df), crs=crs)
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, kind="vector", data_status="raw")
    src_copy, sha = _preserve_original(path, ds.id)
    ds.name = name or path.stem
    ds.source_filename = path.name
    ds.source_format = path.suffix.lower().lstrip(".")
    ds.source_sha256 = sha
    ds.source_path = rel_to_data(src_copy)
    params = {"upload_id": upload_id, "file": path.name, "delimiter": delimiter, "attribute_table": True,
              "crs_origin": "attribute_table"}
    return _finish_vector(db, project, ds, gdf, crs, "attribute_table", params, {"attribute_table": True})


def import_raster(
    db: Session,
    project: Project,
    path: Path,
    *,
    name: str | None,
    assign_crs: str | None,
    upload_id: str,
    service: dict | None = None,
) -> Dataset:
    with rasterio.open(path) as src:
        src_crs = CRS.from_wkt(src.crs.to_wkt()) if src.crs else None
        if src.transform.is_identity and not src.gcps[0]:
            raise ImportErrorTF("Raster is not georeferenced (identity geotransform). Georeference it before import.")
        driver = src.driver
    crs, origin = _resolve_crs(src_crs, assign_crs)
    ds = Dataset(id=uuid.uuid4(), project_id=project.id, kind="raster", data_status="raw")
    src_copy, sha = _preserve_original(path, ds.id)
    working = _dataset_dir(ds.id) / "data.tif"
    try:
        write_cog(src_copy, working, assign_crs=crs if origin == "user_assigned" else None)
    except Exception as exc:
        raise ImportErrorTF(f"Could not convert raster to COG: {exc}") from exc
    ds.name = name or path.stem
    ds.source_filename = path.name
    ds.source_format = driver
    ds.source_sha256 = sha
    ds.source_path = rel_to_data(src_copy)
    ds.crs_origin = origin
    warnings = []
    if origin == "user_assigned":
        warnings.append(f"CRS was not present in the source and was assigned by the user: {crs.name}.")
    params = {"upload_id": upload_id, "file": path.name, "assign_crs": assign_crs, "crs_origin": origin, "working_format": "COG/DEFLATE"}
    if service:
        params["service"] = service
    return register_raster(db, project, ds, working, operation="import.raster", params=params, inputs=[], warnings=warnings)


def import_from_upload(db: Session, project: Project, upload_id: str, req) -> Dataset:
    d = upload_dir(upload_id)
    try:
        path = resolve_inside(d, req.path)
    except StorageError as exc:
        raise ImportErrorTF(str(exc)) from exc
    if not path.is_file():
        raise ImportErrorTF("File not found in upload")
    kind = classify(path)
    if kind == "welllog":
        raise ImportErrorTF(f"{path.name} is a downhole log (LAS ASCII); import it into a drillhole dataset "
                            "(Drillholes → Import downhole logs)")
    if kind == "pointcloud":
        from .pointcloud import import_pointcloud

        return import_pointcloud(db, project, path, name=req.name, assign_crs=req.assign_crs, upload_id=upload_id)
    if kind == "raster":
        return import_raster(db, project, path, name=req.name, assign_crs=req.assign_crs, upload_id=upload_id)
    if kind == "table":
        if getattr(req, "attribute_table", False):
            return import_attribute_table(db, project, path, name=req.name, delimiter=req.delimiter, upload_id=upload_id)
        if not req.x_field or not req.y_field:
            raise ImportErrorTF("x_field and y_field are required for delimited text (or import it as an attribute table)")
        return import_table(
            db, project, path, name=req.name, x_field=req.x_field, y_field=req.y_field, z_field=req.z_field,
            assign_crs=req.assign_crs, delimiter=req.delimiter, upload_id=upload_id,
        )
    return import_vector(db, project, path, name=req.name, layer=req.layer, assign_crs=req.assign_crs, upload_id=upload_id)


__all__ = ["import_from_upload", "ImportErrorTF", "register_raster", "write_cog", "WGS84"]
