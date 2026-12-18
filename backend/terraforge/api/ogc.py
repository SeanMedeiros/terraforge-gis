"""OGC web services and STAC: read capabilities, resolve tile layers, search STAC, import features and assets."""

from __future__ import annotations

import base64
import shutil
import threading
import time
import uuid
from contextlib import nullcontext
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import authorize_project, principal_of, write_audit
from ..db import get_db
from ..models import Project, ServiceCredential, utcnow
from ..schemas import dataset_out
from ..services import credentials, ogc, wmts_warp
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
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
    url: str = Field(min_length=8, max_length=4000)
    kind: Kind = "auto"


class TilesBody(BaseModel):
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
    tilesets_url: str = Field(min_length=8, max_length=4000)
    data_type: Literal["map", "vector"] = "map"
    center: list[float] | None = Field(None, description="[lon, lat] near the data, for sampling vector tiles")


class VectorLayersBody(BaseModel):
    credential_id: str | None = Field(None, max_length=64)
    url: str = Field(min_length=8, max_length=4000, description="Vector-tile URL template with {z} {x} {y}")
    center: list[float] | None = None
    minzoom: int = Field(0, ge=0, le=24)
    maxzoom: int = Field(22, ge=0, le=24)


class StacSearchBody(BaseModel):
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
    url: str = Field(min_length=8, max_length=4000, description="Catalog or collection URL")
    search_url: str | None = None
    method: Literal["POST", "GET"] = "POST"
    collections: list[str] | None = None
    bbox: list[float] | None = None
    datetime: str | None = Field(None, max_length=100, description="RFC 3339 instant or interval, e.g. 2024-01-01/2024-12-31")
    limit: int = Field(50, ge=1, le=500)

    _v = field_validator("bbox")(classmethod(lambda cls, v: _bbox(v)))


class ImportBody(BaseModel):
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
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
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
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


def _is_uuid(v: str) -> bool:
    try:
        uuid.UUID(v)
        return True
    except ValueError:
        return False


