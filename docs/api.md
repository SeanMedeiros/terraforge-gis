# HTTP API

<!-- docs-header -->
[Documentation](README.md) › Developer reference

> Summary of the HTTP API by area; the complete, live OpenAPI description is served by every instance at /api/docs.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [System](#system)
- [Authentication and authorisation](#authentication-and-authorisation)
- [Projects](#projects)
- [Upload, inspection and import](#upload-inspection-and-import)
- [Datasets](#datasets)
- [Features](#features)
- [Tiles](#tiles)
- [Web services (OGC, STAC)](#web-services-ogc-stac)
- [CRS](#crs)
- [Processing](#processing)
- [Geology](#geology)
- [Cartography](#cartography)
- [Drillholes](#drillholes)
- [Geophysics](#geophysics)
- [Resistivity / IP](#resistivity--ip)
- [Radiometrics](#radiometrics)
- [Raster tools (processing operations)](#raster-tools-processing-operations)
- [Point clouds](#point-clouds)
- [3-D geological model](#3-d-geological-model)
- [Electromagnetics](#electromagnetics)
- [Seismic](#seismic)
- [Cross-sections](#cross-sections)
<!-- /toc -->

The live, complete OpenAPI documentation is served at **`/api/docs`** (Swagger UI) and `/api/openapi.json`. Summary:

## System
- `GET /api/system/health`: status, PostGIS, GDAL, PROJ and library versions.

## Authentication and authorisation
With `TERRAFORGE_AUTH_MODE=local` every `/api` route needs a session, except health, `auth/status`, `auth/login`
and the API documentation; requests without one get **401**. A project, dataset, section, run or upload the caller
may not see answers **404**; a role that is too low answers **403**.

Required project role:

| Role | Requests |
|---|---|
| viewer | GET/HEAD, and the read-only POSTs `…/select`, `…/structural/stereonet`, `…/geomodels/preview`, `…/jobs/validate`, `…/duplicate` |
| editor | every other change |
| owner | `DELETE /api/projects/{id}` and changes to members |

Browser sessions are cookies. Scripts sign in with `issue_token: true` and send `Authorization: Bearer <token>`.
State-changing cookie requests must come from the same origin.

- `GET /api/auth/status` returns `{mode: none|local, authenticated, setup_required, user}`.
- `POST /api/auth/login {email, password, issue_token?}` sets the `tf_session` cookie, or returns `token`. It
  answers 401 for bad credentials and 429 when throttled.
- `POST /api/auth/logout` and `POST /api/auth/password {current_password, new_password}`. A password change signs
  out the account's other sessions.
- Administrators:
  - `GET|POST /api/admin/users`
  - `PATCH /api/admin/users/{id} {display_name?, is_admin?, is_active?, password?}`
  - `GET /api/admin/audit?action=&user_email=&project_id=&limit=&offset=`
- Members:
  - `GET /api/projects/{id}/members` (any member) returns `{mode, your_role, members}`.
  - `PUT /api/projects/{id}/members {email, role}` and `DELETE /api/projects/{id}/members/{user_id}` (owner only).
    A project keeps at least one owner.
- `GET /api/projects` lists only the caller's projects (all of them for administrators), with `your_role`.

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

## Web services (OGC, STAC)
- `POST /api/ogc/inspect`: `{url, kind: auto|wms|wmts|wfs|ogcapi|stac}` → the service and its layers (see
  [web-services.md](web-services.md)). A queryable WMS layer's `add.info` holds the GetFeatureInfo URL and formats; a WMTS layer's holds URL templates per
  format.
- `POST /api/ogc/featureinfo`: `{url, version, layers, styles, bbox (EPSG:3857), width, height, i, j, formats,
  feature_count}` → `{format, url, features: [{layer, type, id, properties}], text}`. 502 with the service's message
  when it refuses.
- `POST /api/ogc/wmts-featureinfo`: `{templates: {format: URL with {z} {x} {y} {i} {j}}, z, x, y, i, j}` → the same
  answer shape; the preferred format's template is filled in (a WMTS layer's `add.info.templates`).
- `POST /api/ogc/tiles`, `POST /api/ogc/stac/search`, `POST /api/projects/{id}/ogc/import`.

## CRS
- `GET /api/crs/search?q=`, `GET /api/crs/info?code=`
- `POST /api/crs/transform`: `{source_crs, target_crs, coordinates: [[x, y], ...]}`. Returns coordinates plus the PROJ pipeline and its accuracy.

## Processing
- `GET /api/processing/operations`: descriptors with JSON-schema parameters, references and limitations.
- `POST /api/projects/{id}/jobs/validate`: `{operation, inputs, parameters}` → `{valid, errors, warnings}`.
- `POST /api/projects/{id}/jobs` → 202 with the queued run.
- `GET /api/projects/{id}/jobs`, `GET /api/jobs/{run_id}`

## Geology
- `GET /api/projects/{id}/geology/schemas`: built-in and custom schemas.
- `POST /api/projects/{id}/geology/schemas`: `{definition}` (custom schema, validated).
- `PUT /api/projects/{id}/geology/schemas/{schema_id}`: update a custom schema (its version is bumped).
- `POST /api/projects/{id}/geology/layers`: `{schema_id, name, crs?}` creates an empty geological layer.
- `PUT /api/datasets/{id}/geology`: `{schema_id, field_map?}` binds a schema (auto-matching by name when `field_map` is omitted).
- `DELETE /api/datasets/{id}/geology`: unbinds.
- `GET /api/datasets/{id}/geology/qc`: QC report.
- `POST /api/geology/orientation/convert`:
  - Body: `{text}`, or `{kind, convention, azimuth, inclination}`, optionally with `rake`.
  - Returns every convention, the quadrant notation and the pole.
- `POST /api/geology/orientation/intersection`: `{plane1: [dd, dip], plane2: [dd, dip]}`.
- `GET /api/datasets/{id}/structural/fields`: field suggestions from schema roles or field names.
- `POST /api/datasets/{id}/structural/stereonet`:
  - Body: `{convention, azimuth_field, inclination_field, type_field?, types?, ids?, projection, great_circles, declination, rose_bin, contours?: none|kamb|exponential_kamb, contour_units?: sigma|mud, contour_sigma?, contour_levels?}`.
  - Returns: projected items, Fisher and eigen statistics, the α95 cone, the girdle, rose counts, and skipped records with reasons.
  - With `contours`, `stats.density` holds:
    - `method`, `units`, `expected_uniform` and `counting_angle_deg`/`counting_area_percent` (Kamb);
    - `max` with its trend/plunge;
    - `levels` and `contours[{level, paths}]` in projected coordinates;
    - the `grid` (101 × 101, rows south→north) and a `note`.

## Cartography
- `POST /api/cartography/grid`:
  - Body: `{crs, bounds_wgs84: [w, s, e, n], interval?, samples?}`.
  - Returns grid lines (densified lon/lat polylines with their values), the interval, CRS info, and the convergence and scale factor at the centre.
- `POST /api/cartography/projection-properties`: `{crs, lon, lat}` → meridian convergence, point scale factor, areal scale.

## Drillholes
- `POST /api/projects/{id}/boreholes/import?upload_id=`
  - Body: `{name, crs, depth_units, elevation_units, dip_convention, azimuth_reference, collar{...}, survey{...}|null, intervals[{path, table, hole_id, depth_from, depth_to, full_coverage, units}], trace_step, dls_warn}`.
- `GET /api/projects/{id}/boreholes`: borehole datasets.
- `GET /api/datasets/{id}/boreholes/holes`: hole summaries with issue counts.
- `GET /api/datasets/{id}/boreholes/holes/{hole_id}`: collar, surveys, desurveyed trace, intervals, issues, conventions.
- `GET /api/datasets/{id}/boreholes/validation`
- `GET /api/datasets/{id}/boreholes/holes/{hole_id}` also returns `logs` (curve list) and `revision`.
- `GET /api/datasets/{id}/boreholes/export`: ZIP of canonical tables, plus `logs/` (CSV, canonical LAS and the originals) and `edits.json`.
- **Downhole logs**:
  - `GET /api/datasets/{id}/boreholes/logs/inspect?upload_id=`: one entry per data set (a LAS 1.2/2.0 file, a LAS 3.0
    data section or a DLIS frame): `key` (`path#data_set`), `format` (`LAS`, `LAS3`, `DLIS`), `data_set`,
    `importable` and `refused` (why not), header, curves, depth unit and `depth_factor` (m per unit),
    depth-reference hint and suggested hole.
  - `POST /api/datasets/{id}/boreholes/logs/import?upload_id=` with body
    `{log_set, files[{path, data_set?, hole_id, depth_offset_m, depth_unit?, curves?}], extra_nulls?, replace?}`.
    `depth_offset_m` is required; stored MD = log depth − offset. `data_set` is required when the file holds more
    than one importable data set. The same curve for one hole from two data sets is refused (422).
  - `GET /api/datasets/{id}/boreholes/logs`: log sets and the curve catalogue. `DELETE /api/datasets/{id}/boreholes/logs/{log_set}`.
  - `GET /api/datasets/{id}/boreholes/holes/{hole_id}/logs?mnemonics=GR,RES&step=`: curves (MD in m, `null` = no data).
    `step` block-averages them.
- **Editing** (editor role; canonical units m and dip positive down; `reason` is required):
  - `PATCH /api/datasets/{id}/boreholes/holes/{hole_id}` with body `{reason, base_revision, collar?, surveys?, intervals?{table: [{from, to, properties}]}}`.
    Answers 409 when `base_revision` is outdated.
  - `POST /api/datasets/{id}/boreholes/holes` with body `{hole_id, reason, collar, surveys?, intervals?}`.
  - `DELETE /api/datasets/{id}/boreholes/holes/{hole_id}?reason=&base_revision=`.
  - `GET /api/datasets/{id}/boreholes/edits?hole_id=`: history with before/after states.
  - `POST /api/datasets/{id}/boreholes/bulk-edit/preview`:
    - body `{target (intervals|collars), table?, holes?[], where?{field, op (eq|ne|lt|le|gt|ge|in|empty|not_empty), value}, action{kind (set|replace|scale|offset|clear|delete), field?, value?, old?, factor?, unit?}}`;
    - returns `{holes_checked, holes_changed, rows_matched, rows_changed, rows_deleted, rows_skipped_not_numeric, holes[{hole_id, revision, rows_changed, examples[{before, after}]}], base_revisions{hole: revision}}`; nothing is written.
  - `POST /api/datasets/{id}/boreholes/bulk-edit`: the same body plus `reason` and the preview's `base_revisions`.
    - 409 when any hole changed since the preview;
    - returns `{…counts, run_id, holes[], updated_layers[], issues, data_status}`; one `borehole.bulk_edit` run, one history entry per hole.
  - `GET /api/datasets/{id}/boreholes/holes/{hole_id}/revisions/{r}`: `{state, current_revision, logs_not_restorable}`. The state of the hole at revision r (0 = as imported) is rebuilt from the history; `state` is null when the hole did not exist.
  - `POST /api/datasets/{id}/boreholes/holes/{hole_id}/revert` with body `{revision, reason, base_revision}`.
    - Saves the state of that revision as a new edit (update, re-creation or deletion; only the differing parts are written).
    - Returns the edit result plus `reverted_to` and `logs_not_restored?`.
    - 409 on an outdated `base_revision`; 422 when the hole is already in that state.

## Geophysics
- `GET /api/geophysics/methods`: implemented and planned methods.
- `POST /api/geomag/igrf` with `{latitude, longitude, height_m, date}` (geodetic WGS84; height above the ellipsoid in m; date as decimal year or ISO date): IGRF-14 `field{x, y, z, f, h, d, i}` (nT, degrees) and `secular_variation` (nT/yr, arc-minutes/yr), `definitive`, `warnings`. 422 for dates outside 1900–2035.
- `PUT /api/datasets/{id}/geophysics`: register a point layer as a survey (magnetics or gravity).
  - Gravity adds `gravity{elevation_field, height_type: ellipsoidal|orthometric, geoid_field, station_field, time_field, base_field, base_gravity_mgal, calibration_factor, datum}` and channel kinds `relative_reading|observed_gravity|free_air_anomaly|bouguer_anomaly`.
  - Body: `{method: "magnetics", channel, channel_kind: total_field|anomaly, units, line_field, order_field, data_status, survey{platform, instrument, acquisition_date, sensor_height_m, line_spacing_m, line_direction_deg, contractor, processing_applied, notes}, field{inclination, declination, intensity_nt, model, epoch, latitude, longitude, height_m}|null}`.
  - Returns 422 for unknown fields, non-numeric channels, a geographic CRS, or methods not implemented.
- `GET | DELETE /api/datasets/{id}/geophysics`
- `POST /api/datasets/{id}/geophysics/qc`
  - Body: `{dummies[], vmin, vmax, spike_k, spike_floor, gap_factor}`.
  - Stores a summary with flagged ids in the dataset metadata and records a `geophysics.qc` provenance run.
- `GET /api/datasets/{id}/geophysics/lines`: per-line statistics and issues.
- `GET /api/datasets/{id}/geophysics/profile?line=`: ordered distance, values, fourth difference and flags.
- Processing operations (`/api/projects/{id}/jobs`):
  - `geophysics.grid`;
  - `gravity.reduce` (drift, normal gravity, free-air, atmospheric, Bouguer, terrain): outputs a station layer with every term, registered as a Bouguer-anomaly survey;
  - `potential.upward_continuation`, `potential.downward_continuation`, `potential.vertical_derivative`, `potential.horizontal_derivative`, `potential.regional_residual`;
  - `magnetics.analytic_signal`, `magnetics.reduction_to_pole`, `magnetics.reduction_to_equator`.

  Output grids carry `metadata.geophysics` (quantity, units, field, chain of operations).

## Resistivity / IP
- `POST /api/projects/{id}/ert/import?upload_id=`
  - Body: `{name, path, format: unified|csv_positions, columns?, crs, line_start [E, N], azimuth | line_end, elevation: file|dem|flat, dem_id?, ip_units}`.
  - Creates an `ert` dataset (canonical CSV tables, original preserved) and a georeferenced electrode point layer.
- `POST /api/datasets/{id}/ert/qc`
  - Body: `{max_recip_pct, max_k, rhoa_min, rhoa_max}`.
  - Writes flags (values untouched) and records an `ert.qc` run.
- `GET /api/datasets/{id}/ert/pseudosection`: plotting positions (mean x, Edwards median depth), ρa, IP, flags, reciprocal errors.
- Processing `resistivity.invert` (SimPEG):
  - Parameters `{rel_error, floor, max_iter, cell_size, depth, exclude_flagged, invert_ip, ip_rel_error, ip_floor_mv_v, regularisation (smooth|blocky), max_irls, doi, doi_factor, doi_cutoff, doi_alpha_scale}`.
- Processing `em.invert_1d` (input `survey`: a registered FDEM survey, or a central-loop, offset-loop or airborne TDEM survey; `mode: independent|lci`, `lateral`, `gap_factor` for the laterally constrained inversion — `settings.lci` in the result, `segment` per sounding in `/em/model`): parameters `{n_layers, first_thickness, depth, rel_error, floor, susceptibility, use_inphase, stride, max_iter}`. Output kind `em_model`; `metadata.em_model` holds `{system, survey_id, n_soundings, n_inverted, layers{n, first_thickness_m, halfspace_top_m, tops_m}, errors, settings, chi2{median, n_over_2}, sigma_range_S_m, lines, warnings}`.
- `GET /api/datasets/{id}/em/model?line=`: per line `{distance, station, x, y, tops, sigma[sounding][layer] (S/m), chi2, dobs, dpred, lines, meta}`; `…/em/model.csv`: one row per sounding and layer.
- Processing `resistivity.invert3d` (inputs `line1`, `line2` and optional `line3`…`line8`, all `ert`, same CRS): parameters `{rel_error, floor, max_iter, cell_size, depth, exclude_flagged}`. Output kind `ert_model3d`; `metadata.ert_model3d` holds `{lines[{id, name, n_used, n_total, electrodes}], origin, cell_size, shape [nx, ny, nz], n_data_used, settings, chi2_history, rho_range, warnings}`.
- `GET /api/datasets/{id}/ert3d/model`: `{origin, size, shape, rho, coverage}` (flat lists, x fastest, then y, then z ascending; `null` above the surface), electrodes, observed/predicted ρa; `…/ert3d/model.vti` (VTK ImageData) and `…/ert3d/model.csv` (cell centres).
- Processing `resistivity.timelapse` (inputs `baseline`, `monitor`, both `ert`): parameters `{method (difference|independent), rel_error, change_rel_error, floor, max_iter, cell_size, depth, exclude_flagged, max_electrode_shift}`. Output `ert_model` whose `metadata.ert_model.timelapse` holds `{method, baseline_id/name, monitor_id/name, n_common, electrode_shift_m, change_rel_error, baseline_chi2, monitor_chi2, change_range}`; `/ert/model` adds `rho_baseline` and `change` (%), and the CSV `baseline_resistivity_ohm_m` and `change_pct`.
  - With `doi`, `metadata.ert_model.doi` holds `{method, factor, cutoff, alpha_s, alpha_scale, reference_rho[2], chi2[2], iterations[2], depth_median, depth_range}`.
  - Produces an `ert_model` dataset.
- `GET /api/datasets/{id}/ert/model`: core-mesh resistivity, chargeability and coverage, plus observed/predicted ρa and settings; `doi_index` (same grid) and `doi_depth` (per column, m below the surface) when computed.
- `GET /api/datasets/{id}/ert/model.csv`: cell centres with along-line x, elevation, easting/northing, ρ, η, coverage and the DOI index.

## Radiometrics
- Registration: `PUT /api/datasets/{id}/geophysics` with `method = radiometrics`, `channel_kind ∈ {concentration, count_rate, dose_rate}` and a `radiometrics` block:
  `{k_field, u_field, th_field, tc_field?, k_units %|cps, u_units ppm|cps, th_units ppm|cps, tc_units?, corrections_applied?}`.
- `POST /api/datasets/{id}/geophysics/qc` accepts `channel`; results are stored in `qc_by_channel`.
- `geophysics.grid` accepts `channel`. `exclude_flagged` needs a QC run on that channel.
- Processing:
  - `radiometrics.derived` (`{min_k, min_th}`) → point layer with `dose_ngy_h, u_th, u_k, th_k`;
  - `radiometrics.ternary` (inputs `k, th, u`; `{p_low, p_high}`) → RGBA COG, limits in `metadata.ternary`;
  - `radiometrics.grid_ratio` (inputs `numerator, denominator`; `{min_denominator}`).

## Raster tools (processing operations)
- `raster.calculator`:
  - inputs `A` (required), `B`–`F` (optional);
  - parameters `{expression, resampling: nearest|bilinear|cubic}`.
- `raster.clip`: inputs `raster`, `mask` (polygons); parameters `{band, crop, all_touched, nodata}`.
- `raster.resample`: parameters `{resolution, method}`.
- `raster.contours`: parameters `{band, interval, base, levels, index_every}`. Output: a LineString layer with `elev`, `index`, `closed`.
- `raster.zonal_stats`: inputs `raster`, `zones`; parameters `{band, all_touched, prefix}`.
- Operation descriptions (`GET /api/processing/operations`) now flag optional inputs (`"optional": true`). Validation and execution accept them missing.

## Point clouds
- Import via `POST /api/projects/{id}/datasets/import?upload_id=` (`.las`/`.laz`; `assign_crs` only if the file has no CRS). This creates a `pointcloud` dataset and a footprint layer.
- `GET /api/datasets/{id}/pointcloud/preview.bin?max_points=`: little-endian binary.
  - Header: `uint32 n, float64 ox, float64 oy`.
  - Then the arrays, in order: `n×float32 x, y` (relative to ox/oy), `n×float32 z`, `n×uint8 class`, `n×uint16 intensity`, `n×uint8 return number`.
- `GET /api/datasets/{id}/pointcloud/download`: the stored LAS/LAZ.
- Processing:
  - `pointcloud.classify_ground`: parameters `{remove_low_noise, low_noise_threshold_m, low_noise_k, cell_m, max_window_m, slope, dh0_m, dh_max_m, keep_existing_classes}`; writes a new LAZ dataset.
  - `pointcloud.rasterize`: parameters `{product: dtm|dsm|chm|density|intensity, resolution_m, method: tin|idw, classes, max_gap_m}`; writes a raster.

## 3-D geological model
- `GET /api/projects/{id}/geomodels/defaults?dem_id=`: extent from the DEM bounds, with the z range from the DEM statistics (−1000 m below the minimum); default resolution.
- `POST /api/projects/{id}/geomodels/preview?dem_id=` (body: model specification): collects the constraints exactly as the job does. Returns `{ok, error, warnings, constraints: {points, orientations, by_source}, points, orientations}`.
- Processing `geomodel.compute`:
  - input `dem`; parameters `{name, extent[6], resolution[3], series[{name, kind: stratigraphic|fault, relation: erode|onlap, units[]}], basement, colors, sources[]}`;
  - source types: `map_units`, `contact_lines`, `points`, `orientations`, `drillholes`, `section`, `fault_traces`;
  - outputs a `geomodel` dataset and the modelled geological map (vector).
- `GET /api/datasets/{id}/geomodel/scene`: axes, units, colours, surfaces (flat vertex/face arrays), inputs, topography, desurveyed drillholes with mapped intervals.
- `GET /api/datasets/{id}/geomodel/block.bin`: lithology ids as bytes, index i + nx·(j + ny·k); 0 = air.
- `GET /api/datasets/{id}/geomodel/download/{model.vti|surfaces.obj|inputs.json}`.
- `GET /api/datasets/{id}/boreholes/values?table=&field=`: distinct values of an interval field, with counts.
- `GET /api/datasets/{id}/boreholes/stats?table=&field=`: exploratory statistics (read-only).
  - **Optional parameters**: `domain_table`, `domain_field`, `weighting` (length|count), `bdl`, `negative_is_bdl`, `lag`, `n_lags`, `bins`, `log_histogram`, `decluster`, `decluster_cell` (empty: searched), `decluster_criterion` (min|max), `decluster_ay`, `decluster_az`.
  - **Response**: `counts`, `parameters` (incl. the lag used) and, per domain in `groups` (plus `All`): `describe`, `histogram`, `probability`, `deciles`, `top_cut`, `caps`, `variogram`, `declustering` (`{cell_size, criterion, chosen, mean, naive_mean, change, curve[{cell_size, mean}], weight_min, weight_max, excluded_not_located, anisotropy}` or null).
- **Block models**:
  - Processing `blockmodel.krige`:
    - inputs: `boreholes` and, optionally, `model` (a geomodel);
    - parameters: `{name, variogram_id, block_size[3], extent?[6], padding, units?, method (ok|sk), sk_mean?, decluster, decluster_cell?, search{ranges?[3], azimuth?, dip?, rake?, min_samples, max_samples, max_per_hole?, max_per_octant?, min_octants}, discretisation[3], cross_validation}`;
    - output: a `block_model` dataset; `metadata.block_model` holds the grid, statistics, cross-validation, warnings, the variogram version and the search.
  - Coregionalisation (two variables of one interval table):
    - `POST /api/datasets/{id}/boreholes/coregionalisation/experimental`, body `{table, field, secondary_field, domain_table?, domain_field?, domain_value?, bdl, negative_is_bdl, top_cut?, secondary_top_cut?, directions[…], lag?, n_lags, lag_tol, pairs}` → `{variograms{"0,0", "1,1", "0,1"}, variables, lag, data{primary, secondary, isotopic, correlation, covariance}}`. The cross variogram uses the intervals with both values; 422 when fewer than 3 have both or the two fields are the same.
    - `POST /api/projects/{id}/coregionalisation/fit`, body `{variables[2], experimental{"0,0", "1,1", "0,1"}, structures[{type, ranges[3]}] (1–3), azimuth, dip, rake, nugget (bool), weights (pairs|pairs_h2|equal)}` → `{model{kind: "lmc", variables, nugget[2][2], structures[{type, ranges, sill[2][2]}], azimuth, dip, rake}, stats{iterations, lags_used, weighted_rmse, warnings}, correlation, curves}` (Goulard–Voltz; every matrix positive semi-definite).
    - `POST /api/projects/{id}/coregionalisations`, body `{name, dataset_id, source (as the experimental body), model, experimental, fit?, notes}` → a saved version (stored with the variogram models: `model.kind` = "lmc", `source.kind` = "coregionalisation"). 422 when a matrix is not positive semi-definite or the variables are not `[field, secondary_field]`.
  - Processing `blockmodel.cokrige`:
    - inputs as `blockmodel.krige`;
    - parameters `{name, coregionalisation_id, block_size[3], extent?, padding, units?, method (ock|sock), search{…}, secondary_max_samples (0–128), discretisation[3]}`;
    - output fields: `estimate`, `cokriging_variance`, `ok_variance`, `variance_reduction`, `secondary_weight`, `n_samples`, `n_secondary`, `n_holes`, `mean_distance`, `in_domain`;
    - `metadata.block_model.cokriging` holds `{secondary_field, secondary_unit, means, secondary_max_samples, correlation}`.
    - `blockmodel.krige`, `blockmodel.ik` and the change of support refuse coregionalisations; `blockmodel.cokrige` refuses single-variable variograms.
  - Processing `blockmodel.cck` (collocated co-kriging, Markov model 1):
    - inputs `boreholes`, exactly one of `secondary_raster` (raster) or `secondary_model` (block_model), optional `model` (geomodel);
    - parameters as `blockmodel.krige` plus `secondary_band` (raster, default 1), `secondary_field` (block model; required), `rho?` (|ρ| < 1; default from the collocated pairs); `method` ok → `ock`, sk → `sck`. With a block-model secondary, its grid is used;
    - output fields: `estimate`, `kriging_variance`, `secondary`, `secondary_weight`, `weight_sum`, `n_samples`, `n_holes`, `mean_distance`, `in_domain`; `metadata.block_model.collocated` holds `{secondary{kind, id, name, field|band}, support (point|block), rho, rho_source, rho_pairs, b, n_pairs, mean_z, mean_y, var_y, var_z_pairs}`.
    - `blockmodel.uc` refuses collocated models.
  - Processing `blockmodel.ik` (indicator kriging):
    - inputs as `blockmodel.krige`;
    - parameters: `{name, variogram_ids[1..30], thresholds?, block_size[3], extent?, padding, units?, method (ok|sk), decluster, decluster_cell?, search{…}, discretisation[3]}`. One variogram per threshold (multiple-indicator), or one for all (median-indicator; `thresholds` then required). Without `thresholds`, they are taken from the indicator variograms;
    - output: a `block_model` dataset with fields `estimate` (E-type), `local_variance`, `p_above_1…K`, `cdf_correction`, `n_samples`, `n_holes`, `mean_distance`, `in_domain`; `metadata.block_model.indicator` holds `{variant, thresholds, global_cdf, class_means, class_variances, class_counts, curve[{cutoff, fraction, volume, mean_above}], weights}`, `method` is `ik_ok` or `ik_sk`, and `variograms` lists the versions used.
    - `blockmodel.krige` and the change of support refuse indicator variograms.
  - Processing `blockmodel.uc` (uniform conditioning):
    - input `panels`: a `block_model` made by `blockmodel.krige` (indicator, co-kriging and uniform-conditioning models are refused);
    - parameters `{name, smu_size[3], smu_discretisation[3], cutoffs[1..12] (increasing), decluster, decluster_cell?, variance (data|sill), panel_variance (experimental|kriging), hermite_terms}`;
    - output: a `block_model` on the panel grid with `estimate`, `y_star` and `tonnage_k`, `grade_k`, `metal_k` per cut-off; `metadata.block_model.uc` holds `{cutoffs, smu_size, panel_size, smu_per_panel, r, r_panel, s, rho, var_smu, var_panel, var_panel_estimates, variance_captured, curve[{cutoff, tonnage, metal, grade, volume}], global_dgm[…], panel_model{id, name}, declustering}`; `method` is `uc`.
    - `blockmodel/cutoff` on such a model returns the uniform-conditioning curve (`uc: true`).
  - Processing `blockmodel.ik_support` (change of support of indicator distributions, affine):
    - input `ik_model`: a `block_model` made by `blockmodel.ik`;
    - parameters `{name, variogram_id (a variogram of the grades on the same data), smu_size[3], smu_discretisation[3], cutoffs? (≤ 12, increasing; default the thresholds), method: "affine"}`;
    - output: a `block_model` with `estimate` (E-type), `local_variance_smu`, `tonnage_k`, `grade_k`, `metal_k`; `metadata.block_model.smu_support` holds `{method, f, gamma_bar_panel, gamma_bar_smu, cutoffs, smu_size, panel_size, smu_per_panel, curve[…], point_curve[…], variogram, ik_model}`; `blockmodel/cutoff` returns its curve.
  - Read-only endpoints under `/api/datasets/{id}/blockmodel/`:
    - `field.bin?field=`: float32 per block, x fastest, NaN = no value; the fields are those in `metadata.block_model.fields`;
    - `samples`: the data used;
    - `swath?axis=&bands=`;
    - `cutoff?n=` (for an indicator model: the indicator curve, `indicator: true`);
    - `download/{blocks.csv|blocks.vti|blocks.npz}`.
- **Variography** (the three POSTs below are read-only):
  - `POST /api/datasets/{id}/boreholes/variogram/experimental`
    - body: `{table, field, domain_table?, domain_field?, domain_value?, bdl, negative_is_bdl, top_cut?, indicator_threshold?, directions[{azimuth, dip, angle_tol, bandwidth?, label}], lag?, n_lags, lag_tol, pairs (all|between_holes|within_holes)}`;
    - returns `{directions[{…, lags[{lag, h, pairs, gamma}]}], lag, data{n, mean, variance, holes, unit, indicator?}, counts}`;
    - with `indicator_threshold` the values are replaced by 1 where value ≤ threshold, else 0 (422 when the indicator is constant), and `data.indicator` is `{threshold, proportion_below, raw_mean, raw_variance}`; the same field is accepted by the map, and a saved model keeps it in `source`.
  - `POST /api/datasets/{id}/boreholes/variogram/map`
    - body: data fields plus `plane` (horizontal|vertical_ns|vertical_ew|major_semi|major_minor|semi_minor), `azimuth`, `dip`, `rake`, `cell?`, `n_cells`, `plane_tol?`;
    - returns `{gamma[v][u], pairs, cell, n_cells}`.
  - `POST /api/projects/{pid}/variograms/fit`
    - body: `{experimental, model{nugget, structures[{type, sill, ranges[3]}], azimuth, dip, rake}, fix_nugget, fix_sills, fix_ranges, weighting (pairs|cressie), min_pairs, data_variance?, evaluate_only}`;
    - returns `{model (with axes), weighted_rmse, relative_rmse, warnings, ranges_fitted, curves}`.
  - Versioned models:
    - `GET` and `POST /api/projects/{pid}/variograms`: list the latest version per name with its version count, or save a new version;
    - `GET /api/variograms/{id}`, `GET /api/variograms/{id}/versions`, `DELETE /api/variograms/{id}` (one version).
  - `POST /api/variograms/{id}/change-of-support` (read-only): body `{block_size[3], discretisation[3], cutoffs?, decluster{enabled, cell_size?, criterion, ay, az}, variance (data|sill), hermite_terms}`; returns `{point_mean, point_variance, variance_used, data_variance, sill, gamma_bar_vv, block_variance, variance_reduction, r, variance_captured, affine_factor, point[], block_dgm[], block_affine[] (each {cutoff, tonnage, metal, grade}), declustering, warnings, …}`.
- Processing `borehole.composite`: input `boreholes`.
  - **Parameters**:
    - `table`, `output_table`, `fields[{name, top_cut?}]`;
    - `method` (length|domain), `length`, `residual` (merge_short|discard_short|keep|best_fit), `min_residual_fraction`, `start`;
    - `domain_table`, `domain_field`, `domain_values`;
    - `weighting` (length|length_density), `density_field`, `default_density`;
    - `min_coverage`, `unsampled` (missing|zero), `bdl` (half|dl|zero|missing), `negative_is_bdl`, `replace`.
  - **Output**: the derived map layer.
  - **Dataset metadata**: `tables.<output>.derived` holds the run, parameters and `stale_holes`; `composites.<output>` holds the per-field balance and counts.
  - **Editing**: derived tables cannot be edited (422).
- `GET /api/datasets/{id}/geomodel/sources`: source classes of the model's constraints, with counts.
- Processing `geomodel.uncertainty`:
  - input `model` (a `geomodel` dataset);
  - parameters `{name, n_realizations (5–200), seed?, points[{source, sigma_z, sigma_xy}], orientations[{source, sigma_deg}]}`, where `source` is a source class or `*`;
  - outputs a `geomodel_uncertainty` dataset (statistics in `metadata.uncertainty`) and a surface-entropy raster.
- `GET /api/datasets/{id}/geomodel/uncertainty.bin?field=entropy|most_probable|reference|p:<unit id>`: one byte per cell, x fastest, 0 = air.
  - entropy is coded as 1 + 254·H/log2 K;
  - probabilities as 1 + 254·P.
- `GET /api/datasets/{id}/geomodel/uncertainty/download/{uncertainty.vti|uncertainty.npz}`.

## Electromagnetics
- Registration: `PUT /api/datasets/{id}/geophysics` with `method = electromagnetics` and `channel_kind ∈ {em_response, apparent_conductivity, apparent_resistivity}`. The `em` block contains:
  - `system: fdem | tdem`;
  - `fdem_channels[{frequency_hz, coil: HCP|VCP, separation_m, inphase_field, quadrature_field, units: ppm|ppt|percent|fraction}]` and `quadrature_sign`;
  - `tdem_gates[{field, time_s}]` and `tdem_units: V|µV|nV|pV/(A·m⁴)`;
  - `configuration`, `tx_loop_side_m|radius_m|area_m2`, `turn_off_ramp_s`, `height_field|height_m`, `station_field`;
  - TDEM system geometry (offset loop, airborne): `tx_model: loop|dipole`, `tx_loop_vertices_m[[x, y]]` (from the loop centre; x in-line), `rx_offset_m [dx, dy, dz]` (z up), `rx_dx_field`, `rx_dz_field`, `rx_component: z|x` (x only with the dipole), `tdem_sign: 1|-1` (+1: the file stores −dB/dt), `waveform[{time_s ≤ 0, current}]` (piecewise linear, ending at (0, 0)).
- `GET /api/datasets/{id}/em/profile?line=`: distance along the line, and the values of every channel (frequency or time, component, units).
- `GET /api/datasets/{id}/em/sounding?fid=`: every channel at one station.
- Processing:
  - `em.fdem_apparent_conductivity` (`{method: halfspace|lin}`) → point layer with `sa_<coil>_<f>hz_<s>m` (mS/m) and `b_…` (induction number);
  - `em.tdem_apparent_resistivity` (`{method: late_time|halfspace}`, central loop) → point layer with `rhoa_gNN` (Ω·m).
- `geophysics.grid` accepts `transform: none|log10`.

## Seismic
- `POST /api/projects/{id}/seismic/import?upload_id=`
  - Body: `{name, path, crs, coordinates: cdp|source|manual, line_start?, azimuth?, trace_spacing?, domain: time|depth}`.
  - Creates a `seismic` dataset (original SEG-Y preserved) and a LineString layer of trace positions.
- `GET /api/datasets/{id}/seismic/image.png?low&high&agc_ms&clip_pct&cmap&max_width&max_height`: display rendering (non-destructive).
- `GET /api/datasets/{id}/seismic/axes`: distance along line and CDP per trace; sample interval; domain.
- `GET /api/datasets/{id}/seismic/spectrum` (same display parameters): mean amplitude spectrum in dB.
- `GET /api/datasets/{id}/seismic/download.sgy`: the stored SEG-Y.
- Processing `seismic.filter` (input `line`; `{low, high, agc_ms, output_name}`) writes a new SEG-Y (headers copied, IEEE float).

## Cross-sections
- `GET /api/projects/{id}/sections`: list (with `line_wgs84`, `corridor_wgs84` for the map overlay).
- `POST /api/projects/{id}/sections`
  - Body: `{name, crs (projected, metres), line [[x, y], ...], line_crs (default EPSG:4326, transformed), width (half-width, m), settings, display}`.
  - `settings`: `{dem_id, layer_ids[], borehole_dataset_ids[], profile_raster_ids[] (grids profiled above the section), interval_table, interval_field, profile_step, azimuth_reference_default (true_north|grid_north|magnetic_north), use_declination_field}`.
  - `display`: `{ve, z_min, z_max}`. VE is display only.
- `GET /api/projects/{id}/fence?ids=a[,b,…]&crs=&dem_id=` (1–12 sections): fence diagram in one projected CRS (default the first section's): per section `panel` ([d, x, y] vertices), `chainage`, `z_range`, interpreted `lines` (xyz, a vertex at each bend) and `polygons` (pieces per panel segment, rings in `dz` and `xyz`), `topography` runs; `holes` (true xyz, intervals), `ties` (x, y), `terrain` (DEM grid), `extent`, `warnings`, `provenance`. Section data (`/api/sections/{id}/data`) now also gives each hole's and interval's true `xyz`.
- `GET /api/projects/{id}/sections/ties?ids=a,b[,…]` (2–6 sections): crossings of the section lines (chainage on each, point in the first section's CRS and in WGS 84, geodesic angle) and, at each, the mis-ties of interpreted lines matched by role and name (`z_a`, `z_b`, `dz`); `overlaps`, `warnings`, `notes`.
- `GET | PATCH | DELETE /api/sections/{id}`
- `GET /api/sections/{id}/data`: projected observations — topography, surface units, line crossings, structures (apparent dip/plunge), points, drillholes (trace with offsets, intervals) — plus `auto_z`, warnings, assumptions and provenance.
- `PUT /api/sections/{id}/interpretation`
  - Body: `{base_version, features[{id, kind: line|polygon, role: contact|fault|unit|horizon|other, coords [[d, z]...], properties}]}`.
  - Returns 409 if `base_version` is outdated and 422 for invalid geometry.
- `GET /api/sections/{id}/interpretation.geojson`: 3-D GeoJSON (x, y, z in the section CRS).
