"""Build the self-contained runtime environment for the desktop application.

    python desktop/scripts/build_env.py --out desktop/src-tauri/resources/runtime

Steps:
1. micromamba creates the environment from desktop/environment.yml in --out (downloaded to desktop/.cache if needed).
2. pip installs the TerraForge backend and the packages pinned in backend/pyproject.toml that are not in the
   environment (GemPy, SimPEG, …) — no network access is needed at run time.
3. Copies the database migrations and the built frontend to <out>/share/terraforge/.
4. Removes caches, headers and static libraries not needed at run time.
5. Verifies the environment: imports, PostgreSQL binaries and the PostGIS extension files.
6. Writes the licence manifest of every bundled package (name, version, licence, home page, exact source URL and
   checksum from the conda-forge recipe) to <out>/share/terraforge/bundled-packages.json and
   THIRD_PARTY_BUNDLE.md, and copies each package's licence files. With --copyleft-sources DIR it also downloads the
   source archives of the copyleft packages (GPL, LGPL, AGPL, EUPL, MPL), to be published with every release that
   distributes the installers.

conda environments are relocatable: conda-forge builds use long placeholder prefixes that micromamba rewrites when
installing, and this environment is created directly at its bundle location. The desktop application starts
<out>/bin/python (Windows: <out>/python.exe) wherever the bundle is installed, and the launcher finds PostgreSQL
next to it, so no absolute path from the build machine is used at run time.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIN = os.name == "nt"

# conda-forge does not publish PostGIS for Windows. There, PostgreSQL comes from the official EnterpriseDB binary
# archive and PostGIS from the official OSGeo bundle built for it (the combination the PostGIS project documents),
# overlaid in <runtime>/pgsql.
WIN_PG_VERSION = "17.10-1"
WIN_PG_URL = f"https://get.enterprisedb.com/postgresql/postgresql-{WIN_PG_VERSION}-windows-x64-binaries.zip"
WIN_POSTGIS_VERSION = "3.7.0"
WIN_POSTGIS_URL = f"https://download.osgeo.org/postgis/windows/pg17/postgis-bundle-pg17-{WIN_POSTGIS_VERSION}x64.zip"
WIN_PG_DROP = ("pgAdmin 4", "StackBuilder", "include", "doc", "symbols", "installer")


# Some upstream hosts (git.kernel.org, for one) refuse urllib's default User-Agent.
USER_AGENT = "terraforge-desktop-build (+https://github.com/SeanMedeiros/terraforge-gis)"


# Longest time one download may take. `timeout` only catches a silent connection: a server that keeps sending a
# few bytes at a time never trips it (the v0.42.0 release stalled for over half an hour on one source archive).
DOWNLOAD_DEADLINE_S = 900


def download(url: str, target: Path, timeout: int = 60, deadline: float | None = None) -> None:
    import time

    limit = DOWNLOAD_DEADLINE_S if deadline is None else deadline
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(target, "wb") as f:
        # read1: what has arrived so far (read(n) would wait for n bytes, so a trickle would hide the deadline);
        # responses without read1 (ftp:, file:) fall back to read
        read = getattr(r, "read1", None) or r.read
        while chunk := read(1 << 16):
            f.write(chunk)
            if time.monotonic() - t0 > limit:
                raise TimeoutError(f"download took longer than {limit:.0f} s")


def micromamba(cache: Path) -> Path:
    exe = shutil.which("micromamba")
    if exe:
        return Path(exe)
    cache.mkdir(parents=True, exist_ok=True)
    plat = {("Linux", "x86_64"): "linux-64", ("Linux", "aarch64"): "linux-aarch64", ("Darwin", "x86_64"): "osx-64",
            ("Darwin", "arm64"): "osx-arm64", ("Windows", "AMD64"): "win-64"}[(platform.system(), platform.machine())]
    target = cache / ("micromamba.exe" if WIN else "micromamba")
    if not target.exists():
        url = f"https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-{plat}"
        print(f"Downloading {url}")
        download(url, target)
        target.chmod(target.stat().st_mode | stat.S_IEXEC)
    return target


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def env_file_for_platform(cache: Path) -> Path:
    src = ROOT / "desktop" / "environment.yml"
    if not WIN:
        return src
    lines = [l for l in src.read_text(encoding="utf-8").splitlines() if not re.match(r"^\s*-\s*(postgresql|postgis)\b", l)]
    out = cache / "environment-windows.yml"
    cache.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


WIN_PG_DROP_FILES = re.compile(r"^bin/(stackbuilder\.exe|wx\w+\.dll)$", re.IGNORECASE)  # StackBuilder GUI and its wxWidgets DLLs
# Windows system DLLs (and the PostgreSQL server itself) that PE imports may name without them being in pgsql/bin.
WIN_SYSTEM_DLL = re.compile(r"^(api-ms-|ext-ms-|kernel32|kernelbase|user32|gdi32|advapi32|ws2_32|wsock32|msvcrt|ucrtbase|bcrypt|"
                            r"crypt32|secur32|shell32|ole32|oleaut32|wldap32|normaliz|iphlpapi|rpcrt4|shlwapi|dnsapi|netapi32|"
                            r"userenv|version|winmm|ntdll|comdlg32|comctl32|vcruntime140|vcruntime140_1|msvcp140|postgres\.exe)",
                            re.IGNORECASE)
# Every file taken from the OSGeo bundle must be listed here (keyed by DLL name, lower case): a bundle update that pulls in
# a new library stops the build until it is reviewed. `pe` is the version the DLL's own VERSIONINFO must report, when it
# has one. `src` is the exact upstream source archive, given for copyleft components.
_GNU = "https://ftp.gnu.org/gnu"
WIN_BUNDLE_COMPONENTS: dict[str, dict] = {
    "postgis-3.dll": {"name": "postgis", "version": WIN_POSTGIS_VERSION, "license": "GPL-2.0-or-later",
                      "src": f"https://download.osgeo.org/postgis/source/postgis-{WIN_POSTGIS_VERSION}.tar.gz"},
    "libgeos.dll": {"name": "geos", "version": "3.15.1", "license": "LGPL-2.1-or-later",
                    "src": "https://download.osgeo.org/geos/geos-3.15.1.tar.bz2"},
    "libgeos_c.dll": {"name": "geos", "version": "3.15.1", "license": "LGPL-2.1-or-later",
                      "src": "https://download.osgeo.org/geos/geos-3.15.1.tar.bz2"},
    "libproj_9.dll": {"name": "proj", "version": "9.8.1", "license": "MIT"},
    "libintl-8.dll": {"name": "gettext (libintl)", "version": "0.22.5", "pe": "0.22.5", "license": "LGPL-2.1-or-later",
                      "src": f"{_GNU}/gettext/gettext-0.22.5.tar.gz"},
    "libiconv-2.dll": {"name": "libiconv", "version": "1.17", "pe": "1.17", "license": "LGPL-2.1-or-later",
                       "src": f"{_GNU}/libiconv/libiconv-1.17.tar.gz"},
    "libunistring-5.dll": {"name": "libunistring", "version": "1.2", "pe": "1.2",
                           "license": "LGPL-3.0-or-later OR GPL-2.0-or-later", "src": f"{_GNU}/libunistring/libunistring-1.2.tar.gz"},
    "libidn2-0.dll": {"name": "libidn2", "version": "2.3.7", "license": "LGPL-3.0-or-later OR GPL-2.0-or-later",
                      "src": f"{_GNU}/libidn/libidn2-2.3.7.tar.gz"},
    # The upstream host has failed a release download (v0.32.0): the archive is pinned (same SHA-256 in the FreeBSD port
    # and as Debian's jbigkit_2.1.orig.tar.gz) and mirrored by Debian and in this repository.
    "libjbig-0.dll": {"name": "jbigkit", "version": "2.1", "license": "GPL-2.0-or-later",
                      "src": "https://www.cl.cam.ac.uk/~mgk25/jbigkit/download/jbigkit-2.1.tar.gz",
                      "sha256": "de7106b6bfaf495d6865c7dd7ac6ca1381bd12e0d81405ea81e7f2167263d932",
                      "mirrors": ["https://deb.debian.org/debian/pool/main/j/jbigkit/jbigkit_2.1.orig.tar.gz",
                                  "repo:desktop/third_party/sources/jbigkit-2.1.tar.gz"]},
    "libtiff-6.dll": {"name": "libtiff", "version": "4.7.2", "license": "libtiff"},
    "libjpeg-8.dll": {"name": "libjpeg-turbo", "version": "MSYS2 build", "license": "IJG AND BSD-3-Clause AND Zlib"},
    "libwebp-7.dll": {"name": "libwebp", "version": "MSYS2 build", "license": "BSD-3-Clause"},
    "libsharpyuv-0.dll": {"name": "libwebp (sharpyuv)", "version": "MSYS2 build", "license": "BSD-3-Clause"},
    "liblerc.dll": {"name": "lerc", "version": "MSYS2 build", "license": "Apache-2.0"},
    "libdeflate.dll": {"name": "libdeflate", "version": "MSYS2 build", "license": "MIT"},
    "liblzma-5.dll": {"name": "xz (liblzma)", "version": "5.6.1", "pe": "5.6.1", "license": "0BSD"},
    "libsqlite3-0.dll": {"name": "sqlite", "version": "MSYS2 build", "license": "blessing (public domain)"},
    "libssh2-1.dll": {"name": "libssh2", "version": "1.11.0", "pe": "1.11.0", "license": "BSD-3-Clause"},
    "libpsl-5.dll": {"name": "libpsl", "version": "MSYS2 build", "license": "MIT"},
    "libprotobuf-c-1.dll": {"name": "protobuf-c", "version": "1.2.1", "license": "BSD-2-Clause"},
    "libxml2-2.dll": {"name": "libxml2 (MSYS2)", "version": "MSYS2 build", "license": "MIT"},
    "libcurl.dll": {"name": "curl", "version": "8.20.0", "pe": "8.20.0", "license": "curl"},
    "libcrypto-3-x64.dll": {"name": "openssl", "version": "3.0.7", "pe": "3.0.7", "license": "Apache-2.0"},
    "libssl-3-x64.dll": {"name": "openssl", "version": "3.0.7", "pe": "3.0.7", "license": "Apache-2.0"},
    "libzstd.dll": {"name": "zstd", "version": "MSYS2 build", "license": "BSD-3-Clause"},
    "zlib1.dll": {"name": "zlib", "version": "1.3.2", "pe": "1.3.2", "license": "Zlib"},
    # GCC 13.2.0 (MSYS2) runtime: the GCC Runtime Library Exception lets this target code be redistributed under any
    # terms, without a source-code obligation.
    "libgcc_s_seh-1.dll": {"name": "gcc runtime (libgcc)", "version": "13.2.0",
                           "license": "GPL-3.0-or-later WITH GCC-exception-3.1", "src": None,
                           "notes": "GCC Runtime Library Exception: no source obligation for this runtime"},
    "libstdc++-6.dll": {"name": "gcc runtime (libstdc++)", "version": "13.2.0",
                        "license": "GPL-3.0-or-later WITH GCC-exception-3.1", "src": None,
                           "notes": "GCC Runtime Library Exception: no source obligation for this runtime"},
    "libwinpthread-1.dll": {"name": "mingw-w64 winpthreads", "version": "MSYS2 build", "license": "MIT AND BSD-3-Clause"},
}
# LGPL libraries inside the EnterpriseDB archive itself (the rest is PostgreSQL-licensed or permissive, see
# licenses/postgresql-windows/commandlinetools_3rd_party_licenses.txt).
WIN_EDB_COPYLEFT: dict[str, dict] = {
    "libintl-9.dll": {"name": "gettext (libintl, EnterpriseDB)", "version": "0.19.8", "pe": "0.19.8", "license": "LGPL-2.1-or-later",
                      "src": f"{_GNU}/gettext/gettext-0.19.8.tar.gz"},
    "libiconv-2.dll": {"name": "libiconv (EnterpriseDB)", "version": "1.15", "pe": "1.15", "license": "LGPL-2.1-or-later",
                       "src": f"{_GNU}/libiconv/libiconv-1.15.tar.gz"},
}


def pe_imports(data: bytes) -> list[str]:
    """DLL names in a PE file's import and delay-import tables (no third-party parser needed)."""
    if data[:2] != b"MZ" or len(data) < 0x40:
        return []
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return []
    nsec, = struct.unpack_from("<H", data, pe + 6)
    optsz, = struct.unpack_from("<H", data, pe + 20)
    opt = pe + 24
    magic, = struct.unpack_from("<H", data, opt)
    dd = opt + (112 if magic == 0x20B else 96)
    secs = []
    for i in range(nsec):
        vsize, va, rsize, raw = struct.unpack_from("<IIII", data, opt + optsz + 40 * i + 8)
        secs.append((va, max(vsize, rsize), raw))

    def off(rva: int) -> int | None:
        for va, size, raw in secs:
            if va <= rva < va + size:
                return rva - va + raw
        return None

    names = []
    for idx, stride, name_at in ((1, 20, 12), (13, 32, 4)):  # import directory, delay-import directory
        rva, _size = struct.unpack_from("<II", data, dd + 8 * idx)
        o = off(rva) if rva else None
        while o is not None and o + stride <= len(data):
            n_rva, = struct.unpack_from("<I", data, o + name_at)
            if n_rva == 0:
                break
            no = off(n_rva)
            if no is not None:
                names.append(data[no:data.index(b"\0", no)].decode("ascii", "replace"))
            o += stride
    return names


