"""WMTS on grids other than Web Mercator, reprojected to Web Mercator tiles.

A SYNTHETIC tile server renders tiles on the fly for three grids — UTM zone 23S (EPSG:31983, projected), EPSG:4326
(latitude first) and CRS84 (longitude first) — each tile grey with a red disc of 4 source pixels' radius around a
known point. The reprojected tile must show the disc where the point falls in Web Mercator.
"""

from __future__ import annotations

import io
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import urlsplit

import numpy as np
import pytest
from PIL import Image
from pyproj import Transformer

from terraforge.services import ogc, wmts_warp

TARGET = (-44.937, -23.061)  # lon, lat of the red disc (not on a tile edge at the zooms tested)
UTM = Transformer.from_crs(4326, 31983, always_xy=True)
E0, N0 = UTM.transform(*TARGET)

# UTM grid: 4 matrices, 256-pixel tiles, top-left at (100 000, 7 600 000) m; pixel sizes 512, 128, 32, 8 m.
UTM_TL = (100000.0, 7600000.0)
UTM_RES = [512.0, 128.0, 32.0, 8.0]
# Geographic grids: 12 matrices of 2 x 1, 4 x 2, 8 x 4 ... tiles of 256 pixels over the world.
GEO_RES = [180 / 256 / 2 ** i for i in range(12)]
DEG_M = 2 * math.pi * 6378137 / 360


def _matrices(res: list[float], tl_text: str, mpu: float, mw, mh) -> str:
    return "".join(f"""<TileMatrix><ows:Identifier>L{i}</ows:Identifier><ScaleDenominator>{r * mpu / 0.00028!r}</ScaleDenominator>
 <TopLeftCorner>{tl_text}</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
 <MatrixWidth>{mw(i)}</MatrixWidth><MatrixHeight>{mh(i)}</MatrixHeight></TileMatrix>""" for i, r in enumerate(res))


CAPS = """<?xml version="1.0"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1" version="1.0.0">
 <ows:ServiceIdentification><ows:Title>Synthetic grids</ows:Title></ows:ServiceIdentification>
 <Contents>""" + "".join(f"""
  <Layer><ows:Title>Marker {g}</ows:Title><ows:Identifier>marker-{g}</ows:Identifier>
   <ows:WGS84BoundingBox><ows:LowerCorner>-48 -26</ows:LowerCorner><ows:UpperCorner>-42 -20</ows:UpperCorner></ows:WGS84BoundingBox>
   <Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style><Format>image/png</Format>
   <TileMatrixSetLink><TileMatrixSet>{g}</TileMatrixSet></TileMatrixSetLink>
   <ResourceURL format="image/png" resourceType="tile" template="{{b}}/t/{g}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png"/>
  </Layer>""" for g in ("utm", "epsg4326", "crs84")) + """
  <TileMatrixSet><ows:Identifier>utm</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::31983</ows:SupportedCRS>""" + \
    _matrices(UTM_RES, f"{UTM_TL[0]} {UTM_TL[1]}", 1.0, lambda i: 4 ** (i + 1), lambda i: 4 ** (i + 1)) + """</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>epsg4326</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::4326</ows:SupportedCRS>""" + \
    _matrices(GEO_RES, "90 -180", DEG_M, lambda i: 2 ** (i + 1), lambda i: 2 ** i) + """</TileMatrixSet>
  <TileMatrixSet><ows:Identifier>crs84</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:OGC:1.3:CRS84</ows:SupportedCRS>""" + \
    _matrices(GEO_RES, "-180 90", DEG_M, lambda i: 2 ** (i + 1), lambda i: 2 ** i) + """</TileMatrixSet>
 </Contents></Capabilities>"""


