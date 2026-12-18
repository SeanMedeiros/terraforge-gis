"""Clients for open geospatial web services: OGC WMS, WMTS, WFS, OGC API (Features, Tiles, Maps) and STAC.

The browser renders map services itself (MapLibre requests the tiles), so this module does what a browser cannot:
- read capabilities documents and landing pages (most servers send no CORS headers);
- reduce them to a normalised list of layers, each saying how it can be used here — or why it cannot;
- download features (WFS GetFeature, OGC API Features items) and STAC assets, and import them through the normal
  import pipeline, so the original file is kept with its checksum, the CRS is never guessed, and provenance records the
  service, the exact request and the retrieval time.

Every request goes through `fetch()`, which enforces http(s), a size limit, a timeout, and — on multi-user servers —
refuses addresses in private, loopback and link-local networks (server-side request forgery), re-checking every
redirect.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import os
import re
import socket
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from ..config import get_settings
from . import credentials, mvt, wmts_warp

# GML read by GDAL during an import must not trigger network requests of its own: no XML-schema download, no remote
# xlink resolution (offline use, and no requests the user did not ask for). GDAL reads these from the environment.
os.environ.setdefault("GML_DOWNLOAD_SCHEMA", "NO")
os.environ.setdefault("GML_SKIP_RESOLVE_ELEMS", "ALL")

USER_AGENT = "TerraForge-GIS (+https://github.com/SeanMedeiros/terraforge-gis)"
CAPS_LIMIT = 32 * 1024**2  # bytes, capabilities and JSON documents
TIMEOUT = httpx.Timeout(60.0, connect=15.0)
MAX_REDIRECTS = 5

# Web Mercator (EPSG:3857) — the projection the map canvas displays.
WEBMERC_HALF = 20037508.342789244
GOOGLE_SCALE_Z0 = 559082264.0287178  # scale denominator of zoom 0, 256-px tiles, 0.28 mm pixels (OGC WMTS Annex E)
WEBMERC_IDS = ("3857", "900913", "3785", "102100", "102113")


class OGCError(ValueError):
    """A service could not be used; the message is meant for the user."""


# --- HTTP ------------------------------------------------------------------------------------------------------------

def allow_private_networks() -> bool:
    """Single-user installations (desktop, auth mode "none") may reach local and intranet servers; a multi-user server
    refuses them unless TERRAFORGE_OGC_ALLOW_PRIVATE=1 says the operator wants that."""
    s = get_settings()
    return s.ogc_allow_private if s.ogc_allow_private is not None else s.auth_mode == "none"


def _check_host(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise OGCError("Only http:// and https:// service URLs are supported")
    if not parts.hostname:
        raise OGCError("The URL has no host name")
    if parts.username or parts.password:
        raise OGCError("A user name or password in the URL is not supported: save a credential for the service instead")
    if allow_private_networks():
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise OGCError(f"Cannot resolve {parts.hostname}: {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise OGCError(f"{parts.hostname} resolves to a non-public address ({ip}); this server is configured not to "
                           "contact private networks (TERRAFORGE_OGC_ALLOW_PRIVATE)")


@dataclass
class Response:
    url: str  # final URL after redirects
    status: int
    content_type: str
    content: bytes = b""
    path: Path | None = None  # when streamed to a file


def fetch(url: str, *, params: dict | None = None, method: str = "GET", json_body: Any = None,
          accept: str | None = None, limit: int = CAPS_LIMIT, to_file: Path | None = None) -> Response:
    """One HTTP request with the guards described in the module docstring. Redirects are followed by hand so each hop
    is checked. With `to_file`, the body is streamed there."""
    if params:
        url = with_params(url, params)
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    auth = credentials.current()
    with httpx.Client(timeout=TIMEOUT, follow_redirects=False, headers=headers) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            _check_host(url)
            # The credential goes only to its own origin, re-checked at every redirect hop.
            send_url, extra = url, {}
            if auth is not None and auth.applies_to(url):
                extra = auth.headers()
                if auth.params():
                    send_url = with_params(url, auth.params())
            try:
                req = client.build_request(method, send_url, json=json_body, headers=extra)
                r = client.send(req, stream=True)
            except httpx.HTTPError as exc:
                raise OGCError(f"Cannot reach {urlsplit(url).netloc}: {exc}") from exc
            try:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    if r.status_code in (301, 302, 303):
                        method, json_body = "GET", None
                    continue
                declared = r.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > limit:
                    raise OGCError(f"The response is {int(declared) / 1e6:.1f} MB, above the limit of {limit / 1e6:.0f} MB")
                ctype = r.headers.get("content-type", "")
                if r.status_code >= 400:
                    body = r.read()[:4000]
                    hint = ""
                    if r.status_code in (401, 403):
                        hint = (" — the credential was refused" if auth is not None and auth.applies_to(url) else
                                " — the service requires authentication: add a credential for it")
                    raise OGCError(f"HTTP {r.status_code} from {urlsplit(url).netloc}{hint}: {_error_text(body, ctype)}")
                total = 0
                if to_file is not None:
                    with open(to_file, "wb") as f:
                        for chunk in r.iter_bytes(1 << 20):
                            total += len(chunk)
                            if total > limit:
                                raise OGCError(f"The download exceeds the limit of {limit / 1e6:.0f} MB")
                            f.write(chunk)
                    return Response(url, r.status_code, ctype, path=to_file)
                buf = bytearray()
                for chunk in r.iter_bytes(1 << 20):
                    buf += chunk
                    if len(buf) > limit:
                        raise OGCError(f"The response exceeds the limit of {limit / 1e6:.0f} MB")
                return Response(url, r.status_code, ctype, bytes(buf))
            finally:
                r.close()
    raise OGCError(f"Too many redirects (more than {MAX_REDIRECTS})")


def with_params(url: str, params: dict) -> str:
    """Add query parameters, replacing existing ones case-insensitively (OGC KVP keys are case-insensitive)."""
    parts = urlsplit(url)
    keep = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in {p.lower() for p in params}]
    query = urlencode(keep + [(k, v) for k, v in params.items() if v is not None])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


# Query parameters that carry secrets in common practice: API keys, access tokens and the signatures of pre-signed URLs
# (AWS S3, Google Cloud Storage, Azure SAS). Their values are masked in anything recorded (provenance, saved specs).
SECRET_PARAMS = {"apikey", "api_key", "api-key", "key", "token", "access_token", "auth", "authkey", "sig", "signature",
                 "x-amz-signature", "x-amz-credential", "x-amz-security-token", "x-goog-signature",
                 "x-goog-credential", "googleaccessid", "se", "sp", "sv", "skoid", "sktid", "skt", "ske", "sks", "skv"}
REDACTED = "REDACTED"


def redact_url(url: str) -> str:
    """The URL with secret-bearing query values masked (also the parameter of the active query-key credential)."""
    try:
        u = urlsplit(url)
    except ValueError:
        return url
    if not u.query:
        return url
    auth = credentials.current()
    names = SECRET_PARAMS | ({auth.name.lower()} if auth is not None and auth.name else set())
    pairs = parse_qsl(u.query, keep_blank_values=True)
    if not any(k.lower() in names for k, _ in pairs):
        return url
    q = urlencode([(k, REDACTED if k.lower() in names else v) for k, v in pairs], safe="{}:,/")
    return urlunsplit((u.scheme, u.netloc, u.path, q, u.fragment))


def redact(obj: Any) -> Any:
    """`redact_url` applied to every http(s) string in a JSON-like structure."""
    if isinstance(obj, str):
        return redact_url(obj) if obj.startswith(("http://", "https://")) else obj
    if isinstance(obj, dict):
        return {k: redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    return obj


def strip_ogc_params(url: str) -> str:
    """Base URL of a KVP service: the given URL without SERVICE/REQUEST/VERSION/ACCEPTVERSIONS."""
    parts = urlsplit(url)
    keep = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in ("service", "request", "version", "acceptversions")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(keep), ""))


def _error_text(body: bytes, ctype: str) -> str:
    text = body.decode("utf-8", "replace")
    if "xml" in ctype or text.lstrip().startswith("<"):
        try:
            root = _xml(body)
            msg = exception_message(root)
            if msg:
                return msg
        except OGCError:
            pass
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()[:300] or "(empty body)"


# --- XML helpers -----------------------------------------------------------------------------------------------------

def _xml(data: bytes) -> ET.Element:
    if b"<!ENTITY" in data[:65536] or b"<!entity" in data[:65536]:
        raise OGCError("XML documents with entity declarations are refused")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise OGCError(f"The service did not return valid XML: {exc}") from exc


def _ln(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _child(el: ET.Element | None, *names: str) -> ET.Element | None:
    """First descendant path following local names (namespaces ignored)."""
    for name in names:
        if el is None:
            return None
        el = next((c for c in el if _ln(c.tag) == name), None)
    return el


def _children(el: ET.Element | None, name: str) -> list[ET.Element]:
    return [] if el is None else [c for c in el if _ln(c.tag) == name]


def _text(el: ET.Element | None, *names: str) -> str | None:
    t = _child(el, *names) if names else el
    return t.text.strip() if t is not None and t.text and t.text.strip() else None


def _href(el: ET.Element | None) -> str | None:
    if el is None:
        return None
    for k, v in el.attrib.items():
        if _ln(k) == "href":
            return v
    return None


def exception_message(root: ET.Element) -> str | None:
    if _ln(root.tag) not in ("ExceptionReport", "ServiceExceptionReport"):
        return None
    msgs = []
    for el in root.iter():
        if _ln(el.tag) in ("ExceptionText", "ServiceException") and el.text and el.text.strip():
            code = el.attrib.get("code") or el.attrib.get("exceptionCode")
            msgs.append((f"{code}: " if code else "") + el.text.strip())
        elif _ln(el.tag) == "Exception" and el.attrib.get("exceptionCode") and not any(
                _ln(c.tag) == "ExceptionText" for c in el):
            msgs.append(el.attrib["exceptionCode"])
    return "; ".join(msgs) or "the service returned an exception report"


def _bbox_ok(b: list[float] | None) -> list[float] | None:
    if not b or len(b) != 4 or not all(math.isfinite(v) for v in b):
        return None
    return [float(v) for v in b]


def is_webmercator(crs: str | None) -> bool:
    if not crs:
        return False
    m = re.search(r"(\d+)\s*$", crs.replace("::", ":"))
    return bool(m) and m.group(1) in WEBMERC_IDS and ("EPSG" in crs.upper() or "OSGEO" in crs.upper()
                                                        or "opengis.net/def/crs" in crs)


# --- normalised description ------------------------------------------------------------------------------------------

@dataclass
class Layer:
    """One usable item of a service. `add` describes a map layer the canvas can render (a service spec for the
    frontend); `imports` lists data downloads; `unsupported` says why an item can be neither."""

    id: str
    title: str
    abstract: str | None = None
    bbox_wgs84: list[float] | None = None
    crs: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)
    styles: list[dict] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    add: dict | None = None
    imports: list[dict] = field(default_factory=list)
    unsupported: str | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items()}
        d["extra"] = {k: v for k, v in self.extra.items() if not k.startswith("_")}  # server-side details
        return d


@dataclass
class Service:
    kind: str  # wms | wmts | wfs | ogcapi | stac
    url: str  # base URL to use for further requests
    version: str | None
    title: str | None
    abstract: str | None = None
    provider: str | None = None
    access_constraints: str | None = None
    fees: str | None = None
    layers: list[Layer] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "layers"}
        d["layers"] = [lyr.to_dict() for lyr in self.layers]
        return d


# --- WMS -------------------------------------------------------------------------------------------------------------

def parse_wms(root: ET.Element, url: str) -> Service:
    version = root.attrib.get("version", "1.3.0")
    svc = _child(root, "Service")
    cap = _child(root, "Capability")
    getmap = _child(cap, "Request", "GetMap")
    formats = [f.text.strip() for f in _children(getmap, "Format") if f.text]
    getmap_url = _href(_child(getmap, "DCPType", "HTTP", "Get", "OnlineResource")) or url
    getfi = _child(cap, "Request", "GetFeatureInfo")
    info_formats = [f.text.strip() for f in _children(getfi, "Format") if f.text]
    info_url = (_href(_child(getfi, "DCPType", "HTTP", "Get", "OnlineResource")) or getmap_url) if getfi is not None else None
    s = Service("wms", strip_ogc_params(url), version, _text(svc, "Title"), _text(svc, "Abstract"),
                provider=_text(svc, "ContactInformation", "ContactPersonPrimary", "ContactOrganization"),
                access_constraints=_text(svc, "AccessConstraints"), fees=_text(svc, "Fees"))
    fmt = next((f for f in ("image/png", "image/png8", "image/jpeg") if f in formats), formats[0] if formats else "image/png")
    crs_tag = "CRS" if version.startswith("1.3") else "SRS"

    def walk(layer: ET.Element, inherited_crs: list[str], inherited_bbox: list[float] | None) -> None:
        crs = inherited_crs + [c.text.strip() for c in _children(layer, crs_tag) if c.text]
        if crs_tag == "SRS":  # 1.1.1 allows several codes separated by spaces in one element
            crs = [x for c in crs for x in c.split()]
        bbox = inherited_bbox
        geo = _child(layer, "EX_GeographicBoundingBox")
        if geo is not None:
            try:
                bbox = _bbox_ok([float(_text(geo, k)) for k in ("westBoundLongitude", "southBoundLatitude",
                                                                 "eastBoundLongitude", "northBoundLatitude")])
            except (TypeError, ValueError):
                pass
        ll = _child(layer, "LatLonBoundingBox")
        if ll is not None:
            try:
                bbox = _bbox_ok([float(ll.attrib[k]) for k in ("minx", "miny", "maxx", "maxy")])
            except (KeyError, ValueError):
                pass
        name = _text(layer, "Name")
        if name:
            styles = [{"name": _text(st, "Name"), "title": _text(st, "Title")} for st in _children(layer, "Style")]
            lyr = Layer(name, _text(layer, "Title") or name, _text(layer, "Abstract"), bbox, sorted(set(crs)), formats,
                        styles, [k.text.strip() for k in _children(_child(layer, "KeywordList"), "Keyword") if k.text],
                        extra={"queryable": layer.attrib.get("queryable") == "1"})
            if any(is_webmercator(c) for c in crs):
                lyr.add = {"kind": "wms", "url": getmap_url, "layers": name, "styles": "", "format": fmt,
                           "version": "1.3.0" if version.startswith("1.3") else "1.1.1", "bounds": bbox}
                if info_url and lyr.extra["queryable"]:
                    lyr.add["info"] = {"url": info_url, "formats": info_formats}
            else:
                lyr.unsupported = ("The layer is not offered in Web Mercator (EPSG:3857), the projection of the map "
                                   "canvas; the server would have to reproject it.")
            s.layers.append(lyr)
        for sub in _children(layer, "Layer"):
            walk(sub, crs, bbox)

    for top in _children(cap, "Layer"):
        walk(top, [], None)
    return s


# --- WMS GetFeatureInfo ----------------------------------------------------------------------------------------------

INFO_LIMIT = 4 * 1024**2  # bytes
INFO_TEXT_MAX = 20000  # characters of a plain-text or HTML answer kept
INFO_PREFERENCE = ("application/json", "application/geo+json", "application/geojson", "application/vnd.ogc.gml",
                   "application/vnd.ogc.gml/3.1.1", "application/gml+xml", "text/xml", "application/xml",
                   "application/vnd.esri.wms_featureinfo_xml", "text/plain", "text/html")
INFO_FALLBACK = ("application/json", "text/plain")  # tried in turn when the capabilities list no formats
GML_NS = ("http://www.opengis.net/gml", "http://www.opengis.net/gml/3.2")


def _info_formats(offered: list[str] | None) -> list[str]:
    if not offered:
        return list(INFO_FALLBACK)
    low = {f.lower().split(";")[0].strip(): f for f in offered}
    chosen = [low[p] for p in INFO_PREFERENCE if p in low]
    return chosen[:1] or offered[:1]


def _scalar(v: Any) -> Any:
    return v if v is None or isinstance(v, (str, int, float, bool)) else json.dumps(v, ensure_ascii=False)


def _html_text(text: str) -> str:
    """Plain text of an HTML answer: scripts and styles dropped, tags removed, whitespace collapsed per line. The
    HTML itself is never passed on to the page."""
    from html import unescape
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", text)
    text = re.sub(r"(?i)</t[dh]>", "\t", text)
    text = unescape(re.sub(r"<[^>]+>", " ", text))
    lines = [re.sub(r" *\t[ \t]*", "\t", re.sub(r"[ \r\f\v]+", " ", ln)).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _gml_features(root: ET.Element) -> list[dict]:
    """Features of a GML / MapServer msGMLOutput / Esri FeatureInfoResponse answer: an element (outside the GML
    namespace) with attribute leaf children is a feature; Esri FIELDS elements carry the values as XML attributes."""
    feats: list[dict] = []
    for el in root.iter():
        name = _ln(el.tag)
        if name == "FIELDS" and el.attrib:
            feats.append({"layer": None, "type": None, "properties": {_ln(k): v for k, v in el.attrib.items()}})
            continue
        if el.tag.startswith("{") and el.tag[1:].split("}")[0] in GML_NS:
            continue
        leaves = {_ln(c.tag): (c.text or "").strip() for c in el
                  if len(c) == 0 and _ln(c.tag) != "FIELDS"
                  and not (c.tag.startswith("{") and c.tag[1:].split("}")[0] in GML_NS)}
        if leaves:
            fid = el.attrib.get("fid") or next((v for k, v in el.attrib.items() if _ln(k) == "id"), None)
            feats.append({"layer": None, "type": name, "id": fid, "properties": leaves})
    return feats


def parse_feature_info(content: bytes, ctype: str, fmt: str) -> dict:
    """Normalise a GetFeatureInfo answer: {"features": [{layer, type, id, properties}], "text": str | None}."""
    c = (ctype or fmt).lower()
    head = content.lstrip()[:200]
    if "json" in c or head.startswith(b"{"):
        try:
            doc = json.loads(content.decode("utf-8", "replace"))
        except ValueError as exc:
            raise OGCError(f"The service did not return valid JSON: {exc}") from exc
        feats = doc.get("features") if isinstance(doc, dict) else None
        if feats is None and isinstance(doc, dict) and doc.get("type") == "Feature":
            feats = [doc]
        if feats is None:
            raise OGCError("The JSON answer has no features")
        out = []
        for f in feats:
            fid = f.get("id")
            layer = fid.rsplit(".", 1)[0] if isinstance(fid, str) and "." in fid else None  # GeoServer: <type>.<n>
            props = {k: _scalar(v) for k, v in (f.get("properties") or {}).items()}
            out.append({"layer": layer, "type": None, "id": fid, "properties": props})
        return {"features": out, "text": None}
    if "xml" in c or "gml" in c or head.startswith(b"<?xml") or (head.startswith(b"<") and "html" not in c):
        root = _xml(content)
        msg = exception_message(root)
        if msg:
            raise OGCError(msg)
        return {"features": _gml_features(root), "text": None}
    text = content.decode("utf-8", "replace")
    if "html" in c:
        text = _html_text(text)
    text = text.strip()
    return {"features": [], "text": text[:INFO_TEXT_MAX] + (" …" if len(text) > INFO_TEXT_MAX else "")}


def wms_feature_info(url: str, version: str, layers: str, bbox: list[float], width: int, height: int, i: int, j: int, *,
                     formats: list[str] | None = None, styles: str = "", feature_count: int = 10) -> dict:
    """GetFeatureInfo at pixel (i, j) of a width x height EPSG:3857 map frame ``bbox`` [minx, miny, maxx, maxy]
    (Web Mercator has easting-northing axis order in WMS 1.1.1 and 1.3.0 alike)."""
    v13 = not version.startswith("1.1")
    base = {"SERVICE": "WMS", "VERSION": "1.3.0" if v13 else "1.1.1", "REQUEST": "GetFeatureInfo", "LAYERS": layers,
            "QUERY_LAYERS": layers, "STYLES": styles, ("CRS" if v13 else "SRS"): "EPSG:3857",
            "BBOX": ",".join(repr(float(b)) for b in bbox), "WIDTH": int(width), "HEIGHT": int(height),
            ("I" if v13 else "X"): int(i), ("J" if v13 else "Y"): int(j), "FORMAT": "image/png",
            "FEATURE_COUNT": int(feature_count)}
    last: OGCError | None = None
    for fmt in _info_formats(formats):
        try:
            r = fetch(url, params={**base, "INFO_FORMAT": fmt}, limit=INFO_LIMIT)
            out = parse_feature_info(r.content, r.content_type, fmt)
            return {"format": fmt, "url": r.url, **out}
        except OGCError as exc:
            last = exc
    raise last or OGCError("No feature-info format to try")


# --- WMTS ------------------------------------------------------------------------------------------------------------

def _webmerc_zooms(tms: ET.Element) -> tuple[dict[int, str], int] | None:
    """{zoom: TileMatrix identifier} when the tile matrix set is the standard Web Mercator grid (scale, origin, tile
    size); None otherwise. Returns also the tile size."""
    if not is_webmercator(_text(tms, "SupportedCRS")):
        return None
    zooms: dict[int, str] = {}
    size = None
    for tm in _children(tms, "TileMatrix"):
        try:
            scale = float(_text(tm, "ScaleDenominator"))
            x0, y0 = (float(v) for v in _text(tm, "TopLeftCorner").split())
            width = int(_text(tm, "TileWidth"))
        except (TypeError, ValueError):
            return None
        if size is None:
            size = width
        if width != size or width not in (256, 512):
            return None
        z = math.log2(GOOGLE_SCALE_Z0 * 256 / width / scale)
        # Upper-left corner (-H, +H). Some servers (GeoServer) write it northing first, as (+H, -H), following the
        # axis order they read from the EPSG URN; the two cannot be confused.
        east_first = abs(x0 + WEBMERC_HALF) <= 1.0 and abs(y0 - WEBMERC_HALF) <= 1.0
        north_first = abs(x0 - WEBMERC_HALF) <= 1.0 and abs(y0 + WEBMERC_HALF) <= 1.0
        if abs(z - round(z)) > 1e-3 or not (east_first or north_first):
            return None
        zooms[round(z)] = _text(tm, "Identifier") or ""
    return (zooms, size) if zooms else None


def _zoom_template(zooms: dict[int, str]) -> str | None:
    """Identifier pattern with "{z}" when every identifier is <prefix><zoom>; else None."""
    prefixes = set()
    for z, ident in zooms.items():
        if not ident.endswith(str(z)):
            return None
        prefixes.add(ident[: len(ident) - len(str(z))])
    if len(prefixes) != 1:
        return None
    prefix = prefixes.pop()
    if prefix[-1:].isdigit():  # zero-padded ("L03"): the pattern would break at the next order of magnitude
        return None
    zs = sorted(zooms)
    if zs != list(range(zs[0], zs[-1] + 1)):
        return None
    return prefix + "{z}"


def _wmts_info(lyr_el, ident, style, tset, ztpl, dims, tile_fmt, kvp_info_url) -> dict | None:
    """GetFeatureInfo templates of a WMTS layer, one per info format, with {z} {x} {y} (tile) and {i} {j} (pixel in
    the tile) placeholders: from FeatureInfo ResourceURLs (REST) or the KVP GetFeatureInfo operation + the layer's
    InfoFormat list."""
    values = {"tilematrixset": tset, "style": style or "", "tilematrix": ztpl, "tilerow": "{y}", "tilecol": "{x}",
              "i": "{i}", "j": "{j}", **{(d or "").lower(): v or "" for d, v in dims.items()}}
    templates: dict[str, str] = {}
    for r in _children(lyr_el, "ResourceURL"):
        if r.attrib.get("resourceType", "").lower() != "featureinfo" or not r.attrib.get("template"):
            continue
        t = re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1).lower(), m.group(0)), r.attrib["template"])
        if any(p not in ("x", "y", "z", "i", "j") for p in re.findall(r"\{(\w+)\}", t)):
            continue
        templates[r.attrib.get("format") or "text/plain"] = t
    if not templates and kvp_info_url:
        for f in [x.text.strip() for x in _children(lyr_el, "InfoFormat") if x.text]:
            base = with_params(kvp_info_url, {"SERVICE": "WMTS", "REQUEST": "GetFeatureInfo", "VERSION": "1.0.0",
                                              "LAYER": ident, "STYLE": style or "", "FORMAT": tile_fmt or "image/png",
                                              "TILEMATRIXSET": tset, "INFOFORMAT": f, **{d: v for d, v in dims.items() if v}})
            templates[f] = base + f"&TILEMATRIX={ztpl}&TILEROW={{y}}&TILECOL={{x}}&J={{j}}&I={{i}}"
    return {"kind": "wmts", "templates": templates} if templates else None


def wmts_feature_info(templates: dict[str, str], z: int, x: int, y: int, i: int, j: int) -> dict:
    """WMTS GetFeatureInfo at pixel (i, j) of tile (z, x, y): the preferred format's template filled in and fetched."""
    if not templates:
        raise OGCError("The layer offers no feature-info request")
    fmt = _info_formats(list(templates))[0]
    url = templates[fmt]
    for k, v in {"z": z, "x": x, "y": y, "i": i, "j": j}.items():
        url = url.replace("{" + k + "}", str(int(v)))
    if re.search(r"\{\w+\}", url):
        raise OGCError("The feature-info template has unfilled placeholders")
    r = fetch(url, limit=INFO_LIMIT)
    return {"format": fmt, "url": r.url, **parse_feature_info(r.content, r.content_type, fmt)}


