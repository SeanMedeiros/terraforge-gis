# Licensing decision

<!-- docs-header -->
[Documentation](README.md) › Project

> Why TerraForge GIS is licensed under Apache-2.0, the alternatives considered, and the obligations that come with its dependencies.
<!-- /docs-header -->

**TerraForge GIS is licensed under the Apache License, Version 2.0** (`LICENSE`, `NOTICE`).

The licence was changed from AGPL-3.0-or-later to Apache-2.0 on 2026-11-30, before the first public release.

## Why Apache-2.0

- **Adoption.** Geological surveys, universities, consulting firms and mining companies can use, modify, embed and
  redistribute TerraForge, including in their own products, without copyleft obligations.
- **Patent grant.** §3 gives users an express patent licence from every contributor, and terminates it for anyone
  who sues over patents in the work. MIT and BSD have no such clause.
- **Contributions** are accepted under the same licence (inbound = outbound, §5). No separate agreement is needed.
- **Authorship of AI-assisted code.** Parts of the code were written with an AI assistant, and the extent of
  copyright protection for such code is unsettled (e.g. US Copyright Office, *Copyright and Artificial
  Intelligence, Part 2*, 2025; Brazilian Law 9.610/1998 art. 11). A permissive licence does not depend on
  enforcing restrictions, so it is the least affected by that uncertainty.

**Trade-off accepted:** third parties may build closed products or hosted services on TerraForge. Users' control
over their data is protected by the architecture instead (self-hosted, local processing, no external services
without consent), not by the licence.

## Alternatives considered

| Licence | Assessment |
|---|---|
| AGPL-3.0 | Covers network use, but deters adoption by many organisations, and its copyleft relies on copyright that may be partly uncertain for AI-assisted code. Used until 2026-11-30. |
| GPL-3.0 | Copyleft on distribution only; same adoption concerns. |
| GPL-2.0-only | Not suitable: Apache-2.0 dependencies are generally considered incompatible with GPL-2.0-only. |
| MIT / BSD | Permissive like Apache-2.0, but no patent grant. |

## Dependency compatibility and obligations

See `dependency-licenses.md`, generated from the installed packages. No dependency imposes strong copyleft on
TerraForge's own code:

| Dependency | Licence | How it is used | Obligation |
|---|---|---|---|
| Most packages | MIT, BSD, ISC, Apache-2.0, PSF | Imported libraries | Keep their notices (and Apache `NOTICE` files) |
| psycopg, segyio, GEOS | LGPL | Dynamically loaded | Keep notices; users must be able to replace them (true for Python imports and shared libraries) |
| certifi | MPL-2.0 | Imported unmodified | Keep notices; file-level copyleft only if modified |
| **GemPy 2026.0.3, gempy_engine 2026.0.3.post1** | **EUPL-1.2** | Imported as unmodified libraries | Keep notices. If GemPy itself is modified and distributed, those modifications fall under the EUPL (or a licence in its Appendix). TerraForge's own code stays Apache-2.0 |
| PostGIS | GPL-2.0-or-later | Separate PostgreSQL server, accessed over SQL | None for TerraForge's code |

**Distribution of binaries.** The source repository and Dockerfile carry no extra obligations. If a pre-built
**Docker image** is distributed, it contains GPL/LGPL binaries (PostGIS, Debian packages, GDAL components). Whoever
distributes it must also offer the corresponding source of those components.

## Candidate future dependencies

Checked before adoption:

| Library | Licence | Note |
|---|---|---|
| pyGIMLi | Apache-2.0 | permissive |
| SimPEG | MIT | permissive |
| ObsPy | LGPL-3.0 | keep as a dynamically imported library |
| PyVista / VTK | MIT / BSD-3 | permissive |
| PDAL | BSD | permissive |
| Tauri (desktop) | MIT / Apache-2.0 | permissive |

## Trademark

The licence does not grant rights to the name "TerraForge" (Apache-2.0 §6).
