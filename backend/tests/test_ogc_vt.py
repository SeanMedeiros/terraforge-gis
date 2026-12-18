"""Vector tiles (Mapbox Vector Tiles) from OGC API - Tiles and WMTS.

The tiles are SYNTHETIC: written by GDAL's MVT driver (an independent implementation of the format) from a few
made-up geological polygons and a fault, then served by a local test server.
"""

from __future__ import annotations

import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlsplit

import geopandas as gpd
import pyogrio
import pytest
from shapely.geometry import LineString, Polygon

from terraforge.services import mvt, ogc

needs_mvt = pytest.mark.skipif("MVT" not in pyogrio.list_drivers(write=True), reason="GDAL without the MVT driver")
Z = 6  # the synthetic tiles exist at this zoom only


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _ld(field: int, payload: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def _hand_tile() -> bytes:
    """A tile encoded by hand from the specification: layer "outcrops" with two point features and keys
    lith, id; layer "contacts" with one line feature."""
    def feature(gtype: int) -> bytes:
        return _varint(3 << 3 | 0) + _varint(gtype) + _ld(4, _varint(9) + _varint(10) + _varint(10))
    outcrops = (_ld(1, b"outcrops") + _ld(2, feature(1)) + _ld(2, feature(1)) + _ld(3, b"lith") + _ld(3, b"id")
                + _varint(5 << 3 | 0) + _varint(4096) + _varint(15 << 3 | 0) + _varint(2))
    contacts = _ld(1, b"contacts") + _ld(2, feature(2)) + _varint(15 << 3 | 0) + _varint(2)
    return _ld(3, outcrops) + _ld(3, contacts)


def test_reader_on_a_hand_encoded_tile():
    got = {lyr["id"]: lyr for lyr in mvt.layers(_hand_tile())}
    assert got["outcrops"]["geometry"] == ["point"] and got["outcrops"]["features"] == 2
    assert got["outcrops"]["fields"] == ["lith", "id"] and got["outcrops"]["extent"] == 4096
    assert got["contacts"]["geometry"] == ["line"] and got["contacts"]["features"] == 1
    assert mvt.layers(gzip.compress(_hand_tile())) == mvt.layers(_hand_tile())  # gzip without Content-Encoding
    with pytest.raises(mvt.MVTError):
        mvt.layers(_hand_tile()[:-3])  # truncated


@pytest.fixture(scope="module")
def tiles(tmp_path_factory) -> Path:
    """GDAL-written tiles: layer 'units' (2 polygons) and layer 'faults' (1 line), merged into one tile per position
    (concatenating two Tile messages gives one tile with both layers: Protocol Buffers merge repeated fields)."""
    if "MVT" not in pyogrio.list_drivers(write=True):
        pytest.skip("GDAL without the MVT driver")
    d = tmp_path_factory.mktemp("mvt")
    units = gpd.GeoDataFrame({"unit": ["granite", "schist"]}, crs=4326, geometry=[
        Polygon([(-45.2, -23.2), (-44.9, -23.2), (-44.9, -22.9), (-45.2, -22.9)]),
        Polygon([(-44.9, -23.2), (-44.8, -23.2), (-44.8, -22.9), (-44.9, -22.9)])])
    faults = gpd.GeoDataFrame({"name": ["F1"], "dip": [70]}, crs=4326,
                              geometry=[LineString([(-45.1, -23.1), (-44.85, -22.95)])])
    opts = {"MINZOOM": str(Z), "MAXZOOM": str(Z), "COMPRESS": "NO", "FORMAT": "DIRECTORY"}
    pyogrio.write_dataframe(units, d / "units", driver="MVT", layer="units", dataset_options=opts)
    pyogrio.write_dataframe(faults, d / "faults", driver="MVT", layer="faults", dataset_options=opts)
    out = d / "merged"
    for f in (d / "units").rglob("*.pbf"):
        rel = f.relative_to(d / "units")
        other = d / "faults" / rel
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_bytes(f.read_bytes() + (other.read_bytes() if other.exists() else b""))
    return out


class Handler(BaseHTTPRequestHandler):
    base = ""
    root: ClassVar[Path] = Path()
    log: ClassVar[list[str]] = []

    def log_message(self, *a):
        pass

    def _send(self, body: bytes | str, ctype: str = "application/json", status: int = 200):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlsplit(self.path)
        b, p = self.base, u.path
        Handler.log.append(p)
        tms = "http://www.opengis.net/def/tilematrixset/OGC/1.0/WebMercatorQuad"
        if p == "/api":
            return self._send(json.dumps({"title": "Synthetic tiles API", "links": [
                {"rel": "data", "href": f"{b}/api/collections"},
                {"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/tiles?f=json", "type": "application/json"},
                {"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/tiles?f=html", "type": "text/html"}]}))
        if p == "/api/collections":
            return self._send(json.dumps({"collections": [
                {"id": "geology", "title": "Geology (vector tiles)",
                 "extent": {"spatial": {"bbox": [[-45.2, -23.2, -44.8, -22.9]]}},
                 "links": [{"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/collections/geology/tiles"}]},
                {"id": "described", "title": "Layers in the metadata",
                 "links": [{"rel": "http://www.opengis.net/def/rel/ogc/1.0/tilesets-vector", "href": f"{b}/api/collections/described/tiles"}]}]}))
        if p in ("/api/collections/geology/tiles", "/api/collections/described/tiles", "/api/tiles"):
            coll = p.split("/")[3] if p.startswith("/api/collections/") else "dataset"
            return self._send(json.dumps({"tilesets": [
                {"dataType": "map", "tileMatrixSetURI": tms, "links": [{"rel": "item", "type": "image/png", "href": f"{b}/png/{{tileMatrix}}/{{tileRow}}/{{tileCol}}.png"}]},
                {"dataType": "vector", "tileMatrixSetURI": tms,
                 "links": [{"rel": "self", "href": f"{b}/api/collections/{coll}/tiles/WebMercatorQuad"}]}]}))
        if p in ("/api/collections/geology/tiles/WebMercatorQuad", "/api/collections/dataset/tiles/WebMercatorQuad"):
            return self._send(json.dumps({"dataType": "vector", "tileMatrixSetURI": tms,
                                          "tileMatrixSetLimits": [{"tileMatrix": str(Z)}],
                                          "links": [{"rel": "item", "type": "application/vnd.mapbox-vector-tile",
                                                     "href": f"{b}/mvt/{{tileMatrix}}/{{tileRow}}/{{tileCol}}?f=mvt"}]}))
        if p == "/api/collections/described/tiles/WebMercatorQuad":
            return self._send(json.dumps({"dataType": "vector", "tileMatrixSetURI": tms,
                                          "tileMatrixSetLimits": [{"tileMatrix": "4"}, {"tileMatrix": "9"}],
                                          "layers": [{"id": "units", "title": "Units", "geometryDimension": 2,
                                                      "propertiesSchema": {"properties": {"unit": {"type": "string"}}}},
                                                     {"id": "faults", "geometryType": "lines"}],
                                          "links": [{"rel": "item", "type": "application/vnd.mapbox-vector-tile",
                                                     "href": f"{b}/mvt/{{tileMatrix}}/{{tileRow}}/{{tileCol}}"}]}))
        if p.startswith("/mvt/"):
            z, row, col = p.split("/")[2:5]
            f = self.root / z / col / f"{row}.pbf"  # GDAL writes z/x/y
            if not f.exists():
                return self._send(b"", "application/vnd.mapbox-vector-tile", 404)
            return self._send(f.read_bytes(), "application/vnd.mapbox-vector-tile")
        if p == "/text-tile/6/36/24":
            return self._send("<html>maintenance</html>", "text/html")
        if p == "/wmts":
            return self._send(WMTS.replace("{b}", b), "application/xml")
        self._send("{}", status=404)


WMTS = """<?xml version="1.0"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1" version="1.0.0">
 <ows:ServiceIdentification><ows:Title>Synthetic vector WMTS</ows:Title></ows:ServiceIdentification>
 <Contents><Layer><ows:Title>Geology</ows:Title><ows:Identifier>geology</ows:Identifier>
  <ows:WGS84BoundingBox><ows:LowerCorner>-45.2 -23.2</ows:LowerCorner><ows:UpperCorner>-44.8 -22.9</ows:UpperCorner></ows:WGS84BoundingBox>
  <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style>
  <Format>application/vnd.mapbox-vector-tile</Format>
  <TileMatrixSetLink><TileMatrixSet>GoogleMapsCompatible</TileMatrixSet></TileMatrixSetLink>
  <ResourceURL format="application/vnd.mapbox-vector-tile" resourceType="tile" template="{b}/mvt/{TileMatrix}/{TileRow}/{TileCol}"/>
 </Layer>
 <TileMatrixSet><ows:Identifier>GoogleMapsCompatible</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::3857</ows:SupportedCRS>
 """ + "".join(f"""<TileMatrix><ows:Identifier>{z}</ows:Identifier><ScaleDenominator>{559082264.0287178 / 2 ** z}</ScaleDenominator>
  <TopLeftCorner>-20037508.3427892 20037508.3427892</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
  <MatrixWidth>{2 ** z}</MatrixWidth><MatrixHeight>{2 ** z}</MatrixHeight></TileMatrix>""" for z in range(0, 8)) + """
 </TileMatrixSet></Contents></Capabilities>"""


@pytest.fixture(scope="module")
def server(tiles):
    Handler.root = tiles
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.base = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Handler.base
    srv.shutdown()


@needs_mvt
def test_reader_agrees_with_gdal(tiles):
    for f in tiles.rglob("*.pbf"):
        ours = {lyr["id"]: lyr for lyr in mvt.layers(f.read_bytes())}
        theirs = {name: gtype for name, gtype in pyogrio.list_layers(f)}
        assert set(ours) == set(theirs)
        for name, gtype in theirs.items():
            kind = {"Polygon": "polygon", "MultiPolygon": "polygon", "LineString": "line", "MultiLineString": "line"}[gtype]
            assert ours[name]["geometry"] == [kind]
            info = pyogrio.read_info(f, layer=name)
            assert ours[name]["features"] == info["features"]
            assert set(info["fields"]) - {"mvt_id"} <= set(ours[name]["fields"])  # GDAL adds the feature id as mvt_id


@needs_mvt
def test_ogcapi_lists_vector_tiles(server):
    s = ogc.inspect_service(f"{server}/api", "ogcapi")
    by = {lyr.id: lyr for lyr in s.layers}
    assert by["geology"].extra["vector_tilesets_url"] == f"{server}/api/collections/geology/tiles"
    assert by["geology"].unsupported is None
    assert by[ogc.DATASET_TILES_ID].extra["vector_tilesets_url"] == f"{server}/api/tiles?f=json"  # JSON, not HTML


@needs_mvt
def test_vector_tileset_layers_from_a_sample_tile(server):
    spec = ogc.resolve_ogcapi_tiles(f"{server}/api/collections/geology/tiles", "vector", (-45.0, -23.05))
    assert spec["kind"] == "mvt" and spec["url"] == f"{server}/mvt/{{z}}/{{y}}/{{x}}?f=mvt"
    assert (spec["minzoom"], spec["maxzoom"]) == (Z, Z) and spec["layers_from"].startswith("sample tile 6/")
    got = {lyr["id"]: lyr for lyr in spec["vector_layers"]}
    assert got["units"]["geometry"] == ["polygon"] and "unit" in got["units"]["fields"]
    assert got["faults"]["geometry"] == ["line"] and {"name", "dip"} <= set(got["faults"]["fields"])
    # map tiles are still resolved separately
    assert ogc.resolve_ogcapi_tiles(f"{server}/api/collections/geology/tiles", "map")["kind"] == "xyz"


@needs_mvt
def test_vector_tileset_layers_from_metadata(server):
    Handler.log.clear()
    spec = ogc.resolve_ogcapi_tiles(f"{server}/api/collections/described/tiles", "vector")
    assert spec["layers_from"] == "tileset metadata" and (spec["minzoom"], spec["maxzoom"]) == (4, 9)
    assert [(v["id"], v["geometry"], v["fields"]) for v in spec["vector_layers"]] == [
        ("units", ["polygon"], ["unit"]), ("faults", ["line"], [])]
    assert not any(p.startswith("/mvt/") for p in Handler.log)  # no tile needed


@needs_mvt
def test_discovery_reports_empty_and_non_tile_answers(server):
    with pytest.raises(ogc.OGCError, match="No features found"):
        ogc.discover_mvt_layers(f"{server}/mvt/{{z}}/{{y}}/{{x}}", (10.0, 50.0), Z, Z)  # no tile there
    with pytest.raises(ogc.OGCError, match="not a vector tile"):
        ogc.discover_mvt_layers(f"{server}/text-tile/{{z}}/{{y}}/{{x}}", (-45.0, -23.05), Z, Z)


@needs_mvt
def test_wmts_vector_layer_and_api(client, server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    add = s.layers[0].add
    assert add["kind"] == "mvt" and add["vector_layers"] is None and add["url"] == f"{server}/mvt/{{z}}/{{y}}/{{x}}"
    assert "info" not in add
    r = client.post("/api/ogc/vector-layers", json={"url": add["url"], "center": [-45.0, -23.05], "minzoom": Z, "maxzoom": 7})
    assert r.status_code == 200, r.text
    assert sorted(v["id"] for v in r.json()["vector_layers"]) == ["faults", "units"]
    r = client.post("/api/ogc/tiles", json={"tilesets_url": f"{server}/api/collections/geology/tiles", "data_type": "vector",
                                            "center": [-45.0, -23.05]})
    assert r.status_code == 200 and r.json()["kind"] == "mvt"
    assert client.post("/api/ogc/vector-layers", json={"url": f"{server}/mvt/1/2"}).status_code == 422
