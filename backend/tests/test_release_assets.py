"""Release assembly: version consistency, installer naming, deduplicated copyleft sources, checksums."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("release_assets", ROOT / "desktop" / "scripts" / "release_assets.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

V = "9.9.9"


def test_repository_versions_agree():
    versions = set(R.version_strings(ROOT).values())
    assert len(versions) == 1, R.version_strings(ROOT)
    assert R.check_version(ROOT, versions.pop()) == []  # release notes exist for the current version
    assert R.check_version(ROOT, "0.0.1")


def _platform(src: Path, plat: str, entries: list[tuple[str, str, bytes | None]]) -> None:
    d = src / f"sources-{plat}"
    d.mkdir(parents=True)
    index = []
    for name, lic, payload in entries:
        files = []
        if payload is not None:
            fn = f"{name}-1.0-{name}-1.0.tar.gz"
            (d / fn).write_bytes(payload)
            files.append({"file": fn, "url": f"https://x/{fn}", "sha256": hashlib.sha256(payload).hexdigest()})
        index.append({"name": name, "version": "1.0", "license": lic, "files": files, "missing": not files})
    (d / "SOURCES.json").write_text(json.dumps(index))
    (d / "bundled-packages.json").write_text("[]")


def _installers(d: Path) -> None:
    d.mkdir(parents=True)
    for n in (f"TerraForge GIS_{V}_amd64.deb", f"TerraForge GIS_{V}_amd64.AppImage", f"TerraForge GIS_{V}_x64-setup.exe",
              f"TerraForge GIS_{V}_arm64.dmg", f"TerraForge GIS_{V}_x86_64.dmg"):
        (d / n).write_bytes(n.encode())


def test_assemble_dedupes_sources_and_writes_checksums(tmp_path):
    _installers(tmp_path / "dist")
    _platform(tmp_path / "src", "Linux-X64", [("geos", "LGPL-2.1", b"geos"), ("readline", "GPL-3.0", b"rl")])
    _platform(tmp_path / "src", "macOS-ARM64", [("geos", "LGPL-2.1", b"geos")])
    assets = R.assemble(tmp_path / "dist", tmp_path / "src", tmp_path / "out", V)
    names = sorted(a.name for a in assets)
    assert f"TerraForge-GIS_{V}_x64-setup.exe" in names and f"TerraForge-GIS_{V}_arm64.dmg" in names
    assert not any(" " in n for n in names) and len(names) == 7
    sums = (tmp_path / "out" / "SHA256SUMS").read_text().splitlines()
    assert len(sums) == 6
    for line in sums:
        h, n = line.split("  ")
        assert hashlib.sha256((tmp_path / "out" / n).read_bytes()).hexdigest() == h
    with tarfile.open(tmp_path / "out" / f"TerraForge-GIS_{V}_third-party-sources.tar") as t:
        members = {m.name.split("/", 1)[1] for m in t.getmembers() if "/" in m.name}
        idx = json.load(t.extractfile(f"TerraForge-GIS_{V}_third-party-sources/SOURCES.json"))
    assert {"geos-1.0-geos-1.0.tar.gz", "readline-1.0-readline-1.0.tar.gz", "README.md",
            "manifests/bundled-packages-Linux-X64.json"} <= members
    geos = next(e for e in idx if e["name"] == "geos")
    assert geos["platforms"] == ["Linux-X64", "macOS-ARM64"] and len(geos["files"]) == 1


def test_assemble_refuses_missing_or_conflicting_sources(tmp_path):
    _installers(tmp_path / "dist")
    _platform(tmp_path / "a", "Linux-X64", [("nosrc", "GPL-2.0", None)])
    with pytest.raises(SystemExit, match="without a source archive"):
        R.assemble(tmp_path / "dist", tmp_path / "a", tmp_path / "out1", V)
    _platform(tmp_path / "b", "Linux-X64", [("geos", "LGPL-2.1", b"one")])
    _platform(tmp_path / "b", "Windows-X64", [("geos", "LGPL-2.1", b"two")])
    with pytest.raises(SystemExit, match="differs between platforms"):
        R.assemble(tmp_path / "dist", tmp_path / "b", tmp_path / "out2", V)


def test_installer_set_and_names_are_checked(tmp_path):
    _installers(tmp_path / "dist")
    (tmp_path / "dist" / f"TerraForge GIS_{V}_x86_64.dmg").unlink()
    with pytest.raises(SystemExit, match="count mismatch"):
        R.collect_installers(tmp_path / "dist", tmp_path / "o", V)
    with pytest.raises(SystemExit, match="version"):
        R.installer_name(Path("TerraForge GIS_0.1.0_amd64.deb"), V)


def test_collect_sources_fetches_shared_archives_once(tmp_path, monkeypatch):
    be = R._build_env()
    calls = []

    def fake_download(url, target):
        calls.append(url)
        Path(target).write_bytes(url.encode())

    monkeypatch.setattr(be, "download", fake_download)
    monkeypatch.setattr(R, "_build_env", lambda: be)
    geos = {"name": "geos", "version": "3.14.1", "license": "LGPL-2.1-only", "channel": "conda-forge",
            "sources": [{"url": "https://download.osgeo.org/geos/geos-3.14.1.tar.bz2"}]}
    mit = {"name": "proj", "version": "9", "license": "MIT", "channel": "conda-forge", "sources": [{"url": "https://x/p.tgz"}]}
    for plat, rows in (("manifest-Linux-X64", [geos, mit]), ("manifest-macOS-ARM64", [geos])):
        (tmp_path / "m" / plat).mkdir(parents=True)
        (tmp_path / "m" / plat / "bundled-packages.json").write_text(json.dumps(rows))
    res = R.collect_sources(tmp_path / "m", tmp_path / "s")
    assert calls == ["https://download.osgeo.org/geos/geos-3.14.1.tar.bz2"]  # once, MIT package skipped
    assert set(res) == {"Linux-X64", "macOS-ARM64"}
    for plat in res:
        d = tmp_path / "s" / f"sources-{plat}"
        assert (d / "SOURCES.json").exists() and (d / "bundled-packages.json").exists()
        assert (d / "geos-3.14.1-geos-3.14.1.tar.bz2").exists()
    assert not (tmp_path / "s" / ".cache").exists()
