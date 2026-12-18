"""OGC services and STAC client.

All service documents below are SYNTHETIC, written for these tests in the shape real servers produce (GeoServer-like
WMS/WFS, a WMTS with a GoogleMapsCompatible grid, pygeoapi-like OGC API, a STAC API). They are served by a local HTTP
server, so the tests run offline.
"""

from __future__ import annotations

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from terraforge.services import ogc

# --- synthetic documents ---------------------------------------------------------------------------------------------

WMS_130 = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms" xmlns:xlink="http://www.w3.org/1999/xlink">
 <Service><Name>WMS</Name><Title>Synthetic geology WMS</Title><Abstract>Test only</Abstract>
  <AccessConstraints>none</AccessConstraints><Fees>none</Fees></Service>
 <Capability>
  <Request><GetMap><Format>image/jpeg</Format><Format>image/png</Format>
   <DCPType><HTTP><Get><OnlineResource xlink:href="{base}/wms-getmap?map=geo"/></Get></HTTP></DCPType></GetMap></Request>
  <Layer><Title>Root</Title><CRS>EPSG:4326</CRS><CRS>EPSG:3857</CRS>
   <EX_GeographicBoundingBox><westBoundLongitude>-50</westBoundLongitude><eastBoundLongitude>-40</eastBoundLongitude>
    <southBoundLatitude>-25</southBoundLatitude><northBoundLatitude>-15</northBoundLatitude></EX_GeographicBoundingBox>
   <Layer queryable="1"><Name>geo:units</Name><Title>Geological units</Title>
    <KeywordList><Keyword>geology</Keyword></KeywordList><Style><Name>default</Name><Title>Default</Title></Style></Layer>
   <Layer><Title>Group</Title>
    <Layer><Name>geo:utm_only</Name><Title>UTM only</Title></Layer></Layer>
  </Layer>
  <Layer><Title>Second root</Title><CRS>EPSG:31983</CRS><Layer><Name>geo:local</Name><Title>Local grid</Title></Layer></Layer>
 </Capability>
</WMS_Capabilities>"""


def _wmts(base: str) -> str:
    def matrices(prefix: str, zs: range) -> str:
        out = []
        for z in zs:
            scale = ogc.GOOGLE_SCALE_Z0 / 2**z
            out.append(f"<TileMatrix><ows:Identifier>{prefix}{z}</ows:Identifier><ScaleDenominator>{scale!r}</ScaleDenominator>"
                       f"<TopLeftCorner>-20037508.3427892 20037508.3427892</TopLeftCorner><TileWidth>256</TileWidth>"
                       f"<TileHeight>256</TileHeight><MatrixWidth>{2**z}</MatrixWidth><MatrixHeight>{2**z}</MatrixHeight></TileMatrix>")
        return "".join(out)

    return f"""<?xml version="1.0"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1"
 xmlns:xlink="http://www.w3.org/1999/xlink" version="1.0.0">
 <ows:ServiceIdentification><ows:Title>Synthetic WMTS</ows:Title></ows:ServiceIdentification>
 <ows:OperationsMetadata><ows:Operation name="GetTile"><ows:DCP><ows:HTTP>
  <ows:Get xlink:href="{base}/wmts-kvp?"><ows:Constraint name="GetEncoding"><ows:AllowedValues><ows:Value>KVP</ows:Value>
  </ows:AllowedValues></ows:Constraint></ows:Get></ows:HTTP></ows:DCP></ows:Operation></ows:OperationsMetadata>
 <Contents>
  <Layer><ows:Title>Hillshade</ows:Title><ows:Identifier>hillshade</ows:Identifier>
   <ows:WGS84BoundingBox><ows:LowerCorner>-50 -25</ows:LowerCorner><ows:UpperCorner>-40 -15</ows:UpperCorner></ows:WGS84BoundingBox>
   <Style isDefault="true"><ows:Identifier>grey</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>WorldCRS84Quad</TileMatrixSet></TileMatrixSetLink>
   <TileMatrixSetLink><TileMatrixSet>GoogleMapsCompatible</TileMatrixSet></TileMatrixSetLink>
   <ResourceURL format="image/png" resourceType="tile"
    template="{base}/tiles/hillshade/{{Style}}/{{TileMatrixSet}}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png"/>
  </Layer>
  <Layer><ows:Title>Magnetics</ows:Title><ows:Identifier>tmi</ows:Identifier>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/jpeg</Format>
   <TileMatrixSetLink><TileMatrixSet>EPSG3857Prefixed</TileMatrixSet></TileMatrixSetLink></Layer>
  <Layer><ows:Title>Only geographic</ows:Title><ows:Identifier>geo</ows:Identifier><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>WorldCRS84Quad</TileMatrixSet></TileMatrixSetLink></Layer>
  <TileMatrixSet><ows:Identifier>GoogleMapsCompatible</ows:Identifier>
   <ows:SupportedCRS>urn:ogc:def:crs:EPSG::3857</ows:SupportedCRS>{matrices("", range(15))}</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>EPSG3857Prefixed</ows:Identifier>
   <ows:SupportedCRS>EPSG:3857</ows:SupportedCRS>{matrices("EPSG:3857:", range(2, 10))}</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>WorldCRS84Quad</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:OGC:1.3:CRS84</ows:SupportedCRS>
   <TileMatrix><ows:Identifier>0</ows:Identifier><ScaleDenominator>279541132.0143589</ScaleDenominator>
   <TopLeftCorner>-180 90</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
   <MatrixWidth>2</MatrixWidth><MatrixHeight>1</MatrixHeight></TileMatrix></TileMatrixSet>
 </Contents>