def pe_version(data: bytes) -> str | None:
    """ProductVersion (or FileVersion) string of the PE's VERSIONINFO resource, if any."""
    for key in ("ProductVersion", "FileVersion"):
        k = key.encode("utf-16-le") + b"\0\0"
        i = data.find(k)
        if i < 0:
            continue
        j = i + len(k)
        j += (-j) % 4  # value is DWORD-aligned
        end = j
        while end + 1 < len(data) and data[end:end + 2] != b"\0\0":
            end += 2
        v = data[j:end].decode("utf-16-le", "replace").strip()
        if v:
            return v
    return None


def pe_closure(roots: list[str], read, provided: set[str], available: set[str]) -> tuple[set[str], set[str]]:
    """DLLs (lower-case names) of `available` reached from `roots` through PE imports. Names in `provided` are satisfied
    elsewhere and not followed; anything else neither available nor a system DLL is returned as unresolved."""
    keep, unresolved, todo = set(), set(), list(roots)
    while todo:
        k = todo.pop()
        if k in keep:
            continue
        keep.add(k)
        for imp in pe_imports(read(k)):
            n = imp.lower()
            if n in provided or WIN_SYSTEM_DLL.match(n):
                continue
            if n in available:
                todo.append(n)
            else:
                unresolved.add(n)
    return keep, unresolved