def _tile(grid: str, level: int, row: int, col: int) -> bytes | None:
    if grid == "utm":
        res, (tlx, tly), (px, py) = UTM_RES[level], UTM_TL, (E0, N0)
    else:
        res, (tlx, tly), (px, py) = GEO_RES[level], (-180.0, 90.0), TARGET
    j, i = np.mgrid[0:256, 0:256]
    x = tlx + (col * 256 + i + 0.5) * res
    y = tly - (row * 256 + j + 0.5) * res
    red = np.hypot(x - px, y - py) <= 4 * res
    img = np.zeros((256, 256, 4), np.uint8)
    img[...] = (128, 128, 128, 255)
    img[red] = (255, 0, 0, 255)
    buf = io.BytesIO()
    Image.fromarray(img, "RGBA").save(buf, "PNG")
    return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    base = ""
    requests: ClassVar[list[str]] = []

    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = urlsplit(self.path).path
        if p == "/wmts":
            return self._send(CAPS.replace("{b}", self.base).encode(), "application/xml")
        if p.startswith("/t/"):
            Handler.requests.append(p)
            grid, lvl, row, col = p[3:-4].split("/")
            return self._send(_tile(grid, int(lvl[1:]), int(row), int(col)), "image/png")
        self._send(b"", "text/plain", 404)


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.base = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Handler.base
    srv.shutdown()


def _merc_pixel(lon: float, lat: float, z: int) -> tuple[int, int, float, float]:
    """Tile x, y and the pixel position in it of a lon/lat at zoom z (256-pixel tiles)."""
    x, y = Transformer.from_crs(4326, 3857, always_xy=True).transform(lon, lat)
    size = 2 * wmts_warp.WEBMERC_HALF / 2 ** z
    fx, fy = (x + wmts_warp.WEBMERC_HALF) / size, (wmts_warp.WEBMERC_HALF - y) / size
    return int(fx), int(fy), (fx % 1) * 256, (fy % 1) * 256


