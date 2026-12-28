# Database schema

<!-- docs-header -->
[Documentation](README.md) › Developer reference

> The PostgreSQL/PostGIS schema, table by table, with the Alembic migration that introduced each part.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [projects](#projects)
- [datasets](#datasets)
- [features](#features)
- [feature_edits (append-only audit log)](#feature_edits-append-only-audit-log)
- [processing_runs (provenance + job queue)](#processing_runs-provenance--job-queue)
- [geo_schemas (migration 0002)](#geo_schemas-migration-0002)
- [Drillholes (migration 0003)](#drillholes-migration-0003)
- [Geophysical surveys (no migration)](#geophysical-surveys-no-migration)
- [sections (migration 0005)](#sections-migration-0005)
- [Migration 0004](#migration-0004)
- [Accounts, sessions, membership and audit (migration 0006)](#accounts-sessions-membership-and-audit-migration-0006)
- [Downhole logs and drillhole edits (migrations 0008, 0009)](#downhole-logs-and-drillhole-edits-migrations-0008-0009)
- [Dataset kinds (migration 0010)](#dataset-kinds-migration-0010)
- [Variogram models (migration 0011)](#variogram-models-migration-0011)
<!-- /toc -->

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
`id, project_id, operation, operation_version, software_version, library_versions jsonb, parameters jsonb, input_dataset_ids jsonb, output_dataset_ids jsonb, status (queued|running|succeeded|failed|interrupted), progress, message, warnings jsonb, error, submitted_by, created_at, started_at, finished_at`. `submitted_by` (migration 0007) is the account e-mail, `local` in single-user mode, or `system`.

Imports are recorded as runs too (`import.vector`, `import.raster`), so every dataset's lineage starts at its original file.

## geo_schemas (migration 0002)

`id uuid, project_id FK (cascade), name, definition jsonb (SchemaDef without id), created_at, updated_at`.

Built-in schemas live in code (`terraforge/geology/schemas.py`) and are read-only.

Dataset binding is stored in `datasets.metadata.geology = {schema_id, schema_version, schema (snapshot), field_map}`.

## Drillholes (migration 0003)

| Table | Columns / notes |
|---|---|
| `bh_collars` | `id, dataset_id (kind = boreholes), hole_id (unique per dataset), x, y, z, total_depth, azimuth, dip (positive down), properties jsonb, desurvey jsonb {method, step, trace {md, xyz, warnings, dogleg_severity}}, geom_wgs84 Point` |
| `bh_surveys` | `id, collar_id, depth (m), azimuth, dip (positive down), properties` |
| `bh_intervals` | `id, collar_id, table_name, depth_from, depth_to (m), properties` |

The borehole dataset's `metadata` holds:
- `conventions` (source dip convention and units, stored units, azimuth reference, desurvey method);
- `tables` (fields and units per interval table, coverage flag, source file);
- `validation` (issues and counts);
- `derived` (ids of the collar, trace and interval layer datasets).

## Geophysical surveys (no migration)

A survey is a point dataset. Its registration is stored in `datasets.metadata.geophysics`:
- method, channel, `channel_kind`, units;
- line and order fields;
- survey information;
- field direction (I, D, F and its source);
- last QC summary: parameters, counts, flagged ids, per-line statistics, run id.

Grids derived from it carry `metadata.geophysics` with `quantity`, `units`, `field` and `chain` (operations applied).

## sections (migration 0005)

| Column | Notes |
|---|---|
| `id, project_id` | cascade-deleted with the project |
| `name` | e.g. `A–A′` |
| `crs_wkt, crs_epsg, crs_name` | projected section CRS (metres) |
| `line jsonb` | `[[x, y], ...]` vertices A → A′ in the section CRS |
| `line_wgs84` | LineString 4326 (densified) for display |
| `width` | projection half-width (m) |
| `settings jsonb` | data selection: DEM, layers, drillhole sets, interval table/field, azimuth reference |
| `display jsonb` | `ve`, `z_min`, `z_max` |
| `interpretation jsonb` | `{features: [{id, kind, role, coords [[d, z]], properties}], data_status: "interpreted"}` — true metres |
| `interpretation_version` | incremented at each save (optimistic concurrency) |

Projected observations are not stored: `/data` recomputes them from the current datasets.

## Migration 0004

`features.geom_native` is now an unconstrained `geometry` column (2D or 3D, Z preserved).

## Accounts, sessions, membership and audit (migration 0006)

| Table | Columns | Notes |
|---|---|---|
| `users` | id, email (unique, lower-case), display_name, password_hash, is_admin, is_active, created_at, last_login_at, password_changed_at | `password_hash` = `scrypt$N$r$p$salt$hash` |
| `auth_sessions` | id, token_sha256 (unique), user_id → users (cascade), created_at, expires_at, last_seen_at, ip, user_agent | only the token's SHA-256 is stored |
| `project_members` | id, project_id → projects (cascade), user_id → users (cascade), role (owner\|editor\|viewer, check constraint), unique (project_id, user_id) | |
| `audit_events` | id bigserial, at, user_id, user_email, action, method, path, status, project_id, ip, details jsonb | append-only; no foreign keys, so events outlive deleted accounts and projects |

Audit actions:
- `api.request`
- `auth.login`, `auth.login_failed`, `auth.login_throttled`, `auth.logout`, `auth.password_changed`,
  `auth.password_change_failed`
- `user.bootstrap_admin`, `user.created`, `user.updated`
- `request.rejected_origin`

## Downhole logs and drillhole edits (migrations 0008, 0009)

| Table | Columns | Notes |
|---|---|---|
| `bh_logs` | id, dataset_id → datasets, collar_id → bh_collars (cascade), log_set, mnemonic, unit, description, depth float8[], value float8[], source_file, run_id, properties jsonb, created_at | `depth` = MD from collar in metres, increasing; `value` NaN = no data; unique (collar_id, log_set, mnemonic); check `cardinality(depth) = cardinality(value)` |
| `bh_edits` | id, dataset_id → datasets, hole_id, action (create\|update\|delete), revision, reason, before jsonb, after jsonb, user_email, run_id, created_at | append-only; unique (dataset_id, hole_id, revision) gives optimistic concurrency |

The LAS originals are stored in `datasets/<borehole dataset>/logs/<log set>/`.

## Dataset kinds (migration 0010)

`datasets.kind` is `varchar(32)`. The kinds are vector, raster, boreholes, ert, ert_model, seismic, geomodel,
geomodel_uncertainty and pointcloud.

## Variogram models (migration 0011)

`variogram_models` holds saved variogram models: `id`, `project_id` (cascade), `name`, `version` (unique per project
and name), `dataset_id` (set null), `source`, `model`, `experimental`, `fit` (JSONB), `notes`, `created_by`,
`software_version` and `created_at`. Saving under an existing name inserts a new version; rows are never updated.

`service_credentials` (migration 0012) holds credentials for authenticated web services: `id`, `project_id`
(cascade), `label`, `origin` (scheme://host:port), `auth_type` (`basic`, `bearer`, `header`, `query`), `username`,
`param_name` (header or query-parameter name), `secret_enc` (the secret encrypted with Fernet; the key is outside the
database), `created_by`, `created_at`, `last_used_at`. The API never returns `secret_enc` or the secret.