def _wmts_tile_template(lyr_el: ET.Element, ident: str, style: str | None, tset: str, dims: dict, fmt: str | None,
                        kvp_url: str | None, matrix: str, row: str, col: str) -> tuple[str | None, str]:
    """Tile URL of a layer on one tile matrix set, with `matrix`, `row`, `col` standing for TileMatrix, TileRow and
    TileCol — from the RESTful ResourceURL template, else the KVP GetTile address. (None, reason) when impossible."""
    resource = next((r for r in _children(lyr_el, "ResourceURL")
                     if r.attrib.get("resourceType") == "tile" and (fmt is None or r.attrib.get("format") == fmt)), None)
    if resource is not None:
        tpl = resource.attrib["template"]
        missing = [d for d, v in dims.items() if f"{{{d}}}".lower() in tpl.lower() and v is None]
        if missing:
            return None, f"The tile URL needs dimension values without a default: {', '.join(missing)}."
        # Placeholder names are matched case-insensitively (GeoServer writes {style}, the standard {Style}).
        values = {"tilematrixset": tset, "style": style or "", "tilematrix": matrix, "tilerow": row,
                  "tilecol": col, **{(d or "").lower(): v or "" for d, v in dims.items()}}
        tile_url = re.sub(r"\{(\w+)\}", lambda m, v=values: v.get(m.group(1).lower(), m.group(0)), tpl)
        ours = {p.strip("{}") for p in (matrix, row, col)}
        unknown = [p for p in re.findall(r"\{(\w+)\}", tile_url) if p not in ours]
        if unknown:
            return None, f"The tile URL template has placeholders without values: {', '.join(unknown)}."
        return tile_url, ""
    if kvp_url:
        base = with_params(kvp_url, {"SERVICE": "WMTS", "REQUEST": "GetTile", "VERSION": "1.0.0", "LAYER": ident,
                                     "STYLE": style or "", "TILEMATRIXSET": tset, "FORMAT": fmt or "image/png",
                                     **{d: v for d, v in dims.items() if v}})
        return base + f"&TILEMATRIX={matrix}&TILEROW={row}&TILECOL={col}", ""
    return None, "The capabilities give neither a tile URL template nor a KVP GetTile address."


