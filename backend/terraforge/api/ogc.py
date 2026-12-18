"""OGC web services and STAC: read capabilities, resolve tile layers, search STAC, import features and assets."""

from __future__ import annotations

import shutil
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Project
from ..schemas import dataset_out
from ..services import ogc
from ..services.crs_service import CRSError
from ..services.importers import ImportErrorTF, import_raster, import_vector
from ..services.inspect import new_upload_dir
from .deps import get_project

router = APIRouter(tags=["ogc"])

Kind = Literal["auto", "wms", "wmts", "wfs", "ogcapi", "stac"]


def _bbox(v: list[float] | None) -> list[float] | None:
    if v is None:
        return None
    if len(v) != 4 or not (-180 <= v[0] < v[2] <= 180 and -90 <= v[1] < v[3] <= 90):
        raise ValueError("bbox must be [west, south, east, north] in degrees (WGS 84), west < east, south < north")
    return v


class InspectBody(BaseModel):
    url: str = Field(min_length=8, max_length=4000)
    kind: Kind = "auto"


class TilesBody(BaseModel):
    tilesets_url: str = Field(min_length=8, max_length=4000)


class StacSearchBody(BaseModel):
    url: str = Field(min_length=8, max_length=4000, description="Catalog or collection URL")
    search_url: str | None = None
    method: Literal["POST", "GET"] = "POST"
    collections: list[str] | None = None
    bbox: list[float] | None = None
    datetime: str | None = Field(None, max_length=100, description="RFC 3339 instant or interval, e.g. 2024-01-01/2024-12-31")
    limit: int = Field(50, ge=1, le=500)

    _v = field_validator("bbox")(classmethod(lambda cls, v: _bbox(v)))


class ImportBody(BaseModel):
    source: Literal["wfs", "ogcapi-features", "stac-asset"]
    service_url: str = Field(min_length=8, max_length=4000)
    name: str | None = Field(None, max_length=200)
    # WFS
    version: str | None = None
    type_name: str | None = None
    crs: str | None = None
    format: str | None = None
    paging: bool = False  # the server declares ImplementsResultPaging (from the capabilities)
    page_size: int | None = Field(None, ge=1, le=1_000_000)  # its CountDefault
    # OGC API - Features
    items_url: str | None = None
    # common
    max_features: int = Field(10000, ge=1, le=1_000_000)
    bbox: list[float] | None = None
    assign_crs: str | None = None
    # STAC
    asset_href: str | None = None
    asset_key: str | None = None
    asset_kind: Literal["raster", "vector"] | None = None
    asset_size: int | None = None
    item: dict | None = None  # id, collection, datetime, self — recorded in provenance

    _v = field_validator("bbox")(classmethod(lambda cls, v: _bbox(v)))


class FeatureInfoBody(BaseModel):
    url: str = Field(min_length=8, max_length=4000, description="GetFeatureInfo endpoint (from the capabilities)")
    version: Literal["1.1.1", "1.3.0"] = "1.3.0"
    layers: str = Field(min_length=1, max_length=2000)
    styles: str = Field("", max_length=2000)
    bbox: list[float] = Field(description="Map frame [minx, miny, maxx, maxy] in EPSG:3857")
    width: int = Field(ge=1, le=4096)
    height: int = Field(ge=1, le=4096)
    i: int = Field(ge=0, description="Pixel column of the query point (from the left)")
    j: int = Field(ge=0, description="Pixel row of the query point (from the top)")
    formats: list[str] | None = Field(None, max_length=50)
    feature_count: int = Field(10, ge=1, le=100)

    @field_validator("bbox")
    @classmethod
    def _merc(cls, v: list[float]) -> list[float]:
        lim = 20037508.3427892 * 1.0001
        if len(v) != 4 or not (v[0] < v[2] and v[1] < v[3]) or any(abs(x) > lim for x in v):
            raise ValueError("bbox must be [minx, miny, maxx, maxy] in EPSG:3857 metres")
        return v


def _fail(exc: Exception, status: int = 422) -> HTTPException:
    return HTTPException(status, str(exc))


@router.post("/api/ogc/inspect")
def inspect(body: InspectBody):
    """Read the service description at `url` and list its layers with how each can be used."""
    try:
        return ogc.inspect_service(body.url, body.kind).to_dict()
    except ogc.OGCError as exc:
        raise _fail(exc, 502) from exc


