# Supported data formats

## Import
| Format | Extension(s) | Engine | Tested | Notes |
|---|---|---|---|---|
| GeoPackage (multi-layer) | .gpkg | GDAL/OGR via pyogrio | ✅ | several layers can be imported in one pass |
| ESRI Shapefile | .shp + sidecars, or .zip | OGR | ✅ (.zip) | all component files are preserved; the checksum combines them |
| GeoJSON | .geojson, .json | OGR | ✅ (inspection) | |
| KML, GPX, GML, FlatGeobuf, SpatiaLite | .kml .gpx .gml .fgb .sqlite | OGR | ⬜ | same code path; no dedicated test yet |
| Delimited text with coordinates | .csv .txt .tsv .xyz | pandas | ✅ | X/Y(/Z) columns chosen in the wizard; the **CRS must be stated** |
| GeoTIFF / COG | .tif .tiff | GDAL via rasterio | ✅ | converted to a COG working copy (DEFLATE, 256-px blocks, overviews) |
| Drillhole tables (collar / survey / intervals) | .csv, .txt | pandas | ✅ | separate tables, column mapping, explicit dip convention and units; see scientific/drillholes.md |
| LAS / LAZ point clouds | .las .laz | laspy + lazrs | ✅ | LAS 1.0–1.4, all point formats; CRS from the WKT/GeoTIFF VLRs (or stated if absent; never re-labelled); original preserved; streamed statistics; see scientific/pointcloud.md |
| ASCII grid, ERDAS IMG, JPEG2000, VRT, NetCDF, Surfer GRD | .asc .img .jp2 .vrt .nc .grd | GDAL | ⬜ | depends on the drivers in the rasterio wheel |

Behaviour on import:
- The original upload is copied unchanged and checksummed (SHA-256).
- A missing CRS blocks the import until you declare one; the declaration is recorded as `user_assigned`.
- A raster without georeferencing (identity geotransform, no GCPs) is rejected.
- Invalid geometries are imported unchanged and listed in `metadata.validation`.
- Nodata is preserved as declared by the source.
- Delimited rows without valid coordinates are kept with a null geometry and counted.

## Export
| Format | Notes |
|---|---|
| GeoPackage | native CRS by default, or any CRS (true transformation) |
| GeoJSON | always WGS 84 lon/lat (RFC 7946) |
| FlatGeobuf | |
| Shapefile (.zip) | field names longer than 10 characters are shortened **explicitly**; `field_name_mapping.csv` is included |
| CSV | geometry as WKT; a `.prj` with the CRS is written alongside |
| GeoTIFF (COG) | rasters, native CRS |
| LAZ | classified copies of point clouds (all dimensions and VLRs kept) and the original LAS/LAZ |

Every vector export includes a `tf_fid` column (TerraForge feature id) so that features can be traced back.

## Downhole logs: LAS 1.2 / 2.0 (CWLS log ASCII standard)

Read with lasio; wrapped files are supported. The index must be measured depth, in metres or feet. Depth reference,
null values and hole assignment are handled as described in [scientific/drillholes.md](scientific/drillholes.md#downhole-logs-las-12--20).

The `.las` extension is shared with the binary ASPRS lidar format; files are told apart by content (`LASF`
signature vs. a `~V` section). LAS 3.0 and DLIS are not supported. Export writes canonical LAS 2.0 (DEPT = MD from
the collar in metres, NULL −999.25).
