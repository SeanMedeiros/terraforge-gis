# Web services: OGC and STAC

**Layer ▸ Connect to OGC / STAC service** reads a service's description and lists its layers. For each layer it states
how the layer can be used here, or why it cannot. You can then:

- **add the layer to the map**: the browser then loads the map images or tiles directly from the server;
- **import data** into the project as an ordinary dataset: WFS or OGC API features, and STAC assets (GeoTIFF/COG,
  GeoJSON, GeoPackage, FlatGeobuf).

All of this is optional. Without internet access the application works normally; only these layers stay empty.

## Supported services

| Service | Detected from | Add to map | Import |
|---|---|---|---|
| OGC **WMS** 1.1.1 / 1.3.0 | `GetCapabilities` | layers offered in EPSG:3857 (GetMap per tile; style can be chosen) | — |
| OGC **WMTS** 1.0.0 | `GetCapabilities` | layers with a standard Web Mercator tile matrix set (REST template or KVP) | — |
| OGC **WFS** 1.0 / 1.1 / 2.0 | `GetCapabilities` | — | features via `GetFeature` (GeoJSON when offered, else GML) |
| **OGC API** - Features | landing page and `/collections` | — | items, following `next` links |
| **OGC API** - Tiles | `tilesets-map` link of a collection | `WebMercatorQuad` map tiles | — |
| **OGC API** - Maps | `map` link of a collection | map per tile (`bbox` in EPSG:3857) | — |
| **STAC** API / static catalog | `stac_version` | — | assets of items found by search (date, area, collection) |

The address may be:
- a bare endpoint (`…/geoserver/wms`);
- a capabilities URL (`…?SERVICE=WFS&REQUEST=GetCapabilities`);
- an OGC API or STAC landing page.

"Detect automatically" tries, in order:
1. the response to the address itself;
2. WMS, WMTS, then WFS `GetCapabilities`.

### How layers are checked

- **WMS:** a layer is offered for the map only if its CRS list, including CRSs inherited from parent layers, contains
  Web Mercator (EPSG:3857, or the older codes 900913/3785/102100). Other layers are listed with the reason. The
  `GetMap` address announced in the capabilities is used, which may differ from the capabilities address.
- **WMTS:** a tile matrix set is used only if it really is the standard Web Mercator grid:
  - every level's scale denominator is the standard one for its zoom (559 082 264.03 / 2^z, 256-pixel tiles);
  - the origin is the upper-left corner of the world. Both axis orders are accepted: some servers, GeoServer
    among them, write northing first.
  - the level identifiers follow the zoom level, e.g. `5` or `EPSG:3857:5`. Zero-padded identifiers (`L05`) are refused,
    because a single URL template cannot express them.

  Placeholders in tile URL templates are matched case-insensitively. Dimensions such as `{Time}` take the
  dimension's default value; without a default, the layer is refused with the reason.
- **OGC API - Tiles:** the `WebMercatorQuad` map tileset of a collection is resolved when you add it.

## Identify on WMS and WMTS layers (GetFeatureInfo)

With the **Identify** tool, a click also queries every visible WMS layer that the capabilities mark as queryable
(`queryable="1"`) and that offers `GetFeatureInfo`. The answers appear in the identify panel under the layer name,
with the service and the answer format.

- **Request:** a small north-up map frame of 101 × 101 pixels in EPSG:3857, at the map's current resolution and
  centred on the clicked point, which is the centre pixel (`I`/`J` = 50, or `X`/`Y` in WMS 1.1.1), with
  `FEATURE_COUNT=10`. A frame around the point, rather than the whole view, keeps the query correct when the map is
  rotated or tilted. What counts as a hit (symbol size, tolerance) is decided by the server.
