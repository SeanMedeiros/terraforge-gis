"""Geometry helpers: CRS transformation of shapely geometries and validation."""

from __future__ import annotations

import numpy as np
import shapely
from geoalchemy2.shape import from_shape
from pyproj import CRS
from shapely.geometry.base import BaseGeometry
from shapely.validation import explain_validity

from .crs_service import WGS84, transformer


def transform_geom(geom: BaseGeometry | None, src: CRS, dst: CRS, keep_z: bool = True) -> BaseGeometry | None:
    """Transform a geometry between CRSs (x/y order always easting/longitude first)."""
    if geom is None or geom.is_empty:
        return geom
    if src.equals(dst):
        return geom if keep_z else shapely.force_2d(geom)
    t = transformer(src, dst)
    has_z = shapely.has_z(geom) and keep_z

    def _f(coords: np.ndarray) -> np.ndarray:
        if coords.shape[1] == 3:
            x, y, z = t.transform(coords[:, 0], coords[:, 1], coords[:, 2], errcheck=True)
            return np.column_stack([x, y, z])
        x, y = t.transform(coords[:, 0], coords[:, 1], errcheck=True)
        return np.column_stack([x, y])

    out = shapely.transform(geom, _f, include_z=has_z)
    return out if keep_z else shapely.force_2d(out)


def to_wgs84_2d(geom: BaseGeometry | None, src: CRS) -> BaseGeometry | None:
    return transform_geom(geom, src, WGS84, keep_z=False)


def native_srid(crs: CRS) -> int:
    epsg = crs.to_epsg(min_confidence=90)
    return int(epsg) if epsg else 0


def wkb_native(geom: BaseGeometry | None, crs: CRS):
    return None if geom is None else from_shape(geom, srid=native_srid(crs))


def wkb_wgs84(geom: BaseGeometry | None):
    return None if geom is None else from_shape(geom, srid=4326)


def validate(geom: BaseGeometry | None) -> dict:
    if geom is None:
        return {"valid": False, "reason": "Null geometry"}
    if geom.is_empty:
        return {"valid": False, "reason": "Empty geometry"}
    if geom.is_valid:
        return {"valid": True, "reason": None}
    return {"valid": False, "reason": explain_validity(geom)}
