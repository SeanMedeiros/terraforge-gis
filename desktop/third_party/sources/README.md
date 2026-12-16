# Mirrored source archives

Unmodified upstream source archives of copyleft components bundled with the Windows installer, kept here because
their only upstream host has failed a release build. The release job downloads each archive from upstream first and
uses these copies (`repo:` mirrors in `desktop/scripts/build_env.py`) only when upstream and the other mirrors fail.
Every copy is checked against a pinned SHA-256 before use.

| File | Component | Licence | Upstream | SHA-256 | Cross-checked against |
|---|---|---|---|---|---|
| `jbigkit-2.1.tar.gz` | JBIG-KIT 2.1 (libjbig, in the OSGeo libtiff build) | GPL-2.0-or-later (text inside the archive) | https://www.cl.cam.ac.uk/~mgk25/jbigkit/download/jbigkit-2.1.tar.gz | `de7106b6bfaf495d6865c7dd7ac6ca1381bd12e0d81405ea81e7f2167263d932` | FreeBSD port `graphics/jbigkit` distinfo (same SHA-256, 438 710 bytes); Debian/Ubuntu `jbigkit_2.1.orig.tar.gz` (same SHA-256) |