def _component_row(dll: str, c: dict, data: bytes, channel: str, package_url: str) -> dict:
    if c.get("pe"):
        got = pe_version(data)
        if got != c["pe"]:
            raise SystemExit(f"{dll}: VERSIONINFO says {got!r}, component table says {c['pe']!r}; review WIN_*_COMPONENTS")
    return {"name": c["name"], "version": c["version"], "channel": channel, "license": c["license"], "files": [dll],
            "package_url": package_url,
            "sources": [{"url": c["src"], **{k: c[k] for k in ("sha256", "mirrors") if c.get(k)}}] if c.get("src") else [],
            **({"notes": c["notes"]} if c.get("notes") else {})}


def windows_postgresql(out: Path, cache: Path) -> list[dict]:
    """EnterpriseDB PostgreSQL binaries plus, from the OSGeo bundle, only the postgis extension and the DLLs it needs, into
    <out>/pgsql. Where both archives ship a DLL of the same name the EnterpriseDB copy is kept (it is the one the server was
    built and security-patched with). Returns licence-manifest rows."""
    import zipfile

    target = out / "pgsql"
    shutil.rmtree(target, ignore_errors=True)
    lic = out / "share" / "terraforge" / "licenses"
    zips = {}
    for url in (WIN_PG_URL, WIN_POSTGIS_URL):
        z = cache / url.rsplit("/", 1)[-1]
        if not z.exists():
            print(f"Downloading {url}")
            cache.mkdir(parents=True, exist_ok=True)
            download(url, z)
        zips[url] = z

    def members(zf):  # relative path (first component stripped) -> member name
        return {n.split("/", 1)[1]: n for n in zf.namelist() if "/" in n and not n.endswith("/") and n.split("/", 1)[1]}

    def put(zf, member, rel):
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(member) as fsrc, open(dest, "wb") as fdst:
            shutil.copyfileobj(fsrc, fdst)

    rows = []
    with zipfile.ZipFile(zips[WIN_PG_URL]) as zf:
        m = members(zf)
        for rel, n in m.items():
            if rel.split("/")[0] in WIN_PG_DROP or WIN_PG_DROP_FILES.match(rel):
                continue
            if rel in ("server_license.txt", "commandlinetools_3rd_party_licenses.txt"):
                (lic / "postgresql-windows").mkdir(parents=True, exist_ok=True)
                (lic / "postgresql-windows" / rel).write_bytes(zf.read(n))
                continue
            put(zf, n, rel)
        edb_bin = {r.split("/", 1)[1].lower() for r in m if r.startswith("bin/") and r.count("/") == 1}
        pg_ver = WIN_PG_VERSION.split("-")[0]
        rows.append({"name": "postgresql (EnterpriseDB binaries)", "version": WIN_PG_VERSION, "channel": "EnterpriseDB",
                     "license": "PostgreSQL", "home": "https://www.enterprisedb.com/download-postgresql-binaries",
                     "package_url": WIN_PG_URL, "package_sha256": _sha256(zips[WIN_PG_URL]),
                     "sources": [{"url": f"https://ftp.postgresql.org/pub/source/v{pg_ver}/postgresql-{pg_ver}.tar.bz2"}]})
        for dll, c in WIN_EDB_COPYLEFT.items():
            rows.append(_component_row(dll, c, zf.read(m["bin/" + dll]), "EnterpriseDB", WIN_PG_URL))

    with zipfile.ZipFile(zips[WIN_POSTGIS_URL]) as zf:
        m = members(zf)
        bundle_bin = {r.split("/", 1)[1].lower(): n for r, n in m.items() if r.startswith("bin/") and r.count("/") == 1}
        lib_ext = m["lib/postgis-3.dll"]
        def read(k: str) -> bytes:
            return zf.read(lib_ext if k == "postgis-3.dll" else bundle_bin[k])

        keep, unresolved = pe_closure(["postgis-3.dll"], read, edb_bin, set(bundle_bin))
        if unresolved:
            raise SystemExit(f"postgis-3.dll needs DLLs found in neither archive: {sorted(unresolved)}")
        missing = sorted(k for k in keep if k not in WIN_BUNDLE_COMPONENTS)
        if missing:
            raise SystemExit(f"Bundle DLLs without an entry in WIN_BUNDLE_COMPONENTS (review licence/source): {missing}")
        put(zf, lib_ext, "lib/postgis-3.dll")
        for k in sorted(keep - {"postgis-3.dll"}):
            put(zf, bundle_bin[k], "bin/" + bundle_bin[k].rsplit("/", 1)[1])
        for rel, n in m.items():
            if re.match(r"share/extension/postgis(\.control|--[^/]+\.sql)$", rel) or \
                    re.match(rf"share/contrib/postgis-{re.escape(WIN_POSTGIS_VERSION.rsplit('.', 1)[0])}/proj/", rel):
                put(zf, n, rel)
            elif rel in ("LICENSE", "README.txt", "version.txt"):
                (lic / "postgis-bundle-windows").mkdir(parents=True, exist_ok=True)
                (lic / "postgis-bundle-windows" / rel).write_bytes(zf.read(n))
        by_component: dict[tuple, dict] = {}
        for k in sorted(keep):
            c = WIN_BUNDLE_COMPONENTS[k]
            r = _component_row(k, c, read(k), "OSGeo PostGIS Windows bundle", WIN_POSTGIS_URL)
            key = (r["name"], r["version"])
            if key in by_component:
                by_component[key]["files"] += r["files"]
            else:
                by_component[key] = r
        bundle_sha = _sha256(zips[WIN_POSTGIS_URL])
        for r in by_component.values():
            r["package_sha256"] = bundle_sha
        rows += by_component.values()
    print(f"Windows PostgreSQL: EnterpriseDB {WIN_PG_VERSION} + postgis {WIN_POSTGIS_VERSION} with "
          f"{len(keep) - 1} bundle DLLs ({len(rows)} licence rows)")
    return rows