def parse_wmts(root: ET.Element, url: str) -> Service:
    sid = _child(root, "ServiceIdentification")
    s = Service("wmts", strip_ogc_params(url), root.attrib.get("version", "1.0.0"), _text(sid, "Title"),
                _text(sid, "Abstract"), provider=_text(_child(root, "ServiceProvider"), "ProviderName"),
                access_constraints=_text(sid, "AccessConstraints"), fees=_text(sid, "Fees"))
    kvp_url = None
    kvp_info_url = None
    for op in _children(_child(root, "OperationsMetadata"), "Operation"):
        if op.attrib.get("name") in ("GetTile", "GetFeatureInfo"):
            http = _child(op, "DCP", "HTTP")
            for get in (list(http) if http is not None else []):
                if _ln(get.tag) != "Get":
                    continue
                enc = [v.text for v in get.iter() if _ln(v.tag) == "Value" and v.text]
                if not enc or "KVP" in enc:
                    if op.attrib.get("name") == "GetTile":
                        kvp_url = _href(get)
                    else:
                        kvp_info_url = _href(get)
    contents = _child(root, "Contents")
    sets = {_text(t, "Identifier"): t for t in _children(contents, "TileMatrixSet")}
    for lyr_el in _children(contents, "Layer"):
        ident = _text(lyr_el, "Identifier") or ""
        bb = _child(lyr_el, "WGS84BoundingBox")
        bbox = None
        if bb is not None:
            try:
                bbox = _bbox_ok([*map(float, _text(bb, "LowerCorner").split()), *map(float, _text(bb, "UpperCorner").split())])
            except (AttributeError, ValueError):
                pass
        styles = [{"name": _text(st, "Identifier"), "title": _text(st, "Title"), "default": st.attrib.get("isDefault") == "true"}
                  for st in _children(lyr_el, "Style")]
        style = next((st["name"] for st in styles if st["default"]), styles[0]["name"] if styles else "default")
        formats = [f.text.strip() for f in _children(lyr_el, "Format") if f.text]
        links = [_text(link, "TileMatrixSet") for link in _children(lyr_el, "TileMatrixSetLink")]
        dims = {_text(d, "Identifier"): _text(d, "Default") for d in _children(lyr_el, "Dimension")}
        lyr = Layer(ident, _text(lyr_el, "Title") or ident, _text(lyr_el, "Abstract"), bbox,
                    sorted({_text(sets[t], "SupportedCRS") for t in links if t in sets and _text(sets[t], "SupportedCRS")}),
                    formats, styles, extra={"tile_matrix_sets": links, "dimensions": dims})
        reason = "The layer has no tile matrix set."
        fmt = next((f for f in ("image/png", "image/jpeg", "image/png8") if f in formats),
                   next((f for f in formats if f.lower().startswith("image/")),
                        next((f for f in formats if _is_mvt_type(f)), formats[0] if formats else None)))
        vector = _is_mvt_type(fmt)
        link_els = {_text(link, "TileMatrixSet"): link for link in _children(lyr_el, "TileMatrixSetLink")}
        # 1. A Web Mercator grid: MapLibre requests the tiles directly.
        for tset in links:
            grid = _webmerc_zooms(sets[tset]) if tset in sets else None
            if grid is None:
                continue
            zooms, size = grid
            ztpl = _zoom_template(zooms)
            if ztpl is None:
                reason = f"Tile matrix set {tset} uses identifiers that do not follow the zoom levels."
                continue
            tile_url, why = _wmts_tile_template(lyr_el, ident, style, tset, dims, fmt, kvp_url, ztpl, "{y}", "{x}")
            if tile_url is None:
                reason = why
                continue
            lyr.add = {"kind": "mvt" if vector else "xyz", "url": tile_url, "minzoom": min(zooms),
                       "maxzoom": max(zooms), "tileSize": size, "bounds": bbox, "tile_matrix_set": tset}
            if vector:
                lyr.add["vector_layers"] = None  # read from a sample tile when the layer is added
                lyr.add["api"] = "WMTS vector tiles"
            info = None if vector else _wmts_info(lyr_el, ident, style, tset, ztpl, dims, fmt, kvp_info_url)
            if info:
                lyr.add["info"] = info
            break
        # 2. Any other grid (geographic, national projected…): image tiles reprojected to Web Mercator on the server.
        if lyr.add is None and not vector:
            for tset in links:
                if tset not in sets:
                    continue
                try:
                    g = wmts_warp.apply_limits(wmts_warp.parse_grid(sets[tset]), link_els.get(tset))
                except wmts_warp.WarpError as exc:
                    reason = str(exc)
                    continue
                tile_url, why = _wmts_tile_template(lyr_el, ident, style, tset, dims, fmt, kvp_url,
                                                    "{tm}", "{row}", "{col}")
                if tile_url is None:
                    reason = why
                    continue
                lat = (bbox[1] + bbox[3]) / 2 if bbox else 0.0
                zmin, zmax = wmts_warp.zoom_range(g, lat)
                lyr.add = {"kind": "xyz", "url": "/api/ogc/wmts-warp/{z}/{x}/{y}.png?" + urlencode(
                               {"c": s.url, "l": ident, "m": tset}), "minzoom": zmin, "maxzoom": zmax,
                           "tileSize": 256, "bounds": bbox, "tile_matrix_set": tset,
                           "reprojected_from": g.crs_text, "api": f"WMTS, reprojected from {g.crs_text}"}
                lyr.extra["_warp"] = {"template": tile_url, "grid": g.to_dict()}
                if g.warnings:
                    s.warnings += [w for w in g.warnings if w not in s.warnings]
                break
        elif lyr.add is None and vector:
            reason = "Vector tiles are supported on the Web Mercator grid only."
        if lyr.add is None:
            lyr.unsupported = reason
        s.layers.append(lyr)
    return s


