# Project file format (`.tfproj.json`)

<!-- docs-header -->
[Documentation](README.md) › Developer reference

> The versioned project file (.tfproj.json): what it stores, what it only references, and the rules for reading it.
<!-- /docs-header -->

A JSON document. It holds **references** to datasets, never the data itself.

```jsonc
{
  "format": "terraforge-project",
  "format_version": 1,
  "state_schema_version": 1,
  "software": "terraforge-gis 0.1.0",
  "exported_at": "2026-11-24T15:00:00Z",
  "project": { "id": "uuid", "name": "...", "description": "...", "crs": "EPSG:31983", "metadata": {} },
  "state": {
    "layers": [                       // top of the list = drawn on top
      { "id": "g1", "type": "group", "name": "Geology", "visible": true, "expanded": true, "children": [ /* layers */ ] },
      { "id": "a1", "type": "layer", "kind": "vector", "datasetId": "uuid", "name": "Faults",
        "visible": true, "opacity": 1,
        "vectorStyle": { "mode": "single|categorized|graduated", "fill": "#hex", "fillOpacity": 0.5,
                         "stroke": "#hex", "strokeWidth": 1, "pointRadius": 4,
                         "field": "unit_code", "categories": [{ "value": "Pmq", "color": "#hex" }],
                         "classes": [{ "min": 0, "max": 10, "color": "#hex" }], "ramp": "viridis" },
        "filter": { "field": "dip", "op": "gt", "value": "50" } },
      { "id": "r1", "type": "layer", "kind": "raster", "datasetId": "uuid", "name": "DEM", "visible": true, "opacity": 1,
        "rasterStyle": { "mode": "pseudocolor|rgb", "bands": [1], "cmap": "terrain", "vmin": [700], "vmax": [1100], "resampling": "bilinear" } },
      { "id": "s1", "type": "layer", "kind": "xyz|wms|mvt", "name": "OSM", "visible": true, "opacity": 1,
        "service": { "url": "...", "layers": "...", "attribution": "...", "version": "1.3.0",
                     "credential_id": "uuid",            // optional: a credential stored (encrypted) on the server
                     "vector_layers": [{ "id": "units", "geometry": ["polygon"], "fields": ["unit"],
                                         "color": "#0072b2", "visible": true }] } }   // kind "mvt" only
    ],
    "view": { "center": [lon, lat], "zoom": 12.5, "bearing": 0, "pitch": 0 },
    "bookmarks": [{ "id": "b1", "name": "...", "view": { /* as above */ } }],
    "connections": [{ "id": "c1", "name": "SGB/CPRM WMS Server", "url": "https://…/geoserver/wms", "kind": "wms",
                      "credential_id": null }],
    "layouts": [{ "id": "l1", "name": "Layout 1", "page": { "size": "A3", "orientation": "landscape" },
                  "center": [lon, lat], "scale": 25000, "title": "...", "subtitle": "", "author": "", "organization": "",
                  "date": "2026-11-24", "notes": "", "sources": "...",
                  "grid": { "show": true, "crs": "EPSG:31983", "interval": null },
                  "show": { "legend": true, "northArrow": true, "scaleBar": true, "crsInfo": true }, "exportDpi": 300 }],
    "mapViews": [{ "id": "v1", "name": "Map 2", "layerIds": ["a1"], "sync": "linked|center|independent",
                   "view": { /* own view, used when not linked */ } }],   // optional, 0–3 additional map views
    "displayCrs": "EPSG:31983",
    "coordFormat": "dd|dms|crs"
  },
  "datasets": [
    { "id": "uuid", "name": "...", "kind": "vector", "data_status": "raw", "source_filename": "...",
      "source_sha256": "...", "source_path": "datasets/<id>/source/...", "storage_path": null,
      "crs_wkt": "...", "produced_by_run_id": "uuid" }
  ],
  "sections": [
    { "id": "uuid", "name": "A–A′", "crs_wkt": "...", "crs_epsg": 31983, "crs_name": "...", "line": [[x, y], ...],
      "width": 600, "settings": { "dem_id": "uuid", "layer_ids": [], "borehole_dataset_ids": [], "...": "..." },
      "display": { "ve": 2, "z_min": null, "z_max": null },
      "interpretation": { "features": [ { "id": "...", "kind": "line", "role": "fault", "coords": [[d, z], ...], "properties": {} } ] },
      "interpretation_version": 3 }
  ]
}
```

## Rules

- Readers reject files whose `format_version` is newer than they support.
- When a project file is imported, the datasets it references that are missing on the server are reported as `missing_datasets`. Layers that reference them fail validation until the data is re-imported.
- The size of the state is limited to 5 MB. Large data belongs in datasets.
- Service credentials are never part of the state: `credential_id` names a credential stored encrypted on the server
  (see [web-services.md](web-services.md#authenticated-services)). On another server the id names nothing and the
  layer stays empty until a credential is entered again.
- A WMTS layer on a non-Web-Mercator grid has a same-origin `url` (`/api/ogc/wmts-warp/{z}/{x}/{y}.png?c=…&l=…&m=…`):
  the server reprojects its tiles.
- Sections (definition and interpretation) are small project objects and are embedded. They are recreated when a file is imported as a new project. Their dataset references may then be reported as missing.
- Version history: v1 (2026-11): initial format; `sections` added (optional, ignored by older readers).