def _credential(request: Request, db: Session, credential_id: str | None, url: str | None = None):
    """Decrypted credential for a request, after checking the caller may use it (viewer of its project) and that it
    belongs to the origin of `url`. A context manager: the credential is attached to service requests inside it."""
    if not credential_id:
        return nullcontext()
    try:
        cid = uuid.UUID(credential_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid credential id") from exc
    cred = db.get(ServiceCredential, cid)
    if cred is None:
        raise HTTPException(404, "Credential not found")
    authorize_project(request, db, cred.project_id, need="viewer")
    try:
        spec = credentials.AuthSpec(cred.origin, cred.auth_type, credentials.decrypt(cred.secret_enc),
                                    username=cred.username, name=cred.param_name)
    except credentials.CredentialError as exc:
        raise HTTPException(409, str(exc)) from exc
    if url is not None and not spec.applies_to(url):
        raise HTTPException(422, f"The credential '{cred.label}' is for {cred.origin}, not for this address")
    cred.last_used_at = utcnow()
    db.commit()
    return credentials.using(spec)


# --- credentials -----------------------------------------------------------------------------------------------------

class CredentialBody(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=8, max_length=4000, description="Any address of the service; its origin is kept")
    auth_type: Literal["basic", "bearer", "header", "query"]
    username: str | None = Field(None, max_length=300)
    name: str | None = Field(None, max_length=100, pattern=r"^[A-Za-z0-9_.\-]+$",
                             description="Header name (auth_type header) or query-parameter name (auth_type query)")
    secret: str = Field(min_length=1, max_length=8000, description="Password, token or key value; stored encrypted")


def _credential_out(c: ServiceCredential) -> dict:
    return {"id": str(c.id), "label": c.label, "origin": c.origin, "auth_type": c.auth_type, "username": c.username,
            "name": c.param_name, "created_by": c.created_by, "created_at": c.created_at.isoformat(),
            "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None}


@router.get("/api/projects/{project_id}/ogc/credentials")
def list_credentials(project: Project = Depends(get_project), db: Session = Depends(get_db)):
    """Saved service credentials of the project, without their secrets."""
    rows = db.scalars(select(ServiceCredential).where(ServiceCredential.project_id == project.id)
                      .order_by(ServiceCredential.created_at)).all()
    return [_credential_out(c) for c in rows]


@router.post("/api/projects/{project_id}/ogc/credentials", status_code=201)
def create_credential(body: CredentialBody, request: Request, project: Project = Depends(get_project),
                      db: Session = Depends(get_db)):
    if body.auth_type == "basic" and not body.username:
        raise HTTPException(422, "HTTP Basic needs a user name")
    if body.auth_type in ("header", "query") and not body.name:
        raise HTTPException(422, "Give the name of the header or query parameter that carries the key")
    if body.auth_type == "header" and body.name.lower() in ("host", "content-length", "cookie", "user-agent"):
        raise HTTPException(422, f"'{body.name}' cannot carry a credential")
    try:
        origin = credentials.origin_of(body.url)
        enc = credentials.encrypt(body.secret)
    except credentials.CredentialError as exc:
        raise HTTPException(422, str(exc)) from exc
    c = ServiceCredential(project_id=project.id, label=body.label, origin=origin, auth_type=body.auth_type,
                          username=body.username if body.auth_type == "basic" else None,
                          param_name=body.name if body.auth_type in ("header", "query") else None,
                          secret_enc=enc, created_by=principal_of(request).email)
    db.add(c)
    db.commit()
    write_audit("ogc.credential.create", principal=principal_of(request), request=request, project_id=project.id,
                details={"credential": str(c.id), "origin": origin, "auth_type": body.auth_type})
    return _credential_out(c)


@router.delete("/api/projects/{project_id}/ogc/credentials/{credential_id}", status_code=204)
def delete_credential(credential_id: str, request: Request, project: Project = Depends(get_project),
                      db: Session = Depends(get_db)):
    try:
        cid = uuid.UUID(credential_id)
    except ValueError as exc:
        raise HTTPException(404, "Credential not found") from exc
    c = db.get(ServiceCredential, cid)
    if c is None or c.project_id != project.id:
        raise HTTPException(404, "Credential not found")
    db.delete(c)
    db.commit()
    write_audit("ogc.credential.delete", principal=principal_of(request), request=request, project_id=project.id,
                details={"credential": credential_id})
    return Response(status_code=204)


# --- authenticated tiles ---------------------------------------------------------------------------------------------

PROXY_LIMIT = 16 * 1024**2
TILE_TYPES = ("image/", "application/vnd.mapbox-vector-tile", "application/x-protobuf", "application/octet-stream",
              "application/vnd.mapbox-vector-tile;")


def encode_template(template: str) -> str:
    return base64.urlsafe_b64encode(template.encode()).decode().rstrip("=")


def fill_tile_template(template: str, z: int, x: int, y: int) -> str:
    """Substitute {z} {x} {y} {-y} (TMS row) and {bbox-epsg-3857} as MapLibre does for a direct tile source."""
    half = ogc.WEBMERC_HALF
    size = 2 * half / 2 ** z
    bbox = f"{-half + x * size!r},{half - (y + 1) * size!r},{-half + (x + 1) * size!r},{half - y * size!r}"
    return (template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
            .replace("{-y}", str(2 ** z - 1 - y)).replace("{bbox-epsg-3857}", bbox))


@router.get("/api/ogc/proxy/{credential_id}/{z}/{x}/{y}")
def proxy_tile(credential_id: str, z: int, x: int, y: int, t: str, request: Request, db: Session = Depends(get_db)):
    """A tile of an authenticated service, requested with the saved credential (so the secret never reaches the
    browser). `t` is the tile URL template (base64url); it must lie on the credential's origin."""
    if not (0 <= z <= 30 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "Tile outside the grid")
    try:
        template = base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)).decode()
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(422, "Invalid tile template") from exc
    if not template.startswith(("http://", "https://")) or len(template) > 4000:
        raise HTTPException(422, "Invalid tile template")
    url = fill_tile_template(template, z, x, y)
    with _credential(request, db, credential_id, url):
        try:
            r = ogc.fetch(url, limit=PROXY_LIMIT, accept="image/png,image/*;q=0.9,application/vnd.mapbox-vector-tile,*/*;q=0.5")
        except ogc.OGCError as exc:
            if "HTTP 404" in str(exc) or "HTTP 204" in str(exc):
                raise HTTPException(404, "No tile") from exc
            raise _fail(exc, 502) from exc
    ctype = (r.content_type or "application/octet-stream").split(";")[0].strip().lower()
    if not ctype.startswith(TILE_TYPES):
        msg = ogc._error_text(r.content[:4000], r.content_type) if ctype.endswith("xml") else ctype
        raise HTTPException(502, f"The service did not return a tile: {msg}")
    return Response(r.content, media_type=r.content_type or ctype,
                    headers={"Cache-Control": "private, max-age=300"})


# --- WMTS on other grids, reprojected ----------------------------------------------------------------------------------

_CAPS_TTL = 900.0  # seconds a parsed capabilities document is reused for reprojected tiles
_CAPS_MAX = 16
_caps_cache: dict[tuple[str, str | None], tuple[float, dict]] = {}
_caps_lock = threading.Lock()


