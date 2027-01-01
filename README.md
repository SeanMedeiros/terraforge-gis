<p align="center">
  <img src="frontend/public/logo.svg" width="120" height="120" alt="TerraForge GIS logo">
</p>

<h1 align="center">TerraForge GIS</h1>

<p align="center">
  <b>Open-source GIS for geology and geophysics</b><br>
  Mapping, drillholes, geostatistics, 3-D geological modelling and geophysical processing in one self-hosted application.
</p>

<p align="center">
  <a href="https://github.com/SeanMedeiros/terraforge-gis/releases/latest"><img src="https://img.shields.io/github/v/release/SeanMedeiros/terraforge-gis?label=release" alt="Latest release"></a>
  <a href="https://github.com/SeanMedeiros/terraforge-gis/actions/workflows/ci.yml"><img src="https://github.com/SeanMedeiros/terraforge-gis/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="https://doi.org/10.5281/zenodo.25308740"><img src="https://zenodo.org/badge/DOI/10.5281/zenodo.25308740.svg" alt="DOI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20Docker-lightgrey" alt="Platforms">
</p>

<p align="center">
  <a href="docs/README.md"><b>Documentation</b></a> ·
  <a href="docs/getting-started.md">Getting started</a> ·
  <a href="https://github.com/SeanMedeiros/terraforge-gis/releases/latest">Download</a> ·
  <a href="docs/features.md">Features</a> ·
  <a href="docs/scientific/README.md">Scientific reference</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="#citing">Cite</a>
</p>

![The demo project: synthetic geological map, drillholes and geophysical surveys](docs/img/demo-project.png)

## Overview

TerraForge GIS is a geographic information system built for the work of geological surveys, universities,
consultancies and exploration teams. It combines a complete GIS core — projects, data import, map, layers,
editing, coordinate systems, print layouts and OGC web services — with specialised workspaces for geological
mapping, structural geology, drillholes and resource estimation, cross-sections, 3-D implicit modelling, and the
main geophysical methods.

It runs as an **offline desktop application** on Windows, macOS and Linux, or as a **self-hosted multi-user
server** with Docker Compose. Everything is open source and built on open standards and mature scientific libraries
(PostGIS, GDAL, PROJ, SimPEG, GemPy). Your data stay on your own computers.

**Design principles**

- **Correct before convenient.** Every scientific method is tested against analytic solutions, published reference
  values or independent software, and its validation and limits are documented.
- **Nothing is guessed.** A missing CRS, unit or orientation convention stops the workflow with an explanation.
- **Raw data are never altered.** Originals are kept byte for byte with their checksums; processing writes new
  datasets.
- **Reproducible by design.** Every processing run records its parameters, software versions, inputs and outputs;
  the lineage of any result can be inspected and exported.

## Highlights

| Area | Capabilities |
|---|---|
| **GIS core** | Multi-format import with inspection and explicit CRS handling; layer tree, symbology and labels; vector editing with validation and audit log; true reprojection; print layouts with atlas; OGC WMS/WMTS/WFS, OGC API and STAC; works fully offline |
| **Geological mapping** | Configurable schemas for units, contacts, faults, folds and measurements; structural symbols; ICS chronostratigraphic colours; stereonets with Fisher, Bingham and Kamb statistics |
| **Drillholes and estimation** | Collar/survey/interval import, minimum-curvature desurvey, QC, LAS and DLIS logs; compositing; variography; ordinary, simple, indicator and co-kriging block models; change of support and uniform conditioning |
| **Sections and 3-D models** | Cross-sections with projected drillholes, apparent dips and interpretation; fence diagrams; 3-D implicit geological models (GemPy) with Monte Carlo uncertainty |
| **Geophysics** | Magnetics (QC, gridding, levelling, IGRF-14, RTP, derivatives, continuation); gravity (drift, Bouguer and terrain corrections); resistivity/IP (2.5-D, time-lapse and 3-D inversion); electromagnetics (FDEM/TDEM, 1-D and laterally constrained inversion, airborne systems, FDEM susceptibility); radiometrics (spectra to K, eU, eTh with NASVD); 2-D seismic with horizon picking and time–depth conversion |
| **Terrain and point clouds** | Hillshade, slope, aspect; raster calculator, contours, zonal and focal statistics, viewshed; lidar ground classification and DTM/DSM |
| **Server** | Accounts and project roles, audit log, Docker Compose deployment, verified backup and restore |

The complete list is in [Features](docs/features.md); the per-feature status, including what is not done yet, is
in [CHECKLIST.md](CHECKLIST.md).

## Screenshots

All screenshots show the bundled demo project. **Every dataset in it is synthetic**, generated by
`scripts/make_sample_data.py`.

| | |
|---|---|
| ![Map layout composer](docs/img/layout-composer.png) | ![Drillholes with downhole logs](docs/img/drillholes.png) |
| Map layout composer with grid, legend and scale | Drillholes, strip logs and interval data |
| ![Cross-section with interpretation](docs/img/cross-section.png) | ![3-D implicit geological model](docs/img/geomodel-3d.png) |
| Cross-section with interpretation (V.E. ×2) | 3-D implicit model: unit bases and a block slice (GemPy) |
| ![Magnetics: reduced-to-pole grid](docs/img/magnetics.png) | ![Gravity: complete Bouguer anomaly](docs/img/gravity.png) |
| Magnetics: reduced-to-pole grid and survey QC | Gravity: complete Bouguer anomaly and reduction summary |
| ![Resistivity inversion section](docs/img/resistivity.png) | ![Electromagnetics: TDEM apparent resistivity](docs/img/electromagnetics.png) |
| Resistivity: SimPEG inversion across a fault, low-coverage cells faded | Electromagnetics: TDEM apparent resistivity and a sounding curve |
| ![Radiometric ternary image](docs/img/radiometrics.png) | ![2-D seismic section](docs/img/seismic.png) |
| Radiometric ternary K–eTh–eU image | 2-D seismic line with band-pass and AGC display |
| ![Fence diagram in 3-D](docs/img/fence-diagram.png) | ![Lidar point cloud after ground classification](docs/img/pointcloud.png) |
| Fence diagram of cross-sections in 3-D | Lidar tile after ground classification |

