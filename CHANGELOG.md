# Changelog

All notable changes to TerraForge GIS, newest first. Each entry summarises a release; the linked release notes
give the details, the validation and the limits. Versions follow [Semantic Versioning](https://semver.org/);
while the version is 0.x, minor versions may add features and patch versions fix defects. This file is generated
by `python scripts/docs.py changelog` from `docs/releases/`.

## [0.61.0](docs/releases/v0.61.0.md)

TerraForge GIS **0.61.0** converts interpreted seismic times to depth: horizons and two-way-time point layers, with a checkshot table, a linear velocity function, a constant velocity or a layer cake.

- Time–depth conversion

## [0.60.0](docs/releases/v0.60.0.md) — 2027-01-01

TerraForge GIS **0.60.0** adds horizon picking on 2-D seismic lines: seeds, manual picks and automatic tracking, with horizons stored as interpretations and exported as two-way-time points.

- Seismic horizon picking

## [0.59.0](docs/releases/v0.59.0.md) — 2026-12-31

TerraForge GIS **0.59.0** processes raw multichannel gamma-ray spectra into potassium, uranium and thorium concentrations, following the IAEA guidelines (IAEA-TECDOC-1363, chapter 5).

- Gamma-ray spectra → K, eU, eTh

## [0.58.0](docs/releases/v0.58.0.md) — 2026-12-29

TerraForge GIS **0.58.0** adds the inversion of magnetic susceptibility to the frequency-domain (FDEM) 1-D inversion, with a synthetic helicopter FDEM line to try it on.

- FDEM magnetic susceptibility

## [0.57.0](docs/releases/v0.57.0.md) — 2026-12-27

TerraForge GIS **0.57.0** adds a laterally constrained inversion (LCI) of electromagnetic soundings: the soundings of a line are inverted together, so that neighbouring models share their structure.

- Laterally constrained 1-D EM inversion

## [0.56.0](docs/releases/v0.56.0.md) — 2026-12-25

TerraForge GIS **0.56.0** adds the system geometry and transmitter waveform of airborne and offset-loop TDEM surveys to the 1-D inversion of electromagnetic soundings.

- Airborne and offset-loop TDEM in the 1-D inversion

## [0.55.0](docs/releases/v0.55.0.md) — 2026-12-25

TerraForge GIS **0.55.0** adds 3-D resistivity inversion of several survey lines and 1-D (layered-earth) inversion of electromagnetic soundings.

- 3-D resistivity inversion
- 1-D inversion of EM soundings

## [0.54.0](docs/releases/v0.54.0.md) — 2026-12-23

TerraForge GIS **0.54.0** adds time-lapse resistivity inversion: the change between two surveys of the same line.

- Time-lapse resistivity

## [0.53.0](docs/releases/v0.53.0.md) — 2026-12-22

TerraForge GIS **0.53.0** adds blocky resistivity models and the depth of investigation to the resistivity/IP inversion.

- Blocky resistivity models
- Depth of investigation

## [0.52.1](docs/releases/v0.52.1.md) — 2026-12-22

TerraForge GIS **0.52.1** shows the new logo on the start-up screen of the desktop application as well.

- Fixes

## [0.52.0](docs/releases/v0.52.0.md) — 2026-12-22

TerraForge GIS **0.52.0** adds collocated co-kriging: drillhole grades estimated with the help of a variable known at every block, such as a geophysical grid. It also introduces the new TerraForge logo.

- Collocated co-kriging
- New logo

## [0.51.0](docs/releases/v0.51.0.md) — 2026-12-22

TerraForge GIS **0.51.0** corrects indicator-kriging distributions to the size of selective mining units.

- SMU support for indicator kriging

## [0.50.1](docs/releases/v0.50.1.md) — 2026-12-21

TerraForge GIS **0.50.1** fixes uniform conditioning, which gave wrong results in 0.50.0 for skewed data.

- Uniform conditioning gave wrong results (0.50.0)
- Release build
- Fixes

## [0.50.0](docs/releases/v0.50.0.md) — 2026-12-21

TerraForge GIS **0.50.0** adds uniform conditioning: recoverable resources of selective mining units within each kriged panel.

- Uniform conditioning (local change of support)

## [0.49.0](docs/releases/v0.49.0.md) — 2026-12-21

TerraForge GIS **0.49.0** reads downhole logs in LAS 3.0 and DLIS, besides LAS 1.2 and 2.0.

- LAS 3.0 and DLIS downhole logs

## [0.48.0](docs/releases/v0.48.0.md) — 2026-12-21

TerraForge GIS **0.48.0** adds bulk edits of drillhole data, and the reverting of a hole to any earlier revision.

- Bulk edits
- Reverting to an earlier revision

## [0.47.1](docs/releases/v0.47.1.md) — 2026-12-20

TerraForge GIS **0.47.1** is the installable release of 0.47.0 (coregionalisation and co-kriging): the application is the same.

- Fixes

## [0.47.0](docs/releases/v0.47.0.md) — 2026-12-20

TerraForge GIS **0.47.0** adds co-kriging to resource estimation from drillholes: two assays modelled together, and block models that show how much the second assay improves the estimate of the first.

- Coregionalisation
- Co-kriging
- Demo project

## [0.46.0](docs/releases/v0.46.0.md) — 2026-12-19

TerraForge GIS **0.46.0** adds indicator kriging to resource estimation from drillholes: indicator variograms at any threshold, and block models giving the share of each block above every threshold.

- Indicator variograms
- Indicator kriging
- Demo project

## [0.45.0](docs/releases/v0.45.0.md) — 2026-12-19

TerraForge GIS **0.45.0** extends resource estimation from drillholes: declustering of clustered samples, octant search in block kriging, and the expected grade–tonnage of blocks of a chosen size (change of support).

- Declustering
- Octant search
- Grade–tonnage of blocks (change of support)
- Demo project

## [0.44.0](docs/releases/v0.44.0.md) — 2026-12-18

TerraForge GIS **0.44.0** puts geological sections in 3-D: several sections can be seen together as a fence diagram, and the 3-D geological model viewer can show the sections inside the model.

- Fence diagrams
- Sections in the 3-D model
- Demo project

## [0.43.0](docs/releases/v0.43.0.md) — 2026-12-18

TerraForge GIS **0.43.0** completes the web-service client: large WFS layers are downloaded page by page, services that need a password or a key can be used without the secret ever reaching the browser or the project file, vector tiles are drawn, and WMTS layers on any tile grid — geographic, or a national projection — are reprojected to the map.

- WFS paging
- Authenticated services
- Vector tiles
- WMTS on any tile grid
- Fixes

## [0.42.1](docs/releases/v0.42.1.md) — 2026-12-17

TerraForge GIS **0.42.1** is a fix release for 0.42.0. It fixes the 3-D geological model, and therefore the demo project, on computers with more than one user account (Linux and macOS).

- 3-D geological model on computers with several users
- Release builds
- Citation
- Fixes

## [0.42.0](docs/releases/v0.42.0.md) — 2026-12-17

TerraForge GIS **0.42.0** adds a **demo project built inside the application**, with a guided tour of everything it can do.

- Demo project, from the start screen
- Guided tour

## [0.41.0](docs/releases/v0.41.0.md) — 2026-12-16

TerraForge GIS **0.41.0** adds kriging of survey data, with a kriging standard-deviation grid, and minimum-curvature gridding above one million nodes. It is the first release archived on Zenodo with a DOI.

- Kriging of survey data
- Minimum curvature above one million nodes
- Citation
- Fixes

## [0.40.0](docs/releases/v0.40.0.md) — 2026-12-16

TerraForge GIS **0.40.0** completes gravity reduction (geoid model and indirect effect, ocean tide loading, marine and airborne surveys) and adds Bingham statistics to the stereonet.

- Geoid model and the indirect effect
- Ocean tide loading
- Marine and airborne surveys
- Bingham statistics on the stereonet
- Fixes

## [0.39.0](docs/releases/v0.39.0.md) — 2026-12-16

TerraForge GIS **0.39.0** adds five raster tools: focal statistics, polygonise, mosaic, histogram matching and viewshed.

- Focal (neighbourhood) statistics
- Polygonise
- Mosaic
- Histogram matching
- Viewshed

## [0.38.0](docs/releases/v0.38.0.md) — 2026-12-16

TerraForge GIS **0.38.0** lets you compare cross-sections side by side and check their ties.

- Compare cross-sections
- Fixes

## [0.37.0](docs/releases/v0.37.0.md) — 2026-12-16

TerraForge GIS **0.37.0** adds the Earth tide correction to relative gravity surveys.

- Earth tide for relative gravity readings
- Fixes

## [0.36.0](docs/releases/v0.36.0.md) — 2026-12-15

TerraForge GIS **0.36.0** extends the Identify tool to tiled web map (WMTS) layers.

- Identify on WMTS layers

## [0.35.0](docs/releases/v0.35.0.md) — 2026-12-15

TerraForge GIS **0.35.0** carries the gravity terrain correction out to 166.7 km with a regional terrain model, completing the reduction recommended by Hinze et al. (2005) together with the spherical cap added in 0.34.

- Regional terrain correction to 166.7 km

## [0.34.0](docs/releases/v0.34.0.md) — 2026-12-15

TerraForge GIS **0.34.0** adds the spherical-cap Bouguer correction (slab + Bullard B) to the gravity reduction.

- Spherical-cap Bouguer correction (Bullard B)

## [0.33.0](docs/releases/v0.33.0.md) — 2026-12-14

TerraForge GIS **0.33.0** adds level-to-drape continuation: a magnetic or gravity grid observed on a level surface can be brought to a drape surface that follows the terrain.

- Level-to-drape continuation (equivalent sources)

## [0.32.0](docs/releases/v0.32.0.md) — 2026-12-13

TerraForge GIS **0.32.0** lets the Identify tool query web map (WMS) layers: a click shows the attributes the service returns for that point.

- Identify on WMS layers (GetFeatureInfo)

## [0.31.0](docs/releases/v0.31.0.md) — 2026-12-13

TerraForge GIS **0.31.0** corrects the gravity terrain correction. **Complete Bouguer anomalies computed with earlier versions should be recomputed**, especially where stations sit on slopes.

- Terrain correction: fixed near the station

## [0.30.0](docs/releases/v0.30.0.md) — 2026-12-07

TerraForge GIS **0.30.0** lets the diurnal correction use a distant base station: the survey may see the variation of the geomagnetic field later (or earlier) than the base records it, and with a different amplitude.

- Distant base station in the diurnal correction

## [0.29.0](docs/releases/v0.29.0.md) — 2026-12-04

TerraForge GIS **0.29.0** adds two steps to magnetic and gravity processing: continuation of draped surveys to a level surface, and cleaning of the base-station record before the diurnal correction.

- Drape to level (equivalent sources)
- Cleaning the base-station record

## [0.28.0](docs/releases/v0.28.0.md) — 2026-12-04

TerraForge GIS **0.28.0** adds a multi-page **atlas** to map layouts, and checks every desktop build by installing and opening it on Windows, macOS and Linux. It includes the 0.27.1 fix for the Linux and macOS installers.

- Atlas: one map page per feature
- Desktop builds tested as installed

## [0.27.1](docs/releases/v0.27.1.md) — 2026-12-03

TerraForge GIS **0.27.1** fixes the desktop installers for **Linux and macOS**: from 0.22.0 to 0.27.0 the installed application could not create its database. Please update. On Windows the database was not affected (its PostgreSQL build can be moved); the GDAL and PROJ settings below now apply there too. This release changes nothing else.

- Fixes

## [0.27.0](docs/releases/v0.27.0.md) — 2026-12-03

TerraForge GIS **0.27.0** adds map views side by side, labels from attributes, a location map with its own layers, and heading and lag corrections for magnetic line surveys.

- Map views side by side
- Labels from attributes
- Location map with its own layers
- Heading and lag corrections (magnetics)

## [0.26.0](docs/releases/v0.26.0.md) — 2026-12-03

TerraForge GIS **0.26.0** applies micro-levelling to the line data, adds a location (inset) map and alignment guides to map layouts, colours geological units from the ICS International Chronostratigraphic Chart, and draws overturned bedding with its own symbol.

- Micro-levelling applied to the line data
- Map layouts: location map and alignment guides
- ICS chronostratigraphic colours
- Overturned bedding

## [0.25.0](docs/releases/v0.25.0.md) — 2026-12-03

TerraForge GIS **0.25.0** adds micro-levelling of gridded line surveys and extends minimum-curvature gridding from 400 000 to 1 000 000 grid nodes. The installers now also carry TerraForge's own licence and notices.

- Micro-levelling (decorrugation)
- Minimum curvature up to 1 000 000 nodes
- Fixes

## [0.24.0](docs/releases/v0.24.0.md) — 2026-12-03

TerraForge GIS **0.24.0** computes the International Geomagnetic Reference Field (IGRF-14): the field direction for reduction to the pole is no longer typed in by hand, and the IGRF can be removed from total-field surveys. It also fixes a race in the feature attribute form that could lose the first value typed.

- IGRF-14
- Fixes

## [0.23.0](docs/releases/v0.23.0.md) — 2026-12-01

TerraForge GIS **0.23.0** adds web services (OGC and STAC), minimum-curvature gridding, and diurnal correction and tie-line levelling of airborne surveys. It also fixes a bug that could put QC-flagged records into grids made from the Geophysics panel; **if you gridded surveys with 0.22.0, read "Fixed" in the release notes.**

- Web services: OGC and STAC
- Minimum-curvature gridding with tension
- Diurnal correction and tie-line levelling
- Fixes

## [0.22.0](docs/releases/v0.22.0.md) — 2026-12-01

First public release of **TerraForge GIS**, an open-source (Apache-2.0) GIS for geology and geophysics. It runs as a desktop application (Windows, macOS, Linux) with its own private PostgreSQL/PostGIS database, or as a self-hosted multi-user server (Docker Compose).
