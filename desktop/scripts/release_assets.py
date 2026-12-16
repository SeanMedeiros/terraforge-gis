#!/usr/bin/env python3
"""Assemble the assets of a GitHub release from the desktop build artifacts.

    python desktop/scripts/release_assets.py check --version 0.23.0
    python desktop/scripts/release_assets.py sources --manifests manifests --out sources
    python desktop/scripts/release_assets.py assemble --version 0.23.0 --installers dist --sources sources --out release

`check` verifies that every version string in the repository equals the tag and that release notes exist.
`sources` downloads, for each platform manifest (manifests/<platform>/bundled-packages.json written by build_env.py),
the source archives of its copyleft components (shared archives are fetched once).
`assemble` copies the installers under uniform names, merges the copyleft source archives collected on each platform
(identical files are stored once; the same file name with different content is an error), refuses to continue if any
copyleft component has no source archive, and writes SHA256SUMS. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parents[2]
GITHUB_ASSET_LIMIT = 2 * 1024**3  # bytes per release asset
# Installer kinds expected from the Desktop workflow matrix (Linux deb + AppImage, Windows NSIS, macOS arm64 + x64).
EXPECTED = {".deb": 1, ".AppImage": 1, ".exe": 1, ".dmg": 2}


def version_strings(root: Path) -> dict[str, str]:
    out = {
        "desktop/src-tauri/tauri.conf.json": json.loads((root / "desktop/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["version"],
        "desktop/package.json": json.loads((root / "desktop/package.json").read_text(encoding="utf-8"))["version"],
        "desktop/src-tauri/Cargo.toml": tomllib.loads((root / "desktop/src-tauri/Cargo.toml").read_text(encoding="utf-8"))["package"]["version"],
        "backend/pyproject.toml": tomllib.loads((root / "backend/pyproject.toml").read_text(encoding="utf-8"))["project"]["version"],
    }
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', (root / "backend/terraforge/__init__.py").read_text(encoding="utf-8"), re.MULTILINE)
    out["backend/terraforge/__init__.py"] = m.group(1) if m else "?"
    # Citation metadata (GitHub "Cite this repository"; Zenodo takes the version from the tag).
    m = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', (root / "CITATION.cff").read_text(encoding="utf-8"), re.MULTILINE)
    out["CITATION.cff"] = m.group(1) if m else "?"
    return out


def check_version(root: Path, version: str) -> list[str]:
    errors = [f"{f}: {v} (tag says {version})" for f, v in version_strings(root).items() if v != version]
    if not (root / "docs" / "releases" / f"v{version}.md").exists():
        errors.append(f"docs/releases/v{version}.md is missing")
    return errors


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def installer_name(p: Path, version: str) -> str:
    """Uniform asset name: TerraForge-GIS_<version>_<arch-and-kind>, with no spaces (GitHub would rewrite them)."""
    name = p.name.replace(" ", "-")
    if not name.startswith("TerraForge-GIS"):
        raise SystemExit(f"Unexpected installer name: {p.name}")
    if f"_{version}_" not in name:
        raise SystemExit(f"Installer {p.name} does not carry version {version}")
    return name


def collect_installers(src: Path, out: Path, version: str) -> list[Path]:
    found: dict[str, list[Path]] = {k: [] for k in EXPECTED}
    for p in sorted(src.rglob("*")):
        if p.is_file() and p.suffix in EXPECTED:
            found[p.suffix].append(p)
    wrong = {k: len(v) for k, v in found.items() if len(v) != EXPECTED[k]}
    if wrong:
        raise SystemExit(f"Installer count mismatch {wrong}, expected {EXPECTED}")
    copied = []
    for p in (q for v in found.values() for q in v):
        dest = out / installer_name(p, version)
        if dest.exists():
            raise SystemExit(f"Two installers map to {dest.name}")
        shutil.copy2(p, dest)
        copied.append(dest)
    return copied


def merge_sources(src: Path, staging: Path) -> list[dict]:
    """src/<platform>/{SOURCES.json, bundled-packages.json, archives...} -> staging (deduplicated); merged index."""
    merged: dict[tuple, dict] = {}
    hashes: dict[str, str] = {}
    platforms = sorted(d for d in src.iterdir() if (d / "SOURCES.json").exists())
    if not platforms:
        raise SystemExit(f"No SOURCES.json under {src}")
    (staging / "manifests").mkdir(parents=True, exist_ok=True)
    for d in platforms:
        plat = d.name.removeprefix("sources-")
        if (d / "bundled-packages.json").exists():
            shutil.copy2(d / "bundled-packages.json", staging / "manifests" / f"bundled-packages-{plat}.json")
        for e in json.loads((d / "SOURCES.json").read_text(encoding="utf-8")):
            key = (e["name"], e["version"])
            m = merged.setdefault(key, {**{k: e[k] for k in ("name", "version", "license")}, "files": [], "platforms": []})
            m["platforms"].append(plat)
            for f in e["files"]:
                h = _sha256(d / f["file"])
                if h != f["sha256"]:
                    raise SystemExit(f"{d.name}/{f['file']}: content does not match its recorded sha256")
                if f["file"] in hashes:
                    if hashes[f["file"]] != h:
                        raise SystemExit(f"{f['file']} differs between platforms")
                else:
                    hashes[f["file"]] = h
                    shutil.copy2(d / f["file"], staging / f["file"])
                if f["file"] not in {x["file"] for x in m["files"]}:
                    m["files"].append(f)
    index = sorted(merged.values(), key=lambda e: (e["name"].lower(), e["version"]))
    missing = [f"{e['name']} {e['version']} ({e['license']})" for e in index if not e["files"]]
    if missing:
        raise SystemExit("Copyleft components without a source archive (fix before releasing):\n  " + "\n  ".join(missing))
    (staging / "SOURCES.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    lines = ["# Source code of the copyleft components bundled with the TerraForge GIS desktop installers", "",
             "Each archive is the unmodified upstream source of a component used, unmodified, by the installers of this",
             "release (platforms in brackets). Licence texts are inside each archive and in the installed application",
             "(`share/terraforge/licenses/`). Complete per-platform package lists: `manifests/`.", "",
             "| Component | Version | Licence | Archive | Platforms |", "|---|---|---|---|---|"]
    for e in index:
        lines.append(f"| {e['name']} | {e['version']} | {e['license']} | {', '.join(f['file'] for f in e['files'])} | "
                     f"{', '.join(sorted(e['platforms']))} |")
    (staging / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return index


def _build_env():
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_env", ROOT / "desktop" / "scripts" / "build_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def collect_sources(manifests: Path, out: Path) -> dict[str, list[dict]]:
    """manifests/<platform>/bundled-packages.json -> out/<platform>/{SOURCES.json, bundled-packages.json, archives}."""
    be = _build_env()
    cache = out / ".cache"
    result = {}
    plats = sorted(d for d in manifests.iterdir() if (d / "bundled-packages.json").exists())
    if not plats:
        raise SystemExit(f"No bundled-packages.json under {manifests}")
    for d in plats:
        plat = d.name.removeprefix("manifest-")
        dest = out / f"sources-{plat}"
        dest.mkdir(parents=True, exist_ok=True)
        rows = json.loads((d / "bundled-packages.json").read_text(encoding="utf-8"))
        shutil.copy2(d / "bundled-packages.json", dest / "bundled-packages.json")
        print(f"== {plat}: {len(rows)} packages")
        result[plat] = be.download_copyleft_sources(rows, dest, cache=cache)
    shutil.rmtree(cache, ignore_errors=True)
    failed = [f"{plat}: {e['name']} {e['version']} ({e['license']})" + "".join(f"\n    {x}" for x in e.get("errors", []))
              for plat, idx in result.items() for e in idx if e["missing"]]
    if failed:
        raise SystemExit("Copyleft components without a source archive:\n  " + "\n  ".join(failed))
    return result


def assemble(installers: Path, sources: Path, out: Path, version: str) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    assets = collect_installers(installers, out, version)
    staging = out.parent / f".sources-{version}"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    index = merge_sources(sources, staging)
    tar_path = out / f"TerraForge-GIS_{version}_third-party-sources.tar"
    with tarfile.open(tar_path, "w") as t:  # members are already compressed archives
        t.add(staging, arcname=f"TerraForge-GIS_{version}_third-party-sources")
    shutil.rmtree(staging)
    assets.append(tar_path)
    too_big = [a.name for a in assets if a.stat().st_size >= GITHUB_ASSET_LIMIT]
    if too_big:
        raise SystemExit(f"Assets over the GitHub 2 GiB limit: {too_big}")
    sums = out / "SHA256SUMS"
    sums.write_text("".join(f"{_sha256(a)}  {a.name}\n" for a in sorted(assets)), encoding="utf-8")
    assets.append(sums)
    print(f"{len(assets)} assets, {len(index)} copyleft components with sources, "
          f"{sum(a.stat().st_size for a in assets) / 1e9:.2f} GB")
    return assets


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--version", required=True)
    so = sub.add_parser("sources")
    so.add_argument("--manifests", required=True)
    so.add_argument("--out", required=True)
    s = sub.add_parser("assemble")
    s.add_argument("--version", required=True)
    s.add_argument("--installers", required=True)
    s.add_argument("--sources", required=True)
    s.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "sources":
        collect_sources(Path(a.manifests), Path(a.out))
        return 0
    version = a.version.removeprefix("v")
    if a.cmd == "check":
        errors = check_version(ROOT, version)
        for e in errors:
            print("Version mismatch:", e, file=sys.stderr)
        return 1 if errors else 0
    assemble(Path(a.installers), Path(a.sources), Path(a.out), version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