# --- WFS -------------------------------------------------------------------------------------------------------------

JSON_FORMATS = ("application/geo+json", "application/json", "json", "geojson", "application/vnd.geo+json")


def parse_wfs(root: ET.Element, url: str) -> Service:
    version = root.attrib.get("version", "2.0.0")
    sid = _child(root, "ServiceIdentification")
    if sid is None:
        sid = _child(root, "Service")
    s = Service("wfs", strip_ogc_params(url), version, _text(sid, "Title"), _text(sid, "Abstract"),
                provider=_text(_child(root, "ServiceProvider"), "ProviderName"),
                access_constraints=_text(sid, "AccessConstraints"), fees=_text(sid, "Fees"))
    getfeature_url = None
    global_formats: list[str] = []
    for op in _children(_child(root, "OperationsMetadata"), "Operation"):
        if op.attrib.get("name") == "GetFeature":
            getfeature_url = _href(_child(op, "DCP", "HTTP", "Get"))
            for p in _children(op, "Parameter"):
                if p.attrib.get("name", "").lower() == "outputformat":
                    global_formats = [v.text.strip() for v in p.iter() if _ln(v.tag) == "Value" and v.text]
    if version.startswith("1.0"):
        gf = _child(root, "Capability", "Request", "GetFeature")
        getfeature_url = _href(_child(gf, "DCPType", "HTTP", "Get")) or getfeature_url
        if getfeature_url is None:
            get = _child(gf, "DCPType", "HTTP", "Get")
            getfeature_url = get.attrib.get("onlineResource") if get is not None else None
        rf = _child(gf, "ResultFormat")
        global_formats = [_ln(f.tag) for f in (list(rf) if rf is not None else [])]
    s.extra["getfeature_url"] = getfeature_url or s.url
    # WFS 2.0 result paging (ISO 19142 §7.7.4.4): STARTINDEX/COUNT are honoured only where the server declares
    # ImplementsResultPaging; CountDefault is the most features it returns for one request.
    paging, count_default = False, None
    om = _child(root, "OperationsMetadata")
    # Service-level constraints, then those of the GetFeature operation (GeoServer puts CountDefault there).
    gf_op = next((op for op in _children(om, "Operation") if op.attrib.get("name") == "GetFeature"), None)
    for c in _children(om, "Constraint") + _children(gf_op, "Constraint"):
        name = c.attrib.get("name", "")
        val = _text(c, "DefaultValue")
        if name == "ImplementsResultPaging":
            paging = (val or "").strip().upper() == "TRUE"
        elif name == "CountDefault" and val and val.strip().isdigit():
            count_default = int(val.strip())
    paging = paging and version.startswith("2.")
    s.extra["paging"], s.extra["count_default"] = paging, count_default
    for ft in _children(_child(root, "FeatureTypeList"), "FeatureType"):
        name = _text(ft, "Name") or ""
        default_crs = _text(ft, "DefaultCRS") or _text(ft, "DefaultSRS") or _text(ft, "SRS")
        other = [o.text.strip() for o in _children(ft, "OtherCRS") + _children(ft, "OtherSRS") if o.text]
        bbox = None
        bb = _child(ft, "WGS84BoundingBox")
        if bb is not None:
            try:
                bbox = _bbox_ok([*map(float, _text(bb, "LowerCorner").split()), *map(float, _text(bb, "UpperCorner").split())])
            except (AttributeError, ValueError):
                pass
        ll = _child(ft, "LatLongBoundingBox")
        if ll is not None:
            try:
                bbox = _bbox_ok([float(ll.attrib[k]) for k in ("minx", "miny", "maxx", "maxy")])
            except (KeyError, ValueError):
                pass
        formats = [f.text.strip() for f in _children(_child(ft, "OutputFormats"), "Format") if f.text] or global_formats
        lyr = Layer(name, _text(ft, "Title") or name, _text(ft, "Abstract"), bbox,
                    [c for c in [default_crs, *other] if c], formats,
                    keywords=[k.text.strip() for k in _children(_child(ft, "Keywords"), "Keyword") if k.text])
        lyr.imports = [{"kind": "wfs", "type_name": name, "crs": default_crs, "format": _wfs_format(formats, version),
                        "paging": paging, "page_size": count_default}]
        s.layers.append(lyr)
    return s


