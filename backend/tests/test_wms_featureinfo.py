"""WMS GetFeatureInfo. The capabilities and answers are SYNTHETIC, in the shapes GeoServer (GeoJSON, GML 2, text),
MapServer (msGMLOutput) and Esri (FeatureInfoResponse) produce; a local HTTP server serves them, offline."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qsl, urlsplit

import pytest

from terraforge.services import ogc

CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms" xmlns:xlink="http://www.w3.org/1999/xlink">
 <Service><Name>WMS</Name><Title>Synthetic queryable WMS</Title></Service>
 <Capability><Request>
  <GetMap><Format>image/png</Format><DCPType><HTTP><Get><OnlineResource xlink:href="{base}/map?x=1"/></Get></HTTP></DCPType></GetMap>
  <GetFeatureInfo><Format>text/html</Format><Format>application/vnd.ogc.gml</Format><Format>application/json</Format>
   <Format>text/plain</Format><DCPType><HTTP><Get><OnlineResource xlink:href="{base}/info?x=1"/></Get></HTTP></DCPType>
  </GetFeatureInfo></Request>
  <Layer><Title>Root</Title><CRS>EPSG:3857</CRS>
   <Layer queryable="1"><Name>geo:units</Name><Title>Units</Title></Layer>
   <Layer><Name>geo:image</Name><Title>Not queryable</Title></Layer>
  </Layer>
 </Capability>
</WMS_Capabilities>"""

GEOJSON = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "id": "units.12", "geometry": None,
     "properties": {"UNIT": "Granito Serra", "AGE_MA": 612.5, "TAGS": ["intrusive", "late"]}}]}

GML2 = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs" xmlns:gml="http://www.opengis.net/gml"
 xmlns:geo="http://example.org/geo">
 <gml:boundedBy><gml:Box><gml:coordinates>0,0 1,1</gml:coordinates></gml:Box></gml:boundedBy>
 <gml:featureMember><geo:units fid="units.12">
  <geo:the_geom><gml:Point><gml:coordinates>-45,-23</gml:coordinates></gml:Point></geo:the_geom>
  <geo:UNIT>Granito Serra</geo:UNIT><geo:AGE_MA>612.5</geo:AGE_MA></geo:units></gml:featureMember>
</wfs:FeatureCollection>"""

MS_GML = """<?xml version="1.0" encoding="UTF-8"?>
<msGMLOutput xmlns:gml="http://www.opengis.net/gml">
 <units_layer><gml:name>units</gml:name>
  <units_feature><gml:boundedBy><gml:Box><gml:coordinates>0,0 1,1</gml:coordinates></gml:Box></gml:boundedBy>
   <UNIT>Gnaisse</UNIT><CODE>NP2g</CODE></units_feature>
  <units_feature><UNIT>Xisto</UNIT><CODE>NP3x</CODE></units_feature>
 </units_layer>
