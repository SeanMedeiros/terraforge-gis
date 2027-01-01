# Features

<!-- docs-header -->
[Documentation](README.md) › Getting started

> Everything TerraForge GIS can do today, area by area, with a link to the page that documents each part. The per-feature status, including what is not done yet, is in [CHECKLIST.md](../CHECKLIST.md).
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Projects and data](#projects-and-data)
- [Map and layers](#map-and-layers)
- [Analysis and editing](#analysis-and-editing)
- [Geology](#geology)
- [Geophysics](#geophysics)
- [Terrain, rasters and point clouds](#terrain-rasters-and-point-clouds)
- [Server and operations](#server-and-operations)
<!-- /toc -->

Every scientific method listed here is covered by tests that check numbers against analytic solutions, published
references or independent software; the [scientific reference](scientific/README.md) gives the validation of each.

## Projects and data

### Projects

Create, open, save, autosave with crash recovery, validate (including source checksums), duplicate, export/import a versioned project file (`.tfproj.json`, which holds references to data, not the data itself).

*See:* [User manual, 1. Projects](user-manual.md#1-projects)

### Data import wizard

GeoPackage (multi-layer), Shapefile (loose files or .zip), GeoJSON, KML, GPX, GML, FlatGeobuf, CSV/XYZ point tables, GeoTIFF/COG, ASCII grid and other GDAL rasters.

- Files are inspected before import (format, CRS, fields, preview).
- Originals are preserved byte for byte with a SHA-256 checksum.
- A missing CRS is **never guessed**: you must declare it, and the declaration is recorded in provenance.

*See:* [Supported data formats](data-formats.md)

### Export

GeoPackage, GeoJSON (RFC 7946), FlatGeobuf, Shapefile (.zip, with a field-name mapping file so truncated names are never lost silently), CSV+WKT, and COG GeoTIFF.

*See:* [User manual, 8. Exporting](user-manual.md#8-exporting)

### Web services

OGC WMS, WMTS, WFS, OGC API (Features, Tiles, Maps) and STAC. A browser lists the layers from the capabilities. Layers can be added to the map; features and STAC assets can be imported with provenance. WFS 2.0 downloads are paged. Vector tiles (MVT) are drawn per source layer. WMTS layers on other tile grids (geographic or national projections) are reprojected to Web Mercator by the server. Authenticated services use credentials stored encrypted on the server, never in the browser or the project file. Plain XYZ tiles are also supported. All of this is optional; the application works fully offline.

*See:* [Web services: OGC and STAC](web-services.md)

## Map and layers

### Map canvas

Pan, zoom, rotation, north arrow, scale bar, editable scale (1:N), cursor coordinates in decimal degrees, DMS or any EPSG CRS, previous/next extent history, spatial bookmarks.

*See:* [User manual, 3. Navigating](user-manual.md#3-navigating)

### Layers

A tree with groups, drag-and-drop ordering, visibility, opacity and rename. Vector symbology can be single symbol, categorized or graduated. Raster rendering can be pseudocolor with 15 ramps and a 2–98 % or min–max stretch, or an RGB composite. You can also filter by attribute, and view metadata, statistics, histograms and provenance.

*See:* [User manual, 4. Layers](user-manual.md#4-layers)

### Labels

From any attribute (size, colour, halo, decimals, scale limit), drawn offline from local fonts.

*See:* [User manual, 4. Layers](user-manual.md#4-layers)

### Map views

Up to three additional map views beside the main one, each with its own layers, linked, sharing the centre or independent.

*See:* [User manual, 3. Navigating](user-manual.md#3-navigating)

### Tiles

Mapbox Vector Tiles straight from PostGIS, and raster XYZ tiles rendered from Cloud-Optimized GeoTIFFs with explicit overview selection.

*See:* [Architecture](architecture.md)

## Analysis and editing

### Identify

(vector attributes, raster pixel values and WMS/WMTS `GetFeatureInfo`), **select** (click, Shift+click, box), **attribute table** (paging, sorting, filtering, selection sync, zoom to selection).

*See:* [User manual, 5. Inspecting](user-manual.md#5-inspecting)

### Measurement

Geodesic distance and area on the WGS 84 ellipsoid (Karney's algorithms).

*See:* [Coordinate reference systems and measurement](scientific/crs-and-measurement.md)

### Vector editing

Create points, lines and polygons; drag vertices, insert and delete them; snap to vertices; delete features; edit typed attributes; add fields; undo and redo.

- Geometry validity and geometry type are checked on the server.
- Polygons that overlap existing ones produce topology warnings.
- Every edit goes to an append-only audit log.

*See:* [User manual, 6. Editing vector layers](user-manual.md#6-editing-vector-layers)

### CRS

EPSG search (from the PROJ database), a coordinate transformation tool that shows the PROJ pipeline and its accuracy, raster and vector **reprojection** (a true transformation, kept separate from CRS assignment), and export to any CRS.

*See:* [Coordinate reference systems and measurement](scientific/crs-and-measurement.md)

### Processing engine

- Asynchronous jobs with progress, validation, references and limitations.
- General operations: **hillshade, slope, aspect** (Horn 1981; validated against analytic surfaces), **raster reprojection**, **vector reprojection**; the method-specific operations are listed below.
- Every run records its parameters, software and library versions, inputs and outputs. You can browse the lineage and export it as JSON.

*See:* [User manual, 7. Processing](user-manual.md#7-processing)

## Geology

### Geological mapping

- 10 configurable attribute schemas (units, contacts, faults, folds, shear zones, structural measurements, outcrops, samples, mineral occurrences, alteration). Ranges and domains are enforced on every edit, and a QC report lists the remaining problems.
- Strike/dip and lineation symbols rotated by attribute, with dip labels; overturned bedding drawn with its own symbol from the facing attribute.
- Fault styles by certainty, with normal and thrust decorations; lithological pattern fills; scale-dependent visibility.
- **ICS chronostratigraphic colours**: units are coloured from the bundled International Chronostratigraphic Chart v2026-06 (CGMW colours, CC BY 4.0), matched by name (English/Portuguese) or CCGM notation.

*See:* [Geological mapping](geological-mapping.md)

### Structural geology

- Explicit conventions with conversions (RHR strike, quadrant notation, dip direction, rake, plane intersections).
- Equal-area and equal-angle stereonets with Fisher mean/α95, eigen analysis (Woodcock K/C, π-axis), **Bingham fit with 95 % confidence regions of the eigenvectors**, **Kamb and exponential-Kamb density contours** (statistically calibrated: random data give 3σ ± 1σ) and rose diagrams, linked to the map selection. SVG export.

*See:* [Structural geology: conventions, conversions, statistics, stereonets](scientific/structural-geology.md)

### Map layouts

- Print-scale map frame and a coordinate grid computed with PROJ (meridian convergence and scale factor printed).
- Automatic legend that includes geological symbols and patterns; scale bar, north arrow, data sources, synthetic-data notice.
- Elements can be freely moved and resized on the page (the map frame keeps its scale), with alignment guides and free text annotations; optional location (inset) map with the frame extent outlined; **atlas**: one page per feature of a coverage layer, exported as a multi-page PDF.
- Export to PDF, SVG and PNG; layouts are saved with the project.

*See:* [Map layouts (print composer)](map-layouts.md)

### Drillholes

- Collar, survey and interval CSV import with column mapping. The dip convention and units must be stated explicitly.
- **Minimum-curvature desurvey**, validated against analytic arcs.
- QC report covering overlaps, gaps, orphans, beyond-TD intervals and doglegs.
- Collar, trace and interval map layers; strip-log viewer; canonical ZIP export.
- **Downhole logs (LAS 1.2/2.0/3.0, DLIS)**: one import row per LAS 3.0 data section or DLIS frame, explicit depth unit and depth-reference offset, header nulls only, originals checksummed. Curves appear as strip-log tracks and beside holes in cross-sections.
- **Corrections after import**: edit collars, surveys and intervals, or add and delete holes. A reason is required, every edit is kept in a before/after history, and the hole is re-desurveyed and revalidated with its map layers updated in place. Originals stay untouched.
- **Compositing**:
  - fixed length or per domain, never crossing lithological/domain boundaries;
  - length or mass weighting, coverage threshold, detection-limit handling and top-cuts;
  - an accumulation (grade × length) balance on every run;
  - results are read-only derived tables that are flagged stale when their source is edited.
- **Grade statistics** by domain:
  - histogram, log-probability plot and CV;
  - Parrish decile analysis with a documented top-cut proposal;
  - downhole variogram with a nugget estimate;
  - cell declustering (cell size given or searched).
- **3-D variography**:
  - directional variograms and variogram maps;
  - nested anisotropic models with a documented rotation convention;
  - weighted fitting that reports what the data cannot constrain;
  - versioned saved models;
  - validated by recovering a known model from simulated Gaussian fields.
- **Block models by kriging** (ordinary/simple):
  - saved variogram versions, anisotropic search (per-hole and octant limits) and block discretisation;
  - kriging variance, slope of regression and kriging efficiency;
  - cross-validation;
  - 3-D block viewer, swath plots, cut-off curve and CSV/VTI export;
  - grade–tonnage of true blocks by change of support (discrete Gaussian model and affine correction);
  - uniform conditioning: recoverable SMU tonnage, grade and metal within each kriged panel;
  - indicator distributions corrected to SMU support (affine correction).
- **Indicator kriging**: indicator variograms at any threshold; multiple-indicator (one variogram per threshold) or
  median-indicator block models with the proportion of each block above every threshold, the E-type estimate and
  local variance, order-relation corrections kept per block, and a warning when the upper tail is too coarse.
- **Co-kriging**: direct and cross variograms of two assays, a linear model of coregionalisation fitted so it is
  always valid, and ordinary co-kriging block models that show, block by block, how much the secondary variable
  reduces the estimation variance compared with kriging.
- **Collocated co-kriging**: grades estimated with a secondary variable known at every block — a geophysical grid
  or another block model — through the Markov model (no cross variogram needed), with the correlation taken from
  the samples and a warning when it is too weak to help.
- **Bulk edits and revert**: one rule (replace a code, rescale a field with its unit, shift collar elevations,
  delete rows) applied to many holes after a preview, and any hole brought back to an earlier revision — every
  change recorded with its reason, nothing in the history lost.

*See:* [Drillholes: conventions, desurveying, validation](scientific/drillholes.md)

### Geological cross-sections

- Section lines drawn on the map (with bends), in an explicit projected CRS, with a projection corridor.
- DEM profile (bilinear; NoData gaps kept).
- Drillholes projected with their offsets and interval strips; map units, contacts and faults intersected.
- Structural measurements as **apparent dips**, with true, grid and magnetic north handled.
- Exact, labelled vertical exaggeration.
- Interpretation editor (contacts, faults, unit polygons, snapping, undo), stored apart from observed data.
- SVG/PDF export and 3-D GeoJSON of the interpretation.
- Sections compared side by side at one scale, with **ties** where the lines cross (also across CRSs) and a mis-tie table of the interpreted lines.
- **Fence diagrams**: up to 12 sections in 3-D, folded at their bends, with interpretation, topography, drillholes at their true positions, ties and a DEM surface; sections can also be shown inside the 3-D geological model.

*See:* [Geological cross-sections](scientific/cross-sections.md)

### 3-D geological modelling

(GemPy, implicit potential fields):

- The pile is defined by the user: series, erode/onlap, faults and basement.
- Constraints come from mapped contacts, structural data (true→grid), drillhole contacts, section interpretations and fault traces. A preview refuses or warns before computing.
- Outputs: lithology block, surfaces (no triangle across faults or unconformities), modelled geological map, VTI/OBJ/JSON exports, with every source in the provenance.
- three.js viewer: topography coloured by the model, unit bases, slices, drillholes, vertical exaggeration.
- Validated on analytic planes, a faulted horizon and an unconformity. The demo model reproduces the input map at 97 % of test points.
- **Monte Carlo uncertainty**:
  - σ per source (drillholes, sections, mapped contacts, orientations);
  - per cell: P(unit), Shannon entropy and the most probable unit;
  - unit volume ranges and a surface-entropy map, shown as slices in the 3-D viewer;
  - validated against the exact Φ(Δz/σ) at data columns.

*See:* [3-D implicit geological modelling](scientific/geomodel-3d.md)

## Geophysics

### Magnetics

- Survey registration with explicit units, status, line and fiducial fields, survey information and field direction (typed in, or computed with IGRF-14).
- **IGRF-14** main field and secular variation (IAGA coefficients, CC BY 4.0), validated against the IAGA/BGS reference Fortran program to < 0.01 nT; IGRF removal (TMI − F) with per-record dates and ellipsoidal heights.
- Line QC (dummies, range, fourth-difference spikes with a single-spike signature, gaps, coordinates); profile viewer.
- Diurnal correction from a base station; tie-line levelling (robust joint adjustment of line constants and drifts, crossings layer, statistics before/after); micro-levelling of grids (directional decorrugation, Minty 1991) with the correction grid kept, and applied back to the line data.
- gridding: Delaunay linear, Clough–Tocher, minimum curvature with tension (Briggs; Smith & Wessel; exact direct solve up to 250 000 nodes, AMG-preconditioned iterative solve up to 1 000 000, overlapping exact tiles with a recorded self-check up to 16 000 000) and ordinary kriging with a kriging standard-deviation grid (variogram entered or fitted in the panel; quadrant search), with blanking; QC flags excluded.
- Upward/downward continuation, vertical and horizontal derivatives, analytic signal, RTP/RTE (with remanence), regional–residual. All are validated against analytic sphere fields to < 0.2 %.
- Grid profiles drawn above cross-sections.

*See:* [Magnetics: survey QC, gridding and potential-field operators](scientific/magnetics.md)

### Gravity

- Relative readings tied to a base, with linear drift between base occupations and the calibration factor; repeat-station statistics.
- optional **Earth tide** removal for relative readings (Moon and Sun, offline ephemerides), WGS 84 normal gravity, second-order free-air, atmospheric, Bouguer slab or **spherical cap (Bullard B)** and **prism terrain correction** from a DEM (near zone re-gridded around each station, inner and outer zones, Earth curvature), plus a **regional zone to 166.7 km** with the cap.
- Explicit height type (ellipsoidal/orthometric). Recovers the synthetic model to 0.026 mGal.

*See:* [Gravity: drift, reductions and terrain correction](scientific/gravity.md)

### Resistivity and IP

- Unified data format import with explicit georeferencing and elevation source.
- Geometric factors and Edwards median depths verified against closed forms.
- QC with reciprocal errors; pseudosections.
- **2.5-D DC + IP inversion through SimPEG**, with topography, coverage, misfit and a mesh modelling-error check. It recovers a synthetic fault zone (17.6 vs 15 Ω·m; η 0.094 vs 0.08).
- Smooth or **blocky** (ℓ1, IRLS) models, and the **depth of investigation** (Oldenburg & Li index from two reference models) drawn on the section.
- **Time-lapse** inversion of a repeat survey (difference inversion tied to the baseline model, or independent inversions), shown as % change.
- **3-D inversion** of several lines (SimPEG, topography from the electrodes), viewed as plan slices and sections, exported to VTK.

*See:* [Resistivity and induced polarisation (2-D lines)](scientific/resistivity-ip.md)

### Electromagnetics

(FDEM and TDEM point data):

- Registration of channels/gates, units, geometry and sensor height, optionally from a JSON system description.
- FDEM apparent conductivity, exact HCP or VCP half-space (Hankel filter, sensor height) or McNeill LIN with induction numbers. The synthetic σ is recovered with median ratio 1.000.
- Central-loop TDEM apparent resistivity, late-time or exact late-branch half-space. The closed form agrees with SimPEG 1-D to 1e-4.
- **1-D inversion** of every FDEM station or TDEM sounding into a smooth layered model (SimPEG; FDEM HCP/VCP, sensor height, susceptibility fixed or inverted as one uniform value per sounding; TDEM central-loop, offset-loop or airborne systems: polygonal loop or dipole transmitter at a height, offset receiver, z or x component, step-off, ramp-off or any piecewise-linear waveform), soundings inverted independently or line by line with lateral constraints (LCI), shown as resistivity sections. The layered-earth kernel matches SimPEG to 1e-6; the airborne geometry and waveforms match closed-form and independently integrated references to 1e-3.
- Profile and sounding viewer; log-space gridding.

*See:* [Electromagnetics (FDEM and TDEM point surveys)](scientific/electromagnetics.md)

### Radiometrics

- Multichannel spectra → K %, eU ppm, eTh ppm (IAEA-TECDOC-1363 ch. 5): NASVD noise reduction, standard windows, aircraft, cosmic
  and radon backgrounds, stripping at the STP height, attenuation to the nominal height and sensitivities, from the spectrometer's
  calibration file; viewer of spectra, singular values and components.
- Corrected K/eU/eTh window data from other processing can be registered directly.
- Per-channel units, QC and gridding; QC flags are never borrowed from another channel.
- IAEA (2003) air dose rate and masked U/Th, U/K and Th/K ratios.
- Ternary K–eTh–eU composites with stated percentile stretch and transparent NoData.

*See:* [Radiometrics (airborne and ground gamma-ray spectrometry)](scientific/radiometrics.md)

### Seismic

(2-D post-stack SEG-Y, via segyio):

- Trace positions from CDP or source headers (coordinate scalar applied and reported) or manual georeferencing; the CRS must be stated.
- Section viewer with display-only zero-phase band-pass, RMS AGC, clip and colour maps; amplitude spectrum; headers.
- Filtered copies written as new SEG-Y files with processing history.
- Horizon picking: seeds, manual picks and seeded best-first auto-tracking on peaks, troughs or zero crossings; horizons
  stored as versioned interpretations, drawn on the section, exported as two-way-time points or CSV.
- Time–depth conversion of horizons and TWT point layers: constant, linear v(z) = v0 + k·z, checkshot table, linear fit to
  a checkshot, or layer cake with interval velocities; depth, elevation and average velocity per pick.

*See:* [Seismic (2-D post-stack lines, SEG-Y)](scientific/seismic.md)

## Terrain, rasters and point clouds

### Raster tools

- raster calculator with a whitelisted expression engine (A–F, bands, `where`, comparisons), warping other grids onto A's with a warning;
- clip by polygons, resample, contours (marching squares), zonal and focal statistics, polygonise, mosaic, histogram matching and viewshed (exact line of sight, curvature and refraction).

*See:* [Raster tools: calculator, clip, resample, contours, zonal and focal statistics, polygonise, mosaic, histogram matching, viewshed](scientific/raster-tools.md)

### Point clouds

(LAS/LAZ via laspy + lazrs):

- Import with the file's CRS (never re-labelled), the original preserved, streamed statistics and a footprint layer.
- Low-noise detection and progressive morphological ground filter, written to a new LAZ. On the synthetic tile: 60/60 outliers, 99.998 % ground.
- DTM (TIN/IDW, 2.2 cm RMSE against the true bare earth), DSM, height above ground, density and intensity rasters.
- three.js viewer coloured by elevation, class, intensity or return.

*See:* [Point clouds (LAS/LAZ)](scientific/pointcloud.md)

## Server and operations

### Multi-user server

(`TERRAFORGE_AUTH_MODE=local`, the Docker Compose default):

- Accounts with scrypt-hashed passwords; HttpOnly SameSite=Strict sessions or Bearer tokens for scripts; sign-in throttling.
- Projects private to their members, with viewer, editor and owner roles. Every route is checked by an automated whole-API sweep.
- Administration screen with an audit log of every change and authentication event. Processing provenance records who ran each operation.
- CLI for accounts (`python -m terraforge.cli`).

*See:* [Operations guide: deployment, accounts, backups, upgrades, 4. Accounts and projects](operations.md#4-accounts-and-projects)

### Operations

- Docker image with a health check, verified Compose deployment, and builds behind TLS-intercepting proxies.
- `scripts/backup.py`: database + dataset files with a SHA-256 manifest, verify, and restore with schema checks.
- Strict Content-Security-Policy and security headers.

*See:* [Operations guide: deployment, accounts, backups, upgrades](operations.md)
