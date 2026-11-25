# Raster tools: calculator, clip, resample, contours, zonal statistics

Implementation: `backend/terraforge/processing/rasterops.py`. The operations are available from the **Processing** menu and the toolbox.

Tests:
- `tests/test_rasterops.py`;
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
