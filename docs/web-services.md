# Web services: OGC and STAC

<!-- docs-header -->
[Documentation](README.md) › User guide

> Connecting to OGC (WMS, WMTS, WFS, OGC API) and STAC services, importing their data with provenance, and how service credentials are protected.
<!-- /docs-header -->

<!-- toc -->
**Contents**

- [Supported services](#supported-services)
- [Identify on WMS and WMTS layers (GetFeatureInfo)](#identify-on-wms-and-wmts-layers-getfeatureinfo)
- [Vector tiles (Mapbox Vector Tiles)](#vector-tiles-mapbox-vector-tiles)
- [WMTS on other tile grids (reprojected)](#wmts-on-other-tile-grids-reprojected)
- [Importing data](#importing-data)
- [Authenticated services](#authenticated-services)
- [Saved connections](#saved-connections)
- [Security](#security)
- [Limitations](#limitations)
<!-- /toc -->

**Layer ▸ Connect to OGC / STAC service** reads a service's description and lists its layers. For each layer it states
how the layer can be used here, or why it cannot. You can then:

- **add the layer to the map**: the browser then loads the map images or tiles directly from the server, except for
  services with a credential and for tile grids reprojected to Web Mercator, whose tiles pass through TerraForge;
- **import data** into the project as an ordinary dataset: WFS or OGC API features, and STAC assets (GeoTIFF/COG,
  GeoJSON, GeoPackage, FlatGeobuf).

All of this is optional. Without internet access the application works normally; only these layers stay empty.

## Supported services

| Service | Detected from | Add to map | Import |
|---|---|---|---|
| OGC **WMS** 1.1.1 / 1.3.0 | `GetCapabilities` | layers offered in EPSG:3857 (GetMap per tile; style can be chosen) | — |
| OGC **WMTS** 1.0.0 | `GetCapabilities` | image layers on any tile matrix set: Web Mercator directly, other grids reprojected by the server; vector-tile layers on Web Mercator | — |
| OGC **WFS** 1.0 / 1.1 / 2.0 | `GetCapabilities` | — | features via `GetFeature` (GeoJSON when offered, else GML), paged on WFS 2.0 servers that declare it |
| **OGC API** - Features | landing page and `/collections` | — | items, following `next` links |
| **OGC API** - Tiles | `tilesets-map` / `tilesets-vector` links of a collection or of the landing page | `WebMercatorQuad` map tiles and vector tiles (MVT) | — |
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
- **WMTS:** a tile matrix set is used directly by the map only if it really is the standard Web Mercator grid:
  - every level's scale denominator is the standard one for its zoom (559 082 264.03 / 2^z, 256-pixel tiles);
  - the origin is the upper-left corner of the world. Both axis orders are accepted: some servers, GeoServer
    among them, write northing first.
  - the level identifiers follow the zoom level, e.g. `5` or `EPSG:3857:5`. Zero-padded identifiers (`L05`) are refused,
    because a single URL template cannot express them.

  Placeholders in tile URL templates are matched case-insensitively. Dimensions such as `{Time}` take the
  dimension's default value; without a default, the layer is refused with the reason.

  Any other grid — geographic (CRS84, EPSG:4326) or projected (a national grid such as EPSG:2056, a UTM zone) — is
  **reprojected by the server** (see below).
- **OGC API - Tiles:** the `WebMercatorQuad` map tileset of a collection, or its vector tileset, is resolved when you
  add it.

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

OGC API - Maps has no standard feature-info request, so its layers are not queried. Reprojected WMTS layers are not
queried either (see the limitations).

## Vector tiles (Mapbox Vector Tiles)

Vector tiles carry the features themselves, cut into tiles; the map draws them here. They come from:

- **OGC API - Tiles:** a collection's `tilesets-vector` link (**Add vector tiles** in the dialog; a collection with
  both map and vector tiles offers both), or the landing page's dataset tiles holding all collections, listed first as
  "… — vector tiles (all collections)". The `WebMercatorQuad` tileset is used.
- **WMTS:** layers whose only format is `application/vnd.mapbox-vector-tile` (or `application/x-protobuf`) on a Web
  Mercator tile matrix set.

A style needs the name of every source layer in the tiles. They are taken from the tileset metadata (`layers`, with
`geometryDimension` or `geometryType` and the attribute schema) when the service lists them. Otherwise TerraForge
reads one sample tile — at the lowest zoom of the tileset, under the centre of the collection's extent (or of the
map view), going down up to three levels until a tile holds features — with a small reader of the vector-tile format
(`services/mvt.py`, checked against GDAL's MVT driver). If no sample tile has features the layer is refused with that
reason: zoom to the data and add it again.

Drawing: one colour per source layer (a colour-blind-aware palette), polygons filled at 35 % with an outline, lines
1.6 px, points as circles. **Layer properties ▸ Symbology** lists the source layers with their geometry and
attributes; each can be hidden or recoloured. The tileset's zoom range is respected; beyond its deepest level the map
enlarges the deepest tiles. **Identify** reads the features as rendered at the clicked point (up to 20 per layer, each
once even when drawn as fill and outline). These are the tiles' geometries, which the server may have simplified for
the zoom level; import the features (WFS or OGC API - Features) for exact geometry.

## WMTS on other tile grids (reprojected)

The map canvas is Web Mercator, so a WMTS whose tile grid is in another CRS cannot be drawn directly. For such a
layer, each Web Mercator tile the map asks for is made by the server (`services/wmts_warp.py`):

1. The tile's extent is transformed to the grid's CRS with pyproj, along densified edges.
2. The tile matrix is chosen: the coarsest one whose pixel size is at most 1.25 × the requested resolution, else the
   finest one. If that would need more than 16 source tiles, a coarser matrix is used; if even the coarsest needs
   more, nothing is drawn at that zoom.
3. The source tiles are fetched (four at a time), placed in a mosaic, and warped to a 256 × 256 Web Mercator tile with
   rasterio (GDAL), bilinear resampling on premultiplied alpha so transparent areas do not darken edges.

Grid geometry follows OGC 07-057r7 (WMTS 1.0) §6.1: pixel size = scale denominator × 0.28 mm ÷ metres per CRS unit.
For a CRS in degrees, metres per unit = 2π·a/360, with a the ellipsoid's semi-major axis (6 378 137 m for WGS 84).
The top-left corner is read in the CRS's axis order, so EPSG:4326 corners are latitude first. A server that writes
longitude first for EPSG:4326 is recognised (the latitude would exceed 90°) and a warning is shown. The layer's
`TileMatrixSetLimits` are respected. The map's zoom range for the layer runs from one level coarser than the
coarsest matrix to one level finer than the finest.

**Tests:**
- A synthetic server draws a red disc around a known point on UTM 23S, EPSG:4326 and CRS84 grids. The disc's
  centroid in the reprojected tile falls on the point's Web Mercator pixel to within one pixel, at zooms 9 and 12.
- Checked by eye on real services: NASA GIBS (CRS84) and swisstopo (EPSG:2056, a grid whose scales are not powers of
  two).

The capabilities are read again at most every 15 minutes for these tiles. Reprojected images are resampled: use them
for display, not for reading values.

## Importing data

Imports go through the same pipeline as file imports:
- the downloaded file is kept unchanged as the dataset's original, with its SHA-256;
- the CRS is read from the data and never guessed;
- the dataset's provenance records the service, the exact request URL, the parameters and the retrieval time.
  For STAC it also records the item, collection, asset key and date.

### WFS

- **Request:** `GetFeature` with `COUNT` (2.0) or `MAXFEATURES` (1.x) set to the chosen maximum, in the layer's
  default CRS. The format is GeoJSON if the server offers it, otherwise GML 3.2 (2.0) or GML 3.1.1 (1.1).
- **Paging (WFS 2.0):** when the capabilities declare `ImplementsResultPaging = TRUE`, features are requested page by
  page with `STARTINDEX` and `COUNT`. A page holds 5000 features, or fewer if the server's `CountDefault` is lower.
  Requests continue until the server's `numberMatched` is reached, a page comes back empty, or, without
  `numberMatched`, a page comes back short. They also stop at the chosen maximum.
  - The pages are merged into one GeoJSON or GML file, which is the dataset's original. Provenance lists every page
    with its address, start index, feature count and the SHA-256 of the response.
  - Paging needs a stable order on the server. A feature id seen on an earlier page is kept once and reported: the
    order changed between requests, so other features may be missing.
  - WFS 1.x has no standard paging and stays a single request.
- **Area filter:** "Only the current map view" sends a `BBOX` in WGS 84. For WFS 1.1/2.0 it uses
  `urn:ogc:def:crs:EPSG::4326`, whose axis order is latitude, longitude. Coordinates in GML with that CRS are read in
  the same order by GDAL; tests check this against a real server, where GeoJSON and GML gave identical coordinates.
- **No network side-effects:** while reading GML, GDAL neither downloads XML schemas nor resolves remote links
  (`GML_DOWNLOAD_SCHEMA=NO`, `GML_SKIP_RESOLVE_ELEMS=ALL`).
- **Limit reached:** if the import stops at the chosen maximum while the layer has more (by `numberMatched`, or by
  a full last page), it says so.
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
- **Signed URLs:** a pre-signed asset address (AWS S3, Google Cloud Storage, Azure SAS) works as given, but it
  expires; catalogs that sign addresses through their own API need a credential (below) or are not supported. The
  signature and credential parameters of a signed address are masked in provenance. If an asset returns a sign-in
  page, the import says so.

## Authenticated services

Services that require a user name and password, a token or an API key are used with a **credential**. In the dialog,
**Authentication ▸ New credential…** asks for a name and one of:

| Type | Sent as |
|---|---|
| HTTP Basic | `Authorization: Basic …` (user name and password) |
| Bearer token | `Authorization: Bearer …` |
| API key in a header | a header you name, e.g. `X-API-Key` |
| API key in a query parameter | a parameter you name, e.g. `apikey` |

How the secret is handled:

- **Bound to the service's origin.** The credential belongs to the origin (scheme, host and port) of the address it
  was entered for. It is attached only to requests to that origin. A redirect to another host, or a link in the
  capabilities pointing elsewhere, is followed without it.
- **Encrypted at rest.** The secret (password, token or key) is encrypted with Fernet (AES-128-CBC with HMAC-SHA256,
  from the `cryptography` package) before it is stored in the database.
  - The key comes from `TERRAFORGE_CREDENTIALS_KEY`, or else from `<data dir>/secrets/service-credentials.key`,
    created on first use with mode 0600.
  - Back the key up separately from the database: a database dump alone does not reveal the secrets.
  - If the key is lost, the credentials must be entered again; nothing else is affected.
- **Never shown or recorded.** The API never returns the secret: credentials are listed by name, type, origin and
  user name.
  - The project file keeps only the credential's id, in the saved connection and on the layers. A project file can
    therefore be shared without the secret, but it opens with authenticated layers empty wherever the credential does
    not exist (another server, or a duplicated project whose members cannot use the original).
  - Provenance records the credential's name, type and origin. API keys passed as query parameters are masked in
    every recorded address (`apikey=REDACTED`), as are the usual signature parameters of pre-signed URLs.
  - The audit log records creating and deleting a credential, never the secret.
- **The secret never reaches the browser.** Tiles of an authenticated WMS, WMTS or OGC API layer are requested by the
  browser from TerraForge (`/api/ogc/proxy/…`), which adds the credential. The proxy accepts only tile URLs on the
  credential's origin, only image or vector-tile answers, and at most 16 MB per tile. Feature info, imports and STAC
  searches send the credential from the server too.
- **Who may use it.** A credential belongs to a project: its members may use it, any viewer included, but only
  editors and owners can create or delete one. Other users cannot use it and get "not found".

## Saved connections

**Save** keeps a connection (name, address, type, and the id of its credential, if any) in the project file (`connections` in the project state; see
[project-format.md](project-format.md)). Saved connections appear at the top of the dialog. Layers added to the map
record their origin: service type, capabilities address and layer.

## Security

The server makes the capabilities and download requests, because most services send no CORS headers. Every request:
- is limited to `http`/`https`, with no user name or password in the URL (use a credential instead);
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

- **Projection:**
  - The map canvas is Web Mercator. WMTS on other grids is reprojected (above), but a **WMS** that does not offer
    EPSG:3857 is still not overlaid: GetMap images would have to be warped the same way, which is not implemented.
    Its data can still be imported if it also has a WFS.
  - Vector tiles are used on the Web Mercator grid only.
- **Not supported:**
  - feature info on reprojected WMTS layers, on OGC API - Maps layers (the standard defines none), and answers
    larger than 4 MB;
  - styles published with vector tiles (Mapbox GL / OGC API - Styles): the layers are drawn with TerraForge's own
    per-layer colours;
  - TileJSON endpoints and PMTiles archives;
  - paging on WFS 1.x;
  - authentication schemes that need interaction or a token exchange: OAuth 2 / OpenID Connect sign-in, NTLM or
    Kerberos, client certificates, cookies. Signing a URL per request is not supported either.
- **Requests are synchronous:** a slow server keeps the dialog busy until the timeout. The request is not a
  background job.