def _wfs_format(formats: list[str], version: str) -> str | None:
    low = {f.lower(): f for f in formats}
    for j in JSON_FORMATS:
        for lf, f in low.items():
            if lf == j or lf.startswith(j + ";"):
                return f
    if version.startswith("2."):
        return next((f for f in formats if "gml" in f.lower() and "3.2" in f), None)
    if version.startswith("1.1"):
        return next((f for f in formats if "gml/3.1.1" in f.lower()), None)
    return None  # server default (GML)


def wfs_getfeature_params(version: str, type_name: str, crs: str | None, fmt: str | None, max_features: int,
                          bbox_wgs84: list[float] | None, start_index: int | None = None) -> dict:
    """GetFeature KVP. A bounding box is given in WGS 84; WFS 1.1/2.0 take it with the EPSG URN, whose axis order is
    latitude, longitude."""
    p: dict[str, Any] = {"SERVICE": "WFS", "REQUEST": "GetFeature", "VERSION": version}
    if version.startswith("2."):
        p["TYPENAMES"] = type_name
        p["COUNT"] = str(max_features)
        if start_index is not None:
            p["STARTINDEX"] = str(start_index)
    else:
        p["TYPENAME"] = type_name
        p["MAXFEATURES"] = str(max_features)
    if crs:
        p["SRSNAME"] = crs
    if fmt:
        p["OUTPUTFORMAT"] = fmt
    if bbox_wgs84:
        w, s_, e, n = bbox_wgs84
        if version.startswith("1.0"):
            p["BBOX"] = f"{w},{s_},{e},{n},EPSG:4326"
        else:
            p["BBOX"] = f"{s_},{w},{n},{e},urn:ogc:def:crs:EPSG::4326"
    return p


# --- OGC API ---------------------------------------------------------------------------------------------------------

