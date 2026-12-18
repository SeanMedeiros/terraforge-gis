"""Authenticated web services: encrypted credentials bound to one origin, the tile proxy, redaction of secrets.

The services are a local synthetic server; nothing here contacts the internet.
"""

from __future__ import annotations

import base64
import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from terraforge.api.ogc import encode_template, fill_tile_template
from terraforge.db import session_factory
from terraforge.models import ServiceCredential
from terraforge.services import credentials, ogc

USER, PASSWORD, KEY = "geologist", "s3cret-Pa55", "k-0123456789abcdef"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")

WFS = """<?xml version="1.0"?>
<wfs:WFS_Capabilities version="2.0.0" xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:ows="http://www.opengis.net/ows/1.1"
 xmlns:xlink="http://www.w3.org/1999/xlink">
 <ows:ServiceIdentification><ows:Title>Protected WFS</ows:Title></ows:ServiceIdentification>
 <ows:OperationsMetadata><ows:Operation name="GetFeature"><ows:DCP><ows:HTTP>
  <ows:Get xlink:href="{base}/secure/wfs?apikey={key}&amp;"/></ows:HTTP></ows:DCP></ows:Operation></ows:OperationsMetadata>
 <wfs:FeatureTypeList><wfs:FeatureType><wfs:Name>geo:samples</wfs:Name><wfs:Title>Samples</wfs:Title>
  <wfs:DefaultCRS>urn:ogc:def:crs:EPSG::4326</wfs:DefaultCRS>
  <wfs:OutputFormats><wfs:Format>application/json</wfs:Format></wfs:OutputFormats></wfs:FeatureType></wfs:FeatureTypeList>
</wfs:WFS_Capabilities>"""


class Handler(BaseHTTPRequestHandler):
    base = ""
    other = ""  # the same server under another host name: another origin
    log: ClassVar[list[dict]] = []

    def log_message(self, *a):
        pass

    def _send(self, body: bytes | str, ctype: str, status: int = 200, headers: dict | None = None):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _basic_ok(self) -> bool:
        want = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        return self.headers.get("Authorization") == want

    def do_GET(self):
        u = urlsplit(self.path)
        q = {k.lower(): v[0] for k, v in parse_qs(u.query).items()}
        Handler.log.append({"host": self.headers.get("Host"), "path": u.path, "query": q,
                            "authorization": self.headers.get("Authorization"), "x-api-key": self.headers.get("X-Api-Key")})
        if u.path == "/secure/wfs":
            if q.get("apikey") != KEY:
                return self._send("<html>Forbidden</html>", "text/html", 403)
            if q.get("request") == "GetCapabilities":
                return self._send(WFS.replace("{base}", self.base).replace("{key}", KEY), "text/xml")
            feats = [{"type": "Feature", "id": f"s.{i}", "geometry": {"type": "Point", "coordinates": [-45 + i, -23]},
                      "properties": {"n": i}} for i in range(3)]
            return self._send(json.dumps({"type": "FeatureCollection", "features": feats}), "application/json")
        if u.path.startswith("/basic/"):
            if not self._basic_ok():
                return self._send("Unauthorized", "text/plain", 401, {"WWW-Authenticate": 'Basic realm="x"'})
            if u.path == "/basic/away":
                return self._send(b"", "text/plain", 302, {"Location": f"{self.other}/echo"})
            if u.path.startswith("/basic/tiles/"):
                return self._send(PNG, "image/png")
            if u.path == "/basic/login-page":
                return self._send("<html>Sign in</html>", "text/html")
        if u.path.startswith("/header/tiles/"):
            if self.headers.get("X-Api-Key") != KEY:
                return self._send("no", "text/plain", 403)
            return self._send(PNG, "image/png")
        if u.path == "/echo":
            return self._send(json.dumps({"authorization": self.headers.get("Authorization")}), "application/json")
        self._send("{}", "application/json", 404)


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Handler.base = f"http://127.0.0.1:{srv.server_port}"
    Handler.other = f"http://localhost:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Handler.base
    srv.shutdown()