def env_python(out: Path) -> Path:
    return out / "python.exe" if WIN else out / "bin" / "python"


def pinned_pip_requirements() -> list[str]:
    import tomllib

    deps = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    # Those already provided by conda-forge in environment.yml are left to conda; the rest come from PyPI.
    conda_names = {"fastapi", "uvicorn", "pydantic", "sqlalchemy", "psycopg", "geoalchemy2", "alembic", "numpy", "scikit-image",
                   "laspy", "lasio", "pandas", "shapely", "pyproj", "pyogrio", "geopandas", "rasterio", "matplotlib", "pillow",
                   "python-multipart", "httpx"}
    out = []
    for d in deps:
        name = d.split("[")[0].split("=")[0].split(">")[0].split("<")[0].strip().lower()
        if name not in conda_names:
            out.append(d)
    return out


def slim(out: Path) -> None:
    for pat in ("**/__pycache__", "pkgs", "conda-meta/history"):
        for p in out.glob(pat):
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    for pat in ("include", "Library/include"):
        shutil.rmtree(out / pat, ignore_errors=True)
    for p in list(out.glob("lib/*.a")) + list(out.glob("Library/lib/*.lib")):
        if not p.name.startswith(("python", "libpq")):
            p.unlink(missing_ok=True)


COPYLEFT = re.compile(r"(?<![A-Z])(A?GPL|LGPL|EUPL|MPL)", re.IGNORECASE)


