# Database schema

Managed by Alembic (`backend/alembic/versions`). PostgreSQL 16 + PostGIS 3.

## projects
| column | type | notes |
|---|---|---|
| id | uuid PK | |
| name, description | text | |
| crs | varchar(64) | project CRS (EPSG code); default target for processing and read-out |
| state | jsonb | saved project document (see project-format.md) |
| state_schema_version | int | |
| autosave_state / autosave_at | jsonb / timestamptz | recovery slot; never overwrites `state` |
| metadata | jsonb | |
| created_at / updated_at | timestamptz | `updated_at` changes on save, not on autosave |

## datasets
| column | notes |
|---|---|
| id uuid PK, project_id FK (cascade) | |
| name, kind (`vector`/`raster`) | |
| data_status | `raw` · `corrected` · `processed` · `interpreted` |
| source_filename, source_format, source_layer | as uploaded |
| source_sha256 | checksum of the original (combined hash for multi-file sources such as shapefiles) |
| source_path | relative path of the preserved original (null for derived datasets) |
| storage_path | relative path of the raster working COG |
| crs_wkt, crs_epsg, crs_name | **WKT is authoritative**; EPSG is filled only when it matches with ≥ 90 % confidence |
| crs_origin | `source` · `user_assigned` · `transformed` · `inherited` |
| geometry_type, feature_count | |
| bounds_native, bounds_wgs84 | `[minx, miny, maxx, maxy]` |
| metadata | field schema, validation report, raster band info and statistics |
| produced_by_run_id | FK → processing_runs (lineage) |

## features
| column | notes |
|---|---|
| id bigserial PK | stable feature id (also the MVT feature id) |
| dataset_id FK (cascade), indexed | |
| properties jsonb | attribute values |
| geom_native geometry (no typmod) | native coordinates; SRID = EPSG or 0 |
| geom_wgs84 geometry(GEOMETRY, 4326), GiST | display and query geometry (2-D) |

## feature_edits (append-only audit log)
`id, dataset_id, feature_id, operation (insert|update|delete), before jsonb, after jsonb, created_at`. The `before` and `after` snapshots contain the properties and native WKT.

## processing_runs (provenance + job queue)
`id, project_id, operation, operation_version, software_version, library_versions jsonb, parameters jsonb, input_dataset_ids jsonb, output_dataset_ids jsonb, status (queued|running|succeeded|failed|interrupted), progress, message, warnings jsonb, error, created_at, started_at, finished_at`.

Imports are recorded as runs too (`import.vector`, `import.raster`), so every dataset's lineage starts at its original file.

## geo_schemas (migration 0002)

`id uuid, project_id FK (cascade), name, definition jsonb (SchemaDef without id), created_at, updated_at`.

Built-in schemas live in code (`terraforge/geology/schemas.py`) and are read-only.

Dataset binding is stored in `datasets.metadata.geology = {schema_id, schema_version, schema (snapshot), field_map}`.
