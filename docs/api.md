# HTTP API

The live, complete OpenAPI documentation is served at **`/api/docs`** (Swagger UI) and `/api/openapi.json`. Summary:

## System
- `GET /api/system/health`: status, PostGIS, GDAL, PROJ and library versions.

## Projects
- `GET|POST /api/projects`
- `GET|PATCH|DELETE /api/projects/{id}`
- `PUT /api/projects/{id}/state`: save the project document.
- `PUT /api/projects/{id}/autosave`, `GET|DELETE /api/projects/{id}/recovery`
- `GET /api/projects/{id}/validate?verify_checksums=true`
- `GET /api/projects/{id}/export`: `.tfproj.json`.
- `POST /api/projects/import` (multipart `file`)
- `POST /api/projects/{id}/duplicate`

## Upload, inspection and import
- `POST /api/uploads` (multipart `files`): stores and inspects; returns detected sources.
- `GET /api/uploads/{upload_id}/inspect?path=&layer=`
- `POST /api/projects/{id}/datasets/import?upload_id=`
  - Body: `{path, name?, layer?, assign_crs?, x_field?, y_field?, z_field?, delimiter?}`.
  - Returns **422** if the source lacks a CRS and `assign_crs` is not given.
  - Returns **422** if `assign_crs` conflicts with the CRS the source declares.

## Datasets
- `GET /api/projects/{id}/datasets`
- `GET|PATCH|DELETE /api/datasets/{id}`
- `GET /api/datasets/{id}/stats`, `/unique-values?field=`, `/histogram?band=&bins=`
- `GET /api/datasets/{id}/lineage`, `/provenance.json`, `/source` (original file)
- `GET /api/datasets/{id}/export?format=gpkg|geojson|fgb|shp|csv|tif&crs=`

## Features
- `GET /api/datasets/{id}/features?offset&limit&sort&order&filter_field&filter_op&filter_value&ids&bbox&geometry`
  - Filter operators: `eq ne lt le gt ge contains is_null not_null`. Numeric comparison applies when the value parses as a number.
- `GET /api/datasets/{id}/features/{fid}`: WGS 84 and native geometry, validity, measures.
- `POST /api/datasets/{id}/features`: `{geometry (GeoJSON, EPSG:4326), properties}`.
- `PATCH /api/datasets/{id}/features/{fid}`: `{geometry?, properties?, replace_properties?}`.
- `DELETE /api/datasets/{id}/features/{fid}`
- `POST /api/datasets/{id}/fields`: `{name, type: string|integer|real|boolean|date}`.
- `GET /api/datasets/{id}/edits`: audit log.
- `GET /api/datasets/{id}/extent?ids=`
- `POST /api/datasets/{id}/select`: `{geometry, predicate: intersects|within|contains}`.
- `GET /api/projects/{id}/identify?lon&lat&tolerance_m&dataset_ids=`

## Tiles
- `GET /api/tiles/vector/{dataset}/{z}/{x}/{y}.pbf`: MVT, layer `features`, feature id = feature id.
- `GET /api/tiles/raster/{dataset}/{z}/{x}/{y}.png?bands=1|r,g,b&vmin&vmax&cmap&resampling&gamma`
- `GET /api/tiles/colormaps`

## CRS
- `GET /api/crs/search?q=`, `GET /api/crs/info?code=`
- `POST /api/crs/transform`: `{source_crs, target_crs, coordinates: [[x, y], ...]}`. Returns coordinates plus the PROJ pipeline and its accuracy.

## Processing
- `GET /api/processing/operations`: descriptors with JSON-schema parameters, references and limitations.
- `POST /api/projects/{id}/jobs/validate`: `{operation, inputs, parameters}` → `{valid, errors, warnings}`.
- `POST /api/projects/{id}/jobs` → 202 with the queued run.
- `GET /api/projects/{id}/jobs`, `GET /api/jobs/{run_id}`