## Installation

**Desktop application** (single user, offline). Download the installer for Windows, macOS (Apple silicon or
Intel) or Linux (.deb, AppImage) from the [latest release](https://github.com/SeanMedeiros/terraforge-gis/releases/latest).
It bundles its own database and runtime; nothing else needs to be installed. The installers are not code-signed
yet: the release notes explain how to open them.

**Server** (multi-user, self-hosted) with Docker Compose:

```bash
cp .env.example .env          # set POSTGRES_PASSWORD and the first administrator
docker compose up -d --build
# open http://localhost:8000 and sign in
```

A native installation (Python, Node, PostgreSQL/PostGIS) is also supported. See [Installation](docs/installation.md)
for all options and configuration, and the [operations guide](docs/operations.md) for TLS, accounts, backups and
upgrades.

**First steps.** On the start screen, choose **Build demo project**: the server imports the synthetic sample data
and runs every processing step for real (about 10–15 minutes), then opens the project with a **guided tour** of 27
steps. [Getting started](docs/getting-started.md) walks through a first session.

## Documentation

| Guide | Contents |
|---|---|
| [Getting started](docs/getting-started.md) | Install, explore the demo, build a first project |
| [User manual](docs/user-manual.md) | Every workspace, task by task |
| [Scientific reference](docs/scientific/README.md) | Methods, conventions, validation and limits |
| [Processing operations](docs/processing-operations.md) | Inputs, parameters and references of every operation |
| [Operations guide](docs/operations.md) | Deployment, accounts, backups, upgrades |
| [Developer reference](docs/README.md#developer-reference) | Architecture, API, database, project format |

The full index is in the [documentation home](docs/README.md).

## Quality and validation

Scientific results are tested against analytic solutions, published reference values and independent software,
with stated tolerances. A few examples:

- IGRF-14 matches the IAGA/BGS reference program to better than 0.02 nT at 81 points from 1900 to 2030.
- Potential-field operators reproduce analytic sphere fields to better than 0.2 %.
- The layered-earth EM kernel agrees with SimPEG to 1e-6; the airborne geometry and waveforms match closed-form
  and independently integrated references to 1e-3.
- Minimum-curvature desurvey reproduces analytic arcs; geodesic distances match reference arcs to 1 cm.

| Test suite | Command | Tests |
|---|---|---|
| Backend (real PostGIS) | `cd backend && pytest` | 679 |
| Frontend unit | `cd frontend && npm test` | 149 |
| Browser end-to-end | `pytest e2e/` | 35 workflows |
| Documentation | `python scripts/docs.py check` | links, anchors, page standard |

All suites run in CI on every change. The validation of each method is summarised in the
[scientific reference](docs/scientific/README.md).

## Project status

TerraForge GIS is in **beta (0.x)**. The features are implemented and tested, but the software has not yet been
used in production by third parties: check important results against independent software before relying on them.
Latest release: **[v0.61.0](https://github.com/SeanMedeiros/terraforge-gis/releases/tag/v0.61.0)**. What changed
in each release is in the [changelog](CHANGELOG.md).

## Contributing and support

Contributions are welcome — bug reports, scientific checks, documentation and code. Read
[CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and the rules for scientific code, and the
[code of conduct](CODE_OF_CONDUCT.md). For help, see [SUPPORT.md](SUPPORT.md). Report security problems privately
as described in [SECURITY.md](SECURITY.md).

## Citing

If you use TerraForge GIS in your work, please cite it. Every release from 0.41.0 on is archived on Zenodo with its
own DOI:

- **all versions** (always resolves to the latest): [10.5281/zenodo.25308740](https://doi.org/10.5281/zenodo.25308740);
- **each version** has its own, e.g. 0.60.0: [10.5281/zenodo.25868295](https://doi.org/10.5281/zenodo.25868295).
  Cite the DOI of the version you used; the Zenodo record lists the DOIs of all versions.

> Medeiros Souza, S. C. TerraForge GIS (version 0.60.0) [Computer software]. Zenodo.
> https://doi.org/10.5281/zenodo.25868295

Citation metadata is in [CITATION.cff](CITATION.cff); GitHub's *Cite this repository* button gives APA and BibTeX.
When publishing a result, also cite the original references of the methods used, listed in the
[scientific reference](docs/scientific/README.md).

## License

Copyright 2026 Sean Carlos Medeiros Souza. Licensed under the [Apache License 2.0](LICENSE); see also
[NOTICE](NOTICE), [licensing](docs/licensing.md) and [third-party notices](THIRD_PARTY_NOTICES.md). The sample data
are synthetic and released under CC0-1.0. The bundled IGRF-14 coefficients (IAGA) and the ICS chronostratigraphic
chart colours are licensed CC BY 4.0.
