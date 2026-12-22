"""Licence manifest of the desktop bundle: source URLs and checksums from conda recipes in all observed forms."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_env", ROOT / "desktop" / "scripts" / "build_env.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)


def _parse(tmp_path, text):
    f = tmp_path / "meta.yaml"
    f.write_text(text)
    return B._recipe_sources(f)


def test_single_source(tmp_path):
    assert _parse(tmp_path, "package:\n  name: postgis\nsource:\n  sha256: abc\n  url: https://x/postgis-3.5.3.tar.gz\nbuild:\n  number: '0'\n") == \
        [{"sha256": "abc", "url": "https://x/postgis-3.5.3.tar.gz"}]


def test_mirror_list_keeps_first_url_and_checksum(tmp_path):
    t = "source:\n  url:\n    - https://ftp.gnu.org/gnu/readline/readline-8.3.tar.gz\n    - https://mirror/readline-8.3.tar.gz\n  sha256: fe53\nbuild:\n"
    assert _parse(tmp_path, t) == [{"url": "https://ftp.gnu.org/gnu/readline/readline-8.3.tar.gz",
                                    "mirrors": ["https://mirror/readline-8.3.tar.gz"], "sha256": "fe53"}]


def test_rattler_nested_list(tmp_path):
    t = ("recipe:\n  package:\n    name: numpy\n  source:\n  - url: https://gh/numpy-2.5.5.tar.gz\n    sha256: 5cdd\n    patches:\n"
         "    - patches/0001.patch\n  build:\n    number: 1\n")
    assert _parse(tmp_path, t) == [{"url": "https://gh/numpy-2.5.5.tar.gz", "sha256": "5cdd"}]


def test_item_starting_with_another_key_and_several_sources(tmp_path):
    t = ("source:\n  - patches:\n      - p.diff\n    sha256: 324e\n    url:\n      - https://ftp.gnu.org/binutils-2.46.1.tar.bz2\n"
         "      - https://mirror/binutils.tar.bz2\n  - url: https://other/extra.tar.gz\n    sha256: 99\nbuild:\n")
    assert _parse(tmp_path, t) == [{"sha256": "324e", "url": "https://ftp.gnu.org/binutils-2.46.1.tar.bz2",
                                    "mirrors": ["https://mirror/binutils.tar.bz2"]},
                                   {"url": "https://other/extra.tar.gz", "sha256": "99"}]


def test_copyleft_detection():
    for lic in ("GPL-2.0-or-later", "LGPL-3.0-only", "AGPL-3.0", "EUPL-1.2", "MPL-2.0", "GPL-3.0-only WITH GCC-exception-3.1"):
        assert B.COPYLEFT.search(lic), lic
    for lic in ("MIT", "BSD-3-Clause", "Apache-2.0", "PostgreSQL", "PSF-2.0", ""):
        assert not B.COPYLEFT.search(lic), lic


# --- Windows bundle: PE import tables, version resources, dependency closure ---------------------------------------
import struct

import pytest


def _pe(imports: list[str], delay: list[str] = (), version: str | None = None) -> bytes:
    """Minimal PE32+ image with one section holding an import directory, a delay-import directory, the DLL name strings
    and (optionally) a VERSIONINFO-like ProductVersion string."""
    sect_rva, sect_raw = 0x1000, 0x200
    body = bytearray(0x400)
    names_at = 0x200
    name_rvas = []
    for n in list(imports) + list(delay):
        name_rvas.append(sect_rva + names_at)
        body[names_at:names_at + len(n) + 1] = n.encode() + b"\0"
        names_at += len(n) + 1
    o = 0
    for r in name_rvas[:len(imports)]:
        struct.pack_into("<5I", body, o, 0, 0, 0, r, 0)
        o += 20
    o += 20  # null descriptor
    delay_at = o
    for r in name_rvas[len(imports):]:
        struct.pack_into("<8I", body, o, 1, r, 0, 0, 0, 0, 0, 0)
        o += 32
    if version:
        v = "ProductVersion".encode("utf-16-le") + b"\0\0"
        at = 0x300
        body[at:at + len(v)] = v
        j = at + len(v)
        j += (-j) % 4
        val = version.encode("utf-16-le") + b"\0\0"
        body[j:j + len(val)] = val
    head = bytearray(sect_raw)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    head[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HH", head, 0x44, 0x8664, 1)          # machine, number of sections
    struct.pack_into("<H", head, 0x44 + 16, 240)            # size of optional header
    opt = 0x58
    struct.pack_into("<H", head, opt, 0x20B)                # PE32+
    dd = opt + 112
    struct.pack_into("<II", head, dd + 8 * 1, sect_rva, 20 * (len(imports) + 1))
    if delay:
        struct.pack_into("<II", head, dd + 8 * 13, sect_rva + delay_at, 32 * len(delay))
    sec = opt + 240
    head[sec:sec + 8] = b".idata\0\0"
    struct.pack_into("<IIII", head, sec + 8, len(body), sect_rva, len(body), sect_raw)
    return bytes(head) + bytes(body)


def test_pe_imports_reads_import_and_delay_tables():
    data = _pe(["libgeos_c.dll", "KERNEL32.dll"], delay=["libproj_9.dll"])
    assert B.pe_imports(data) == ["libgeos_c.dll", "KERNEL32.dll", "libproj_9.dll"]
    assert B.pe_imports(b"not a PE file") == []


def test_pe_version():
    assert B.pe_version(_pe([], version="3.0.20")) == "3.0.20"
    assert B.pe_version(_pe([])) is None


def test_pe_closure_prefers_provided_dlls_and_reports_unresolved():
    files = {
        "postgis-3.dll": _pe(["postgres.exe", "libgeos_c.dll", "libssl-3-x64.dll", "KERNEL32.dll"]),
        "libgeos_c.dll": _pe(["libgeos.dll", "api-ms-win-crt-runtime-l1-1-0.dll"]),
        "libgeos.dll": _pe(["libstdc++-6.dll"]),
        "libstdc++-6.dll": _pe(["libmissing.dll"]),
        "libssl-3-x64.dll": _pe(["libcrypto-3-x64.dll"]),  # shadowed by the server's own copy: not followed
        "unused.dll": _pe([]),
    }
    keep, unresolved = B.pe_closure(["postgis-3.dll"], files.__getitem__, provided={"libssl-3-x64.dll"},
                                    available=set(files))
    assert keep == {"postgis-3.dll", "libgeos_c.dll", "libgeos.dll", "libstdc++-6.dll"}
    assert unresolved == {"libmissing.dll"}


def test_component_row_checks_embedded_version():
    c = {"name": "openssl", "version": "3.0.7", "pe": "3.0.7", "license": "Apache-2.0"}
    row = B._component_row("libssl-3-x64.dll", c, _pe([], version="3.0.7"), "x", "u")
    assert row["files"] == ["libssl-3-x64.dll"] and row["sources"] == []
    with pytest.raises(SystemExit, match="VERSIONINFO"):
        B._component_row("libssl-3-x64.dll", c, _pe([], version="3.0.20"), "x", "u")


def test_copyleft_bundle_components_name_their_source():
    for table in (B.WIN_BUNDLE_COMPONENTS, B.WIN_EDB_COPYLEFT):
        for dll, c in table.items():
            if B.needs_source(c["license"]):
                assert c.get("src", "").startswith("https://"), dll


@pytest.mark.parametrize("lic,needed", [
    ("LGPL-2.1-or-later", True),
    ("GPL-3.0-only WITH GCC-exception-3.1", False),
    ("GPL-3.0-or-later WITH GCC-exception-3.1", False),
    ("GPL-3.0-only WITH GCC-exception-3.1 AND LGPL-2.1-or-later", True),
    ("MIT", False),
    (None, False),
])
def test_needs_source(lic, needed):
    assert B.needs_source(lic) is needed


def test_download_copyleft_sources_index_and_checksums(tmp_path, monkeypatch):
    import hashlib

    payload = b"source tarball"

    def fake_retrieve(url, target):
        Path(target).write_bytes(payload)

    monkeypatch.setattr(B, "download", fake_retrieve)
    good = hashlib.sha256(payload).hexdigest()
    rows = [
        {"name": "geos", "version": "3.15.1", "license": "LGPL-2.1-or-later", "channel": "x",
         "sources": [{"url": "https://download.osgeo.org/geos/geos-3.15.1.tar.bz2", "sha256": good}]},
        {"name": "proj", "version": "9.8.1", "license": "MIT", "channel": "x", "sources": [{"url": "https://x/proj.tar.gz"}]},
        {"name": "libgcc", "version": "13", "license": "GPL-3.0-only WITH GCC-exception-3.1", "channel": "x", "sources": []},
        {"name": "nosrc", "version": "1", "license": "GPL-2.0-or-later", "channel": "x", "sources": []},
    ]
    index = B.download_copyleft_sources(rows, tmp_path / "src")
    assert [(e["name"], e["missing"]) for e in index] == [("geos", False), ("nosrc", True)]
    assert index[0]["files"][0] == {"file": "geos-3.15.1-geos-3.15.1.tar.bz2",
                                    "url": "https://download.osgeo.org/geos/geos-3.15.1.tar.bz2", "sha256": good}
    assert (tmp_path / "src" / "SOURCES.json").exists()
    rows[0]["sources"][0]["sha256"] = "0" * 64
    (tmp_path / "src" / "geos-3.15.1-geos-3.15.1.tar.bz2").unlink()
    index = B.download_copyleft_sources(rows[:1], tmp_path / "src")  # failures are collected, not raised
    assert index[0]["missing"] and "No verified download" in index[0]["errors"][0]


def test_rattler_mirror_list_as_in_the_gmp_recipe(tmp_path):
    t = ("recipe:\n  source:\n  - url:\n    - https://gmplib.org/download/gmp/gmp-6.3.0.tar.xz\n"
         "    - https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz\n    sha256: a3c2\n  build:\n    number: 3\n")
    assert _parse(tmp_path, t) == [{"url": "https://gmplib.org/download/gmp/gmp-6.3.0.tar.xz",
                                    "mirrors": ["https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz"], "sha256": "a3c2"}]


def test_fetch_falls_back_to_mirror_and_rejects_html(tmp_path, monkeypatch):
    import hashlib

    served = {"https://primary/gmp.tar.xz": b"<!DOCTYPE html><p>rate limited</p>", "https://mirror/gmp.tar.xz": b"tarball"}
    monkeypatch.setattr(B, "download", lambda url, target: Path(target).write_bytes(served[url]))
    good = hashlib.sha256(b"tarball").hexdigest()
    B._fetch_verified(["https://primary/gmp.tar.xz", "https://mirror/gmp.tar.xz"], good, tmp_path / "a.tar.xz")
    assert (tmp_path / "a.tar.xz").read_bytes() == b"tarball"
    B._fetch_verified(["https://primary/gmp.tar.xz", "https://mirror/gmp.tar.xz"], None, tmp_path / "b.tar.xz")
    assert (tmp_path / "b.tar.xz").read_bytes() == b"tarball"  # no checksum: the HTML page is still refused
    with pytest.raises(SystemExit, match="HTML page"):
        B._fetch_verified(["https://primary/gmp.tar.xz"], None, tmp_path / "c.tar.xz")
    assert not (tmp_path / "c.tar.xz").exists() and not list(tmp_path.glob("*.part"))


def test_pypi_source_sdist_or_upstream_tag(monkeypatch):
    import io
    import json as _json

    pages = {
        "withsdist": {"urls": [{"packagetype": "bdist_wheel", "url": "w", "digests": {"sha256": "x"}},
                               {"packagetype": "sdist", "url": "https://files/p-1.0.tar.gz", "digests": {"sha256": "ab"}}],
                      "info": {}},
        "wheelonly": {"urls": [{"packagetype": "bdist_wheel", "url": "w", "digests": {"sha256": "x"}}],
                      "info": {"project_urls": {"homepage": "https://github.com/equinor/segyio"}, "home_page": None}},
        "nowhere": {"urls": [], "info": {"project_urls": {"Docs": "https://example.org"}}},
    }
    seen_ua = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen_ua.append(req.get_header("User-agent"))
        return Resp(_json.dumps(pages[req.full_url.split("/")[4]]).encode())

    monkeypatch.setattr(B.urllib.request, "urlopen", fake_urlopen)
    assert B._pypi_source("withsdist", "1.0") == {"url": "https://files/p-1.0.tar.gz", "sha256": "ab"}
    tag = B._pypi_source("wheelonly", "1.9.15")
    assert tag["url"] == "https://github.com/equinor/segyio/archive/refs/tags/v1.9.15.tar.gz"
    assert tag["mirrors"] == ["https://github.com/equinor/segyio/archive/refs/tags/1.9.15.tar.gz"] and "sha256" not in tag
    assert B._pypi_source("nowhere", "1") is None
    assert all(ua == B.USER_AGENT for ua in seen_ua)


def test_gnu_mirrors():
    assert B.gnu_mirrors(["https://cairographics.org/releases/cairo-1.18.6.tar.xz"])[1:] == [
        "https://deb.debian.org/debian/pool/main/c/cairo/cairo_1.18.6.orig.tar.xz"]
    assert B.gnu_mirrors(["http://cairographics.org/releases/pixman-0.46.4.tar.gz"])[1:] == [
        "https://deb.debian.org/debian/pool/main/p/pixman/pixman_0.46.4.orig.tar.gz"]
    assert B.gnu_mirrors(["https://gmplib.org/download/gmp/gmp-6.3.0.tar.xz", "https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz"]) == [
        "https://gmplib.org/download/gmp/gmp-6.3.0.tar.xz", "https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz",
        "https://ftpmirror.gnu.org/gmp/gmp-6.3.0.tar.xz", "https://mirrors.kernel.org/gnu/gmp/gmp-6.3.0.tar.xz"]
    assert B.gnu_mirrors(["https://download.osgeo.org/geos/geos-3.15.1.tar.bz2"]) == ["https://download.osgeo.org/geos/geos-3.15.1.tar.bz2"]
    assert B.gnu_mirrors(["https://download.savannah.gnu.org/releases/freetype/freetype-2.14.3.tar.gz"])[1:] == [
        "https://download-mirror.savannah.gnu.org/releases/freetype/freetype-2.14.3.tar.gz",
        "https://download.savannah.nongnu.org/releases/freetype/freetype-2.14.3.tar.gz"]


def test_fetch_retries_an_empty_response(tmp_path, monkeypatch):
    import hashlib

    responses = iter([b"", b"archive"])
    monkeypatch.setattr(B, "download", lambda url, target: Path(target).write_bytes(next(responses)))
    B._fetch_verified(["https://git.kernel.org/snap.tar.gz"], hashlib.sha256(b"archive").hexdigest(),
                      tmp_path / "k.tar.gz", pause=0)
    assert (tmp_path / "k.tar.gz").read_bytes() == b"archive"
    monkeypatch.setattr(B, "download", lambda url, target: Path(target).write_bytes(b""))
    with pytest.raises(SystemExit, match="empty response"):
        B._fetch_verified(["https://git.kernel.org/snap.tar.gz"], None, tmp_path / "e.tar.gz", pause=0)


@pytest.fixture(autouse=True)
def _no_retry_pause(monkeypatch):
    monkeypatch.setattr(B, "RETRY_PAUSE", 0)


def test_jbigkit_falls_back_to_the_copy_in_the_repository(tmp_path, monkeypatch):
    """The upstream host and Debian unreachable: the pinned archive kept in the repository is used (real download()
    through a file:// URL), and its checksum must match the pin."""
    import hashlib

    c = B.WIN_BUNDLE_COMPONENTS["libjbig-0.dll"]
    real = B.download

    def offline(url, target, timeout=60):
        if url.startswith("http"):
            raise OSError("Network is unreachable")
        return real(url, target, timeout)

    monkeypatch.setattr(B, "download", offline)
    target = tmp_path / "jbigkit-2.1.tar.gz"
    B._fetch_verified([c["src"], *c["mirrors"]], c["sha256"], target, retries=1, pause=0)
    assert hashlib.sha256(target.read_bytes()).hexdigest() == c["sha256"]
    row = B._component_row("libjbig-0.dll", c, b"", "OSGeo", "https://example/bundle.zip")
    assert row["sources"] == [{"url": c["src"], "sha256": c["sha256"], "mirrors": c["mirrors"]}]
    with pytest.raises(SystemExit, match="outside the repository"):
        B.resolve_mirror("repo:../../etc/passwd")


def test_download_has_a_total_deadline(tmp_path):
    """A server that keeps sending a few bytes at a time never trips the socket timeout; the total deadline stops it
    (OSError, so _fetch_verified moves on to the next attempt or mirror). A normal download is unaffected."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Slow(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "1000000")
            self.end_headers()
            if self.path == "/fast":
                self.wfile.write(b"x" * 1000000)
                return
            try:
                for _ in range(200):
                    self.wfile.write(b"x" * 10)
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        B.download(base + "/fast", tmp_path / "fast.bin", deadline=5)
        assert (tmp_path / "fast.bin").stat().st_size == 1000000
        t0 = time.monotonic()
        with pytest.raises(OSError, match="longer than"):
            B.download(base + "/slow", tmp_path / "slow.bin", timeout=5, deadline=0.5)
        assert time.monotonic() - t0 < 4  # stopped by the deadline, not by the 10 s the server would take
    finally:
        srv.shutdown()


def test_source_candidates_try_https_first():
    """A plain-HTTP source URL is tried over HTTPS first (cairographics.org timed out over HTTP from the CI runner
    on 2026-12-20 while HTTPS worked), then as given, then the mirrors, without duplicates."""
    c = B.source_candidates("http://cairographics.org/releases/cairo-1.18.6.tar.xz", ["https://mirror.example/cairo.tar.xz"])
    assert c == ["https://cairographics.org/releases/cairo-1.18.6.tar.xz", "http://cairographics.org/releases/cairo-1.18.6.tar.xz",
                 "https://mirror.example/cairo.tar.xz"]
    assert B.source_candidates("https://x.org/a.tgz", ["https://x.org/a.tgz"]) == ["https://x.org/a.tgz"]
