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
    assert _parse(tmp_path, t) == [{"url": "https://ftp.gnu.org/gnu/readline/readline-8.3.tar.gz", "sha256": "fe53"}]


def test_rattler_nested_list(tmp_path):
    t = ("recipe:\n  package:\n    name: numpy\n  source:\n  - url: https://gh/numpy-2.5.5.tar.gz\n    sha256: 5cdd\n    patches:\n"
         "    - patches/0001.patch\n  build:\n    number: 1\n")
    assert _parse(tmp_path, t) == [{"url": "https://gh/numpy-2.5.5.tar.gz", "sha256": "5cdd"}]


def test_item_starting_with_another_key_and_several_sources(tmp_path):
    t = ("source:\n  - patches:\n      - p.diff\n    sha256: 324e\n    url:\n      - https://ftp.gnu.org/binutils-2.46.1.tar.bz2\n"
         "      - https://mirror/binutils.tar.bz2\n  - url: https://other/extra.tar.gz\n    sha256: 99\nbuild:\n")
    assert _parse(tmp_path, t) == [{"sha256": "324e", "url": "https://ftp.gnu.org/binutils-2.46.1.tar.bz2"},
                                   {"url": "https://other/extra.tar.gz", "sha256": "99"}]


def test_copyleft_detection():
    for lic in ("GPL-2.0-or-later", "LGPL-3.0-only", "AGPL-3.0", "EUPL-1.2", "MPL-2.0", "GPL-3.0-only WITH GCC-exception-3.1"):
        assert B.COPYLEFT.search(lic), lic
    for lic in ("MIT", "BSD-3-Clause", "Apache-2.0", "PostgreSQL", "PSF-2.0", ""):
        assert not B.COPYLEFT.search(lic), lic