def _recipe_sources(meta_yaml: Path) -> list[dict]:
    """url/sha256 pairs of the 'source:' section of a rendered conda recipe (conda-build meta.yaml, or rattler-build
    rendered_recipe.yaml where the section is nested); handles a single source, a list of sources, and url given as a
    list of mirrors (the first is "url", the others "mirrors"). No YAML library needed."""
    out: list[dict] = []
    cur: dict = {}
    indent = item_lead = None
    pending_url = in_mirrors = False
    for line in meta_yaml.read_text(encoding="utf-8", errors="replace").splitlines():
        if indent is None:
            m = re.match(r"^(\s*)source:\s*$", line)
            if m:
                indent = len(m.group(1))
            continue
        stripped = line.lstrip()
        if not stripped:
            continue
        lead = len(line) - len(stripped)
        if lead <= indent and not stripped.startswith("-"):
            break  # next key at the same or an outer level
        if re.match(r"^-\s*(https?|ftp)://", stripped):  # an entry of a url mirror list
            u = stripped[1:].strip().strip("'\"")
            if pending_url:
                cur["url"], pending_url, in_mirrors = u, False, True
            elif in_mirrors:
                cur.setdefault("mirrors", []).append(u)
            continue
        in_mirrors = False
        content = stripped
        if stripped.startswith("- "):
            if item_lead is None:
                item_lead = lead
            if lead == item_lead:  # a new source item
                if cur.get("url"):
                    out.append(cur)
                cur, pending_url = {}, False
                content = stripped[2:]
        m = re.match(r"^(url|sha256|git_url|git_rev):\s*(.*?)\s*$", content)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip("'\"")
        if k in ("url", "git_url"):
            if v:
                cur.setdefault("url", v)
            else:
                pending_url = True
        else:
            cur[k] = v
    if cur.get("url"):
        out.append(cur)
    return out


def _recipe_file(pkg: Path) -> Path | None:
    for name in ("meta.yaml", "rendered_recipe.yaml"):
        if (pkg / "info" / "recipe" / name).exists():
            return pkg / "info" / "recipe" / name
    return None