</msGMLOutput>"""

ESRI = """<?xml version="1.0" encoding="UTF-8"?>
<FeatureInfoResponse xmlns:esri_wms="http://www.esri.com/wms"><FIELDS UNIT="Basalto" CODE="K1b"></FIELDS></FeatureInfoResponse>"""

HTML = """<html><head><style>td {color: red}</style><script>alert('x')</script></head><body>
<table><tr><th>UNIT</th><th>CODE</th></tr><tr><td>Granito &amp; Serra</td><td>NP3</td></tr></table></body></html>"""

EXC = """<?xml version="1.0"?><ServiceExceptionReport version="1.3.0" xmlns="http://www.opengis.net/ogc">
<ServiceException code="LayerNotQueryable">Layer geo:image is not queryable</ServiceException></ServiceExceptionReport>"""


GFI_OP = (' <ows:Operation name="GetFeatureInfo"><ows:DCP><ows:HTTP><ows:Get xlink:href="{base}/wmts-kvp?">'
          '<ows:Constraint name="GetEncoding"><ows:AllowedValues><ows:Value>KVP</ows:Value></ows:AllowedValues>'
          '</ows:Constraint></ows:Get></ows:HTTP></ows:DCP></ows:Operation>\n')
REST_INFO = ('\n   <ResourceURL format="application/json" resourceType="FeatureInfo" template="{base}/rest-info/'
             '{{Style}}/{{TileMatrixSet}}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}/{{J}}/{{I}}.json"/>')


def _wmts_caps(base: str) -> str:
    """The synthetic WMTS of test_ogc, plus FeatureInfo: a REST ResourceURL on 'hillshade', KVP + InfoFormat on 'tmi'."""
    from tests.test_ogc import _wmts

    caps = _wmts(base)
    caps = caps.replace("<ows:OperationsMetadata>", "<ows:OperationsMetadata>\n" + GFI_OP.format(base=base), 1)
    tile = f"{base}/tiles/hillshade/{{Style}}/{{TileMatrixSet}}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png\"/>"
    assert tile in caps
    caps = caps.replace(tile, tile + REST_INFO.format(base=base), 1)
    caps = caps.replace("<Format>image/jpeg</Format>", "<Format>image/jpeg</Format><InfoFormat>text/html</InfoFormat>"
                        "<InfoFormat>application/vnd.ogc.gml</InfoFormat>", 1)
    return caps


class Handler(BaseHTTPRequestHandler):
    base = ""
    log: ClassVar[list[dict]] = []

    def log_message(self, *a):
        pass

    def _send(self, body, ctype, status=200):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlsplit(self.path)
        q = {k.upper(): v for k, v in parse_qsl(u.query)}
        if u.path == "/wms":
            return self._send(CAPS.replace("{base}", Handler.base), "text/xml")
        if u.path == "/wmts":
            return self._send(_wmts_caps(Handler.base), "text/xml")
        if u.path.startswith("/rest-info/"):
            Handler.log.append({"PATH": u.path})
            return self._send(json.dumps(GEOJSON), "application/json")
        if u.path == "/wmts-kvp" and q.get("REQUEST") == "GetFeatureInfo":
            Handler.log.append(q)
            return self._send(GML2, "application/vnd.ogc.gml")
        if u.path == "/info":
            Handler.log.append(q)
            fmt = q.get("INFO_FORMAT", "")
            if q.get("QUERY_LAYERS") == "geo:image":
                return self._send(EXC, "application/vnd.ogc.se_xml")
            if q.get("QUERY_LAYERS") == "ms:units":
                return self._send(MS_GML, "application/vnd.ogc.gml")
            if q.get("QUERY_LAYERS") == "esri:units":
                return self._send(ESRI, "text/xml")
            if q.get("QUERY_LAYERS") == "plain:only":
                if fmt != "text/plain":
                    return self._send(EXC.replace("LayerNotQueryable", "InvalidFormat"), "text/xml")
                return self._send("Results for FeatureType 'units':\nUNIT = Granito\n", "text/plain")
            if fmt == "application/json":
                return self._send(json.dumps(GEOJSON), "application/json;charset=UTF-8")
            if fmt == "application/vnd.ogc.gml":
                return self._send(GML2, "application/vnd.ogc.gml")
            if fmt == "text/html":
                return self._send(HTML, "text/html; charset=utf-8")
            return self._send("UNIT = Granito Serra", "text/plain")
        self._send("{}", "application/json", 404)


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.base = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Handler.base
    srv.shutdown()


BBOX = [-5009377.085697311, -2621255.2829, -5008377.085697311, -2620255.2829]


def test_capabilities_carry_the_query_endpoint(server):
    s = ogc.inspect_service(f"{server}/wms")
    layers = {lyr.id: lyr for lyr in s.layers}
    assert layers["geo:units"].add["info"] == {"url": f"{server}/info?x=1", "formats": [
        "text/html", "application/vnd.ogc.gml", "application/json", "text/plain"]}
    assert "info" not in layers["geo:image"].add  # not queryable


def test_geojson_preferred_and_parameters(server):
    Handler.log.clear()
    r = ogc.wms_feature_info(f"{server}/info?x=1", "1.3.0", "geo:units", BBOX, 101, 101, 50, 50,
                             formats=["text/html", "application/vnd.ogc.gml", "application/json"])
    assert r["format"] == "application/json"
    assert r["features"] == [{"layer": "units", "type": None, "id": "units.12",
                              "properties": {"UNIT": "Granito Serra", "AGE_MA": 612.5, "TAGS": '["intrusive", "late"]'}}]
    q = Handler.log[-1]
    assert q["REQUEST"] == "GetFeatureInfo" and q["VERSION"] == "1.3.0" and q["CRS"] == "EPSG:3857"
    assert (q["I"], q["J"], q["WIDTH"], q["HEIGHT"]) == ("50", "50", "101", "101") and q["X"] == "1"
    assert [float(v) for v in q["BBOX"].split(",")] == BBOX  # Web Mercator: easting first in 1.3.0 too
    assert q["QUERY_LAYERS"] == "geo:units" and q["FEATURE_COUNT"] == "10"


def test_wms_111_uses_srs_and_x_y(server):
    Handler.log.clear()
    ogc.wms_feature_info(f"{server}/info", "1.1.1", "geo:units", BBOX, 101, 101, 7, 9, formats=["application/json"])
    q = Handler.log[-1]
    assert q["SRS"] == "EPSG:3857" and (q["X"], q["Y"]) == ("7", "9") and "I" not in q and "CRS" not in q


def test_gml_answers(server):
    r = ogc.wms_feature_info(f"{server}/info", "1.3.0", "geo:units", BBOX, 101, 101, 50, 50,
                             formats=["application/vnd.ogc.gml", "text/plain"])
    assert r["format"] == "application/vnd.ogc.gml"
    assert r["features"] == [{"layer": None, "type": "units", "id": "units.12",
                              "properties": {"UNIT": "Granito Serra", "AGE_MA": "612.5"}}]
    ms = ogc.wms_feature_info(f"{server}/info", "1.3.0", "ms:units", BBOX, 101, 101, 50, 50,
                              formats=["application/vnd.ogc.gml"])
    assert [f["properties"] for f in ms["features"]] == [{"UNIT": "Gnaisse", "CODE": "NP2g"},
                                                         {"UNIT": "Xisto", "CODE": "NP3x"}]
    esri = ogc.wms_feature_info(f"{server}/info", "1.3.0", "esri:units", BBOX, 101, 101, 50, 50,
                                formats=["text/xml"])
    assert esri["features"][0]["properties"] == {"UNIT": "Basalto", "CODE": "K1b"}


def test_html_becomes_plain_text(server):
    r = ogc.wms_feature_info(f"{server}/info", "1.3.0", "geo:units", BBOX, 101, 101, 50, 50, formats=["text/html"])
    assert r["features"] == [] and "<" not in r["text"] and "alert" not in r["text"] and "color" not in r["text"]
    assert r["text"].splitlines() == ["UNIT\tCODE", "Granito & Serra\tNP3"]


def test_exception_and_fallback(server):
    with pytest.raises(ogc.OGCError, match="not queryable"):
        ogc.wms_feature_info(f"{server}/info", "1.3.0", "geo:image", BBOX, 101, 101, 50, 50,
                             formats=["application/json"])
    # no formats in the capabilities: JSON is tried, then plain text
    r = ogc.wms_feature_info(f"{server}/info", "1.3.0", "plain:only", BBOX, 101, 101, 50, 50)
    assert r["format"] == "text/plain" and r["text"].startswith("Results for FeatureType")


def test_api(client, server):
    body = {"url": f"{server}/info", "layers": "geo:units", "bbox": BBOX, "width": 101, "height": 101, "i": 50,
            "j": 50, "formats": ["application/json"]}
    r = client.post("/api/ogc/featureinfo", json=body)
    assert r.status_code == 200 and r.json()["features"][0]["properties"]["UNIT"] == "Granito Serra"
    assert client.post("/api/ogc/featureinfo", json={**body, "i": 101}).status_code == 422
    assert client.post("/api/ogc/featureinfo", json={**body, "bbox": [0, 0, -1, 1]}).status_code == 422
    assert client.post("/api/ogc/featureinfo", json={**body, "layers": "geo:image"}).status_code == 502


def test_wmts_rest_and_kvp_feature_info(server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    layers = {lyr.id: lyr for lyr in s.layers}
    rest = layers["hillshade"].add["info"]
    assert rest == {"kind": "wmts", "templates": {
        "application/json": f"{server}/rest-info/grey/GoogleMapsCompatible/{{z}}/{{y}}/{{x}}/{{j}}/{{i}}.json"}}
    kvp = layers["tmi"].add["info"]["templates"]
    assert set(kvp) == {"text/html", "application/vnd.ogc.gml"}
    assert kvp["application/vnd.ogc.gml"].endswith("&TILEMATRIX=EPSG:3857:{z}&TILEROW={y}&TILECOL={x}&J={j}&I={i}")
    Handler.log.clear()
    r = ogc.wmts_feature_info(rest["templates"], 12, 1500, 2300, 17, 201)
    assert r["features"][0]["properties"]["UNIT"] == "Granito Serra"
    assert Handler.log[-1]["PATH"] == "/rest-info/grey/GoogleMapsCompatible/12/2300/1500/201/17.json"
    r = ogc.wmts_feature_info(kvp, 5, 11, 17, 3, 4)  # GML preferred over HTML
    assert r["format"] == "application/vnd.ogc.gml" and r["features"][0]["properties"]["AGE_MA"] == "612.5"
    q = Handler.log[-1]
    assert (q["REQUEST"], q["LAYER"], q["INFOFORMAT"], q["TILEMATRIXSET"]) == (
        "GetFeatureInfo", "tmi", "application/vnd.ogc.gml", "EPSG3857Prefixed")
    assert (q["TILEMATRIX"], q["TILEROW"], q["TILECOL"], q["I"], q["J"]) == ("EPSG:3857:5", "17", "11", "3", "4")


def test_wmts_api(client, server):
    tpl = {"application/json": f"{server}/rest-info/a/b/{{z}}/{{y}}/{{x}}/{{j}}/{{i}}.json"}
    r = client.post("/api/ogc/wmts-featureinfo", json={"templates": tpl, "z": 3, "x": 2, "y": 5, "i": 1, "j": 2})
    assert r.status_code == 200 and r.json()["features"][0]["id"] == "units.12"
    bad_tile = {"templates": tpl, "z": 3, "x": 8, "y": 5, "i": 1, "j": 2}  # column outside zoom 3
    assert client.post("/api/ogc/wmts-featureinfo", json=bad_tile).status_code == 422
    bad_url = {"templates": {"a": "file:///etc/passwd"}, "z": 0, "x": 0, "y": 0, "i": 0, "j": 0}
    assert client.post("/api/ogc/wmts-featureinfo", json=bad_url).status_code == 422