def _cred(client, project, **body) -> dict:
    r = client.post(f"/api/projects/{project['id']}/ogc/credentials", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_credential_is_stored_encrypted_and_never_returned(client, project, server):
    c = _cred(client, project, label="Survey WMS", url=f"{server}/basic/wms?service=WMS", auth_type="basic",
              username=USER, secret=PASSWORD)
    assert c["origin"] == server and c["username"] == USER
    assert PASSWORD not in json.dumps(c)
    listed = client.get(f"/api/projects/{project['id']}/ogc/credentials").json()
    assert [x["id"] for x in listed] == [c["id"]] and PASSWORD not in json.dumps(listed)
    with session_factory()() as db:
        row = db.scalar(select(ServiceCredential))
        assert PASSWORD not in row.secret_enc and credentials.decrypt(row.secret_enc) == PASSWORD
    if not os.environ.get(credentials.KEY_ENV):
        key = credentials._key_path()
        assert stat.S_IMODE(key.stat().st_mode) == 0o600 and stat.S_IMODE(key.parent.stat().st_mode) == 0o700
    assert client.delete(f"/api/projects/{project['id']}/ogc/credentials/{c['id']}").status_code == 204
    assert client.get(f"/api/projects/{project['id']}/ogc/credentials").json() == []


def test_credential_validation(client, project, server):
    base = f"/api/projects/{project['id']}/ogc/credentials"
    assert client.post(base, json={"label": "a", "url": f"{server}/x", "auth_type": "basic", "secret": "p"}).status_code == 422
    assert client.post(base, json={"label": "a", "url": f"{server}/x", "auth_type": "header", "secret": "p"}).status_code == 422
    assert client.post(base, json={"label": "a", "url": "ftp://example.org/x", "auth_type": "bearer",
                                   "secret": "p"}).status_code == 422
    assert client.post(base, json={"label": "a", "url": f"{server}/x", "auth_type": "header", "name": "Cookie",
                                   "secret": "p"}).status_code == 422


def test_origin_normalisation():
    assert credentials.origin_of("HTTPS://Maps.Example.org/wms?x=1") == "https://maps.example.org:443"
    assert credentials.origin_of("http://example.org:8080/a") == "http://example.org:8080"
    spec = credentials.AuthSpec("https://maps.example.org:443", "bearer", "t")
    assert spec.applies_to("https://maps.example.org/tiles/1/2/3.png")
    assert not spec.applies_to("http://maps.example.org/tiles")  # other scheme
    assert not spec.applies_to("https://maps.example.org.evil.net/tiles")
    assert "t" not in repr(spec).replace("bearer", "").replace("AuthSpec", "").replace("https", "")


def test_inspect_needs_the_credential_and_masks_echoed_keys(client, project, server):
    url = f"{server}/secure/wfs?service=WFS&request=GetCapabilities"
    r = client.post("/api/ogc/inspect", json={"url": url, "kind": "wfs"})
    assert r.status_code == 502 and "requires authentication" in r.json()["detail"]
    c = _cred(client, project, label="Key", url=url, auth_type="query", name="apikey", secret=KEY)
    r = client.post("/api/ogc/inspect", json={"url": url, "kind": "wfs", "credential_id": c["id"]})
    assert r.status_code == 200, r.text
    assert KEY not in r.text and "apikey=REDACTED" in r.text  # the server echoed the key in its GetFeature address
    other = _cred(client, project, label="Other", url="https://example.org/", auth_type="bearer", secret="t")
    r = client.post("/api/ogc/inspect", json={"url": url, "kind": "wfs", "credential_id": other["id"]})
    assert r.status_code == 422 and "not for this address" in r.json()["detail"]


def test_import_records_no_secret(client, project, server):
    c = _cred(client, project, label="Key", url=server, auth_type="query", name="apikey", secret=KEY)
    r = client.post(f"/api/projects/{project['id']}/ogc/import", json={
        "source": "wfs", "service_url": f"{server}/secure/wfs?apikey=REDACTED&", "version": "2.0.0",
        "type_name": "geo:samples", "crs": "urn:ogc:def:crs:EPSG::4326", "format": "application/json",
        "credential_id": c["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["feature_count"] == 3
    prov = client.get(f"/api/datasets/{r.json()['id']}/provenance.json").text
    assert KEY not in prov and "REDACTED" in prov
    auth = {"label": "Key", "auth_type": "query", "origin": server, "credential": c["id"]}
    assert _has(json.loads(prov), auth)


def _has(obj, sub: dict) -> bool:
    if isinstance(obj, dict):
        return all(obj.get(k) == v for k, v in sub.items()) or any(_has(v, sub) for v in obj.values())
    return isinstance(obj, list) and any(_has(v, sub) for v in obj)


def test_credential_not_sent_to_another_origin(server):
    spec = credentials.AuthSpec(credentials.origin_of(server), "basic", PASSWORD, username=USER)
    Handler.log.clear()
    with credentials.using(spec):
        r = ogc.fetch(f"{server}/basic/away")
    assert json.loads(r.content) == {"authorization": None}
    hops = [(x["host"].split(":")[0], x["authorization"] is not None) for x in Handler.log]
    assert hops == [("127.0.0.1", True), ("localhost", False)]
    assert ogc.credentials.current() is None  # released after the block


def test_tile_proxy(client, project, server):
    basic = _cred(client, project, label="Basic", url=server, auth_type="basic", username=USER, secret=PASSWORD)
    header = _cred(client, project, label="Header", url=server, auth_type="header", name="X-Api-Key", secret=KEY)
    for c, tpl in ((basic, f"{server}/basic/tiles/{{z}}/{{x}}/{{y}}.png"), (header, f"{server}/header/tiles/{{z}}/{{x}}/{{-y}}")):
        r = client.get(f"/api/ogc/proxy/{c['id']}/3/2/1", params={"t": encode_template(tpl)})
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "image/png" and r.content == PNG
        assert "private" in r.headers["cache-control"]
    assert Handler.log[-1]["path"] == "/header/tiles/3/2/6"  # {-y}: TMS row 2^3 - 1 - 1
    # The template must lie on the credential's origin; a login page is not a tile.
    r = client.get(f"/api/ogc/proxy/{basic['id']}/3/2/1", params={"t": encode_template("https://example.org/{z}/{x}/{y}")})
    assert r.status_code == 422
    r = client.get(f"/api/ogc/proxy/{basic['id']}/3/2/1", params={"t": encode_template(f"{server}/basic/login-page")})
    assert r.status_code == 502 and "did not return a tile" in r.json()["detail"]
    assert client.get(f"/api/ogc/proxy/{basic['id']}/3/9/1", params={"t": encode_template(f"{server}/x")}).status_code == 404


def test_fill_tile_template_bbox():
    url = fill_tile_template("http://h/wms?BBOX={bbox-epsg-3857}&z={z}", 1, 0, 0)
    bbox = [float(v) for v in parse_qs(urlsplit(url).query)["BBOX"][0].split(",")]
    h = ogc.WEBMERC_HALF
    assert bbox == [-h, 0.0, 0.0, h]


def test_redact_signed_urls():
    s3 = ("https://bucket.s3.amazonaws.com/dem.tif?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIA%2F20240101"
          "&X-Amz-Signature=abcdef&X-Amz-Expires=3600")
    out = ogc.redact_url(s3)
    assert "abcdef" not in out and "AKIA" not in out and "X-Amz-Expires=3600" in out
    sas = "https://acct.blob.core.windows.net/c/dem.tif?st=2024&se=2025&sp=r&sv=2021&sig=Zm9v"
    assert "Zm9v" not in ogc.redact_url(sas)
    plain = "https://example.org/wms?SERVICE=WMS&LAYERS=geology"
    assert ogc.redact_url(plain) == plain
    assert ogc.redact({"a": [plain, {"u": sas}], "n": 3})["a"][1]["u"] == ogc.redact_url(sas)