def license_manifest(out: Path, cache: Path, extra: list[dict] | None = None) -> list[dict]:
    pkgs_root = cache / "mamba-root" / "pkgs"
    dirs = {p.name: p for p in pkgs_root.rglob("*") if p.is_dir() and (p / "info" / "index.json").exists()} if pkgs_root.exists() else {}
    lic_root = out / "share" / "terraforge" / "licenses"  # emptied by main() together with share/terraforge
    rows = []
    for meta in sorted((out / "conda-meta").glob("*.json")):
        d = json.loads(meta.read_text(encoding="utf-8"))
        stem = f"{d['name']}-{d['version']}-{d['build']}"
        pkg = dirs.get(stem)
        about = json.loads((pkg / "info" / "about.json").read_text(encoding="utf-8")) if pkg and (pkg / "info" / "about.json").exists() else {}
        rf = _recipe_file(pkg) if pkg else None
        sources = _recipe_sources(rf) if rf else []
        if pkg and (pkg / "info" / "licenses").exists():
            shutil.copytree(pkg / "info" / "licenses", lic_root / d["name"], dirs_exist_ok=True)
        rows.append({"name": d["name"], "version": d["version"], "build": d["build"], "channel": "conda-forge",
                     "license": d.get("license") or about.get("license"), "home": about.get("home"), "package_url": d.get("url"),
                     "sources": sources})
    # Python packages installed with pip (not managed by conda)
    code = ("import json, importlib.metadata as m; print(json.dumps([{'name': d.metadata['Name'], 'version': d.version, "
            "'license': d.metadata.get('License-Expression') or d.metadata.get('License') or '', "
            "'installer': (d.read_text('INSTALLER') or '').strip()} for d in m.distributions()]))")
    res = subprocess.run([str(env_python(out)), "-c", code], capture_output=True, text=True, check=True)
    conda_names = {r["name"].lower().replace("_", "-") for r in rows}
    for d in json.loads(res.stdout):
        if d["installer"] == "pip" and d["name"].lower().replace("_", "-") not in conda_names:
            lic = d["license"] if len(d["license"]) < 80 else d["license"].splitlines()[0][:80]
            rows.append({"name": d["name"], "version": d["version"], "channel": "PyPI", "license": lic,
                         "home": f"https://pypi.org/project/{d['name']}/{d['version']}/",
                         "sources": [{"url": f"https://pypi.org/project/{d['name']}/{d['version']}/#files"}]})
    rows += extra or []
    share = out / "share" / "terraforge"
    (share / "bundled-packages.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    lines = ["# Third-party software bundled with the TerraForge GIS desktop application", "",
             "The desktop installer contains a Python runtime with PostgreSQL, PostGIS and the libraries below, each under its own",
             "licence (licence texts in `licenses/<package>/`). Copyleft components (GPL, LGPL, EUPL, MPL) are used as separate",
             "programs or dynamically loaded libraries, unmodified; their exact source archives are listed here and are published",
             "with each release.", "", "| Package | Version | Licence | Source |", "|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["name"].lower()):
        src = ", ".join(s_["url"] for s_ in r["sources"]) or r.get("notes") or r.get("home") or ""
        lines.append(f"| {r['name']} | {r['version']} | {r.get('license') or '?'} | {src} |")
    (share / "THIRD_PARTY_BUNDLE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows


def needs_source(license_: str | None) -> bool:
    """Copyleft licence whose terms oblige the distributor to offer the source. Licences that are copyleft only through
    the GCC Runtime Library Exception (compiler runtimes: libgcc, libstdc++, libgfortran, libgomp) carry no such
    obligation for the runtime itself."""
    lic = license_ or ""
    if not COPYLEFT.search(lic):
        return False
    rest = re.sub(r"\S*GPL\S*\s+WITH\s+GCC-exception-[\d.]+", "", lic, flags=re.IGNORECASE)
    return bool(COPYLEFT.search(rest))


def _pypi_source(name: str, version: str) -> dict | None:
    """Source archive of a PyPI release: its sdist (with PyPI's sha256) or, for wheel-only releases, the archive of the
    upstream repository tag named in the project metadata (GitHub; tags v<version> or <version>)."""
    req = urllib.request.Request(f"https://pypi.org/pypi/{name}/{version}/json", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        info = json.load(r)
    for u in info.get("urls", []):
        if u.get("packagetype") == "sdist":
            return {"url": u["url"], "sha256": u["digests"]["sha256"]}
    meta = info.get("info") or {}
    for link in [*(meta.get("project_urls") or {}).values(), meta.get("home_page") or ""]:
        m = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", link or "")
        if m:
            base = f"https://github.com/{m.group(1)}/{m.group(2)}/archive/refs/tags"
            return {"url": f"{base}/v{version}.tar.gz", "mirrors": [f"{base}/{version}.tar.gz"],
                    "origin": "upstream repository tag (no sdist on PyPI)"}
    return None


# Official alternatives for hosts that redirect to a random mirror or are often slow from CI runners. The same file is
# served under each prefix; the checksum still decides.
MIRROR_RULES = (
    (r"https?://ftp\.gnu\.org/(?:pub/)?gnu/(.+)$", ("https://ftpmirror.gnu.org/{}", "https://mirrors.kernel.org/gnu/{}")),
    (r"https?://download\.savannah\.(?:non)?gnu\.org/releases/(.+)$",
     ("https://download-mirror.savannah.gnu.org/releases/{}", "https://download.savannah.nongnu.org/releases/{}")),
    # cairographics.org timed out from the runners on 2026-12-20/21 (v0.47.0, v0.49.0, v0.50.0); Debian's .orig tarballs
    # of cairo and pixman are the upstream release files (cairo 1.18.6: same SHA-256, checked 2026-12-22)
    (r"https?://(?:www\.)?cairographics\.org/releases/(cairo|pixman)-([0-9][0-9.]*)\.(tar\.(?:xz|gz|bz2))$",
     ("https://deb.debian.org/debian/pool/main/{0[0]}/{0}/{0}_{1}.orig.{2}",)),
)


def gnu_mirrors(urls: list[str]) -> list[str]:
    """`urls` followed by the official mirror equivalents of GNU and Savannah URLs (and Debian's copies of the
    cairographics.org releases)."""
    out = list(urls)
    for u in urls:
        for pattern, templates in MIRROR_RULES:
            m = re.match(pattern, u)
            if m:
                out += [t.format(*m.groups()) for t in templates if t.format(*m.groups()) not in out]
    return out


RETRY_PAUSE = 20.0  # seconds between attempts on one URL


REPO_ROOT = Path(__file__).resolve().parents[2]


def resolve_mirror(url: str) -> str:
    """"repo:<path>" names a copy kept in this repository (resolved where the download runs, so a manifest written on
    one runner works on another); other URLs pass through."""
    if url.startswith("repo:"):
        p = (REPO_ROOT / url[5:]).resolve()
        if REPO_ROOT not in p.parents:
            raise SystemExit(f"{url}: outside the repository")
        return p.as_uri()
    return url


def _fetch_verified(urls: list[str], sha256: str | None, target: Path, retries: int = 3, pause: float | None = None) -> None:
    """Download the first of `urls` (mirrors of one archive) whose content matches `sha256`. Without a checksum, the
    first download that is neither empty nor an HTML page (some project sites answer automated downloads with one) is
    accepted. Each URL is tried `retries` times, `pause` seconds apart: generated snapshots (git.kernel.org) are
    sometimes served empty for a moment."""
    import hashlib
    import time

    tmp = target.with_name(target.name + ".part")
    problems = []
    for url in gnu_mirrors([resolve_mirror(u) for u in urls]):
        for attempt in range(retries):
            if attempt:
                time.sleep(RETRY_PAUSE if pause is None else pause)
            try:
                download(url, tmp)
            except OSError as e:
                problem = f"{url}: {e}"
            else:
                data = tmp.read_bytes()
                h = hashlib.sha256(data).hexdigest()
                if not data:
                    problem = f"{url}: empty response"
                elif sha256 and h != sha256:
                    problem = f"{url}: sha256 {h} != {sha256}"
                elif data[:512].lstrip().lower().startswith((b"<!doctype", b"<html")):
                    problem = f"{url}: an HTML page, not an archive"
                else:
                    tmp.rename(target)
                    return
            tmp.unlink(missing_ok=True)
        problems.append(problem + (f" ({retries} attempts)" if retries > 1 else ""))
    raise SystemExit(f"No verified download of {target.name}:\n  " + "\n  ".join(problems))


def source_candidates(url: str, mirrors: list[str] | None = None) -> list[str]:
    """Download order for a source archive: the HTTPS form of a plain-HTTP URL first (some upstream servers answer
    HTTP slowly or not at all from CI runners, while HTTPS works — cairographics.org, 2026-12-20), then the URL as
    given, then the recipe's mirrors. The checksum is verified whichever URL serves the file."""
    out = []
    if url.startswith("http://"):
        out.append("https://" + url[len("http://"):])
    out.append(url)
    for m in mirrors or []:
        if m not in out:
            out.append(m)
    return out


def download_copyleft_sources(rows: list[dict], dest: Path, cache: Path | None = None) -> list[dict]:
    """Download (and verify, where the recipe gives a checksum) the source archive of every component whose licence needs
    one; write dest/SOURCES.json. Entries that could not be fetched are recorded with "missing": true. Archives already
    in `cache` (e.g. fetched for another platform) are reused."""
    import hashlib

    dest.mkdir(parents=True, exist_ok=True)
    index = []
    for r in rows:
        if not needs_source(r.get("license")):
            continue
        sources = list(r.get("sources") or [])
        if r.get("channel") == "PyPI":
            sd = _pypi_source(r["name"], r["version"])
            sources = [sd] if sd else []
        entry = {"name": r["name"], "version": r["version"], "license": r["license"], "channel": r.get("channel"), "files": []}
        for s_ in sources:
            url = s_["url"]
            if not url.startswith("http"):
                continue
            name = re.sub(r"[^\w.+-]", "_", f"{r['name']}-{r['version']}-") + url.rstrip("/").split("/")[-1].split("?")[0]
            target = dest / name
            if not target.exists() and cache is not None and (cache / name).exists():
                shutil.copy2(cache / name, target)
            if not target.exists():
                print(f"Source of {r['name']} {r['version']} ({r['license']}): {url}")
                try:
                    _fetch_verified(source_candidates(url, s_.get("mirrors", [])), s_.get("sha256"), target)
                except SystemExit as e:  # keep going: report every failure at the end
                    entry.setdefault("errors", []).append(str(e))
                    continue
                if cache is not None:
                    cache.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, cache / name)
            h = hashlib.sha256(target.read_bytes()).hexdigest()
            if s_.get("sha256") and h != s_["sha256"]:
                target.unlink()
                raise SystemExit(f"Checksum mismatch for {name}: downloaded {h}, recipe says {s_['sha256']}")
            entry["files"].append({"file": name, "url": url, "sha256": h, **({"origin": s_["origin"]} if s_.get("origin") else {})})
        entry["missing"] = not entry["files"]
        index.append(entry)
    (dest / "SOURCES.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    n_missing = sum(e["missing"] for e in index)
    print(f"Copyleft sources: {len(index)} components, {n_missing} without a downloadable source archive")
    for e in index:
        for err in e.get("errors", []):
            print(f"  {e['name']} {e['version']}: {err}")
    return index


def verify(out: Path) -> None:
    py = env_python(out)
    code = ("import terraforge, terraforge.desktop as d, gempy, simpeg, rasterio, geopandas, psycopg, pyamg, astropy, erfa, cryptography.fernet; "
            "b = d.find_pg_bin(None); d.check_postgis(b); print('PostgreSQL binaries:', b); "
            # the bundled EGM96 grid is package data: N at (0, 0) is 17.16 m
            "from terraforge.geophysics.geoid import undulation; n = float(undulation(0.0, 0.0)); "
            "assert abs(n - 17.16) < 0.01, n; print('EGM96 geoid grid: OK'); "
            "from terraforge.geophysics.oceanload import tide_table; assert len(tide_table()[1]) == 342; "
            "print('Ocean-loading tide table: OK'); "
            # the synthetic sample data of the in-app demo project (share/terraforge/sample-data)
            "from terraforge.demo import find_sample_data; s = find_sample_data(); assert s is not None; "
            "print('Demo sample data:', s)")
    run([py, "-c", code])
    run([py, "-m", "terraforge.desktop", "--help"], stdout=subprocess.DEVNULL)
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        if not (out / "share" / "terraforge" / name).is_file():
            raise SystemExit(f"share/terraforge/{name} is missing from the runtime")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "desktop" / "src-tauri" / "resources" / "runtime"))
    ap.add_argument("--frontend-dist", default=str(ROOT / "frontend" / "dist"))
    ap.add_argument("--keep", action="store_true", help="Reuse an existing environment (skip creation)")
    ap.add_argument("--archive", help="Also write a .tar.gz of the environment")
    ap.add_argument("--copyleft-sources", help="Download the source archives of the copyleft packages to this folder")
    a = ap.parse_args()
    out = Path(a.out).resolve()
    cache = ROOT / "desktop" / ".cache"
    if not (Path(a.frontend_dist) / "index.html").exists():
        print("Build the frontend first (cd frontend && npm ci && npm run build)", file=sys.stderr)
        return 2
    if not (a.keep and env_python(out).exists()):
        shutil.rmtree(out, ignore_errors=True)
        mm = micromamba(cache)
        env = {**os.environ, "MAMBA_ROOT_PREFIX": str(cache / "mamba-root")}
        run([mm, "create", "-y", "-p", out, "-f", env_file_for_platform(cache)], env=env)
    py = env_python(out)
    reqs = pinned_pip_requirements()
    run([py, "-m", "pip", "install", "--no-cache-dir", *reqs])
    run([py, "-m", "pip", "install", "--no-cache-dir", "--no-deps", ROOT / "backend"])
    share = out / "share" / "terraforge"
    shutil.rmtree(share, ignore_errors=True)
    extra_rows = windows_postgresql(out, cache) if WIN else []
    shutil.copytree(ROOT / "backend" / "alembic", share / "alembic", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(a.frontend_dist, share / "frontend")
    # SYNTHETIC sample data for the in-app demo project (terraforge.demo.find_sample_data looks here)
    shutil.copytree(ROOT / "sample-data", share / "sample-data", ignore=shutil.ignore_patterns("__pycache__"))
    # The application's own licence and notices (Apache-2.0 section 4d: the NOTICE travels with every distribution).
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, share / name)
    slim(out)
    verify(out)
    rows = license_manifest(out, cache, extra_rows)
    n_copyleft = sum(1 for r in rows if needs_source(r.get("license")))
    print(f"Licence manifest: {len(rows)} packages ({n_copyleft} copyleft)")
    if a.copyleft_sources:
        download_copyleft_sources(rows, Path(a.copyleft_sources))
    if a.archive:
        with tarfile.open(a.archive, "w:gz") as t:
            t.add(out, arcname="runtime")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file() and not p.is_symlink())
    print(f"Runtime environment ready: {out} ({size / 1e9:.2f} GB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