def _warp_layers(caps_url: str, credential_id: str | None) -> dict:
    key = (caps_url, credential_id)
    now = time.monotonic()
    with _caps_lock:
        hit = _caps_cache.get(key)
        if hit and now - hit[0] < _CAPS_TTL:
            return hit[1]
    svc = ogc.inspect_service(caps_url, "wmts")
    layers = {lyr.id: lyr.extra["_warp"] for lyr in svc.layers if "_warp" in lyr.extra}
    with _caps_lock:
        if len(_caps_cache) >= _CAPS_MAX:
            _caps_cache.pop(min(_caps_cache, key=lambda k: _caps_cache[k][0]))
        _caps_cache[key] = (now, layers)
    return layers


@router.get("/api/ogc/wmts-warp/{z}/{x}/{y}.png")
def wmts_warp_tile(z: int, x: int, y: int, c: str, l: str, m: str, request: Request,  # noqa: E741
                   cred: str | None = None, db: Session = Depends(get_db)):
    """A Web Mercator tile of a WMTS layer whose tile grid is not Web Mercator: source tiles fetched, mosaicked and
    reprojected here (see services/wmts_warp.py). 204 where the layer has nothing to draw."""
    if not (0 <= z <= 24 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "Tile outside the grid")
    if not c.startswith(("http://", "https://")) or len(c) > 4000:
        raise HTTPException(422, "Invalid capabilities address")
    with _credential(request, db, cred, c):
        try:
            layers = _warp_layers(c, cred)
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc
        spec = layers.get(l)
        if spec is None:
            raise HTTPException(404, f"Layer {l} is not a reprojectable WMTS layer of this service")
        grid = wmts_warp.Grid.from_dict(spec["grid"])
        if grid.id != m:
            raise HTTPException(404, f"Tile matrix set {m} is not the one used for layer {l}")
        plan = wmts_warp.plan_tile(grid, z, x, y)
        if plan is None:
            return Response(status_code=204, headers={"Cache-Control": "private, max-age=300"})
        template = spec["template"]

        def get_tile(tm: str, row: int, col: int) -> bytes | None:
            url = template.replace("{tm}", tm).replace("{row}", str(row)).replace("{col}", str(col))
            try:
                r = ogc.fetch(url, limit=PROXY_LIMIT, accept="image/png,image/*;q=0.9")
            except ogc.OGCError as exc:
                if any(f"HTTP {code}" in str(exc) for code in (204, 404)):
                    return None
                raise
            if not (r.content_type or "").lower().startswith("image/"):
                if (r.content_type or "").lower().endswith("xml") and b"Exception" in r.content[:2000]:
                    return None  # an OWS exception for a tile outside the data (TileOutOfRange)
                raise ogc.OGCError(f"The service did not return an image for tile {tm}/{row}/{col}")
            return r.content
        try:
            png, _info = wmts_warp.render(grid, plan, z, x, y, get_tile)
        except (ogc.OGCError, wmts_warp.WarpError) as exc:
            raise _fail(exc, 502) from exc
    if png is None:
        return Response(status_code=204, headers={"Cache-Control": "private, max-age=300"})
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.post("/api/ogc/inspect")
def inspect(body: InspectBody, request: Request, db: Session = Depends(get_db)):
    """Read the service description at `url` and list its layers with how each can be used."""
    with _credential(request, db, body.credential_id, body.url):
        try:
            out = ogc.inspect_service(body.url, body.kind).to_dict()
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc
        # A server may echo a query-parameter key in the addresses it lists: mask it (tiles go through the proxy,
        # which adds the credential again).
        return ogc.redact(out) if body.credential_id else out


@router.post("/api/ogc/featureinfo")
def feature_info(body: FeatureInfoBody, request: Request, db: Session = Depends(get_db)):
    """WMS GetFeatureInfo at a map pixel. The query point goes to the service the layer comes from."""
    if body.i >= body.width or body.j >= body.height:
        raise HTTPException(422, "The query pixel lies outside the map frame")
    with _credential(request, db, body.credential_id, body.url):
        try:
            return ogc.redact(ogc.wms_feature_info(body.url, body.version, body.layers, body.bbox, body.width,
                                                   body.height, body.i, body.j, formats=body.formats,
                                                   styles=body.styles, feature_count=body.feature_count))
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc


class WmtsInfoBody(BaseModel):
    credential_id: str | None = Field(None, max_length=64, description="Saved credential to send to this service's origin")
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
def wmts_feature_info(body: WmtsInfoBody, request: Request, db: Session = Depends(get_db)):
    """WMTS GetFeatureInfo at a pixel of a tile. The query point goes to the service the layer comes from."""
    if body.x >= 2 ** body.z or body.y >= 2 ** body.z:
        raise HTTPException(422, "Tile outside the zoom level")
    with _credential(request, db, body.credential_id, next(iter(body.templates.values()))):
        try:
            return ogc.redact(ogc.wmts_feature_info(body.templates, body.z, body.x, body.y, body.i, body.j))
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc


@router.post("/api/ogc/tiles")
def tiles(body: TilesBody, request: Request, db: Session = Depends(get_db)):
    """Tile URL template of an OGC API - Tiles collection (WebMercatorQuad map tiles)."""
    with _credential(request, db, body.credential_id, body.tilesets_url):
        try:
            c = tuple(body.center[:2]) if body.center and len(body.center) >= 2 else None
            out = ogc.resolve_ogcapi_tiles(body.tilesets_url, body.data_type, c)
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc
        return ogc.redact(out) if body.credential_id else out


@router.post("/api/ogc/vector-layers")
def vector_layers(body: VectorLayersBody, request: Request, db: Session = Depends(get_db)):
    """Source layers of a vector-tile service (names, geometry types, attribute keys), read from sample tiles."""
    if not all(k in body.url for k in ("{z}", "{x}", "{y}")):
        raise HTTPException(422, "The URL template needs {z}, {x} and {y}")
    with _credential(request, db, body.credential_id, body.url):
        c = tuple(body.center[:2]) if body.center and len(body.center) >= 2 else None
        try:
            layers, where = ogc.discover_mvt_layers(body.url, c, body.minzoom, max(body.minzoom, body.maxzoom))
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc
        return {"vector_layers": layers, "layers_from": f"sample tile {where['tile']}"}


@router.post("/api/ogc/stac/search")
def stac_search(body: StacSearchBody, request: Request, db: Session = Depends(get_db)):
    with _credential(request, db, body.credential_id, body.url):
        try:
            out = ogc.stac_search(body.search_url, body.url, collections=body.collections, bbox=body.bbox,
                                  datetime_range=body.datetime, limit=body.limit, method=body.method)
        except ogc.OGCError as exc:
            raise _fail(exc, 502) from exc
        return ogc.redact(out) if body.credential_id else out


@router.post("/api/projects/{project_id}/ogc/import", status_code=201)
def import_from_service(body: ImportBody, request: Request, project: Project = Depends(get_project),
                        db: Session = Depends(get_db)):
    """Download features (WFS, OGC API - Features) or a STAC asset and import it as a dataset of the project. The
    original download is kept with its checksum; provenance records the service request."""
    upload_id, d = new_upload_dir()
    files = d / "files"
    files.mkdir(parents=True, exist_ok=True)
    try:
        cred = None
        if body.credential_id:
            c = db.get(ServiceCredential, uuid.UUID(body.credential_id)) if _is_uuid(body.credential_id) else None
            cred = {"credential": body.credential_id, "label": c.label if c else None,
                    "auth_type": c.auth_type if c else None, "origin": c.origin if c else None}
        with _credential(request, db, body.credential_id, body.service_url):
            warnings: list[str] = []
            if body.source == "wfs":
                if not body.type_name:
                    raise HTTPException(422, "type_name is required")
                path, req, warnings = ogc.download_wfs(body.service_url, body.version or "2.0.0", body.type_name,
                                                           body.crs, body.format, body.max_features, body.bbox, files,
                                                           paging=body.paging, page_size=body.page_size)
                kind, name = "vector", body.name or body.type_name
            elif body.source == "ogcapi-features":
                if not body.items_url:
                    raise HTTPException(422, "items_url is required")
                path, req, warnings = ogc.download_ogcapi_features(body.items_url, body.max_features, body.bbox, files)
                kind, name = "vector", body.name or body.items_url.rstrip("/").split("/")[-2]
            else:
                if not body.asset_href or not body.asset_kind:
                    raise HTTPException(422, "asset_href and asset_kind are required")
                path, req = ogc.download_asset(body.asset_href, files, body.asset_size)
                req.update({"service": "STAC", "catalog": body.service_url, "asset_key": body.asset_key,
                                "item": {k: (body.item or {}).get(k) for k in ("id", "collection", "datetime", "self")}})
                kind = body.asset_kind
                item_id = (body.item or {}).get("id")
                name = body.name or " ".join(x for x in (item_id, body.asset_key) if x) or path.stem
            req["service_url"] = body.service_url
            # Secrets never enter provenance: query keys and URL signatures are masked; only the credential's
            # label, type and origin are recorded.
            req = ogc.redact(req)
        if cred:
            req["authentication"] = cred
        if kind == "raster":
            ds = import_raster(db, project, path, name=name, assign_crs=body.assign_crs, upload_id=upload_id,
                               service=req)
        else:
            ds = import_vector(db, project, path, name=name, layer=None, assign_crs=body.assign_crs,
                               upload_id=upload_id, service=req)
        out = dataset_out(ds)
        out["import_warnings"] = warnings
        return out
    except (ogc.OGCError, ImportErrorTF, CRSError) as exc:
        db.rollback()
        raise _fail(exc, 502 if isinstance(exc, ogc.OGCError) else 422) from exc
    finally:
        shutil.rmtree(d, ignore_errors=True)  # the importer keeps its own copy of the original
