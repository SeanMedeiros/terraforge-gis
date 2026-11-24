"""Export datasets to open formats without discarding attributes or CRS."""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path

import geopandas as gpd
from geoalchemy2.shape import to_shape
from pyproj import CRS
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Dataset, Feature
from .crs_service import parse_crs
from .geometry import transform_geom

VECTOR_FORMATS = {
    "gpkg": ("GPKG", ".gpkg", "application/geopackage+sqlite3"),
    "geojson": ("GeoJSON", ".geojson", "application/geo+json"),
    "csv": ("CSV", ".csv", "text/csv"),
    "shp": ("ESRI Shapefile", ".zip", "application/zip"),
    "fgb": ("FlatGeobuf", ".fgb", "application/octet-stream"),
}


def dataset_gdf(db: Session, ds: Dataset, target_crs: CRS | None = None) -> gpd.GeoDataFrame:
    src_crs = CRS.from_wkt(ds.crs_wkt)
    rows = db.execute(
        select(Feature.id, Feature.properties, Feature.geom_native).where(Feature.dataset_id == ds.id).order_by(Feature.id)
    ).all()
    field_order = [f["name"] for f in (ds.metadata_ or {}).get("fields", [])]
    records, geoms = [], []
    for fid, props, g in rows:
        rec = {"tf_fid": fid}
        for k in field_order:
            rec[k] = props.get(k)
        for k, v in props.items():  # attributes added after import (editing)
            if k not in rec:
                rec[k] = v
        records.append(rec)
        geom = to_shape(g) if g is not None else None
        if target_crs is not None and geom is not None:
            geom = transform_geom(geom, src_crs, target_crs)
        geoms.append(geom)
    return gpd.GeoDataFrame(records, geometry=geoms, crs=target_crs or src_crs)


def export_vector(db: Session, ds: Dataset, fmt: str, crs: str | None, out_dir: Path) -> tuple[Path, str]:
    if fmt not in VECTOR_FORMATS:
        raise ValueError(f"Unsupported vector format {fmt}")
    driver, ext, mime = VECTOR_FORMATS[fmt]
    target = parse_crs(crs) if crs else None
    if fmt == "geojson":
        # RFC 7946 mandates WGS84 longitude/latitude
        target = parse_crs("EPSG:4326")
    gdf = dataset_gdf(db, ds, target)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in ds.name) or "dataset"
    if fmt == "csv":
        out = out_dir / f"{safe}.csv"
        df = gdf.copy()
        df["geometry_wkt"] = df.geometry.to_wkt()
        df.drop(columns="geometry").to_csv(out, index=False)
        (out_dir / f"{safe}.prj").write_text(gdf.crs.to_wkt())
        return out, mime
    if fmt == "shp":
        shp_dir = out_dir / safe
        shp_dir.mkdir()
        # Shapefile (dBase) limits field names to 10 characters. Rename explicitly
        # and ship a mapping file so no attribute is silently lost or renamed.
        mapping, used = {}, set()
        for c in gdf.columns:
            if c == gdf.geometry.name:
                continue
            short = c[:10]
            k = 1
            while short.lower() in used:
                suffix = f"_{k}"
                short = c[: 10 - len(suffix)] + suffix
                k += 1
            used.add(short.lower())
            mapping[c] = short
        gdf = gdf.rename(columns=mapping)
        (shp_dir / "field_name_mapping.csv").write_text(
            "original_name,shapefile_name\n" + "".join(f"{a},{b}\n" for a, b in mapping.items())
        )
        gdf.to_file(shp_dir / f"{safe}.shp", driver=driver, engine="pyogrio", encoding="UTF-8")
        out = out_dir / f"{safe}_shp.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in shp_dir.iterdir():
                zf.write(p, p.name)
        return out, mime
    out = out_dir / f"{safe}{ext}"
    gdf.to_file(out, driver=driver, engine="pyogrio", layer=safe if fmt == "gpkg" else None)
    return out, mime


def export_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="tf-export-"))


def write_json(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, indent=2, default=str))
