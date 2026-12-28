# TerraForge GIS documentation

TerraForge GIS is an open-source geographic information system for geology and geophysics. This is the home of
its documentation. Pages are grouped by what you want to do; each page opens with a one-line summary, and long
pages have a table of contents.

**New here?** Start with [Getting started](getting-started.md), a first session of about 30 minutes, then the
[user manual](user-manual.md).

## Getting started

| Page | What it covers |
|---|---|
| [Getting started](getting-started.md) | Install, explore the demo project and its guided tour, then build a first project of your own |
| [Installation](installation.md) | Desktop application, Docker Compose server, native installation, configuration variables |
| [Features](features.md) | Everything the application can do, area by area, with links to the detailed pages |

## User guide

| Page | What it covers |
|---|---|
| [User manual](user-manual.md) | Task-by-task guide: projects, data, the map, editing, processing, export, and every geology and geophysics workspace |
| [Geological mapping](geological-mapping.md) | Attribute schemas for geological objects, geological symbology, the structural analysis workspace |
| [Map layouts](map-layouts.md) | The print composer: map frame at a true scale, grid, legend, atlas, export to PDF, SVG and PNG |
| [Web services](web-services.md) | WMS, WMTS, WFS, OGC API and STAC: connecting, adding layers, importing data, credentials |

## Scientific reference

The [scientific reference](scientific/README.md) documents every method — conventions, equations, validation and
limitations — and summarises the validation of each in one table.

| Geology and drillholes | Geophysics | Terrain, rasters and point clouds |
|---|---|---|
| [Structural geology](scientific/structural-geology.md) | [Magnetics](scientific/magnetics.md) | [CRS and measurement](scientific/crs-and-measurement.md) |
| [Drillholes](scientific/drillholes.md) | [Gravity](scientific/gravity.md) | [Terrain derivatives](scientific/terrain-derivatives.md) |
| [Grade statistics](scientific/grade-statistics.md) | [Resistivity and IP](scientific/resistivity-ip.md) | [Raster tools](scientific/raster-tools.md) |
| [Variography](scientific/variography.md) | [Electromagnetics](scientific/electromagnetics.md) | [Point clouds](scientific/pointcloud.md) |
| [Block models by kriging](scientific/kriging.md) | [Radiometrics](scientific/radiometrics.md) | |
| [Cross-sections](scientific/cross-sections.md) | [Seismic](scientific/seismic.md) | |
| [3-D geological modelling](scientific/geomodel-3d.md) | | |

## Reference

| Page | What it covers |
|---|---|
| [Processing operations](processing-operations.md) | All processing operations with their inputs, parameters, outputs, references and limitations (generated from the code) |
| [Data formats](data-formats.md) | Formats that can be imported and exported, the engine for each, and what is tested |
| [Glossary](glossary.md) | Terms and abbreviations used in the interface and the documentation |

## Installation and operation

| Page | What it covers |
|---|---|
| [Operations guide](operations.md) | Running a server: deployment, TLS, accounts and roles, audit log, backups, upgrades, hardening |
| [Desktop application](desktop.md) | How the offline application works, its security model, bundled software, building and releasing |

## Developer reference

| Page | What it covers |
|---|---|
| [Architecture](architecture.md) | Components, data lifecycle and the key design decisions |
| [Development](development.md) | Development environment, repository layout, adding a processing operation |
| [HTTP API](api.md) | The API by area (the live OpenAPI description is at `/api/docs` on every instance) |
| [Database schema](database.md) | Tables and the migrations that introduced them |
| [Project file format](project-format.md) | The versioned `.tfproj.json` project file |
| [Contributing](../CONTRIBUTING.md) | How to propose changes, the test and validation requirements, documentation rules |

## Project

| Page | What it covers |
|---|---|
| [Changelog](../CHANGELOG.md) | Summary of every release, with links to the full [release notes](releases/) |
| [Feature status](../CHECKLIST.md) | What is implemented, partly implemented and not yet done, feature by feature |
| [Licensing](licensing.md) | Why Apache-2.0, the alternatives considered, obligations from dependencies |
| [Dependency licenses](dependency-licenses.md) | Licence of every installed package |
| [Third-party notices](../THIRD_PARTY_NOTICES.md) | Notices for bundled data and software |
| [Security policy](../SECURITY.md) | Supported versions, how to report a vulnerability, the security model |
| [Code of conduct](../CODE_OF_CONDUCT.md) | Expected behaviour in the project's spaces |
| [Support](../SUPPORT.md) | Where to ask questions and report problems |

## Conventions used in this documentation

- Menu paths are written **Menu ▸ Item**; dialog fields and buttons in *italics* or **bold** as they appear on screen.
- Every example dataset is **synthetic** and is labelled so; none of it is real field data.
- Units are SI unless a page states otherwise; angles are in degrees.
- The documentation describes the current version. What changed in each release is in the [changelog](../CHANGELOG.md).
- `python scripts/docs.py check` verifies links, anchors, page headers and tables of contents; CI runs it on every
  change.
