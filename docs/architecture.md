# Architecture

<!-- docs-header -->
[Documentation](README.md) › Developer reference

> How the system is put together — browser client, API server, processing workers, PostGIS and file storage — and the key design decisions.
<!-- /docs-header -->

```
┌──────────────────────── Browser ────────────────────────┐
│ React 19 + TypeScript (Vite)                            │
│  ├─ zustand store: project state (layers, view, ...)    │
│  ├─ MapLibre GL JS 6: rendering (EPSG:3857), MVT, XYZ   │
│  ├─ EditController: sketch, vertices, snapping, undo    │
│  ├─ geographiclib: geodesic measurement                 │
│  └─ proj4js: cursor read-out only (display)             │
└──────────────┬─────────────────────────────────▲────────┘
               │ JSON / multipart / tiles (HTTP) │
┌──────────────▼─────────────────────────────────┴────────┐
│ FastAPI (terraforge.main)                               │
│  api/: projects · datasets · features · tiles · crs ·   │
│        processing · geology · cartography ·             │
│        boreholes · sections                             │
│  services/: inspect · importers · tiles · export ·      │
│             crs_service · geometry · provenance ·       │
│             storage · boreholes · sections              │
│  geology/: orientation · schemas · drillholes ·         │
│            sections (pure, unit-tested maths)           │
│  processing/: registry · base(Operation) · jobs         │
│               (thread pool) · terrain · reproject       │
└──────┬───────────────────────────┬──────────────────────┘
       │ SQLAlchemy / GeoAlchemy2  │ rasterio / pyogrio / pyproj / shapely
┌──────▼───────────────┐   ┌───────▼───────────────────────┐
│ PostgreSQL + PostGIS │   │ Data directory                │
│ projects, datasets,  │   │ datasets/<id>/source/*        │
│ features (2 geoms),  │   │   (originals, never modified) │
│ feature_edits, geo_  │
│ schemas, bh_*,       │
│ sections,            │   │ datasets/<id>/data.tif (COG)  │
│ processing_runs      │   │ uploads/<id>/ (staging)       │
└──────────────────────┘   └───────────────────────────────┘
```

## Key decisions

| Decision | Rationale |
|---|---|
| **Web client and Python server** rather than a desktop toolkit | The same code runs on a laptop (localhost) and a self-hosted server. The scientific Python ecosystem (GDAL, PROJ, NumPy, and later GemPy, pyGIMLi, SimPEG) is available directly. A Tauri desktop shell can be added later. |
| **Vector features in PostGIS with two geometries** (`geom_native`, `geom_wgs84`) | The native geometry keeps the original coordinates (no round-trip drift on export). The WGS 84 copy has a GiST index and drives tiles, identification and selection. The native CRS is stored as **WKT** on the dataset, so CRSs without an EPSG code survive. |
| **Attributes in JSONB** with a field schema in dataset metadata | Datasets of any schema need no DDL per layer. Types are enforced in the API (`_coerce_props`). |
| **Rasters stay as files** (COG working copy and the untouched original) | Large grids are never loaded into the database. COG internal tiling and overviews give efficient windowed reads. |
| **Tiles generated on the server** (ST_AsMVT; GDAL warp to 256-px PNG) | Data never leaves the server in bulk. Rendering works for datasets far larger than browser memory. |
| **Display in Web Mercator; analysis in native or ellipsoidal space** | MapLibre renders 3857. Measurements are geodesic (WGS 84), and processing runs in the dataset CRS. The two are never mixed. |
| **Processing operations as declarative classes** | Each operation declares inputs, a Pydantic parameter model (its JSON schema drives the UI form), validation, references, limitations and a version. The job runner records provenance in `processing_runs`. |
| **In-process thread-pool job runner** | Adequate for workstation and single-node use. Status is persisted, so restarts mark runs as `interrupted` and never re-run them silently. Replaceable by Celery/RQ behind `JobRunner`. |
| **Authorisation at the resolver, not per route** | Every route reaches a project, dataset, section or run only through one of four resolvers, which check the caller's project role. The role needed follows from the HTTP method, plus a short explicit list of exceptions. A test sweeps every OpenAPI route with a non-member, so a new route cannot silently skip the check. An HTTP middleware establishes the account (session cookie or Bearer token) and writes the audit trail. |
| **Local accounts with server-side sessions** rather than JWT | Sessions can be revoked at once (sign-out, password reset, deactivation). Only token hashes are stored. There are no signing keys to manage. SSO can be layered on later or provided by an authenticating proxy. |
| **Assignment vs transformation of CRS** | Assignment is only allowed when the source has no CRS, and is recorded as `user_assigned`. Changing coordinates requires a reprojection operation, which creates a new dataset with lineage. |

## Data lifecycle

1. `POST /api/uploads` stores files in a staging directory (names sanitized, size-limited, zip entries checked for traversal, symlinks and expansion size), then inspects them.
2. `POST /api/projects/{id}/datasets/import`:
   - copies the original into `datasets/<id>/source/` and checksums it;
   - reads it with GDAL;
   - validates geometries (reported, not "fixed");
   - writes features or the COG working copy;
   - records an `import.*` run.
3. Processing creates **new** datasets (`data_status = processed`) with `produced_by_run_id`. Inputs are never overwritten.
4. Editing changes database features only, logs every change in `feature_edits`, and leaves the original file intact.

## Frontend state

- `useStore` holds the project document (layer tree, styles, view, bookmarks, display CRS) plus UI state.
- The project document is what gets saved (`PUT /state`) and autosaved (`PUT /autosave`, a separate slot used for recovery).
- `syncLayers` reconciles the MapLibre style with the layer tree. It is pure for unchanged layers and rebuilds only the layers whose specification changed.
