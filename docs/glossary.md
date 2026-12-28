# Glossary

<!-- docs-header -->
[Documentation](README.md) › Reference

> Terms and abbreviations used in the TerraForge GIS interface and documentation, with the sense in which TerraForge uses them.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [GIS and data](#gis-and-data)
- [Geology and drillholes](#geology-and-drillholes)
- [Structural geology](#structural-geology)
- [Geophysics](#geophysics)
- [Software and operations](#software-and-operations)
<!-- /toc -->

## GIS and data

**Assign CRS** — Declare the coordinate reference system that a dataset's coordinates are already in. It changes
metadata only; compare *reprojection*. TerraForge never assigns a CRS silently.

**COG (Cloud-Optimized GeoTIFF)** — A GeoTIFF arranged in internal tiles with overviews, so that parts of it can be
read without reading the whole file. TerraForge stores imported rasters as COGs and draws map tiles from them.

**CRS (coordinate reference system)** — The definition that gives coordinates their meaning on the Earth: datum,
ellipsoid and, for projected systems, the map projection. Identified in TerraForge by EPSG codes or WKT.

**Dataset** — An imported or derived set of data (vector, raster, point cloud, drillholes, survey, model) stored by
the server. A *layer* is a view of a dataset on the map; removing a layer does not delete its dataset unless asked.

**EPSG code** — The identifier of a CRS in the EPSG geodetic parameter registry, for example EPSG:31983 (SIRGAS
2000 / UTM zone 23S).

**Geodesic** — The shortest path between two points on the ellipsoid. TerraForge measures distances and areas
geodesically on WGS 84 (Karney's algorithms).

**MVT (Mapbox Vector Tiles)** — The vector tile format the server produces from PostGIS for drawing large vector
layers.

**OGC** — Open Geospatial Consortium, whose standards (WMS, WMTS, WFS, OGC API) TerraForge uses to read web
services. **STAC** (SpatioTemporal Asset Catalog) is a related specification for catalogues of imagery and data.

**Project** — A TerraForge workspace: layers, styles, map views, layouts, sections, models and the references to
its datasets. A project file (`.tfproj.json`) holds references, never the data themselves.

**Provenance (lineage)** — The record of how a dataset was produced: its source file and checksum, the processing
runs with their parameters and software versions, and the datasets they used.

**Reprojection** — Transforming coordinates from one CRS to another with PROJ. It changes the coordinates; compare
*assign CRS*.

## Geology and drillholes

**Collar, survey, intervals** — The three tables of a drillhole: the collar position, the downhole survey
(azimuth and dip at depths) and the from–to intervals (lithology, assays, alteration).

**Compositing** — Recomputing sample values over regular lengths or over domain runs, so that all values have the
same support before statistics or estimation.

**Declustering** — Weighting samples so that densely sampled areas do not dominate global statistics (cell
declustering).

**Desurvey** — Computing the 3-D trace of a drillhole from its collar and survey. TerraForge uses the
minimum-curvature method.

**Domain** — A part of the deposit treated as one statistical population, usually a geological unit; composites and
estimates do not cross domain boundaries.

**Implicit model** — A 3-D geological model in which surfaces are level sets of interpolated scalar fields (here,
GemPy's potential fields) constrained by interface points and orientations.

**Kriging** — Linear estimation that minimises the estimation variance given a variogram model. *OK*: ordinary
kriging (unknown local mean); *SK*: simple kriging (known mean); *IK*: indicator kriging; *co-kriging* uses a
second, correlated variable.

**SMU (selective mining unit)** — The smallest volume that can be mined selectively. Change of support converts
block-estimate distributions to SMU support.

**Top-cut** — A cap applied to extreme sample values before compositing or estimation.

**Uniform conditioning (UC)** — Estimation of the recoverable tonnage and grade of SMUs inside each kriged panel.

**Variogram** — Half the mean squared difference between values as a function of their separation; it describes
spatial continuity. The variogram *model* is the fitted function used by kriging.

**Vertical exaggeration (VE)** — The ratio of vertical to horizontal scale in a section. Apparent dips are drawn
at atan(VE · tan θ); stored geometry is always in true metres.

## Structural geology

**Dip direction / dip** — The azimuth of the steepest descent of a plane and its angle from horizontal. One of the
plane notations TerraForge reads; the convention of a dataset is always stated, never inferred.

**RHR strike** — Strike given so that the plane dips to the right when looking along the strike (right-hand rule).

**Rake** — The angle of a line measured within a plane from the plane's strike.

**Trend / plunge** — The azimuth and inclination of a line.

**Stereonet** — A projection of orientations on a lower-hemisphere net: equal-area (Schmidt) or equal-angle (Wulff).

## Geophysics

**Analytic signal** — The amplitude of the gradient of a potential field, used to locate magnetic sources with
little dependence on magnetisation direction.

**Bouguer anomaly** — Gravity after removing normal gravity, the height effect (free-air) and the attraction of
the rock between the station and the reference surface (Bouguer slab or spherical cap) and, for the complete
Bouguer anomaly, the terrain correction.

**χ² (normalised misfit)** — The mean squared data residual divided by the data errors; a fit consistent with the
assigned errors has χ² ≈ 1.

**DOI (depth of investigation) index** — A measure of how much an inverted resistivity model depends on the
reference model rather than the data (Oldenburg & Li 1999). Cells above the cut-off are below the depth of
investigation.

**FDEM / TDEM** — Frequency-domain and time-domain electromagnetic methods. *HCP* and *VCP*: horizontal and vertical
coplanar coil orientations. *Gate*: a time window of a TDEM receiver.

**IGRF** — International Geomagnetic Reference Field, the model of the Earth's main field. TerraForge implements
IGRF-14.

**Inversion** — Finding a model of the subsurface whose predicted data fit the measured data within their errors,
regularised (smooth, blocky, laterally constrained) to make the answer unique.

**LCI (laterally constrained inversion)** — Inversion of all 1-D soundings of a line together, with constraints
between neighbouring models.

**Levelling (tie-line, micro-levelling)** — Removing line-to-line errors from airborne survey data using crossing
tie lines (tie-line levelling) or directional filtering of the grid (micro-levelling).

**Pseudosection** — A plot of apparent resistivity or chargeability against position and a nominal depth; it is
not an image of the subsurface.

**RTP / RTE** — Reduction to the pole or to the equator: transforming a magnetic anomaly to what it would be with
vertical (or horizontal) magnetisation and field.

**TMI** — Total magnetic intensity: the measured magnitude of the magnetic field.

## Software and operations

**Audit log** — The append-only record of every change and authentication event on a multi-user server.

**Desktop application** — The single-user, offline distribution (Tauri) that bundles its own PostgreSQL/PostGIS
and Python runtime.

**Operation** — One processing method of the toolbox, with a stable identifier (for example `em.invert_1d`) and a
version that is recorded with every run.
