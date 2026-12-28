# Raster tools: calculator, clip, resample, contours, zonal and focal statistics, polygonise, mosaic, histogram matching, viewshed

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> The raster tools — calculator, clip, resample, contours, zonal and focal statistics, polygonise, mosaic, histogram matching and viewshed — and their validation.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Raster calculator (raster.calculator)](#raster-calculator-rastercalculator)
- [Clip by polygons (raster.clip)](#clip-by-polygons-rasterclip)
- [Resample (raster.resample)](#resample-rasterresample)
- [Contours (raster.contours)](#contours-rastercontours)
- [Zonal statistics (raster.zonal_stats)](#zonal-statistics-rasterzonal_stats)
- [Focal statistics (raster.focal_stats)](#focal-statistics-rasterfocal_stats)
- [Polygonise (raster.polygonise)](#polygonise-rasterpolygonise)
- [Mosaic (raster.mosaic)](#mosaic-rastermosaic)
- [Histogram matching (raster.histogram_match)](#histogram-matching-rasterhistogram_match)
- [Viewshed (raster.viewshed)](#viewshed-rasterviewshed)
- [Validation](#validation)
<!-- /toc -->

Implementation: `backend/terraforge/processing/rasterops.py` and `rastertools.py` (focal statistics, polygonise, mosaic, histogram matching, viewshed). The operations are available from the **Processing** menu and the toolbox.

Tests:
- `tests/test_rasterops.py` and `tests/test_raster_tools.py`;
- E2E `test_raster_tools_workflow`.

## Raster calculator (`raster.calculator`)

**Expression.** The expression is parsed into a Python syntax tree and checked against a whitelist before evaluation with NumPy. Nothing is passed to `eval`, and attribute access, indexing, strings, lambdas and comprehensions are rejected.

| Element | Accepted |
|---|---|
| Variables | `A`…`F` (band 1 of each input); `A_2` (band 2 of A), and so on |
| Arithmetic | `+ - * / ** % //` |
| Comparisons | `< <= > >= == !=`, chainable (`1 < A < 3`); give 1/0 |
| Logic | `and`, `or`, `not` |
| Functions | `sqrt log log10 exp abs sin cos tan arcsin arccos arctan arctan2 minimum maximum where clip floor ceil round degrees radians isnan` |
| Constants | `pi`, `e`, `nan` |

**Grid and NoData.**
- The output grid is A's grid.
- An input on another grid (CRS, resolution or extent) is **warped onto A's grid** (true reprojection, with the chosen resampling). This is reported as a validation warning before running.
- NoData in any input used gives NoData.
- ±∞ results (for example division by zero) become NoData and are counted in the job warnings.

**Output and provenance.** Output is float32 with NaN NoData. The expression and the variable → dataset mapping are kept in the output metadata and the provenance.

## Clip by polygons (`raster.clip`)

- Polygons are transformed into the raster CRS.
- A cell is kept when its centre is inside a polygon, or when the polygon touches it with *all touched*.
- Cells outside become NoData. Optionally the output is cropped to the polygons' extent.
- An integer raster without NoData needs an explicit NoData value; it is never invented.

## Resample (`raster.resample`)

GDAL warp to a new cell size in the same CRS, keeping the top-left corner.

Kernels:
- `nearest`, `bilinear`, `cubic`, `cubic_spline`, `lanczos`;
- aggregations: `average`, `mode`, `min`, `max`, `med`.

Warnings are given when:
- refining (interpolation adds no information);
- coarsening with a sampling kernel.

## Contours (`raster.contours`)

- **Levels**: *base* + *k*·*interval* within the data range, or explicit levels.
- **Method**: marching squares (scikit-image `find_contours`) with linear interpolation between cell centres.
- **NoData** cells are masked out, so lines never cross them. No smoothing.
- **Attributes**: `elev`, `index` (every *n*-th level from the base) and `closed`.

## Zonal statistics (`raster.zonal_stats`)

For each polygon, computed on the valid cells whose centre is inside it (or that it touches): count, NoData cells, mean, standard deviation (population), min, max, median and sum.

Polygons are transformed into the raster CRS. The result is a copy of the polygon layer with the statistics as attributes. Cells are not weighted by the fraction of the cell covered.

## Focal statistics (`raster.focal_stats`)

Each output cell is a statistic of the input cells in a window centred on it: mean, median, minimum, maximum, range,
standard deviation (population, ddof = 0), sum, count of valid cells, or majority (the most frequent value; ties go
to the smallest).

- **Window:** a square of (2r + 1) × (2r + 1) cells, or a circle with the cells whose centre lies within r cell
  widths of the centre (r = 1: 5 cells; r = 2: 13; r = 3: 29). The radius is counted in cells, so on a geographic
  (degree) grid it is not a fixed distance on the ground; a warning says so.
- **NoData:** NoData cells in the window are ignored. Cells outside the raster count as NoData, so windows at the
  edges are partial. *Minimum valid fraction* sets how many valid cells a window needs (default: at least one).
  By default a NoData cell stays NoData; unticking *keep NoData* fills it from its neighbours.
- **Computation:** sum, mean, count and standard deviation by correlation of the values and of the valid-cell mask
  with the window (scipy.ndimage); the standard deviation from the first two moments about the block mean, which
  avoids the cancellation of the plain formula. Minimum and maximum with scipy.ndimage minimum/maximum filters.
  Median and majority from the stack of the window's cells, which limits their radius to 10 cells.
- **Large rasters** are processed in row blocks, each read with r extra rows above and below. The result is the
  same as processing the raster whole (tested with blocks of a few rows).

## Polygonise (`raster.polygonise`)

Connected cells with the same value become one polygon (GDAL's polygonise algorithm, through
`rasterio.features.shapes`). Polygon edges follow the cell edges exactly.

- **Connectivity:** 4 (cells joined by an edge) or 8 (also by a corner). Two cells of the same class touching only at
  a corner are two polygons with 4-connectivity and one with 8.
- **Attributes:** the value, the number of cells, and the area in the CRS units (not given for a geographic raster,
  where cells differ in ground area with latitude).
- **Classes only:** a raster with non-integer values is refused, because every distinct value would become its own
  polygon. Classify it first, for example with the raster calculator: `floor(A / 100)`.
- NoData cells give no polygon. Every valid cell belongs to exactly one polygon (tested).

## Mosaic (`raster.mosaic`)

Two to six rasters (A–F) are combined on the grid of A.

- **Output grid:** A's CRS and cell size, over the union of the inputs' extents, extended outward to whole cells of
  A's grid. A's cells are therefore copied exactly, without resampling.
- **Other inputs:** an input on A's grid (same CRS, same cell size, cell corners on A's grid lines) is copied exactly.
  Any other input is warped onto A's grid with the chosen resampling, and a warning names it.
- **Overlaps:** *first* or *last* (in the order A–F), *min*, *max* or *mean*. NoData in an input never hides a
  value of another input.
- **Not done:** the inputs are not levelled against each other. A difference in base level between two surveys
  remains visible at the seam; level the inputs first if that matters.
- Output is float32 with NaN NoData; all inputs must have the same number of bands.

## Histogram matching (`raster.histogram_match`)

Each valid value of the raster is replaced by the reference value at the same cumulative frequency: the empirical
cumulative distributions of both bands are computed, and the reference's is interpolated linearly between its
distinct values. This is the mapping of scikit-image's `match_histograms`, with NoData ignored on both sides.

- The mapping is monotonic: the order of the values is kept.
- The output takes the reference's distribution **and units**. Use it for images, or to make two rasters look alike
  before a mosaic; it is not a conversion of measurements.
- The whole band is matched at once: a trend or a seam inside the raster is not removed.

## Viewshed (`raster.viewshed`)

Cells of a DEM visible from one or more observer points. The output counts, for each cell, the observers that see it:
0 = analysed but hidden; NoData = beyond the radius of every observer (or NoData in the DEM).

- **Line of sight** (Franklin & Ray's R3): for each target cell, the terrain is sampled where the line from the eye
  to the target crosses each column (or row) of the major axis, by linear interpolation between the two cells of the
  minor axis. The target is visible when no sample rises above the straight line from the eye to the target.
  Every cell gets its own line, so the result does not depend on the order of processing.
- **Heights:** the eye is the DEM at the observer's cell plus the observer height; the target is the DEM plus the
  target height (0 = the ground). Observers are placed at the centre of the cell that contains them.
- **Earth curvature and refraction** (on by default): all elevations are lowered by d²(1 − k)/(2R) relative to the
  observer, with R = 6 371 008.8 m and refraction coefficient k = 0.13. Over a flat DEM this puts the ground horizon at
  √(2Rh/(1 − k)) (21.1 km for a 30 m eye), as tested.
- **Limits:** a radius of up to 600 cells around each observer and up to 50 observers. At the maximum radius, about
  1.1 million cells are analysed in roughly 15 s per observer.
- Vegetation and buildings block the view only if they are in the DEM: use a surface model (DSM) for that.
- NoData cells along a line of sight do not block it.

## Validation

| Case | Result |
|---|---|
| Expression engine | Accepts the allowed constructs. Rejects `__import__`, attributes, indexing, strings, lambdas, comprehensions, conditional expressions, unknown names, expressions without inputs, and syntax errors. |
| `A / B` | Matches NumPy; a zero in B gives NoData and a warning. |
| `A − C`, with C a plane on a 2× coarser grid (bilinear) | Below 1e-3 in the interior: the plane is reproduced. |
| Clip by a cell-aligned square | Exactly the 10 × 10 cells inside. Cropped grid origin at the square's corner. |
| Resample a plane ×2 with `average` | Equals the plane at the new cell centres (1e-4). |
| Contours of z = x | Lines at x = level (1e-6). |
| Contours of a cone | Circles of the right radius (error < 0.1 cell). |
| Contours of the test plane | 29 levels and 29 lines; index contours every 50. |
| Zonal mean of a linear field over a cell-aligned square | Equals the field at the square's centre. Min and count are exact. |
| Focal statistics (9 statistics, square and circle windows, radius 1–2, minimum valid count, keep or fill NoData) on a random raster with 15 % NoData | Equal to a direct cell-by-cell computation with NumPy (1e-10). Majority on classes also equal, ties to the smallest. |
| Focal mean, std and range of a plane | The plane itself; √(2/3·(a² + b²)) and 2(|a| + |b|) for the 3 × 3 window (1e-12). |
| Focal statistics in row blocks (600 rows; median with blocks of a few rows) | Same result as the whole raster. |
| Polygonise of a class raster | 4- vs 8-connectivity at a corner contact gives 2 polygons vs 1; areas = cells × cell area; every valid cell in exactly one polygon; a continuous raster is refused. |
| Mosaic of two overlapping aligned rasters | Outside the overlap each input is copied; in it first/last/min/max/mean give 1, 2, 1, 2, 1.5; NoData of B shows A; cells outside both inputs are NoData. |
| Mosaic with an input in another CRS (EPSG:32723 vs 31983) | Reprojected onto A's grid with a warning. |
| Histogram matching | Equal to scikit-image `match_histograms` (1e-12), also with NoData removed from both sides; monotonic; quantiles of the output equal the reference's (1 %). |
| Viewshed on flat ground | Every cell visible. |
| Viewshed behind a wall lower than the eye | Hidden exactly up to the analytic shadow edge a·h/(h − H) on the observer's row; a wall above the eye hides the whole row behind it. |
| Viewshed from the centre of a bowl | Every cell visible. |
| Viewshed with curvature on a flat DEM | Ground horizon at √(2Rh/(1 − k)) within one cell; a 50 m target seen up to the sum of both horizon distances. |
| Viewshed vs an independent line of sight sampled 20 times per cell (smooth random DEM) | 97 % or more of the cells agree; the rest are lines that graze the terrain. |
| Viewshed with two observers on either side of a wall (API) | Each side seen by its own observer only, the wall top by both; cells beyond both radii are NoData. |