</Capabilities>"""


WFS_200 = """<?xml version="1.0"?>
<wfs:WFS_Capabilities version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:ows="http://www.opengis.net/ows/1.1"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <ows:ServiceIdentification><ows:Title>Synthetic WFS</ows:Title><ows:Fees>NONE</ows:Fees></ows:ServiceIdentification>
 <ows:OperationsMetadata><ows:Operation name="GetFeature"><ows:DCP><ows:HTTP><ows:Get xlink:href="{base}/wfs?"/></ows:HTTP></ows:DCP>
  <ows:Parameter name="outputFormat"><ows:AllowedValues><ows:Value>application/gml+xml; version=3.2</ows:Value>
   <ows:Value>application/json</ows:Value></ows:AllowedValues></ows:Parameter>
   <ows:Constraint name="CountDefault"><ows:NoValues/><ows:DefaultValue>10</ows:DefaultValue></ows:Constraint></ows:Operation>
  <ows:Constraint name="ImplementsResultPaging"><ows:NoValues/><ows:DefaultValue>TRUE</ows:DefaultValue></ows:Constraint>
 </ows:OperationsMetadata>
 <wfs:FeatureTypeList>
  <wfs:FeatureType><wfs:Name>geo:outcrops</wfs:Name><wfs:Title>Outcrops</wfs:Title>
   <wfs:DefaultCRS>urn:ogc:def:crs:EPSG::4326</wfs:DefaultCRS><wfs:OtherCRS>urn:ogc:def:crs:EPSG::31983</wfs:OtherCRS>
   <ows:WGS84BoundingBox><ows:LowerCorner>-46 -24</ows:LowerCorner><ows:UpperCorner>-44 -22</ows:UpperCorner></ows:WGS84BoundingBox>
  </wfs:FeatureType>
  <wfs:FeatureType><wfs:Name>geo:gmlonly</wfs:Name><wfs:Title>GML only</wfs:Title>
   <wfs:DefaultCRS>urn:ogc:def:crs:EPSG::4326</wfs:DefaultCRS>
   <wfs:OutputFormats><wfs:Format>application/gml+xml; version=3.2</wfs:Format></wfs:OutputFormats></wfs:FeatureType>
 </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>"""

# Two outcrops; GML in urn:ogc:def:crs:EPSG::4326 lists latitude first.
OUTCROPS = [(-45.25, -23.5, "granite"), (-44.75, -22.5, "gneiss")]
GML_32 = """<?xml version="1.0"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2"
 xmlns:geo="http://example.org/geo" numberMatched="2" numberReturned="2">
