"""Safe file storage helpers (path-traversal protection, checksums)."""

from __future__ import annotations

import hashlib
import re
import shutil
import zipfile
from pathlib import Path

from ..config import get_settings

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class StorageError(ValueError):
    pass


def safe_filename(name: str) -> str:
    """Strip any directory component and unsafe characters from a filename."""
    base = Path(name.replace("\\", "/")).name
    base = _SAFE.sub("_", base).strip("._")
    if not base:
        raise StorageError("Invalid file name")
    return base[:200]


def resolve_inside(root: Path, *parts: str) -> Path:
    """Join ``parts`` to ``root`` and guarantee the result stays inside ``root``."""
    root = root.resolve()
    p = root.joinpath(*parts).resolve()
    if p != root and root not in p.parents:
        raise StorageError("Path escapes storage root")
    return p


def rel_to_data(p: Path) -> str:
    return str(p.resolve().relative_to(get_settings().data_dir))


def abs_from_data(rel: str) -> Path:
    return resolve_inside(get_settings().data_dir, rel)


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def sha256_paths(paths: list[Path]) -> str:
    """Combined checksum for multi-file sources (e.g. shapefile components)."""
    if len(paths) == 1:
        return sha256_file(paths[0])
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda x: x.name):
        h.update(p.name.encode())
        h.update(sha256_file(p).encode())
    return h.hexdigest()


def safe_extract_zip(zip_path: Path, dest: Path, max_total_bytes: int) -> list[Path]:
    """Extract a zip while rejecting traversal, symlinks and zip bombs."""
    out: list[Path] = []
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            # Reject symlinks (unix mode bits in external_attr)
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise StorageError(f"Symlink in archive rejected: {info.filename}")
            total += info.file_size
            if total > max_total_bytes:
                raise StorageError("Archive expands beyond the configured size limit")
            parts = [safe_filename(p) for p in Path(info.filename.replace("\\", "/")).parts if p not in ("", ".", "..")]
            if not parts:
                continue
            target = resolve_inside(dest, *parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            out.append(target)
    return out