- **Format:** from those listed in the capabilities, in this order: GeoJSON, GML (including MapServer's
  `msGMLOutput` and Esri's `FeatureInfoResponse`), plain text, then HTML. GeoJSON and GML become attribute tables;
  plain text is shown as it is.
- **HTML answers are shown as plain text:** scripts and styles are removed and the HTML is never inserted into the
  page.
- WMS layers added before version 0.32 have no recorded query endpoint. They are queried at their GetMap address,
  trying GeoJSON and then plain text, and the panel shows the service's error if it refuses. Adding the layer again
  records the endpoint from the capabilities.
- The query sends the clicked position (as a map frame) to the service the layer comes from; nothing else.

### WMTS layers

WMTS layers that offer `GetFeatureInfo` are queried too, in either of the standard's two forms:

- **REST:** a `ResourceURL` with `resourceType="FeatureInfo"`, one per format.
- **KVP:** the `GetFeatureInfo` operation in `OperationsMetadata` plus the layer's `InfoFormat` list.

The request names the tile and the pixel inside it (`TileMatrix`, `TileRow`, `TileCol`, `I`, `J`). They are computed
on the Web Mercator tile grid at the zoom level MapLibre displays for that tile size, clamped to the layer's zoom
range. The format is chosen as for WMS, and the answers are read the same way.

OGC API - Maps has no standard feature-info request, so its layers are not queried.
- **Vector tiles:** these are listed but not supported yet.

## Importing data

Imports go through the same pipeline as file imports:
- the downloaded file is kept unchanged as the dataset's original, with its SHA-256;
- the CRS is read from the data and never guessed;
- the dataset's provenance records the service, the exact request URL, the parameters and the retrieval time.
  For STAC it also records the item, collection, asset key and date.

### WFS

- **Request:** `GetFeature` with `COUNT` (2.0) or `MAXFEATURES` (1.x) set to the chosen maximum, in the layer's
  default CRS. The format is GeoJSON if the server offers it, otherwise GML 3.2 (2.0) or GML 3.1.1 (1.1).
- **Area filter:** "Only the current map view" sends a `BBOX` in WGS 84. For WFS 1.1/2.0 it uses
  `urn:ogc:def:crs:EPSG::4326`, whose axis order is latitude, longitude. Coordinates in GML with that CRS are read in
  the same order by GDAL; tests check this against a real server, where GeoJSON and GML gave identical coordinates.
- **No network side-effects:** while reading GML, GDAL neither downloads XML schemas nor resolves remote links
  (`GML_DOWNLOAD_SCHEMA=NO`, `GML_SKIP_RESOLVE_ELEMS=ALL`).
- **Limit reached:** if the service returns exactly the maximum number of features, the import warns that the layer
  may contain more.
- **Errors:** an OGC exception report is shown with the server's own message.

### OGC API - Features

- Items are requested as GeoJSON in OGC:CRS84, the API's default, with `limit` up to 1000 per page.
- Pages are followed until the chosen maximum. If more remain, the import says so.

### STAC

- **Search:**
  - STAC APIs are searched with `POST /search`, or `GET` if that is all the API offers, by collection, date
    interval and the current map view.
  - Static catalogs without search are read through their item links.
- **Importable assets:** GeoTIFF/COG becomes a raster dataset. GeoJSON, GeoPackage or FlatGeobuf becomes a vector
  dataset.
- **Asset addresses:** relative addresses are resolved against the item. Assets published as `s3://` or `gs://` are
  fetched from the bucket's public HTTPS address, or from an HTTPS alternate listed by the catalog; the original
  address is recorded too.
- **Size:** an asset larger than `TERRAFORGE_MAX_UPLOAD_BYTES` is refused before downloading.
- **Signed URLs:** assets that need a signed URL or a token (some commercial catalogs) are not supported. If such an
  asset returns a sign-in page, the import says so.

## Saved connections

**Save** keeps a connection (name, address, type) in the project file (`connections` in the project state; see
[project-format.md](project-format.md)). Saved connections appear at the top of the dialog. Layers added to the map
record their origin: service type, capabilities address and layer.

## Security

The server makes the capabilities and download requests, because most services send no CORS headers. Every request:
- is limited to `http`/`https`, with no credentials in the URL;
- is limited to 32 MB for descriptions, and `TERRAFORGE_MAX_UPLOAD_BYTES` for downloads;
- has a 60-second timeout;
- follows at most 5 redirects, each one checked again;
- refuses XML with entity declarations.

On a **multi-user server** (`TERRAFORGE_AUTH_MODE=local`) requests to private, loopback, link-local and other
non-public addresses are refused. This prevents server-side request forgery, for example reading a cloud metadata
endpoint or an internal service through TerraForge.
- If your WMS/WFS servers are on the intranet, set `TERRAFORGE_OGC_ALLOW_PRIVATE=true` and restrict outgoing traffic
  with a firewall instead.
- The check resolves the host name before each request. A DNS server controlled by an attacker could still answer
  differently between the check and the connection, so on exposed servers keep egress filtering as well.

In single-user mode (desktop application, `AUTH_MODE=none`) local and intranet servers are allowed.

Only the requests you trigger are sent: capabilities, the chosen layer, the area you choose to download, and the
clicked point of an identify on a WMS layer. Project data are never sent to a service.

## Limitations

- **Projection:** the map canvas is Web Mercator, so map layers must be available in EPSG:3857. A WMS that only
  serves, say, UTM cannot be overlaid yet. Its data can still be imported if it also has a WFS.
- **Not yet supported:**
  - vector tiles (Mapbox Vector Tiles from OGC API - Tiles or WMTS);
  - WMTS grids other than the standard Web Mercator grid;
  - feature info on OGC API - Maps layers (the standard defines none), and feature-info answers larger than 4 MB;
  - WFS paging (`startIndex`): a single request up to the maximum;
  - authenticated services (HTTP authentication, API keys, signed URLs).
- **Requests are synchronous:** a slow server keeps the dialog busy until the timeout. The request is not a
  background job.