""" + "".join(f"""<wfs:member><geo:gmlonly gml:id="o.{i}"><geo:lith>{lith}</geo:lith><geo:geom>
 <gml:Point srsName="urn:ogc:def:crs:EPSG::4326" gml:id="p.{i}"><gml:pos>{lat} {lon}</gml:pos></gml:Point></geo:geom>
 </geo:gmlonly></wfs:member>""" for i, (lon, lat, lith) in enumerate(OUTCROPS)) + "</wfs:FeatureCollection>"

EXCEPTION = """<?xml version="1.0"?><ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1" version="2.0.0">
<ows:Exception exceptionCode="InvalidParameterValue"><ows:ExceptionText>Unknown type geo:nope</ows:ExceptionText>
</ows:Exception></ows:ExceptionReport>"""


def _feature(i: int) -> dict:
    return {"type": "Feature", "id": i, "geometry": {"type": "Point", "coordinates": [-45 + i * 0.01, -23]},
            "properties": {"n": i, "lith": "basalt"}}


class Handler(BaseHTTPRequestHandler):
    base = ""
    log: ClassVar[list[str]] = []

    def log_message(self, *a):  # keep test output quiet
        pass

    def _send(self, body: bytes | str, ctype: str = "application/json", status: int = 200, headers: dict | None = None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _paged(self, q: dict):
        """23 features served with STARTINDEX/COUNT, capped at CountDefault (10). 'geo:unstable' shifts its order by
        one after the first page, as a server without a stable sort can."""
        total, start = 23, int(q.get("startindex", 0))
        count = min(int(q.get("count", 10)), 10)
        order = list(range(total))
        if q["typenames"] == "geo:unstable" and start > 0:
            order = order[1:] + order[:1]
        ids = order[start:start + count]
        if "gml" in q.get("outputformat", "").lower():
            members = "".join(f"""<wfs:member><geo:many gml:id="many.{i}"><geo:n>{i}</geo:n><geo:geom>
 <gml:Point srsName="urn:ogc:def:crs:EPSG::4326" gml:id="pt.{i}"><gml:pos>-23 {-45 + i * 0.01:.2f}</gml:pos></gml:Point>
 </geo:geom></geo:many></wfs:member>""" for i in ids)
            return self._send(f"""<?xml version="1.0"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"
 xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:geo="http://example.org/geo" numberMatched="{total}"
 numberReturned="{len(ids)}">{members}</wfs:FeatureCollection>""", "application/gml+xml; version=3.2")
        feats = [{"type": "Feature", "id": f"many.{i}", "geometry": {"type": "Point", "coordinates": [-45 + i * 0.01, -23]},
                  "properties": {"n": i}} for i in ids]
        return self._send(json.dumps({"type": "FeatureCollection", "features": feats, "numberMatched": total,
                                      "numberReturned": len(ids)}), "application/json")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        Handler.log.append("POST " + self.path + " " + json.dumps(body, sort_keys=True))
        if self.path == "/stac/search":
            return self._send(json.dumps(_stac_items(self.base, body)), "application/geo+json")
        self._send("{}", status=404)

    def do_GET(self):
        u = urlsplit(self.path)
        q = {k.lower(): v[0] for k, v in parse_qs(u.query).items()}
        Handler.log.append("GET " + self.path)
        b = self.base
        if u.path == "/wms":
            return self._send(WMS_130.replace("{base}", b), "text/xml")
        if u.path == "/wmts":
            return self._send(_wmts(b), "application/xml")
        if u.path == "/wfs":
            if q.get("request") == "GetCapabilities":
                return self._send(WFS_200.replace("{base}", b), "text/xml")
            if q.get("typenames") == "geo:nope":
                return self._send(EXCEPTION, "text/xml", 400)
            if q.get("typenames") == "geo:gmlonly":
                return self._send(GML_32, "application/gml+xml; version=3.2")
            if q.get("typenames") in ("geo:many", "geo:unstable"):
                return self._paged(q)
            count = int(q.get("count", 100))
            feats = [{"type": "Feature", "id": f"outcrops.{i}", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                      "properties": {"lith": lith}} for i, (lon, lat, lith) in enumerate(OUTCROPS)][:count]
            return self._send(json.dumps({"type": "FeatureCollection", "features": feats}), "application/json")
        if u.path == "/redirect-to-wms":
            return self._send(b"", "text/plain", 302, {"Location": f"{b}/wms?service=WMS&request=GetCapabilities"})
        if u.path in ("/api", "/api/"):
            return self._send(json.dumps({"title": "Synthetic OGC API", "links": [
                {"rel": "data", "href": f"{b}/api/collections", "type": "application/json"},
                {"rel": "conformance", "href": f"{b}/api/conformance"}]}))
        if u.path == "/api/collections":
            return self._send(json.dumps({"collections": [
                {"id": "samples", "title": "Rock samples", "itemType": "feature",
                 "extent": {"spatial": {"bbox": [[-46, -24, 0, -44, -22, 100]]}},
                 "links": [{"rel": "items", "href": f"{b}/api/collections/samples/items", "type": "application/geo+json"},
                           {"rel": "http://www.opengis.net/def/rel/ogc/1.0/map", "href": f"{b}/api/collections/samples/map"},
                           {"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-map", "href": f"{b}/api/collections/samples/map/tiles"}]},
                {"id": "mvt", "title": "Vector tiles only", "links": [
                    {"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/collections/mvt/tiles"}]},
            ]}))
        if u.path == "/api/collections/samples/items":
            start, limit = int(q.get("offset", 0)), int(q.get("limit", 10))
            total = 25
            feats = [_feature(i) for i in range(start, min(start + limit, total))]
            links = [{"rel": "next", "href": f"/api/collections/samples/items?offset={start + limit}&limit={limit}&f=json",
                      "type": "application/geo+json"}] if start + limit < total else []
            if q.get("bbox"):
                Handler.log.append("BBOX " + q["bbox"])
            return self._send(json.dumps({"type": "FeatureCollection", "features": feats, "links": links,
                                          "numberMatched": total}), "application/geo+json")
        if u.path == "/api/collections/samples/map/tiles":
            return self._send(json.dumps({"tilesets": [
                {"tileMatrixSetURI": "http://www.opengis.net/def/tilematrixset/OGC/1.0/WorldCRS84Quad", "dataType": "map",
                 "links": [{"rel": "item", "href": f"{b}/x/{{tileMatrix}}/{{tileRow}}/{{tileCol}}.png"}]},
                {"tileMatrixSetURI": "http://www.opengis.net/def/tilematrixset/OGC/1.0/WebMercatorQuad", "dataType": "map",
                 "links": [{"rel": "self", "href": f"{b}/api/collections/samples/map/tiles/WebMercatorQuad"}]}]}))
        if u.path == "/api/collections/samples/map/tiles/WebMercatorQuad":
            return self._send(json.dumps({"links": [
                {"rel": "item", "type": "image/png",
                 "href": f"{b}/api/collections/samples/map/tiles/WebMercatorQuad/{{tileMatrix}}/{{tileRow}}/{{tileCol}}?f=png"}]}))
        if u.path == "/stac":
            return self._send(json.dumps({"type": "Catalog", "id": "synthetic", "title": "Synthetic STAC API",
                                          "stac_version": "1.0.0", "links": [
                {"rel": "data", "href": f"{b}/stac/collections"},
                {"rel": "search", "href": f"{b}/stac/search", "method": "GET"},
                {"rel": "search", "href": f"{b}/stac/search", "method": "POST"}]}))
        if u.path == "/stac/collections":
            return self._send(json.dumps({"collections": [{"type": "Collection", "id": "dem", "title": "Synthetic DEM",
                                                           "license": "CC-BY-4.0", "extent": {
                "spatial": {"bbox": [[-45.01, -23.01, -44.99, -22.99]]},
                "temporal": {"interval": [["2024-01-01T00:00:00Z", None]]}}, "links": []}]}))
        if u.path == "/stac/assets/dem.tif":
            return self._send(Path(Handler.dem_path).read_bytes(), "image/tiff; application=geotiff")
        if u.path == "/stac/assets/login":
            return self._send("<!DOCTYPE html><html><body>Sign in</body></html>", "text/html")
        self._send("{}", status=404)


def _stac_items(base: str, body: dict) -> dict:
    item = {"type": "Feature", "stac_version": "1.0.0", "id": "dem-2024", "collection": "dem",
            "bbox": [-45.01, -23.01, -44.99, -22.99], "geometry": None,
            "properties": {"datetime": "2024-06-01T00:00:00Z", "gsd": 30, "nested": {"x": 1}},
            "links": [{"rel": "self", "href": f"{base}/stac/collections/dem/items/dem-2024"}],
            "assets": {"elevation": {"href": "../../../assets/dem.tif", "type": "image/tiff; application=geotiff; profile=cloud-optimized",
                                     "roles": ["data"], "file:size": 2000},
                       "thumbnail": {"href": f"{base}/thumb.png", "type": "image/png", "roles": ["thumbnail"]},
                       "private": {"href": f"{base}/stac/assets/login", "type": "image/tiff"}}}
    return {"type": "FeatureCollection", "features": [item], "numberMatched": 1, "links": []}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    dem = tmp_path_factory.mktemp("stac") / "dem.tif"
    with rasterio.open(dem, "w", driver="GTiff", width=20, height=20, count=1, dtype="float32", crs="EPSG:4326",
                       transform=from_origin(-45.01, -22.99, 0.001, 0.001)) as dst:
        dst.write(np.arange(400, dtype="float32").reshape(1, 20, 20))
    Handler.dem_path = str(dem)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.base = f"http://127.0.0.1:{srv.server_port}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield Handler.base
    srv.shutdown()


# --- parsing ---------------------------------------------------------------------------------------------------------

def test_wms_capabilities(server):
    s = ogc.inspect_service(f"{server}/wms")  # bare endpoint: capabilities requested with KVP
    assert (s.kind, s.version, s.title, s.fees) == ("wms", "1.3.0", "Synthetic geology WMS", "none")
    layers = {lyr.id: lyr for lyr in s.layers}
    assert set(layers) == {"geo:units", "geo:utm_only", "geo:local"}
    u = layers["geo:units"]
    assert u.bbox_wgs84 == [-50, -25, -40, -15] and u.extra["queryable"] and u.keywords == ["geology"]
    assert u.add == {"kind": "wms", "url": f"{server}/wms-getmap?map=geo", "layers": "geo:units", "styles": "",
                     "format": "image/png", "version": "1.3.0", "bounds": [-50, -25, -40, -15]}
    assert layers["geo:utm_only"].add is not None  # CRS and bbox inherited from the parent layer
    assert layers["geo:local"].add is None and "Web Mercator" in layers["geo:local"].unsupported


def test_wmts_web_mercator_grid_detection(server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    layers = {lyr.id: lyr for lyr in s.layers}
    hs = layers["hillshade"].add
    assert hs["url"] == f"{server}/tiles/hillshade/grey/GoogleMapsCompatible/{{z}}/{{y}}/{{x}}.png"
    assert (hs["minzoom"], hs["maxzoom"], hs["tileSize"], hs["tile_matrix_set"]) == (0, 14, 256, "GoogleMapsCompatible")
    tmi = layers["tmi"].add  # KVP, identifiers "EPSG:3857:<z>"
    assert tmi["url"].startswith(f"{server}/wmts-kvp?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=tmi")
    assert tmi["url"].endswith("&TILEMATRIX=EPSG:3857:{z}&TILEROW={y}&TILECOL={x}") and "FORMAT=image%2Fjpeg" in tmi["url"]
    assert (tmi["minzoom"], tmi["maxzoom"]) == (2, 9)
    # A geographic-only grid is reprojected to Web Mercator on the server (tests/test_wmts_warp.py).
    geo = layers["geo"].add
    assert geo["url"].startswith("/api/ogc/wmts-warp/{z}/{x}/{y}.png?") and "m=WorldCRS84Quad" in geo["url"]
    assert geo["reprojected_from"] == "urn:ogc:def:crs:OGC:1.3:CRS84" and layers["geo"].unsupported is None


def test_wmts_grid_rejects_wrong_scales():
    import xml.etree.ElementTree as ET

    def tms(scale_factor: float, origin: str = "-20037508.3427892 20037508.3427892") -> ET.Element:
        return ET.fromstring(
            '<TileMatrixSet xmlns:ows="http://www.opengis.net/ows/1.1"><ows:SupportedCRS>EPSG:3857</ows:SupportedCRS>'
            f'<TileMatrix><ows:Identifier>0</ows:Identifier><ScaleDenominator>{ogc.GOOGLE_SCALE_Z0 * scale_factor}'
            f'</ScaleDenominator><TopLeftCorner>{origin}</TopLeftCorner><TileWidth>256</TileWidth></TileMatrix></TileMatrixSet>')

    assert ogc._webmerc_zooms(tms(1.0)) == ({0: "0"}, 256)
    assert ogc._webmerc_zooms(tms(1.01)) is None  # not a power-of-two level of the standard grid
    assert ogc._webmerc_zooms(tms(1.0, "0 0")) is None  # wrong origin
    assert ogc._webmerc_zooms(tms(1.0, "2.003750834E7 -2.003750834E7")) == ({0: "0"}, 256)  # GeoServer: northing first
    assert ogc._zoom_template({3: "L03", 4: "L04"}) is None  # zero-padded identifiers cannot be templated
    assert ogc._zoom_template({3: "3", 5: "5"}) is None  # gap


def test_wfs_capabilities_and_formats(server):
    s = ogc.inspect_service(f"{server}/wfs?service=WFS&request=GetCapabilities")
    assert (s.kind, s.version, s.extra["getfeature_url"]) == ("wfs", "2.0.0", f"{server}/wfs?")
    layers = {lyr.id: lyr for lyr in s.layers}
    assert layers["geo:outcrops"].imports == [{"kind": "wfs", "type_name": "geo:outcrops",
                                               "crs": "urn:ogc:def:crs:EPSG::4326", "format": "application/json",
                                              "paging": True, "page_size": 10}]
    assert layers["geo:outcrops"].bbox_wgs84 == [-46, -24, -44, -22]
    assert layers["geo:gmlonly"].imports[0]["format"] == "application/gml+xml; version=3.2"


def test_wfs_bbox_axis_order():
    p = ogc.wfs_getfeature_params("2.0.0", "t", None, None, 10, [-46, -24, -44, -22])
    assert p["BBOX"] == "-24,-46,-22,-44,urn:ogc:def:crs:EPSG::4326" and p["COUNT"] == "10"
    p = ogc.wfs_getfeature_params("1.0.0", "t", "EPSG:4326", None, 5, [-46, -24, -44, -22])
    assert p["BBOX"] == "-46,-24,-44,-22,EPSG:4326" and p["MAXFEATURES"] == "5" and p["TYPENAME"] == "t"


def test_ogcapi_landing(server):
    s = ogc.inspect_service(f"{server}/api")
    layers = {lyr.id: lyr for lyr in s.layers}
    smp = layers["samples"]
    assert smp.bbox_wgs84 == [-46, -24, -44, -22]  # 3-D extent reduced to 2-D
    assert smp.imports == [{"kind": "ogcapi-features", "items_url": f"{server}/api/collections/samples/items"}]
    assert smp.add["url"].startswith(f"{server}/api/collections/samples/map?bbox={{bbox-epsg-3857}}")
    assert smp.extra["tilesets_url"] == f"{server}/api/collections/samples/map/tiles"
    assert layers["mvt"].unsupported is None and layers["mvt"].extra["vector_tilesets_url"].endswith("/api/collections/mvt/tiles")
    t = ogc.resolve_ogcapi_tiles(smp.extra["tilesets_url"])
    assert t["url"] == f"{server}/api/collections/samples/map/tiles/WebMercatorQuad/{{z}}/{{y}}/{{x}}?f=png"


def test_stac_landing_and_search(server):
    s = ogc.inspect_service(f"{server}/stac")
    assert s.kind == "stac" and s.extra["search_url"] == f"{server}/stac/search"  # the POST variant is preferred
    assert [lyr.id for lyr in s.layers] == ["dem"] and s.layers[0].extra["license"] == "CC-BY-4.0"
    r = ogc.stac_search(s.extra["search_url"], s.url, collections=["dem"], bbox=[-46, -24, -44, -22],
                        datetime_range="2024-01-01/2024-12-31", limit=10)
    assert Handler.log[-1].startswith("POST /stac/search") and '"collections": ["dem"]' in Handler.log[-1]
    item = r["items"][0]
    assert item["id"] == "dem-2024" and r["matched"] == 1 and "nested" not in item["properties"]
    assets = {a["key"]: a for a in item["assets"]}
    assert assets["elevation"]["href"] == f"{server}/stac/assets/dem.tif"  # relative href resolved against the item
    assert assets["elevation"]["importable"] == "raster" and assets["elevation"]["cloud_optimized"]
    assert assets["thumbnail"]["importable"] is None


def test_redirect_and_exception(server):
    assert ogc.inspect_service(f"{server}/redirect-to-wms").kind == "wms"
    with pytest.raises(ogc.OGCError, match="Unknown type geo:nope"):
        ogc.fetch(f"{server}/wfs", params={"REQUEST": "GetFeature", "TYPENAMES": "geo:nope"})


def test_entity_declarations_refused():
    with pytest.raises(ogc.OGCError, match="entity"):
        ogc._xml(b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a>&x;</a>')


def test_with_params_replaces_case_insensitively():
    assert ogc.with_params("http://h/wms?map=a&request=x", {"REQUEST": "GetMap"}) == "http://h/wms?map=a&REQUEST=GetMap"
    assert ogc.strip_ogc_params("http://h/wms?SERVICE=WMS&map=a&Request=GetCapabilities") == "http://h/wms?map=a"


def test_private_addresses_refused_on_multi_user_servers(monkeypatch):
    from terraforge.config import Settings

    monkeypatch.setattr(ogc, "get_settings", lambda: Settings(auth_mode="local", ogc_allow_private=None))
    for url in ("http://127.0.0.1:8000/wms", "http://169.254.169.254/latest/meta-data", "http://10.1.2.3/x", "http://[::1]/x"):
        with pytest.raises(ogc.OGCError, match="non-public address"):
            ogc._check_host(url)
    with pytest.raises(ogc.OGCError, match="http"):
        ogc._check_host("file:///etc/passwd")
    with pytest.raises(ogc.OGCError, match="save a credential"):
        ogc._check_host("http://user:pw@example.org/")
    monkeypatch.setattr(ogc, "get_settings", lambda: Settings(auth_mode="local", ogc_allow_private=True))
    ogc._check_host("http://127.0.0.1:8000/wms")  # explicitly allowed by the operator
    monkeypatch.setattr(ogc, "get_settings", lambda: Settings(auth_mode="none", ogc_allow_private=None))
    ogc._check_host("http://127.0.0.1:8000/wms")  # desktop / single user


def test_response_size_limit(server):
    with pytest.raises(ogc.OGCError, match="limit"):
        ogc.fetch(f"{server}/wmts", limit=1000)


# --- imports through the API -----------------------------------------------------------------------------------------

def _lineage_params(client, ds_id: str) -> dict:
    r = client.get(f"/api/datasets/{ds_id}/provenance.json")
    assert r.status_code == 200, r.text
    text = json.dumps(r.json())
    assert '"service"' in text
    return r.json()


def test_import_wfs_geojson(client, project, server):
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "wfs", "service_url": f"{server}/wfs?", "version": "2.0.0", "type_name": "geo:outcrops",
        "crs": "urn:ogc:def:crs:EPSG::4326", "format": "application/json", "max_features": 2})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["feature_count"] == 2 and ds["name"] == "geo:outcrops"
    assert any("may contain more" in w for w in ds["import_warnings"])  # returned == maximum
    prov = json.dumps(_lineage_params(client, ds["id"]))
    assert "TYPENAMES=geo%3Aoutcrops" in prov and "COUNT=2" in prov


def test_import_wfs_gml_latitude_first(client, project, server):
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "wfs", "service_url": f"{server}/wfs?", "version": "2.0.0", "type_name": "geo:gmlonly",
        "crs": "urn:ogc:def:crs:EPSG::4326", "format": "application/gml+xml; version=3.2"})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["feature_count"] == 2
    fc = client.get(f"/api/datasets/{ds['id']}/features", params={"limit": 10, "geometry": True}).json()
    pts = sorted((f["properties"]["lith"], f["geometry"]["coordinates"]) for f in fc["features"])
    # GML listed latitude first; the stored geometry must be (lon, lat): longitude -45.25 for the granite.
    expected = sorted((lith, [lon, lat]) for lon, lat, lith in OUTCROPS)
    for (l1, c1), (l2, c2) in zip(pts, expected, strict=True):
        assert l1 == l2 and math.isclose(c1[0], c2[0], abs_tol=1e-9) and math.isclose(c1[1], c2[1], abs_tol=1e-9)


def _wfs_many(client, project, **kw) -> dict:
    body = {"source": "wfs", "service_url": f"{kw.pop('server')}/wfs?", "version": "2.0.0", "type_name": "geo:many",
            "crs": "urn:ogc:def:crs:EPSG::4326", "format": "application/json", "paging": True, "page_size": 10}
    body.update(kw)
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_wfs_paging_capabilities(server):
    s = ogc.inspect_service(f"{server}/wfs?service=WFS&request=GetCapabilities", "wfs")
    assert s.extra["paging"] is True and s.extra["count_default"] == 10
    assert s.layers[0].imports[0]["paging"] is True and s.layers[0].imports[0]["page_size"] == 10


def test_import_wfs_paged_geojson(client, project, server):
    Handler.log.clear()
    ds = _wfs_many(client, project, server=server, max_features=1000)
    assert ds["feature_count"] == 23 and ds["import_warnings"] == []
    starts = sorted(int(parse_qs(urlsplit(x[4:]).query)["STARTINDEX"][0]) for x in Handler.log if "geo%3Amany" in x)
    assert starts == [0, 10, 20]  # three pages; stops once numberMatched (23) is reached
    req = _lineage_params(client, ds["id"])
    text = json.dumps(req)
    assert '"number_matched": 23' in text and '"features_merged": 23' in text and text.count('"sha256"') >= 3
    ns = sorted(f["properties"]["n"] for f in client.get(f"/api/datasets/{ds['id']}/features",
                                                          params={"limit": 100}).json()["features"])
    assert ns == list(range(23))


def test_import_wfs_paged_stops_at_maximum(client, project, server):
    ds = _wfs_many(client, project, server=server, max_features=15)
    assert ds["feature_count"] == 15
    assert any("Stopped at 15 features of 23" in w for w in ds["import_warnings"])


def test_import_wfs_paged_gml(client, project, server):
    ds = _wfs_many(client, project, server=server, format="application/gml+xml; version=3.2", max_features=1000)
    assert ds["feature_count"] == 23 and ds["import_warnings"] == []
    fc = client.get(f"/api/datasets/{ds['id']}/features", params={"limit": 100, "geometry": True}).json()
    by_n = {int(f["properties"]["n"]): f["geometry"]["coordinates"] for f in fc["features"]}
    assert sorted(by_n) == list(range(23))
    assert math.isclose(by_n[7][0], -44.93, abs_tol=1e-9) and math.isclose(by_n[7][1], -23, abs_tol=1e-9)  # lat first


def test_import_wfs_paged_unstable_order_is_reported(client, project, server):
    ds = _wfs_many(client, project, server=server, type_name="geo:unstable", max_features=1000)
    # Pages 2 and 3 are shifted by one: feature 10 is skipped and feature 0 comes again at the end.
    assert ds["feature_count"] == 22
    assert any("more than one page" in w for w in ds["import_warnings"])


def test_import_wfs_exception_is_reported(client, project, server):
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "wfs", "service_url": f"{server}/wfs?", "version": "2.0.0", "type_name": "geo:nope"})
    assert r.status_code == 502 and "Unknown type geo:nope" in r.json()["detail"]
    assert client.get(f"/api/projects/{project['id']}/datasets").json() == []


def test_import_ogcapi_features_paging(client, project, server):
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "ogcapi-features", "service_url": f"{server}/api", "items_url": f"{server}/api/collections/samples/items",
        "max_features": 22, "bbox": [-46, -24, -44, -22]})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["feature_count"] == 22 and ds["name"] == "samples"
    assert any("has more" in w for w in ds["import_warnings"])
    assert "BBOX -46.00000000,-24.00000000,-44.00000000,-22.00000000" in Handler.log
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "ogcapi-features", "service_url": f"{server}/api", "items_url": f"{server}/api/collections/samples/items",
        "max_features": 1000})
    assert r.json()["feature_count"] == 25 and r.json()["import_warnings"] == []  # three pages of ≤ 1000, all read


def test_import_stac_asset_raster(client, project, server):
    item = ogc.stac_search(f"{server}/stac/search", f"{server}/stac", collections=None, bbox=None,
                           datetime_range=None, limit=5)["items"][0]
    asset = next(a for a in item["assets"] if a["key"] == "elevation")
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "stac-asset", "service_url": f"{server}/stac", "asset_href": asset["href"], "asset_key": "elevation",
        "asset_kind": "raster", "asset_size": asset["size"], "item": item})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["kind"] == "raster" and ds["name"] == "dem-2024 elevation"
    st = client.get(f"/api/datasets/{ds['id']}/stats").json()
    band = st["bands"][0] if "bands" in st else st[0]
    assert band["min"] == 0 and band["max"] == 399  # values preserved
    prov = json.dumps(_lineage_params(client, ds["id"]))
    assert "dem-2024" in prov and "elevation" in prov


def test_import_stac_asset_refuses_html_and_size(client, project, server):
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "stac-asset", "service_url": f"{server}/stac", "asset_href": f"{server}/stac/assets/login",
        "asset_kind": "raster"})
    assert r.status_code == 502 and "HTML page" in r.json()["detail"]
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "stac-asset", "service_url": f"{server}/stac", "asset_href": f"{server}/stac/assets/dem.tif",
        "asset_kind": "raster", "asset_size": 10**13})
    assert r.status_code == 502 and "above the import limit" in r.json()["detail"]


def test_api_inspect_and_validation(client, server):
    r = client.post("/api/ogc/inspect", json={"url": f"{server}/wmts", "kind": "wmts"})
    assert r.status_code == 200 and r.json()["kind"] == "wmts"
    r = client.post("/api/ogc/inspect", json={"url": f"{server}/nothing-here"})
    assert r.status_code == 502
    r = client.post("/api/ogc/stac/search", json={"url": f"{server}/stac", "bbox": [10, 0, 5, 1]})
    assert r.status_code == 422


def test_cloud_bucket_hrefs():
    assert ogc.public_https("s3://copernicus-dem-30m/A/B.tif") == "https://copernicus-dem-30m.s3.amazonaws.com/A/B.tif"
    assert ogc.public_https("gs://gcp-public-data/x.tif") == "https://storage.googleapis.com/gcp-public-data/x.tif"
    assert ogc.public_https("s3://b/k.tif", {"alternate": {"https": {"href": "https://cdn.example.org/k.tif"}}}) == "https://cdn.example.org/k.tif"
    it = ogc.stac_item({"id": "i", "properties": {}, "links": [], "assets": {"d": {"href": "s3://b/k.tif", "type": "image/tiff"}}}, "https://x/")
    assert it["assets"][0]["href"] == "https://b.s3.amazonaws.com/k.tif" and it["assets"][0]["original_href"] == "s3://b/k.tif"