REL_ITEMS = "items"
REL_TILESETS_MAP = ("http://www.opengis.net/def/rel/ogc/1.0/tilesets-map", "tilesets-map")
REL_TILESETS_VECTOR = ("http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "tilesets-vector")
REL_MAP = ("http://www.opengis.net/def/rel/ogc/1.0/map", "map")
WEBMERCATOR_QUAD = "WebMercatorQuad"


def _links(doc: dict, rels: tuple[str, ...] | str, base: str, mime: tuple[str, ...] = ()) -> list[dict]:
    rels = (rels,) if isinstance(rels, str) else rels
    out = []
    for link in doc.get("links") or []:
        if link.get("rel") in rels and link.get("href"):
            if mime and link.get("type") and not any(m in link["type"] for m in mime):
                continue
            out.append({**link, "href": urljoin(base, link["href"])})
    return out


def _json(resp: Response) -> Any:
    try:
        return json.loads(resp.content)
    except ValueError as exc:
        raise OGCError(f"The service did not return JSON ({resp.content_type or 'no content type'})") from exc


def get_json(url: str, params: dict | None = None) -> tuple[Any, str]:
    r = fetch(url, params=params, accept="application/json, application/geo+json;q=0.9, */*;q=0.1")
    return _json(r), r.url


def _extent_bbox(coll: dict) -> list[float] | None:
    """First spatial extent of an OGC API / STAC collection, as [w, s, e, n] (a 3-D box has six numbers)."""
    try:
        b = coll["extent"]["spatial"]["bbox"][0]
        return _bbox_ok(list(b) if len(b) == 4 else [b[0], b[1], b[3], b[4]])
    except (KeyError, IndexError, TypeError):
        return None


def parse_ogcapi(landing: dict, url: str) -> Service:
    s = Service("ogcapi", url.split("?")[0].rstrip("/"), None, landing.get("title"), landing.get("description"))
    data = _links(landing, ("data", "http://www.opengis.net/def/rel/ogc/1.0/data"), url)
    coll_url = data[0]["href"] if data else s.url + "/collections"
    doc, coll_final = get_json(coll_url, {"f": "json"} if "f=" not in coll_url else None)
    for c in doc.get("collections", []):
        cid = c.get("id") or ""
        lyr = Layer(cid, c.get("title") or cid, c.get("description"), _extent_bbox(c), c.get("crs") or [],
                    keywords=[k for k in c.get("keywords") or [] if isinstance(k, str)])
        items = _links(c, REL_ITEMS, coll_final, mime=("json",))
        if items or c.get("itemType") == "feature":
            href = items[0]["href"] if items else f"{coll_url.split('?')[0].rstrip('/')}/{cid}/items"
            lyr.imports.append({"kind": "ogcapi-features", "items_url": href})
        tilesets = _links(c, REL_TILESETS_MAP, coll_final)
        maps = _links(c, REL_MAP, coll_final)
        if tilesets:
            lyr.extra["tilesets_url"] = tilesets[0]["href"]
        if maps:
            href = maps[0]["href"].split("?")[0]
            lyr.add = {"kind": "xyz", "url": f"{href}?bbox={{bbox-epsg-3857}}&bbox-crs="
                       "http://www.opengis.net/def/crs/EPSG/0/3857&width=256&height=256&transparent=true&f=png",
                       "bounds": lyr.bbox_wgs84, "api": "OGC API - Maps"}
        vector = _links(c, REL_TILESETS_VECTOR, coll_final, mime=("json",)) or _links(c, REL_TILESETS_VECTOR, coll_final)
        if vector:
            lyr.extra["vector_tilesets_url"] = _json_link(vector)
        if not lyr.add and not lyr.imports and not lyr.extra.get("tilesets_url") and not vector:
            lyr.unsupported = "The collection offers neither features, map tiles, vector tiles nor maps."
        s.layers.append(lyr)
    # Vector tiles of the whole dataset (all collections in one tile), offered by the landing page.
    vector = _links(landing, REL_TILESETS_VECTOR, url)
    if vector:
        lyr = Layer(DATASET_TILES_ID, f"{s.title or 'Dataset'} — vector tiles (all collections)",
                    "Vector tiles holding every collection of the dataset, one source layer per collection.", None)
        lyr.extra["vector_tilesets_url"] = _json_link(vector)
        s.layers.insert(0, lyr)
    return s


DATASET_TILES_ID = "__dataset_vector_tiles"


def _json_link(links: list[dict]) -> str:
    """The JSON representation among alternative links (f=json, type application/json), else the first."""
    for link in links:
        t = (link.get("type") or "").lower()
        if "json" in t or "f=json" in link["href"]:
            return link["href"]
    return next((link["href"] for link in links if "f=html" not in link["href"] and "html" not in (link.get("type") or "")),
                links[0]["href"])


MVT_TYPES = ("application/vnd.mapbox-vector-tile", "application/x-protobuf", "application/vnd.mapbox-vector-tile;")
GEOM_DIMENSION = {0: "point", 1: "line", 2: "polygon"}
GEOM_TYPE_NAMES = {"points": "point", "point": "point", "multipoint": "point", "lines": "line", "linestring": "line",
                   "multilinestring": "line", "curve": "line", "polygons": "polygon", "polygon": "polygon",
                   "multipolygon": "polygon", "surface": "polygon"}


def _is_mvt_type(t: str | None) -> bool:
    return bool(t) and t.lower().startswith(MVT_TYPES)


def _tile_template(href: str) -> str:
    return (href.replace("{tileMatrix}", "{z}").replace("{tileRow}", "{y}").replace("{tileCol}", "{x}")
            .replace("{tileMatrixSetId}", WEBMERCATOR_QUAD))


def _metadata_layers(doc: dict) -> list[dict]:
    """Source layers declared by an OGC API - Tiles tileset (2DTMS tileset metadata `layers`)."""
    out = []
    for lyr in doc.get("layers") or []:
        if not isinstance(lyr, dict) or not lyr.get("id"):
            continue
        geom: list[str] = []
        dim = lyr.get("geometryDimension")
        if isinstance(dim, int) and dim in GEOM_DIMENSION:
            geom = [GEOM_DIMENSION[dim]]
        gt = str(lyr.get("geometryType") or "").lower()
        if gt in GEOM_TYPE_NAMES:
            geom = [GEOM_TYPE_NAMES[gt]]
        props = ((lyr.get("propertiesSchema") or {}).get("properties") or {})
        zmin, zmax = lyr.get("minTileMatrix"), lyr.get("maxTileMatrix")
        out.append({"id": str(lyr["id"]), "title": lyr.get("title"), "geometry": geom, "fields": list(props)[:200],
                    "minzoom": int(zmin) if str(zmin).isdigit() else None,
                    "maxzoom": int(zmax) if str(zmax).isdigit() else None})
    return out


def _zoom_limits(doc: dict) -> tuple[int | None, int | None]:
    zs = [int(x["tileMatrix"]) for x in doc.get("tileMatrixSetLimits") or []
          if isinstance(x, dict) and str(x.get("tileMatrix", "")).isdigit()]
    return (min(zs), max(zs)) if zs else (None, None)


def _lonlat_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    lat = max(-85.0511, min(85.0511, lat))
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return min(n - 1, max(0, x)), min(n - 1, max(0, y))


def discover_mvt_layers(template: str, center: tuple[float, float] | None, minzoom: int, maxzoom: int,
                        tries: int = 4) -> tuple[list[dict], dict]:
    """Source layers of a vector-tile service, read from sample tiles (the tile under `center`, from `minzoom` down,
    until one holds features). Returns the layers and where they were read."""
    lon, lat = center or (0.0, 0.0)
    tried = []
    for z in range(minzoom, min(maxzoom, minzoom + tries - 1) + 1):
        x, y = _lonlat_tile(lon, lat, z)
        url = template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
        tried.append(f"{z}/{x}/{y}")
        try:
            r = fetch(url, accept="application/vnd.mapbox-vector-tile,application/x-protobuf;q=0.9,*/*;q=0.5",
                      limit=8 * 1024**2)
        except OGCError as exc:
            if any(f"HTTP {c}" in str(exc) for c in (204, 404)):
                continue
            raise
        if not r.content:
            continue
        ctype = (r.content_type or "").lower()
        if ctype.startswith(("text/", "application/json", "application/xml")):
            raise OGCError(f"A sample tile came back as {ctype.split(';')[0]}, not a vector tile: "
                           f"{_error_text(r.content[:2000], r.content_type)}")
        try:
            found = mvt.layers(r.content)
        except mvt.MVTError as exc:
            raise OGCError(f"A sample tile is not a valid Mapbox Vector Tile: {exc}") from exc
        if any(lyr["features"] for lyr in found):
            return found, {"tile": f"{z}/{x}/{y}"}
    raise OGCError("No features found in the sample tiles (" + ", ".join(tried) + ") and the service does not list "
                   "its layers, so they cannot be styled. Zoom to the data and try again, or use another tileset.")


def resolve_ogcapi_tiles(tilesets_url: str, data_type: str = "map", center: tuple[float, float] | None = None) -> dict:
    """Tile spec of the WebMercatorQuad tileset of a collection: XYZ map tiles (`data_type` "map"), or vector tiles
    ("vector") with their source layers — from the tileset metadata or, when it lists none, from sample tiles."""
    doc, final = get_json(tilesets_url, None if "f=" in tilesets_url else {"f": "json"})
    want_mvt = data_type == "vector"
    for ts in doc.get("tilesets", []):
        tms = ts.get("tileMatrixSetURI") or ts.get("tileMatrixSetId") or ""
        if not tms.rstrip("/").endswith(WEBMERCATOR_QUAD) or ts.get("dataType", "map") != data_type:
            continue

        def ok(link: dict) -> bool:
            t = link.get("type")
            return _is_mvt_type(t) if (want_mvt and t) else (not t or (want_mvt or "image" in t))
        items = [link for link in _links(ts, "item", final) if ok(link)]
        meta = ts
        if not items or (want_mvt and not ts.get("layers")):
            selfs = _links(ts, ("self", "http://www.opengis.net/def/rel/ogc/1.0/tiling-scheme"), final)
            selfs = [x for x in selfs if "tilematrixsets/" not in x["href"].lower()] or selfs
            if selfs:
                href = selfs[0]["href"]
                meta, tfinal = get_json(href, None if "f=" in href else {"f": "json"})
                items = items or [link for link in _links(meta, "item", tfinal) if ok(link)]
        if not items:
            continue
        url = _tile_template(items[0]["href"])
        if not all(k in url for k in ("{z}", "{x}", "{y}")):
            continue
        if not want_mvt:
            return {"kind": "xyz", "url": url, "api": "OGC API - Tiles", "tile_matrix_set": WEBMERCATOR_QUAD}
        zmin, zmax = _zoom_limits(meta)
        zmin = 0 if zmin is None else zmin
        zmax = 22 if zmax is None else zmax
        layers = _metadata_layers(meta)
        source = "tileset metadata"
        if not layers:
            cp = (meta.get("centerPoint") or {}).get("coordinates")
            c = (float(cp[0]), float(cp[1])) if isinstance(cp, list) and len(cp) >= 2 else center
            layers, where = discover_mvt_layers(url, c, zmin, zmax)
            source = f"sample tile {where['tile']}"
        else:
            missing = [lyr for lyr in layers if not lyr["geometry"]]
            if missing:
                cp = (meta.get("centerPoint") or {}).get("coordinates")
                c = (float(cp[0]), float(cp[1])) if isinstance(cp, list) and len(cp) >= 2 else center
                try:
                    sampled = {lyr["id"]: lyr for lyr in discover_mvt_layers(url, c, zmin, zmax)[0]}
                except OGCError:
                    sampled = {}
                for lyr in missing:
                    lyr["geometry"] = sampled.get(lyr["id"], {}).get("geometry") or ["point", "line", "polygon"]
        return {"kind": "mvt", "url": url, "api": "OGC API - Tiles", "tile_matrix_set": WEBMERCATOR_QUAD,
                "minzoom": zmin, "maxzoom": zmax, "vector_layers": layers, "layers_from": source}
    kind = "vector-tile" if want_mvt else "map"
    raise OGCError(f"The collection has no WebMercatorQuad {kind} tileset with a tile URL template.")


# --- STAC ------------------------------------------------------------------------------------------------------------

RASTER_TYPES = ("image/tiff", "image/geotiff", "application/geotiff")
VECTOR_TYPES = ("application/geo+json", "application/geopackage+sqlite3", "application/x-shapefile", "application/flatgeobuf")


def parse_stac(doc: dict, url: str) -> Service:
    s = Service("stac", url.split("?")[0], doc.get("stac_version"), doc.get("title") or doc.get("id"),
                doc.get("description"))
    s.extra["stac_type"] = doc.get("type")
    search = _links(doc, "search", url)
    s.extra["search_url"] = next((link["href"] for link in search if link.get("method", "GET") == "POST"),
                                 search[0]["href"] if search else None)
    s.extra["search_methods"] = sorted({link.get("method", "GET") for link in search})
    if doc.get("type") == "Feature":
        s.extra["items"] = [stac_item(doc, url)]
        return s
    data = _links(doc, "data", url)
    collections: list[dict] = []
    if doc.get("type") == "Collection":
        collections = [doc]
    elif data:
        cdoc, _ = get_json(data[0]["href"])
        collections = cdoc.get("collections", [])
    else:
        for child in _links(doc, "child", url)[:100]:
            try:
                cdoc, cfinal = get_json(child["href"])
            except OGCError as exc:
                s.warnings.append(f"Child {child['href']}: {exc}")
                continue
            if cdoc.get("type") == "Collection":
                cdoc.setdefault("_self", cfinal)
                collections.append(cdoc)
    for c in collections:
        lyr = Layer(c.get("id") or "", c.get("title") or c.get("id") or "", c.get("description"), _extent_bbox(c),
                    keywords=[k for k in c.get("keywords") or [] if isinstance(k, str)])
        lyr.extra["license"] = c.get("license")
        lyr.extra["temporal"] = (c.get("extent") or {}).get("temporal", {}).get("interval", [[None, None]])[0]
        lyr.extra["self"] = c.get("_self") or next((link["href"] for link in _links(c, "self", url)), None)
        lyr.imports.append({"kind": "stac-search"})
        s.layers.append(lyr)
    if not s.extra["search_url"] and not collections:
        s.warnings.append("This STAC catalog offers no search and no collections.")
    return s


def public_https(href: str, asset: dict | None = None) -> str:
    """HTTPS address of an asset given as s3:// or gs:// (public buckets): an https "alternate" of the asset when the
    catalog lists one, else the bucket's public endpoint."""
    if not href.startswith(("s3://", "gs://")):
        return href
    for alt in ((asset or {}).get("alternate") or {}).values():
        if isinstance(alt, dict) and str(alt.get("href", "")).startswith("https://"):
            return alt["href"]
    bucket, _, key = href[5:].partition("/")
    return f"https://{bucket}.s3.amazonaws.com/{key}" if href.startswith("s3://") else f"https://storage.googleapis.com/{bucket}/{key}"


def stac_item(item: dict, base: str) -> dict:
    self_href = next((link["href"] for link in _links(item, "self", base)), base)
    assets = []
    for key, a in (item.get("assets") or {}).items():
        raw = a.get("href", "")
        href = public_https(raw, a) if raw.startswith(("s3://", "gs://")) else urljoin(self_href, raw)
        t = (a.get("type") or "").lower()
        kind = ("raster" if any(x in t for x in RASTER_TYPES) or (not t and href.lower().endswith((".tif", ".tiff")))
                else "vector" if any(x in t for x in VECTOR_TYPES) or (not t and href.lower().endswith((".geojson", ".gpkg", ".fgb")))
                else None)
        assets.append({"key": key, "href": href, **({"original_href": raw} if href != raw and "://" in raw else {}),
                       "type": a.get("type"), "title": a.get("title"), "roles": a.get("roles") or [],
                       "size": a.get("file:size"), "importable": kind, "cloud_optimized": "cloud-optimized" in t})
    props = item.get("properties") or {}
    return {"id": item.get("id"), "collection": item.get("collection"), "bbox": _bbox_ok((item.get("bbox") or [])[:4]),
            "geometry": item.get("geometry"), "datetime": props.get("datetime") or props.get("start_datetime"),
            "properties": {k: v for k, v in props.items() if isinstance(v, (str, int, float, bool)) or v is None},
            "self": self_href, "assets": assets}


def stac_search(search_url: str | None, catalog_url: str, *, collections: list[str] | None, bbox: list[float] | None,
                datetime_range: str | None, limit: int, method: str = "POST") -> dict:
    """STAC API item search (POST, or GET when the API only offers that). Without a search endpoint, the items of the
    given static collection are read through its item links."""
    limit = max(1, min(int(limit), 500))
    if search_url:
        body: dict[str, Any] = {"limit": limit}
        if collections:
            body["collections"] = collections
        if bbox:
            body["bbox"] = bbox
        if datetime_range:
            body["datetime"] = datetime_range
        if method == "POST":
            r = fetch(search_url, method="POST", json_body=body, accept="application/geo+json, application/json")
        else:
            params = {k: (",".join(map(str, v)) if isinstance(v, list) else str(v)) for k, v in body.items()}
            r = fetch(search_url, params=params, accept="application/geo+json, application/json")
        doc = _json(r)
        feats = doc.get("features", [])
        matched = doc.get("numberMatched") or (doc.get("context") or {}).get("matched")
        # Some APIs send a "next" link even on the last page; the count, when given, decides.
        more = bool(_links(doc, "next", r.url)) and (matched is None or matched > len(feats))
        return {"items": [stac_item(f, r.url) for f in feats[:limit]], "matched": matched, "more": more,
                "request": {"url": search_url, "method": method, "body": body}}
    doc, final = get_json(catalog_url)
    items = []
    for link in _links(doc, "item", final)[:limit]:
        idoc, ifinal = get_json(link["href"])
        if bbox and idoc.get("bbox") and not _intersects(idoc["bbox"][:4], bbox):
            continue
        items.append(stac_item(idoc, ifinal))
    return {"items": items, "matched": None, "more": len(_links(doc, "item", final)) > limit,
            "request": {"url": catalog_url, "method": "GET (static catalog)"}}


def _intersects(a: list[float], b: list[float]) -> bool:
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


# --- detection -------------------------------------------------------------------------------------------------------

def inspect_service(url: str, kind: str = "auto") -> Service:
    """Read a service description and normalise it. `kind`: auto | wms | wmts | wfs | ogcapi | stac."""
    url = url.strip()
    if kind in ("wms", "wmts", "wfs"):
        return _kvp_caps(url, kind)
    if kind in ("ogcapi", "stac"):
        doc, final = get_json(url)
        return parse_stac(doc, final) if kind == "stac" else parse_ogcapi(doc, final)
    q = {k.lower(): v for k, v in parse_qsl(urlsplit(url).query)}
    if q.get("service", "").lower() in ("wms", "wmts", "wfs"):
        return _kvp_caps(url, q["service"].lower())
    r = fetch(url, accept="application/json, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.1")
    body = r.content.lstrip()
    if body[:1] in (b"{", b"["):
        doc = _json(r)
        if isinstance(doc, dict) and (doc.get("stac_version") or doc.get("type") in ("Catalog", "Collection")):
            return parse_stac(doc, r.url)
        if isinstance(doc, dict) and doc.get("links"):
            return parse_ogcapi(doc, r.url)
        raise OGCError("JSON response that is neither an OGC API landing page nor a STAC catalog")
    if body[:1] == b"<":
        root = _xml(body)
        name = _ln(root.tag)
        if name in ("WMS_Capabilities", "WMT_MS_Capabilities"):
            return parse_wms(root, r.url)
        if name == "Capabilities" and "wmts" in root.tag.lower():
            return parse_wmts(root, r.url)
        if name == "WFS_Capabilities":
            return parse_wfs(root, r.url)
    # A bare KVP endpoint (often answering with an exception report when called without parameters): ask for
    # capabilities of each service type in turn.
    errors = []
    for k in ("wms", "wmts", "wfs"):
        try:
            return _kvp_caps(url, k)
        except OGCError as exc:
            errors.append(f"{k.upper()}: {exc}")
    raise OGCError("No WMS, WMTS, WFS, OGC API or STAC service found at this address (" + "; ".join(errors) + ")")


def _kvp_caps(url: str, kind: str) -> Service:
    params = {"SERVICE": kind.upper(), "REQUEST": "GetCapabilities"}
    if kind == "wmts":
        params["VERSION"] = "1.0.0"
    r = fetch(url, params=params, accept="application/xml, text/xml")
    root = _xml(r.content)
    msg = exception_message(root)
    if msg:
        raise OGCError(msg)
    name = _ln(root.tag)
    if kind == "wms" and name in ("WMS_Capabilities", "WMT_MS_Capabilities"):
        return parse_wms(root, url)
    if kind == "wmts" and name == "Capabilities":
        return parse_wmts(root, url)
    if kind == "wfs" and name == "WFS_Capabilities":
        return parse_wfs(root, url)
    raise OGCError(f"The response is not {kind.upper()} capabilities (root element {name})")


# --- downloads for import --------------------------------------------------------------------------------------------

def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


WFS_PAGE_SIZE = 5000  # features per GetFeature request when paging (lowered to the server's CountDefault)
WFS_MAX_PAGES = 2000


def _wfs_check_exception(path: Path) -> None:
    head = path.read_bytes()[:4096].lstrip()
    if head.startswith(b"<"):
        try:
            root = _xml(path.read_bytes()) if path.stat().st_size < CAPS_LIMIT else None
        except OGCError:
            root = None
        msg = exception_message(root) if root is not None else None
        if msg:
            raise OGCError(f"WFS GetFeature failed: {msg}")


def _number_matched(value: Any) -> int | None:
    """numberMatched of a WFS 2.0 response ("unknown" is allowed by the standard)."""
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _gml_page(path: Path) -> tuple[ET.Element, list[ET.Element], int | None, dict[str, str]]:
    """Root, member elements and numberMatched of one GML GetFeature page, with the namespace prefixes it declares
    (so a merged document keeps them)."""
    ns: dict[str, str] = {}
    for _ev, (prefix, uri) in ET.iterparse(path, events=("start-ns",)):
        ns.setdefault(prefix, uri)
    root = _xml(path.read_bytes())
    members: list[ET.Element] = []
    for el in list(root):
        if _ln(el.tag) in ("member", "featureMember"):
            members.append(el)
        elif _ln(el.tag) == "featureMembers":
            members += list(el)
    return root, members, _number_matched(root.attrib.get("numberMatched")), ns


def _gml_id(member: ET.Element) -> str | None:
    feat = next(iter(member), member) if _ln(member.tag) in ("member", "featureMember") else member
    for k, v in feat.attrib.items():
        if _ln(k) in ("id", "fid"):
            return v
    return None


def download_wfs(base_url: str, version: str, type_name: str, crs: str | None, fmt: str | None, max_features: int,
                 bbox_wgs84: list[float] | None, dest_dir: Path, *, paging: bool = False,
                 page_size: int | None = None) -> tuple[Path, dict, list[str]]:
    """GetFeature for one feature type. With `paging` (a WFS 2.0 server that declares ImplementsResultPaging) the
    features are requested page by page with STARTINDEX/COUNT until the server has no more or `max_features` is
    reached, and the pages are merged into one file; otherwise one request up to `max_features`."""
    is_json = bool(fmt) and "json" in fmt.lower()
    safe = re.sub(r"[^\w.-]+", "_", type_name)[:80] or "features"
    path = dest_dir / f"{safe}.{'geojson' if is_json else 'gml'}"
    accept = "application/json" if is_json else "application/gml+xml, text/xml"
    limit = get_settings().max_upload_bytes
    paging = paging and version.startswith("2.")
    if not paging:
        params = wfs_getfeature_params(version, type_name, crs, fmt, max_features, bbox_wgs84)
        r = fetch(base_url, params=params, to_file=path, limit=limit, accept=accept)
        _wfs_check_exception(path)
        warnings = []
        n = _count_features(path, is_json)
        if n is not None and n >= max_features:
            warnings.append(f"The service returned {n} features, the requested maximum: the layer may contain more. "
                            "Raise the limit or restrict the area to get all of them."
                            + ("" if version.startswith("2.") else " (This WFS version has no standard paging.)"))
        if n == 0:
            warnings.append("The service returned no features for this request.")
        request = {"url": with_params(base_url, params), "service": "WFS", "version": version, "type_name": type_name,
                   "srs_name": crs, "output_format": fmt or "(server default)", "max_features": max_features,
                   "bbox_wgs84": bbox_wgs84, "retrieved": now_iso(), "final_url": r.url, "paging": False}
        return path, request, warnings

    size = max(1, min(page_size or WFS_PAGE_SIZE, WFS_PAGE_SIZE))
    pages: list[dict] = []
    json_features: list[dict] = []
    gml_root: ET.Element | None = None
    gml_members: list[ET.Element] = []
    gml_ns: dict[str, str] = {}
    seen: set[str] = set()
    duplicates = 0
    matched: int | None = None
    total_bytes = 0
    start = 0
    exhausted = False
    first_params = None
    head: dict = {}
    while start < max_features and len(pages) < WFS_MAX_PAGES:
        count = min(size, max_features - start)
        params = wfs_getfeature_params(version, type_name, crs, fmt, count, bbox_wgs84, start_index=start)
        first_params = first_params or params
        page_path = dest_dir / f".page-{len(pages):05d}"
        fetch(base_url, params=params, to_file=page_path, limit=limit, accept=accept)
        _wfs_check_exception(page_path)
        data = page_path.read_bytes()
        total_bytes += len(data)
        if total_bytes > limit:
            raise OGCError(f"The paged download exceeds the limit of {limit / 1e6:.0f} MB")
        if is_json:
            try:
                doc = json.loads(data)
            except ValueError as exc:
                raise OGCError(f"Page {len(pages) + 1} is not valid JSON") from exc
            if doc.get("type") != "FeatureCollection":
                raise OGCError("The GetFeature response is not a GeoJSON FeatureCollection")
            feats = doc.get("features") or []
            m = _number_matched(doc.get("numberMatched", doc.get("totalFeatures")))
            for f in feats:
                fid = f.get("id")
                if fid is not None and str(fid) in seen:
                    duplicates += 1
                    continue
                if fid is not None:
                    seen.add(str(fid))
                json_features.append(f)
            returned = len(feats)
            if not pages:
                head = {k: v for k, v in doc.items() if k not in ("features", "numberReturned", "links")}
        else:
            root, members, m, ns = _gml_page(page_path)
            for prefix, uri in ns.items():
                gml_ns.setdefault(prefix, uri)
            if gml_root is None:
                gml_root = root
                for el in list(root):
                    if _ln(el.tag) in ("member", "featureMember", "featureMembers"):
                        root.remove(el)
            for el in members:
                fid = _gml_id(el)
                if fid is not None and fid in seen:
                    duplicates += 1
                    continue
                if fid is not None:
                    seen.add(fid)
                gml_members.append(el)
            returned = len(members)
        matched = m if m is not None else matched
        pages.append({"start_index": start, "count": count, "returned": returned,
                      "sha256": hashlib.sha256(data).hexdigest(), "url": with_params(base_url, params)})
        page_path.unlink()
        start += returned
        if returned == 0:
            exhausted = True
            break
        if matched is not None and start >= matched:
            exhausted = True
            break
        if matched is None and returned < count:
            exhausted = True  # a short page with no numberMatched: the server had no more
            break

    if is_json:
        doc = dict(head)
        doc["type"] = "FeatureCollection"
        doc["features"] = json_features
        doc.pop("numberMatched", None)
        doc.pop("totalFeatures", None)
        path.write_text(json.dumps(doc))
        n = len(json_features)
    else:
        for prefix, uri in gml_ns.items():
            if prefix and not re.match(r"ns\d+$", prefix):
                ET.register_namespace(prefix, uri)
        assert gml_root is not None
        for el in gml_members:
            gml_root.append(el)
        for k in list(gml_root.attrib):
            if _ln(k) in ("numberReturned", "numberMatched", "next", "previous"):
                del gml_root.attrib[k]
        gml_root.set("numberReturned", str(len(gml_members)))
        gml_root.set("numberMatched", str(len(gml_members)))
        ET.ElementTree(gml_root).write(path, encoding="utf-8", xml_declaration=True)
        n = len(gml_members)

    warnings = []
    if duplicates:
        warnings.append(f"{duplicates} features appeared on more than one page and were kept once: the server's order "
                        "changed between requests, so features may also be missing. Compare the count with the "
                        "service or restrict the area to fit one page.")
    if matched is not None and n < min(matched, max_features) and not duplicates:
        warnings.append(f"The service reported {matched} matching features but returned {n}.")
    if not exhausted:
        more = f"of {matched} " if matched is not None else ""
        warnings.append(f"Stopped at {n} features {more}(the requested maximum): the layer has more. Raise the limit "
                        "or restrict the area to get all of them.")
    if n == 0:
        warnings.append("The service returned no features for this request.")
    request = {"url": with_params(base_url, first_params or {}), "service": "WFS", "version": version,
               "type_name": type_name, "srs_name": crs, "output_format": fmt or "(server default)",
               "max_features": max_features, "bbox_wgs84": bbox_wgs84, "retrieved": now_iso(), "paging": True,
               "page_size": size, "number_matched": matched, "features_merged": n, "duplicates_dropped": duplicates,
               "pages": pages,
               "note": "The imported file is the merge of the pages listed (each with the SHA-256 of the response)."}
    return path, request, warnings


def _count_features(path: Path, is_json: bool) -> int | None:
    if is_json:
        try:
            doc = json.loads(path.read_bytes())
            return len(doc.get("features", []))
        except (ValueError, OSError):
            return None
    try:
        n = 0
        for _ev, el in ET.iterparse(path, events=("start",)):
            if _ln(el.tag) in ("member", "featureMember"):
                n += 1
            elif _ln(el.tag) == "featureMembers":
                n += sum(1 for _ in el)
        return n
    except ET.ParseError:
        return None


def download_ogcapi_features(items_url: str, max_features: int, bbox_wgs84: list[float] | None,
                             dest_dir: Path) -> tuple[Path, dict, list[str]]:
    """All pages of an items request (following rel="next") up to `max_features`, written as one GeoJSON file in
    CRS84, the default of OGC API - Features."""
    features: list[dict] = []
    page_size = max(1, min(max_features, 1000))
    params: dict | None = {"limit": str(page_size), "f": "json"}
    if bbox_wgs84:
        params["bbox"] = ",".join(f"{v:.8f}" for v in bbox_wgs84)
    url, pages, more = items_url, 0, False
    first_url = with_params(items_url, params)
    while url and len(features) < max_features:
        r = fetch(url, params=params, accept="application/geo+json, application/json",
                  limit=get_settings().max_upload_bytes)
        doc = _json(r)
        if doc.get("type") != "FeatureCollection":
            raise OGCError("The items response is not a GeoJSON FeatureCollection")
        features += doc.get("features", [])
        pages += 1
        nxt = _links(doc, "next", r.url)
        url, params = (nxt[0]["href"], None) if nxt else (None, None)
        more = bool(nxt)
    truncated = more or len(features) > max_features
    features = features[:max_features]
    path = dest_dir / "features.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    warnings = []
    if truncated:
        warnings.append(f"Stopped at {max_features} features; the collection has more. Raise the limit or restrict the area.")
    if not features:
        warnings.append("The service returned no features for this request.")
    request = {"url": first_url, "service": "OGC API - Features", "pages": pages, "max_features": max_features,
               "bbox_wgs84": bbox_wgs84, "crs": "OGC:CRS84 (default of the API)", "retrieved": now_iso()}
    return path, request, warnings


def download_asset(href: str, dest_dir: Path, size_hint: int | None = None) -> tuple[Path, dict]:
    limit = get_settings().max_upload_bytes
    if size_hint and size_hint > limit:
        raise OGCError(f"The asset is {size_hint / 1e6:.0f} MB, above the import limit of {limit / 1e6:.0f} MB")
    name = re.sub(r"[^\w.-]+", "_", urlsplit(href).path.rsplit("/", 1)[-1])[:120] or f"asset-{uuid.uuid4().hex[:8]}"
    path = dest_dir / name
    r = fetch(href, to_file=path, limit=limit, accept="*/*")
    if path.read_bytes()[:512].lstrip().lower().startswith((b"<!doctype", b"<html")):
        raise OGCError("The asset URL returned an HTML page (a sign-in or error page?), not data. Assets that need a "
                       "signed URL or a token are not supported.")
    return path, {"url": href, "final_url": r.url, "content_type": r.content_type, "retrieved": now_iso()}
