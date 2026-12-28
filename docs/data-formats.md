# Supported data formats

<!-- docs-header -->
[Documentation](README.md) › Reference

> Every format that can be imported or exported, the engine that reads or writes it, and what the test suite covers.
<!-- /docs-header -->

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

## Downhole logs: LAS 1.2 / 2.0 / 3.0 (CWLS log ASCII standard) and DLIS (API RP66 v1)

- **LAS 1.2 / 2.0**: read with lasio; wrapped files are supported.
- **LAS 3.0**: read by TerraForge's own parser (`geology/las3.py`, after the CWLS LAS 3.0 specification). Every data
  section (`~Log_Data`, `~Core_Data[2]` …, with its `_Definition`) is a separate data set; `DLM` SPACE, COMMA and TAB,
  quoted strings and arrays (`NMR[1]`, `NMR[2]` …) are read. Text (`{S}`), date/time (`{D}`, `{T}`) and non-numeric
  channels are skipped and listed. Wrapped LAS 3.0 (`WRAP YES`, which the specification forbids) is refused, as
  is a row whose number of values differs from the number of channels.
- **DLIS**: read by TerraForge's own RP66 v1 reader (`geology/dlis.py`, pure Python + NumPy): visible and logical
  record structure, TIF-wrapped files, all 27 representation codes (including IBM and VAX floats), FILE-HEADER,
  ORIGIN, PARAMETER, CHANNEL and FRAME sets. Every frame of every logical file is a data set
  (`<logical file>:<frame>`). A frame is importable only when its index is `BOREHOLE-DEPTH` in a length unit
  (m, cm, mm, ft, in, 0.1 in); time-indexed frames are listed and refused. Channels with more than 16 values per
  sample (images, waveforms) are skipped and listed; smaller arrays become one curve per element. Encrypted
  records are skipped and counted. The reader is checked against dlisio (LGPL, used only by the tests).

The index must be measured depth. Depth reference, null values and hole assignment are handled as described in
[scientific/drillholes.md](scientific/drillholes.md#downhole-logs-las-12--20--30-dlis).

The `.las` extension is shared with the binary ASPRS lidar format; files are told apart by content (`LASF`
signature vs. a `~V` section). Export writes canonical LAS 2.0 (DEPT = MD from the collar in metres, NULL −999.25)
whatever the original format; the original file is exported too.
