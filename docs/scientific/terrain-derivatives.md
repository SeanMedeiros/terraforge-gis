# Terrain derivatives: hillshade, slope, aspect

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Slope, aspect and hillshade from elevation grids (Horn gradient), their edge and NoData handling, and their validation.
<!-- /docs-header -->

Implementation: `backend/terraforge/processing/terrain.py`. Tests: `backend/tests/test_terrain_numerics.py`, `test_api_workflow.py::test_hillshade_job_and_provenance`.

## Gradient (Horn, 1981)

For the 3×3 window

```
a b c
d e f
g h i
```

on a north-up grid with cell sizes Δx (east-west) and Δy (north-south):

- ∂z/∂x = ((c + 2f + i) − (a + 2d + g)) / (8 Δx) (positive eastwards)
- ∂z/∂y = ((g + 2h + i) − (a + 2b + c)) / (8 Δy) (positive southwards, because rows increase to the south)

Rectangular cells are supported: Δx and Δy are used separately.

## Slope

slope = atan(z_factor · √((∂z/∂x)² + (∂z/∂y)²)). The output is in degrees, or in percent as 100·tan(slope).

## Aspect

Aspect is the azimuth of the **downslope** direction, in degrees clockwise from **grid** north, in [0, 360).

- It is computed as atan2(∂z/∂y, −∂z/∂x) converted to an azimuth (same convention as `gdaldem aspect`).
- Flat cells (zero gradient) are nodata.

Note that grid north differs from true north by the meridian convergence of the projection (about 0.3° at the demo location).

## Hillshade (Burrough & McDonnell, 1998)

hs = cos(Z)·cos(S) + sin(Z)·sin(S)·cos(A_sun − A_aspect)

- Z is the zenith angle (90° − sun altitude). A_sun is converted from a compass azimuth to the mathematical convention.
- Negative values are clipped to 0 (self-shadow; cast shadows are not modelled).
- The output is uint8 = 1 + 254·hs. **0 is reserved for nodata.**

## Nodata and edges

- A cell is nodata if any cell of its 3×3 window, **including the centre**, is nodata. This matches GDAL.
- The outer ring of cells is nodata (no `compute_edges` option yet).

## Validation

| Test | Expected |
|---|---|
| Planes z = a·x + b·y with several (a, b) | Horn gradients exactly (a, −b) |
| \|∇z\| = 0.5 | slope = atan(0.5) to 1e-10 |
| Rectangular cells 10 × 20 m | correct per-axis gradient |
| Planes rising E / W / N / S / NE / SW | aspect 270 / 90 / 180 / 0 / 225 / 45 |
| Flat surface | hillshade = sin(altitude); aspect nodata |
| 45° slope facing the sun at 45° altitude | hillshade = 1 (and 0 when facing away) |
| NaN centre or neighbour | nodata propagates to all affected windows |
| Block processing with 1-row halo, block sizes 1, 2, 7, 16, whole | identical results |
| End-to-end job on the synthetic DEM | pixel (100, 200) equals the analytic implementation; edges and the nodata neighbourhood are 0 |

## Limitations

- The operation **refuses geographic (degree) CRSs**. Reproject the DEM first.
- Elevation units are assumed to equal the horizontal units × z_factor.
- Rotated grids are rejected.
- Cast shadows and curvature are not modelled.

## References

- Horn, B.K.P. (1981). Hill shading and the reflectance map. *Proc. IEEE* 69(1), 14–47.
- Burrough, P.A. & McDonnell, R.A. (1998). *Principles of Geographical Information Systems*. Oxford University Press.