def test_grid_parsing_and_axis_order(server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    by = {lyr.id: lyr for lyr in s.layers}
    for g in ("utm", "epsg4326", "crs84"):
        add = by[f"marker-{g}"].add
        assert add and add["kind"] == "xyz" and add["url"].startswith("/api/ogc/wmts-warp/{z}/{x}/{y}.png?")
        assert "_warp" not in by[f"marker-{g}"].to_dict()["extra"]  # server-side detail, not sent to the client
    g = {k: wmts_warp.Grid.from_dict(by[f"marker-{k}"].extra["_warp"]["grid"]) for k in ("utm", "epsg4326", "crs84")}
    assert [round(m.res, 6) for m in g["utm"].matrices] == UTM_RES  # scale denominator × 0.28 mm, metres
    assert (g["utm"].matrices[0].tlx, g["utm"].matrices[0].tly) == UTM_TL
    # EPSG:4326 lists latitude first: "90 -180" is read as longitude -180, latitude 90 — same as CRS84's "-180 90".
    for k in ("epsg4326", "crs84"):
        m = g[k].matrices[0]
        assert (m.tlx, m.tly) == (-180.0, 90.0) and math.isclose(m.res, GEO_RES[0], rel_tol=1e-9)
    assert not s.warnings


@pytest.mark.parametrize("grid", ["utm", "epsg4326", "crs84"])
@pytest.mark.parametrize("z", [9, 12])
def test_marker_lands_on_its_web_mercator_pixel(client, server, grid, z):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    add = next(lyr for lyr in s.layers if lyr.id == f"marker-{grid}").add
    tx, ty, px, py = _merc_pixel(*TARGET, z)
    r = client.get(add["url"].replace("{z}", str(z)).replace("{x}", str(tx)).replace("{y}", str(ty)))
    assert r.status_code == 200, r.text
    img = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA")).astype(int)
    red = (img[..., 0] > 200) & (img[..., 1] < 80) & (img[..., 2] < 80)
    assert red.any(), "marker missing"
    jj, ii = np.nonzero(red)
    cx, cy = ii.mean() + 0.5, jj.mean() + 0.5
    # The disc is round in the source CRS and small: its centroid must sit on the point to within a pixel.
    assert abs(cx - px) < 1.0 and abs(cy - py) < 1.0, (cx, cy, px, py)
    assert (img[..., 3] == 255).mean() > 0.99  # fully covered by the source grid here


def test_matrix_choice_and_limits(server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    g = wmts_warp.Grid.from_dict(next(lyr for lyr in s.layers if lyr.id == "marker-utm").extra["_warp"]["grid"])
    tx, ty, _, _ = _merc_pixel(*TARGET, 12)
    plan = wmts_warp.plan_tile(g, 12, tx, ty)
    # Web Mercator z12 at 23° S: 38.2 m × cos(23°) ≈ 35 m per pixel on the ground; the coarsest matrix at least as
    # fine (with 25 % tolerance) is 32 m.
    assert plan.matrix.res == 32.0
    n = (plan.cols[1] - plan.cols[0] + 1) * (plan.rows[1] - plan.rows[0] + 1)
    assert 1 <= n <= wmts_warp.MAX_SOURCE_TILES
    # Far outside the grid: nothing to draw.
    assert wmts_warp.plan_tile(g, 12, 100, 100) is None
    # A zoomed-out tile that would need too many fine tiles falls back to a coarser matrix.
    p5 = wmts_warp.plan_tile(g, 5, *_merc_pixel(*TARGET, 5)[:2])
    assert p5 is not None and p5.matrix.res == 512.0
    assert wmts_warp.zoom_range(g, -23.0) == (7, 16)  # log2(144 098 m / 512 m) = 8.1 → 7; log2(144 098 / 8) = 14.1 → 16


def test_outside_and_errors(client, server):
    s = ogc.inspect_service(f"{server}/wmts", "wmts")
    add = next(lyr for lyr in s.layers if lyr.id == "marker-utm").add
    assert client.get(add["url"].replace("{z}", "12").replace("{x}", "100").replace("{y}", "100")).status_code == 204
    bad = add["url"].replace("l=marker-utm", "l=nope").replace("{z}", "1").replace("{x}", "0").replace("{y}", "0")
    assert client.get(bad).status_code == 404
    assert client.get(add["url"].replace("{z}", "3").replace("{x}", "9").replace("{y}", "0")).status_code == 404


def test_longitude_first_corner_with_epsg4326_is_recognised():
    import xml.etree.ElementTree as ET

    tms = ET.fromstring("""<TileMatrixSet xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1">
     <ows:Identifier>wrong-order</ows:Identifier><ows:SupportedCRS>EPSG:4326</ows:SupportedCRS>
     <TileMatrix><ows:Identifier>0</ows:Identifier><ScaleDenominator>279541132.0143589</ScaleDenominator>
     <TopLeftCorner>-180 90</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
     <MatrixWidth>2</MatrixWidth><MatrixHeight>1</MatrixHeight></TileMatrix></TileMatrixSet>""")
    g = wmts_warp.parse_grid(tms)
    m = g.matrices[0]
    assert (m.tlx, m.tly) == (-180.0, 90.0) and g.warnings and "longitude first" in g.warnings[0]
    assert math.isclose(m.res, 0.703125, rel_tol=1e-6)  # 279 541 132 × 0.28 mm / 111 319.49 m per degree


def test_crs_forms():
    assert wmts_warp.crs_from_ogc("urn:ogc:def:crs:EPSG:6.3:2056").to_epsg() == 2056
    assert wmts_warp.crs_from_ogc("urn:ogc:def:crs:EPSG:2056").to_epsg() == 2056
    assert wmts_warp.crs_from_ogc("http://www.opengis.net/def/crs/EPSG/0/31983").to_epsg() == 31983
    assert wmts_warp.crs_from_ogc("urn:ogc:def:crs:OGC:1.3:CRS84").to_string() == "OGC:CRS84"
    with pytest.raises(wmts_warp.WarpError):
        wmts_warp.crs_from_ogc("EPSG:999999")