@router.post("/api/ogc/featureinfo")
def feature_info(body: FeatureInfoBody):
    """WMS GetFeatureInfo at a map pixel. The query point goes to the service the layer comes from."""
    if body.i >= body.width or body.j >= body.height:
        raise HTTPException(422, "The query pixel lies outside the map frame")
    try:
        return ogc.wms_feature_info(body.url, body.version, body.layers, body.bbox, body.width, body.height, body.i,
                                    body.j, formats=body.formats, styles=body.styles, feature_count=body.feature_count)
    except ogc.OGCError as exc:
        raise _fail(exc, 502) from exc


class WmtsInfoBody(BaseModel):
    templates: dict[str, str] = Field(description="Info format → URL template with {z} {x} {y} {i} {j}")
    z: int = Field(ge=0, le=30)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    i: int = Field(ge=0, le=4095)
    j: int = Field(ge=0, le=4095)

    @field_validator("templates")
    @classmethod
    def _tpl(cls, v: dict[str, str]) -> dict[str, str]:
        if not v or len(v) > 50 or any(len(t) > 4000 or not t.startswith(("http://", "https://")) for t in v.values()):
            raise ValueError("templates must be 1-50 http(s) URL templates")
        return v


@router.post("/api/ogc/wmts-featureinfo")
def wmts_feature_info(body: WmtsInfoBody):
    """WMTS GetFeatureInfo at a pixel of a tile. The query point goes to the service the layer comes from."""
    if body.x >= 2 ** body.z or body.y >= 2 ** body.z:
        raise HTTPException(422, "Tile outside the zoom level")
    try:
        return ogc.wmts_feature_info(body.templates, body.z, body.x, body.y, body.i, body.j)
    except ogc.OGCError as exc:
        raise _fail(exc, 502) from exc


@router.post("/api/ogc/tiles")
def tiles(body: TilesBody):
    """Tile URL template of an OGC API - Tiles collection (WebMercatorQuad map tiles)."""
    try:
        return ogc.resolve_ogcapi_tiles(body.tilesets_url)
    except ogc.OGCError as exc:
        raise _fail(exc, 502) from exc


@router.post("/api/ogc/stac/search")
def stac_search(body: StacSearchBody):
    try:
        return ogc.stac_search(body.search_url, body.url, collections=body.collections, bbox=body.bbox,
                               datetime_range=body.datetime, limit=body.limit, method=body.method)
    except ogc.OGCError as exc:
        raise _fail(exc, 502) from exc


@router.post("/api/projects/{project_id}/ogc/import", status_code=201)
def import_from_service(body: ImportBody, project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Download features (WFS, OGC API - Features) or a STAC asset and import it as a dataset of the project. The
    original download is kept with its checksum; provenance records the service request."""
    upload_id, d = new_upload_dir()
    files = d / "files"
    files.mkdir(parents=True, exist_ok=True)
    try:
        warnings: list[str] = []
        if body.source == "wfs":
            if not body.type_name:
                raise HTTPException(422, "type_name is required")
            path, request, warnings = ogc.download_wfs(body.service_url, body.version or "2.0.0", body.type_name,
                                                       body.crs, body.format, body.max_features, body.bbox, files,
                                                       paging=body.paging, page_size=body.page_size)
            kind, name = "vector", body.name or body.type_name
        elif body.source == "ogcapi-features":
            if not body.items_url:
                raise HTTPException(422, "items_url is required")
            path, request, warnings = ogc.download_ogcapi_features(body.items_url, body.max_features, body.bbox, files)
            kind, name = "vector", body.name or body.items_url.rstrip("/").split("/")[-2]
        else:
            if not body.asset_href or not body.asset_kind:
                raise HTTPException(422, "asset_href and asset_kind are required")
            path, request = ogc.download_asset(body.asset_href, files, body.asset_size)
            request.update({"service": "STAC", "catalog": body.service_url, "asset_key": body.asset_key,
                            "item": {k: (body.item or {}).get(k) for k in ("id", "collection", "datetime", "self")}})
            kind = body.asset_kind
            item_id = (body.item or {}).get("id")
            name = body.name or " ".join(x for x in (item_id, body.asset_key) if x) or path.stem
        request["service_url"] = body.service_url
        if kind == "raster":
            ds = import_raster(db, project, path, name=name, assign_crs=body.assign_crs, upload_id=upload_id,
                               service=request)
        else:
            ds = import_vector(db, project, path, name=name, layer=None, assign_crs=body.assign_crs,
                               upload_id=upload_id, service=request)
        out = dataset_out(ds)
        out["import_warnings"] = warnings
        return out
    except (ogc.OGCError, ImportErrorTF, CRSError) as exc:
        db.rollback()
        raise _fail(exc, 502 if isinstance(exc, ogc.OGCError) else 422) from exc
    finally:
        shutil.rmtree(d, ignore_errors=True)  # the importer keeps its own copy of the original
