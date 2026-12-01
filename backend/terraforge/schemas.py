"""API request/response schemas and serializers."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from .models import Dataset, Project

PROJECT_STATE_SCHEMA_VERSION = 1


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    crs: str = "EPSG:4326"


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    crs: str | None = None
    metadata: dict | None = None


class ProjectState(BaseModel):
    """Client project state (layer tree, styles, view, bookmarks, layouts...)."""

    state: dict[str, Any]


class ImportRequest(BaseModel):
    path: str = Field(..., description="Relative path of the file inside the upload (from inspection)")
    name: str | None = None
    layer: str | None = None
    assign_crs: str | None = Field(None, description="CRS to declare when the source has none")
    x_field: str | None = None
    y_field: str | None = None
    z_field: str | None = None
    delimiter: str | None = None
    attribute_table: bool = Field(False, description="Delimited text without coordinates: import the rows as an attribute "
                                  "table (no geometry), e.g. a base-station record or laboratory results")


class DatasetUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    data_status: Literal["raw", "corrected", "processed", "interpreted"] | None = None


class FeatureIn(BaseModel):
    geometry: dict | None = Field(None, description="GeoJSON geometry in EPSG:4326 (lon/lat)")
    properties: dict[str, Any] = {}


class FeaturePatch(BaseModel):
    geometry: dict | None = None
    properties: dict[str, Any] | None = None
    replace_properties: bool = False


class FieldAdd(BaseModel):
    name: str = Field(..., min_length=1, max_length=63, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    type: Literal["string", "integer", "real", "boolean", "date"]


class SpatialSelect(BaseModel):
    geometry: dict = Field(..., description="GeoJSON polygon in EPSG:4326")
    predicate: Literal["intersects", "within", "contains"] = "intersects"


class TransformRequest(BaseModel):
    source_crs: str
    target_crs: str
    coordinates: list[list[float]] = Field(..., max_length=100000)


class JobRequest(BaseModel):
    operation: str
    inputs: dict[str, str]
    parameters: dict[str, Any] = {}


def project_out(p: Project, include_state: bool = True) -> dict:
    d = {
        "id": str(p.id),
        "name": p.name,
        "description": p.description,
        "crs": p.crs,
        "metadata": p.metadata_ or {},
        "state_schema_version": p.state_schema_version,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        "autosave_at": p.autosave_at.isoformat() if p.autosave_at else None,
    }
    if include_state:
        d["state"] = p.state or {}
        d["has_recovery"] = bool(
            p.autosave_state is not None and p.autosave_at and p.updated_at and p.autosave_at > p.updated_at
        )
    return d


def dataset_out(d: Dataset) -> dict:
    return {
        "id": str(d.id),
        "project_id": str(d.project_id),
        "name": d.name,
        "kind": d.kind,
        "data_status": d.data_status,
        "source_filename": d.source_filename,
        "source_format": d.source_format,
        "source_layer": d.source_layer,
        "source_sha256": d.source_sha256,
        "crs": {
            "wkt": d.crs_wkt,
            "epsg": d.crs_epsg,
            "name": d.crs_name,
            "origin": d.crs_origin,
            "code": f"EPSG:{d.crs_epsg}" if d.crs_epsg else None,
        },
        "geometry_type": d.geometry_type,
        "feature_count": d.feature_count,
        "bounds_native": d.bounds_native,
        "bounds_wgs84": d.bounds_wgs84,
        "metadata": d.metadata_ or {},
        "produced_by_run_id": str(d.produced_by_run_id) if d.produced_by_run_id else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }
