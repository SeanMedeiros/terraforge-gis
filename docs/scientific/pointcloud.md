# Point clouds (LAS/LAZ)

<!-- docs-header -->
[Documentation](../README.md) › [Scientific reference](README.md)

> Lidar point clouds (LAS/LAZ): import, low-noise detection, ground classification and the rasters derived from them.
<!-- /docs-header -->

Implementation:
- `backend/terraforge/lidar.py`: algorithms (pure NumPy/SciPy);
- `backend/terraforge/services/pointcloud.py`: inspection, import, statistics, preview, classified copies;
- operations `pointcloud.classify_ground` and `pointcloud.rasterize`;
- `api/pointcloud.py`: binary preview, download;
- UI: `frontend/src/components/PointCloud.tsx` (panel and three.js viewer).

Tests:
- `tests/test_lidar.py`;
- `src/components/PointCloud.test.ts`;
- E2E `test_pointcloud_workflow`.

## Engine choice

PDAL (BSD) was the first candidate. Its Python package needs the native PDAL library, which is not distributable as a wheel and was not available in the target environment.

Reading and writing therefore use:
- **laspy 2.7** (BSD-2-Clause): LAS 1.0–1.4, all point formats, VLRs and the CRS;
- **lazrs 0.9** (MIT): LAZ compression, pure wheels.

Processing uses published algorithms implemented with NumPy/SciPy and validated below. PDAL can be added later behind the same operations.

## Import

- The original file is preserved byte for byte and stays the dataset's storage.
- **CRS** is read from the file's OGC WKT (or GeoTIFF) VLRs.
  - If the file has none, the CRS must be stated.
  - A CRS that differs from the file's is refused: re-labelling is not reprojection.
  - Geographic CRSs are refused for processing, which needs metres.
  - A missing vertical CRS is reported; heights are used as stored.
- **Statistics** come from streaming the file in chunks of 10⁶ points, so the whole cloud never needs to be in memory:
  - class and return counts;
  - z and intensity ranges;
  - density over the convex hull.
- **Preview**: a reproducible uniform random subset (seed 0, at most 1.5 M points) feeds the 3-D viewer. The viewer says how many points it shows.
- **Footprint**: the convex hull, added as a vector layer.
- **Processing limit**: 40 M points per operation. Larger clouds must be tiled first.

## Low-noise outliers

A point is low noise (class 7) when it lies more than *t* (default 1 m) below **every** one of its *k* nearest neighbours (default *k* = 32).

With *k* = 8, ground points under tree crowns were falsely flagged (202 on the synthetic tile), because all 8 neighbours could be canopy returns. With *k* = 32 the probability of that is about 0.65³² ≈ 10⁻⁶ at 65 % canopy interception.

High noise (birds, clouds) is **not** detected.

## Ground: progressive morphological filter

Zhang et al. (2003). The method:
1. Build a minimum-elevation grid with cell *c* (empty cells take the nearest filled value).
2. Open it with square windows *w_k* = 2·2ᵏ + 1 cells, up to the largest non-ground object.
3. Classify a point as non-ground when it rises above the opened surface by more than *dh_k*, where *dh_k* = min(*dh₀* + *s*·(*w_k* − *w_{k−1}*)·*c*, *dh_max*).

Defaults: *c* = 1 m, windows up to 33 m, *s* = 0.15, *dh₀* = 0.3 m, *dh_max* = 3 m. The iterations (window, threshold, ground count) are recorded.

The result is a **new LAZ** with every original dimension, VLR and header field. Classes are 2 ground, 1 other and 7 low noise. Delivered classes can be kept, so that only classes 0 and 1 are reclassified.

Limitations:
- Slopes steeper than *s*, and cliffs higher than *dh_max*, may be lost as non-ground.
- Objects larger than the largest window stay ground.
- Vegetation and buildings are not separated.

## Rasters

| Product | Method |
|---|---|
| DTM | Linear interpolation on the Delaunay triangulation of the ground points (TIN), or IDW of the 8 nearest points (power 2). |
| DSM | Highest point per cell (noise classes 7 and 18 excluded). |
| Height above ground | DSM − DTM, clipped at 0. |
| Density | Points per m² per cell. |
| Intensity | Mean intensity per cell (sensor units). |

Cells farther than *max_gap* (default 3 × resolution) from any selected point are NoData: nothing is extrapolated. Grids are aligned to multiples of the resolution.

## Validation

**Analytic tests:**
- a TIN reproduces a plane exactly (< 1e-9 m);
- IDW is biased on planes (< 0.1 m at 5 m cells), as expected for a weighted mean;
- gaps beyond *max_gap* stay empty;
- grid counts conserve the number of points;
- the subsets are reproducible.

**Synthetic tile** (`sample-data/synthetic_lidar_unclassified_utm23s.laz`, 480 000 points, 2 pts/m²): delivered unclassified, with the true class of every point in `synthetic_lidar_truth.npz`. It contains:
- bare earth = the synthetic DEM + 3 cm noise;
- 6 flat-roofed buildings, 12–35 m wide and 5–14 m high;
- 400 trees;
- 60 isolated low outliers.

| Check | Result |
|---|---|
| Low outliers | 60 of 60 found, 0 false positives |
| Ground (PMF, defaults) | 99.998 % of true ground kept; 0 % of canopy/roof points classified as ground |
| PMF with a 10 m maximum window | Most roof points remain ground (the documented limitation, tested) |
| DTM 2 m (TIN) vs the true bare earth | RMSE 2.2 cm (IDW 2.9 cm); < 3 % NoData at the edges |
| Height above ground | Up to 5–20 m on trees and roofs, median < 0.2 m |
| Density raster | 2.0 pts/m² inside the tile |
| Classified copy | Same X/Y/Z integers and intensities as the source; CRS kept; original untouched |

## References

- Zhang, K., Chen, S.-C., Whitman, D., Shyu, M.-L., Yan, J., Zhang, C. (2003). A progressive morphological filter for removing nonground measurements from airborne LIDAR data. *IEEE Transactions on Geoscience and Remote Sensing* 41(4), 872–882.
- ASPRS (2019). *LAS Specification 1.4 – R15*.
- Barber, C.B., Dobkin, D.P., Huhdanpaa, H. (1996). The Quickhull algorithm for convex hulls. *ACM TOMS* 22(4), 469–483.
