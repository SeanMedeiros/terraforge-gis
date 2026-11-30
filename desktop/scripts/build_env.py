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
import re
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIN = os.name == "nt"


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
        urllib.request.urlretrieve(url, target)
        target.chmod(target.stat().st_mode | stat.S_IEXEC)
    return target


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def env_python(out: Path) -> Path:
    return out / "python.exe" if WIN else out / "bin" / "python"


def pinned_pip_requirements() -> list[str]:
    import tomllib

    deps = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["dependencies"]
    # Those already provided by conda-forge in environment.yml are left to conda; the rest come from PyPI.
    conda_names = {"fastapi", "uvicorn", "pydantic", "sqlalchemy", "psycopg", "geoalchemy2", "alembic", "numpy", "scikit-image",
                   "laspy", "lasio", "pandas", "shapely", "pyproj", "pyogrio", "geopandas", "rasterio", "matplotlib", "pillow",
                   "python-multipart", "httpx", "segyio"}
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


COPYLEFT = re.compile(r"(?<![A-Z])(A?GPL|LGPL|EUPL|MPL)", re.I)


def _recipe_sources(meta_yaml: Path) -> list[dict]:
    """url/sha256 pairs of the 'source:' section of a rendered conda recipe (conda-build meta.yaml, or rattler-build
    rendered_recipe.yaml where the section is nested); handles a single source, a list of sources, and url given as a
    list of mirrors (the first is kept). No YAML library needed."""
    out: list[dict] = []
    cur: dict = {}
    indent = item_lead = None
    pending_url = False
    for line in meta_yaml.read_text(errors="replace").splitlines():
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
        if re.match(r"^-\s*(https?|ftp)://", stripped):  # an entry of a url mirror list: keep the first
            if pending_url:
                cur["url"] = stripped[1:].strip().strip("'\"")
                pending_url = False
            continue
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


def license_manifest(out: Path, cache: Path) -> list[dict]:
    pkgs_root = cache / "mamba-root" / "pkgs"
    dirs = {p.name: p for p in pkgs_root.rglob("*") if p.is_dir() and (p / "info" / "index.json").exists()} if pkgs_root.exists() else {}
    lic_root = out / "share" / "terraforge" / "licenses"
    shutil.rmtree(lic_root, ignore_errors=True)
    rows = []
    for meta in sorted((out / "conda-meta").glob("*.json")):
        d = json.loads(meta.read_text())
        stem = f"{d['name']}-{d['version']}-{d['build']}"
        pkg = dirs.get(stem)
        about = json.loads((pkg / "info" / "about.json").read_text()) if pkg and (pkg / "info" / "about.json").exists() else {}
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
    share = out / "share" / "terraforge"
    (share / "bundled-packages.json").write_text(json.dumps(rows, indent=1))
    lines = ["# Third-party software bundled with the TerraForge GIS desktop application", "",
             "The desktop installer contains a Python runtime with PostgreSQL, PostGIS and the libraries below, each under its own",
             "licence (licence texts in `licenses/<package>/`). Copyleft components (GPL, LGPL, EUPL, MPL) are used as separate",
             "programs or dynamically loaded libraries, unmodified; their exact source archives are listed here and are published",
             "with each release.", "", "| Package | Version | Licence | Source |", "|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["name"].lower()):
        src = ", ".join(s_["url"] for s_ in r["sources"]) or (r.get("home") or "")
        lines.append(f"| {r['name']} | {r['version']} | {r.get('license') or '?'} | {src} |")
    (share / "THIRD_PARTY_BUNDLE.md").write_text("\n".join(lines) + "\n")
    return rows


def download_copyleft_sources(rows: list[dict], dest: Path) -> None:
    import hashlib

    dest.mkdir(parents=True, exist_ok=True)
    for r in rows:
        if not COPYLEFT.search(r.get("license") or ""):
            continue
        for s_ in r["sources"]:
            url = s_["url"]
            if not url.startswith("http") or "#files" in url:
                if r["channel"] == "PyPI":
                    subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--no-binary", ":all:", "-d", str(dest),
                                    f"{r['name']}=={r['version']}"], check=False)
                continue
            name = f"{r['name']}-{r['version']}-" + url.rstrip("/").split("/")[-1]
            target = dest / name
            if not target.exists():
                print(f"Source of {r['name']} {r['version']} ({r['license']}): {url}")
                urllib.request.urlretrieve(url, target)
            if s_.get("sha256"):
                h = hashlib.sha256(target.read_bytes()).hexdigest()
                if h != s_["sha256"]:
                    raise SystemExit(f"Checksum mismatch for {target.name}")


def verify(out: Path) -> None:
    py = env_python(out)
    code = ("import terraforge, terraforge.desktop as d, gempy, simpeg, rasterio, geopandas, psycopg; "
            "b = d.find_pg_bin(None); d.check_postgis(b); print('PostgreSQL binaries:', b)")
    run([py, "-c", code])
    run([py, "-m", "terraforge.desktop", "--help"], stdout=subprocess.DEVNULL)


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
        run([mm, "create", "-y", "-p", out, "-f", ROOT / "desktop" / "environment.yml"], env=env)
    py = env_python(out)
    reqs = pinned_pip_requirements()
    run([py, "-m", "pip", "install", "--no-cache-dir", *reqs])
    run([py, "-m", "pip", "install", "--no-cache-dir", "--no-deps", ROOT / "backend"])
    share = out / "share" / "terraforge"
    shutil.rmtree(share, ignore_errors=True)
    shutil.copytree(ROOT / "backend" / "alembic", share / "alembic", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(a.frontend_dist, share / "frontend")
    slim(out)
    verify(out)
    rows = license_manifest(out, cache)
    n_copyleft = sum(1 for r in rows if COPYLEFT.search(r.get("license") or ""))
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
