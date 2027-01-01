# Development checklist

Legend:
- ✅ implemented and covered by automated tests.
- ☑️ implemented and verified manually or in the browser E2E run, without dedicated unit tests.
- 🟡 partial (limits noted).
- ⬜ not started.

Last update: 2026-12-16 (session 65: release 0.40.0; Bingham statistics).

## Phase 0–1 — Environment & architecture
| Item | Status | Notes |
|---|---|---|
| Repository structure, git | ✅ | |
| Architecture document | ✅ | docs/architecture.md |
| Database schema + Alembic migration | ✅ | `0001_initial_schema` |
| Dependency licence audit | ✅ | scripts/license_report.py → docs/dependency-licenses.md |
| Licence choice | ✅ | Apache-2.0 (changed from AGPL-3.0 on 2026-11-30), docs/licensing.md |

## Phase 2 — Functional GIS foundation
| Item | Status | Notes |
|---|---|---|
| App shell (menu, toolbar, panels, status bar) | ☑️ | |
| Map canvas: pan / zoom / rotation | ☑️ | MapLibre GL JS 6 |
| Scale bar, editable scale 1:N, north arrow | ✅ | scale maths unit-tested |
| Cursor coordinates (DD, DMS, any CRS) | ☑️ | projected read-out via proj4js (display only) |
| Extent history, bookmarks | ☑️ | |
| Layer tree: groups, DnD order, visibility, opacity, rename, remove | ☑️ | |
| Vector symbology: single / categorized / graduated | ✅ | expression builder unit-tested |
| Labels from attributes: field, size, colour, halo, fixed decimals, minimum scale, overlap option; points/lines/polygons; drawn from local fonts (no glyph server, works offline); saved with the style, in layouts and in the extra map views | ✅ | unit tests (number formatting, layers, scale limit); E2E: unit codes placed on the map and kept after reload |
| Raster rendering: pseudocolor, RGB, stretch, histogram | ✅ | tile rendering tested |
| Attribute filter (map + table) | ✅ | |
| Layer metadata, statistics, provenance views | ☑️ | stats endpoint tested |
| Import wizard (inspect, CRS check, field map, preview, summary) | ✅ | GPKG, SHP(.zip), GeoJSON, CSV, GeoTIFF tested; KML/GPX/GML/FGB via the same OGR path, not individually tested |
| Original-file preservation + SHA-256 | ✅ | |
| Missing-CRS handling (explicit, recorded) | ✅ | |
| Vector tiles (MVT from PostGIS) | ✅ | |
| Raster tiles (COG + overviews) | ✅ | |
| Identify (vector + raster) | ✅ | |
| Spatial selection (click, box) | ✅ | box select via API (exact) |
| Attribute table (paging, sort, filter, selection, zoom) | ☑️ | |
| Geodesic measurement (distance, area) | ✅ | Karney / geographiclib |
| CRS search, info, coordinate transformation tool | ✅ | |
| Vector editing: create / modify vertices / delete | ✅ | API tested; UI exercised in E2E |
| Snapping (vertex) | ☑️ | vertex-only, active layer, ≤5000 features in view |
| Undo / redo | ☑️ | session-scoped; id remapping on re-create |
| Geometry validation, type check, topology warnings | ✅ | overlap check for polygons only |
| Attribute typing, add field | ✅ | no rename/delete field yet |
| Edit audit log | ✅ | |
| Project save / open / autosave / recovery | ✅ | |
| Project validation, duplication, file export/import | ✅ | |
| Export: GPKG, GeoJSON, FGB, SHP(.zip + mapping), CSV, COG | ✅ | |
| XYZ / WMS service layers | ✅ | WMS from capabilities (inherited CRS/bbox, style, announced GetMap URL); XYZ by URL |
| WMTS | ✅ | standard Web Mercator grid checked by scale and origin (both axis orders), REST template (case-insensitive placeholders, dimension defaults) or KVP; verified on the SGB GeoWebCache (tile fetched) |
| WFS 1.0/1.1/2.0 feature import | ✅ | GeoJSON or GML; WGS 84 BBOX with EPSG-URN axis order; exception reports; limit warning; verified on SGB outcrops (GeoJSON and GML give identical coordinates) |
| OGC API - Features / Tiles / Maps | ✅ | items with paging; WebMercatorQuad map tiles; maps by bbox; verified on demo.pygeoapi.io |
| STAC search and asset import | ✅ | POST/GET search, static catalogs, relative and s3/gs hrefs, size check, HTML/sign-in pages refused; verified on Earth Search (Copernicus DEM tile imported) |
| Service connection manager (GetCapabilities browser, saved connections, metadata) | ✅ | connections stored in the project; SSRF protection on multi-user servers (`TERRAFORGE_OGC_ALLOW_PRIVATE`) |
| WMS GetFeatureInfo in Identify (queryable layers; GeoJSON, GML, MapServer/Esri XML, text; HTML shown as plain text; 101 × 101 px frame around the point, rotation-safe) | ✅ | unit tests (request parameters 1.1.1/1.3.0, formats, exceptions, fallback); frame maths (vitest); E2E: identify on a rotated map checks the queried pixel centre |
| WMTS GetFeatureInfo in Identify (REST FeatureInfo ResourceURL or KVP + InfoFormat; tile and pixel on the Web Mercator grid at the displayed zoom) | ✅ | unit tests (REST and KVP templates, filled requests, format choice); API test (tile range, URL scheme); tile maths vs the slippy-map formula (vitest) |
| WFS 2.0 result paging (STARTINDEX/COUNT when ImplementsResultPaging; page size ≤ CountDefault; stops at numberMatched; pages merged into one original; per-page SHA-256 in provenance; duplicate ids from an unstable order reported) | ✅ | mock tests (3 pages, maximum, GML merge read by GDAL with latitude-first axes, unstable order); verified on the SGB GeoServer (geocronologia: 2500 of 3158 in pages of 1000, GeoJSON and GML) |
| Authenticated services: credentials (HTTP Basic, bearer, API key in a header or query parameter) encrypted with Fernet, bound to one origin, never returned or recorded; same-origin tile proxy; keys and URL signatures masked in provenance | ✅ | tests: encryption and key file mode, origin binding incl. redirect to another host, proxy (Basic/header, TMS {-y}, origin check, login page refused), import provenance without the secret, multi-user (non-member 404, viewer may use not manage); E2E: protected WMTS refused, credential saved, tiles only via the server, password never in the page or project |
| Vector tiles (MVT) from OGC API - Tiles (collection and dataset tilesets) and WMTS: source layers from tileset metadata or a sample tile; per-layer colours and visibility; legend; identify of rendered features | ✅ | MVT reader vs GDAL's MVT driver; hand-encoded tile; metadata vs sampling; verified on demo.pygeoapi.io, demo.ldproxy.net and maps.gnosis.earth; vitest (style layers, proxy, identify de-duplication); E2E: add, draw, identify |
| WMTS on non-Web-Mercator grids (geographic, projected national grids): server-side reprojection (matrix choice by resolution, ≤ 16 source tiles, rasterio warp on premultiplied alpha; axis order and TileMatrixSetLimits respected) | ✅ | synthetic marker on UTM 23S, EPSG:4326 and CRS84 grids lands on its Web Mercator pixel within 1 px (z 9 and 12); verified by eye on NASA GIBS (CRS84) and swisstopo (EPSG:2056); E2E: 10 km UTM checkerboard reprojected |
| WMS without EPSG:3857 (GetMap reprojection), feature info on reprojected WMTS, OAuth/OIDC-protected services, published vector-tile styles | ⬜ | limitations in docs/web-services.md |
| Multiple map views: up to 3 additional views beside the main map, each with its own layer list (order and styles from the main tree), synchronisation linked / same centre / independent (two-way), cursor cross-hair, saved with the project | ✅ | unit tests (sync modes, layer visibility, limit, serialisation); E2E: own layers, linked both ways by dragging, same-centre keeps its scale, independent, cross-hair, restored after reload |
| Authentication / multi-user | ✅ | accounts, project roles, audit log and sharing (`TERRAFORGE_AUTH_MODE=local`); see Phase 8 and SECURITY.md |

## Processing engine
| Item | Status | Notes |
|---|---|---|
| Operation registry, schema-driven UI, validation endpoint | ✅ | |
| Async job runner, progress, interruption marking | ✅ | in-process thread pool |
| Provenance (params, versions, inputs, outputs, lineage, JSON export) | ✅ | |
| Hillshade / slope / aspect (Horn) | ✅ | analytic reference tests; block processing equivalence test |
| Raster reprojection | ✅ | |
| Vector reprojection | ✅ | compared with pyproj to 1e-10 |
| Raster calculator, clip, resample, contours | ✅ | Phase 7 — see below |

## Phase 3 — Geological mapping & structural geology
| Item | Status | Notes |
|---|---|---|
| Built-in geological schemas (10 object types) with roles, ranges, domains, conditional rules | ✅ | |
| Custom per-project schemas (create, update, versioning) | ✅ | API only; no schema-editor UI yet |
| New geological layer from schema | ✅ | API + UI + E2E |
| Bind existing layer to schema (validated field mapping) | ✅ | |
| Range/domain enforcement on edit; schema-aware attribute form | ✅ | E2E: dip 95 rejected |
| QC report (required, conditional, domain, range, type, geometry) | ✅ | |
| Orientation maths: conventions, quadrant parsing, pole, rake, intersection, apparent dip | ✅ | 37 reference tests |
| Fisher statistics (mean, κ, α95), orientation tensor, Woodcock K/C, π-axis | ✅ | vMF and girdle reference tests |
| Stereonet (equal-area/equal-angle, poles, lines, great circles, cone, girdle) | ✅ | API tested; UI in E2E |
| Rose diagrams (axial strike/trend, dip direction) | ✅ | |
| Stereonet ↔ map selection, SVG/JSON export | ☑️ | |
| Orientation converter dialog (+ plane intersection) | ✅ | |
| Strike/dip and lineation symbols rotated by attribute, dip labels | ✅ | expressions evaluated with the MapLibre engine in unit tests; orientation verified visually |
| Fault/contact line styles by certainty; normal/thrust decorations | ☑️ | strike-slip arrows pending |
| Lithological pattern fills (10 patterns) | ☑️ | |
| Scale-dependent visibility | ☑️ | |
| Density contouring: Kamb counting cone and exponential Kamb (Vollmer), σ or MUD units, contours continuous across the rim, banded fill + legend in SVG export, small-sample warning | ✅ | calibration 3σ ± 1σ on random data, Fisher reference count, contour vertices on level; E2E |
| Bingham statistics (ML concentrations), 95 % confidence regions of the eigenvectors, drawn for the fabric axis | ✅ | Mardia & Zemroch table (8 nodes, 3 decimals); Monte Carlo coverage 94.75 % / 95.0 %; E2E |
| Map layout composer: page sizes, templates, print scale, title/texts | ✅ | E2E |
| Coordinate grid in any CRS computed with PROJ, labels on all sides | ✅ | grid lines verified to 1 mm; 40.0 mm spacing at 1:25 000 checked in exported SVG |
| Automatic legend (geological symbols, patterns, line classes, ramps, filters) | ☑️ | verified visually in SVG/PDF |
| Scale bar, north arrow, scale/CRS block with convergence and scale factor | ✅ | PROJ factors tested |
| Synthetic-data notice, data sources, software/date footer | ✅ | |
| Export SVG / PDF / PNG | ✅ | E2E downloads checked (%PDF, PNG signature) |
| Layouts saved in the project | ✅ | E2E: reopened after reload |
| Free element positioning: move/resize frame, title, legend, information, north arrow, scale bar (1 mm snap, kept on page); text annotations (pt, bold, colour, rotation); reset to template; stored in the project | ✅ | unit tests on rectangles/fit/overflow; E2E: legend dragged, frame shrunk with grid still 40.0 mm at 1:25 000, annotation exported and persisted |
| Location (inset) map: same layers at a smaller (entered or automatic) scale, frame extent outlined | ✅ | unit tests on placement/outline/warnings; E2E: at 1:250 000 the outline is frame width / 10 (0.5 %) |
| Alignment guides: snapping to other elements' and the page's edges/centres (2 mm), guide lines, Alt to disable | ✅ | unit tests (move/resize/tolerance); E2E: inset snapped to the frame edge to 0.05 mm |
| Location map with its own layer selection (any project layers, drawn whatever their main-map visibility, in the main draw order; stored in the layout) | ✅ | unit tests (filtering, sources, prefix-safe ids); E2E: no layers → background only, geological units only → units drawn |
| Multi-page atlas: one page per coverage feature (sort field, fit with margin and nice scale or fixed scale, `{field}`/`{page}`/`{pages}` in texts, page feature outlined or outlined with the rest lightened, page browser, multi-page PDF, saved with the layout) | ✅ | unit tests (fit exact vs the renderer's zoom rule, margin, rounding, bounds, substitution, ordering); E2E: 4 unit pages, title substituted, scale checked from the feature extent, 4-page PDF |
| Stratigraphic colour table: ICS International Chronostratigraphic Chart v2026-06 (178 units, CGMW colours, CC BY 4.0) bundled; *ICS colours* on categorized styles matches names (EN/PT-BR, Early/Lower) or CCGM notation; colour source in the legend note | ✅ | 3 backend tests (extraction, matching, API); E2E: Paleo-/Neoproterozoic → #F74370/#FEB342, source shown and cleared on reclassify |
| Overturned-bedding symbol: bedding with facing = overturned (schema field `facing`, role-bound automatically) drawn with a hooked dip tick (FGDC-STD-013-2006 §6); legend entry | ✅ | unit tests on the MapLibre expression (case, other types, dip 90, no facing field); E2E: a digitised overturned bed renders the `bedding_overturned` symbol |

## Phase 4 — Drillholes (part 1) and cross-sections (part 2)
| Item | Status | Notes |
|---|---|---|
| Drillhole data model (collars, surveys, interval tables), migration 0003 | ✅ | |
| Import of separate collar/survey/interval CSVs with column mapping | ✅ | API + wizard + E2E |
| Explicit dip convention (mandatory), depth/elevation units (m/ft), azimuth reference | ✅ | wrong-convention test |
| Minimum-curvature desurvey with exact in-segment arc interpolation | ✅ | analytic planar/3D arcs to 1e-7 m |
| Validation: duplicates, orphans, from/to, overlaps, gaps (coverage-aware), beyond TD, survey issues, doglegs | ✅ | |
| Derived layers: collars, traces, interval segments (3D, with midpoint XYZ) | ✅ | |
| Drillhole panel, validation list, strip-log viewer (categorical / numeric / log scale), SVG export | ☑️ | E2E |
| Identify collar → open log | ✅ | E2E |
| Canonical export (ZIP: tables, desurveyed traces, CRS, conventions) | ✅ | |
| Project duplication copies drillhole tables | ✅ | |
| LAS 1.2/2.0 downhole logs (lasio, MIT): explicit depth unit and depth offset, header-NULL only, upward logs sorted, MD-only index, hole matching, originals + SHA-256, provenance run | ✅ | contacts align with lithology ≤ 0.10 m (m, ft, rig-floor offset); 0.8 m error detected without offset |
| ASCII-log vs lidar `.las` told apart by content; general import wizard redirects logs | ✅ | |
| Log tracks in the strip log (auto/forced log scale), curves beside holes in cross-sections (1 m means placed along the desurveyed trace, shared scale) | ✅ | section points verified on the trace; E2E |
| Log export (CSV, canonical LAS 2.0, originals), duplication, deletion of log sets | ✅ | |
| Drillhole editing: collar / survey / interval corrections, add and delete holes; reason required; history with before/after; optimistic concurrency; re-desurvey, revalidation and in-place update of derived layers; dataset → `corrected`; originals untouched | ✅ | API + E2E (gap fixed, collar raised exactly) |
| Downhole compositing: fixed length (4 residual rules) or per domain, never crossing domains (any categorical interval field), length or mass weighting, coverage threshold, unsampled = missing/zero, <DL (½DL, DL, 0, missing), top-cut, accumulation balance; derived read-only table + map layer; stale flag after edits; replace in place | ✅ | hand-computed cases; conservation over random series (1e-10); independent pandas reference on synthetic holes; API + E2E |
| Grade statistics by domain (samples or composites): length-weighted moments/quantiles, histogram, log-probability plot with lognormal fit, Parrish decile analysis, top-cut proposal (top percentile = 10 % of capped metal) and cap table, downhole experimental variogram with nugget estimate; SVG/JSON export; proposal → compositing dialog | ✅ | hand cases; lognormal recovery; analytic variograms (nugget, exponential, nugget+exponential); API vs source CSV; E2E |
| 3-D variography: directional experimental variograms of desurveyed interval centres (angle tolerance, bandwidth, lag tolerance, pair restriction by hole), variogram maps in 6 planes with model range ellipses, nested anisotropic models (sph/exp/gau, documented rotation convention), weighted least-squares fit with identifiability and bound warnings, versioned saved models | ✅ | exact lattice cases; known anisotropic model recovered from simulated Gaussian fields; rotated-model recovery; TS mirror cross-checked; API + E2E |
| Block models by ordinary/simple kriging with a saved variogram version: regular grid, optional restriction to 3-D geological-model units, anisotropic search (min/max, max per hole), block discretisation, kriging variance, slope of regression, kriging efficiency, LOO cross-validation; 3-D block viewer with cut-off and clipping, swath plots, cut-off curve; CSV/VTI | ✅ | exactness; independent variogram-form solver (1e-9); block variance vs Monte Carlo; CV on simulated fields (MSSE 1.0 ± 0.1); job = direct kriging; API + E2E |
| Cell declustering (GSLIB declus: 1/(n_cells·n_i), 8 diagonal origin offsets, anisotropic cells, cell size given or searched for min/max mean, curve shown), combined with length weights; in grade statistics per domain and as the simple-kriging mean of block models | ✅ | exact weights on a grid with a cluster; search finds the grid spacing; API; E2E (demo tour step) |
| Octant search in block kriging (max per octant in the search ellipsoid's axes, minimum occupied octants; blocks failing it counted separately) | ✅ | samples from every side enter; one-sided block left unestimated; API job equals a direct kriging with the same search |
| Global change of support: Krige's relation with γ̄(v,v) from the variogram, discrete Gaussian model (exact Hermite coefficients of the declustered step anamorphosis, support coefficient r) and affine correction; grade–tonnage tables and curves in the block-model dialog | ✅ | Hermite orthonormality; lognormal coefficients and permanence of lognormality (tonnage ± 0.005); Gaussian DGM = affine; API identities; E2E |
| Indicator kriging: indicator variograms (threshold on the variography data), multiple-indicator (one variogram per threshold) and median-indicator block models, OK or SK with global (declustered) proportions, GSLIB order-relation averaging (correction kept per block), E-type, local variance, proportion and grade above each threshold, indicator grade–tonnage; upper-tail warning | ✅ | exact E-type/moments with the global cdf; exact at data; MIK = per-threshold OK; API = direct computation; E2E variography → MIK → viewer |
| Co-kriging: direct and cross experimental variograms of two interval variables (heterotopic), linear model of coregionalisation fitted by Goulard–Voltz (always positive semi-definite), saved versions; ordinary (traditional and standardised) co-kriging block models with the kriging variance for comparison and the variance reduction per block; warnings for negligible gain or weak correlation | ✅ | exact LMC recovery; zero cross = OK; exact at data; variance ≤ OK; lower error on LMC-simulated fields; API; E2E coregionalisation → co-kriging → viewer |
| Drillhole bulk edits (replace, set, multiply with unit change, add, clear, delete rows; condition; collars or one interval table; preview with per-hole revisions, all-or-nothing apply, one run) and revert of a hole to any earlier revision (rebuilt from the edit history, saved as a new edit; deleted holes restored) | ✅ | API tests (exact rows changed, unit recorded, trace offset, conflict after preview, revert to import state equals the original, delete → restore, create → delete); E2E bulk edit → history revert |
| LAS 3.0 (own parser after the CWLS spec: data sections, DLM space/comma/tab, arrays, text channels skipped) and DLIS RP66 v1 (own reader: TIF, all representation codes, frames/channels/parameters, BOREHOLE-DEPTH frames only): one import row per data set, own hole and offset | ✅ | DLIS reader = dlisio on dliswriter files (all values, TIF-wrapped too); IBM/VAX/FSHORT worked values; samples at generated depth ±10⁻⁴ m (0.1 in, rig floor 1.20 m) |
| Local change of support by uniform conditioning (DGM, ρ = s/r, per-panel SMU tonnage, metal and grade at up to 12 cut-offs; operation `blockmodel.uc`, dialog on kriged block models) | ✅ | Lognormal closed form (T 10⁻⁶, Q 10⁻⁴); exact step transforms (bounded, monotone) with r ≈ 1; Q at zero cut-off = panel estimate; mean over Y* = global DGM; Monte Carlo; job and E2E |
| Change of support of indicator distributions (affine correction of each panel's local distribution, f = D²(v\|V)/D²(·\|V) from a grade variogram; operation `blockmodel.ik_support`, dialog on indicator models) | ✅ | Brute-force enumeration (10⁻¹²); f = 1 returns the kriged proportions; mean kept, variance × f; per-panel inequalities; job and E2E |
| Collocated co-kriging (Markov model 1; simple or ordinary; secondary from a raster at the block centres or a block-model field on its grid; ρ from the collocated pairs or given; operation `blockmodel.cck`, secondary option of the block-model dialog) | ✅ | Independent system solution (10⁻⁹) for both systems and supports; ρ = 0 = SK; simulation: MSE < 0.75 × kriging, variance = MSE ± 10 %; job with raster and block model; E2E |
| Indirect lognormal correction of indicator distributions | ⬜ | optional; the affine correction is implemented |
| Sections data model (line in a projected CRS, width, data selection, display, interpretation), migration 0005 | ✅ | |
| Section line drawn on the map (polylines with bends), CRS chosen explicitly (projected, metres) | ✅ | API + E2E |
| Chainage / signed offset projection, end exclusion, polyline sections | ✅ | checked against shapely on random points |
| Topographic profile from the DEM (bilinear, NoData gaps kept) | ✅ | exact on an analytic plane |
| Drillholes projected (recomputed min-curvature), interval strips, offsets, corridor in/out | ✅ | analytic inclined hole |
| Map polygons → surface unit intervals; map lines → crossings with trace/section angle | ✅ | |
| Structural measurements → apparent dip / apparent plunge, true/grid/magnetic north handled via meridian convergence | ✅ | vs. independent vector & geodesic references |
| Collar vs DEM elevation check (vertical datum warning) | ✅ | |
| Section viewer: exact VE, axes, scale bars, legend, bends, warnings/assumptions, provenance | ☑️ | VE maths unit-tested; E2E |
| Interpretation editor (lines by role, unit polygons, vertex drag, snapping to observations, undo), stored in true metres apart from observed data | ✅ | E2E: VE-independent storage verified |
| Optimistic concurrency on interpretation saves (409) | ✅ | |
| Export: SVG, PDF (A3 width, scale statement verified 1:13 553), interpretation as 3-D GeoJSON | ✅ | E2E + API |
| Sections in project export file, project import and duplication (dataset ids remapped) | ✅ | |
| Section line overlay on the map (A / A′ labels, corridor) | ☑️ | E2E |
| Sections compared side by side (2–4; one horizontal scale, V.E. and elevation window; ties where lines cross, also across CRSs; mis-ties of interpreted lines by role and name; combined SVG) | ✅ | intersections vs shapely (200 random polylines); tie found in either CRS agrees within 1 cm (UTM vs Polyconic); geodesic angle; analytic mis-tie 7.5 m; E2E (scale ratio, tie positions, flag) |
| Fence diagrams and sections in 3-D: up to 12 sections as vertical panels folded at their bends (lines get a vertex at each bend; polygons cut per panel segment and triangulated in their own plane), topography, drillholes at true positions with interval colours, ties, DEM surface, V.E., PNG; sections shown inside the 3-D model viewer | ✅ | API tests with analytic answers (bend vertex, split area, planar topography, hole ends, tie, DEM, CRS change within 1 mm); vitest (triangulation with holes, placement, colours, toggles); E2E: demo tour step (scene contents and non-blank canvas); demo: second, bent section B–B′ |
| 3D drillhole visualisation | ☑️ | in the 3-D model viewer, for drillhole sets used as model constraints |

## Phase 5 — Geophysics
| Item | Status | Notes |
|---|---|---|
| Survey registration (method, channel, units, line/fiducial, status, survey info, field I/D with source) | ✅ | 422 for unknown fields, non-numeric channels, geographic CRS, unimplemented methods |
| Line QC: dummies, range, 4th-difference spikes with single-spike signature, gaps, coordinates | ✅ | exactly the planted spikes/dummy/gap on 18 332 synthetic samples, no false positives |
| Profile viewer (channel + 4th difference + flags) | ☑️ | E2E |
| Gridding: Delaunay linear, Clough–Tocher cubic, blanking, QC-flag exclusion | ✅ | 99th-percentile error 0.28 % / 0.02 % of amplitude |
| Upward / downward (stabilised) continuation | ✅ | vs analytic sphere: 0.07 % / 0.03 % |
| Vertical (1–3) and horizontal derivatives, total horizontal gradient, analytic signal | ✅ | |
| Reduction to the pole / equator, with optional known remanence; low-latitude warning and amplification report | ✅ | RTP 0.18 % |
| Regional–residual (polynomial, upward continuation) | ✅ | |
| Provenance: chain of operations, units and field carried by every grid | ✅ | |
| Grid profiles above cross-sections | ✅ | |
| Synthetic airborne survey + demo (QC, grid, RTP, section profile) | ✅ | |
| Diurnal correction from a base-station record or a survey column (numeric, date-time or HH:MM:SS times; no extrapolation; datum recorded) | ✅ | exact on synthetic data; E2E with the sample base record imported as an attribute table |
| Tie-line levelling: crossings, joint robust adjustment of line constants and traverse drifts, explicit gauge (tie level and along-line gradient kept), crossings layer, before/after statistics, QC flags carried over | ✅ | offsets and drifts recovered to < 0.005 nT up to the documented gauge; E2E crossing RMS 7.97 → 0.021 nT |
| Attribute-table import (CSV without coordinates); date-time order fields | ✅ | |
| IGRF-14 synthesis (main field + SV, 1900–2035, geodetic/geocentric) from the shipped IAGA coefficient file | ✅ | vs IAGA/BGS reference Fortran `igrf14.f` at 81 points: ≤ 0.006 nT, SV ≤ 0.0005 nT/yr |
| Field direction computed with IGRF-14 in survey registration; `POST /api/geomag/igrf` | ✅ | E2E: form values = API values |
| IGRF removal (`magnetics.igrf_anomaly`): per-record or constant date, constant or per-record ellipsoidal height, registered as anomaly with the IGRF direction, QC flags carried over | ✅ | synthetic IGRF + anomaly recovered to 0.001 nT (API); E2E on the levelled sample survey |
| Micro-levelling of grids (`geophysics.micro_level`, Minty 1991): directional Butterworth decorrugation, clipping, correction grid, line geometry from the registration | ✅ | corrugation band −75 % or more at 0/30/90/135°; API dipole survey −70 %; E2E from the toolbox |
| Micro-levelling correction sampled back onto line data (`geophysics.micro_level_lines`): bilinear, no extrapolation, QC flags carried over | ✅ | bilinear exact on a plane; API: line-to-line differences −63 %; E2E from the toolbox |
| Heading correction from cloverleaf offsets (`magnetics.heading_correction`, circular interpolation by direction of travel) and lag/parallax correction (`geophysics.lag_correction`, metres or samples, along-track interpolation, no extrapolation) | ✅ | unit tests (exact on linear profiles, opposite-direction lines agree to 1e-9 nT, interpolation and azimuth cases); API: lag + heading errors removed to 0.05 nT (interpolation bound 0.044); E2E from the toolbox |
| Drape-to-level continuation by equivalent sources (`geophysics.drape_to_level`: block means, point sources at a relative depth, damped LSQR, level grid; magnetics and gravity) | ✅ | unit tests vs analytic dipole fields (draped 58–402 m → level 450 m within 1 % of range; flat 100 → 300 m within 1 %); API test with the grid checked against the analytic field; refused when the level crosses the sources |
| Level-to-drape continuation by equivalent sources (`geophysics.level_to_drape`: level grid + terrain model + clearance; downward continuation reported, too-shallow sources refused; level height from a drape-to-level run) | ✅ | unit tests vs analytic dipoles (level 450 m → drape 138–482 m, 97 % downward by up to 312 m: max 0.9 %, RMS 0.09 % of range; level 120 m upward: max 0.6 %); API test with imported GeoTIFFs (< 1.5 %); refusal of shallow sources |
| Base-record filtering in the diurnal correction: Hampel despiking (window, k × 1.4826 MAD) and running-mean low-pass, irregular sampling, recorded in the correction metadata | ✅ | unit tests (all spikes found, none else; noise ÷√n; trend kept; correction error 15 nT → 0.5 nT); API test through `magnetics.diurnal` |
| Distant base station in the diurnal correction: user-supplied time shift (base read at t − Δt) and amplitude ratio, recorded; warning that they are not estimated | ✅ | unit tests (delayed, damped synthetic variation: > 5 nT → < 10⁻³ nT; sign convention; coverage); API test through `magnetics.diurnal` |
| Minimum-curvature gridding with tension (Briggs 1974; Smith & Wessel 1990) | ✅ | exact sparse solve; per-square block means; converges to the thin-plate spline at second order; beats Clough–Tocher on line data; validated through the API and E2E |
| Minimum curvature from 250 000 to 1 000 000 nodes: AMG-preconditioned MINRES on the augmented KKT system (pyamg) | ✅ | equals the direct LU to < 10⁻⁶ of the range (tension 0/0.25/1; 600 × 600: 1.1 × 10⁻⁶); 1 M nodes ≈ 8 min, 1.6 GB |
| Minimum curvature above 1 000 000 nodes (up to 16 000 000): overlapping tiles of 200 + 2 × 48 nodes, each solved exactly, blended across the overlap; per-node tile spread as self-check, recorded, warning above 0.1 % of the range | ✅ | approximation, reported as such: 1100 × 1000 nodes vs the exact solution 6 × 10⁻⁶ of the range (125 s, 0.8 GB); planes exact; widened tiles in large gaps; spread 0.7–12 × the true difference (indicator, not a bound); API test |
| Ordinary kriging of survey data (`geophysics.grid`, method `ordinary_kriging`): estimate + kriging standard-deviation grids; model entered (anisotropic) or fitted (spherical/exponential/Gaussian, lag = cell); quadrant search; batched solve; unstable nodes (Σ\|λ\| > 10) left empty; Gaussian fits get a 10⁻⁴ nugget; *Fit variogram* in the panel | ✅ | equals an independent GLS formulation and the node-by-node drillhole kriging to 10⁻⁹; calibrated on simulated fields (MSSE 0.85–1.15, 92–98 % within ±1.96σ); fit recovers simulated range/sill; API (dipole: 5.1 % max, 0.25 % RMS) and E2E |
| QC flags honoured by default when gridding from the panel | ✅ | fixed: the panel had left "exclude flagged" off after QC; validation now warns when flagged records would be included |
| Gravity survey registration (relative/absolute, height type, geoid N, base tie, calibration) | ✅ | refusals for incomplete drift information |
| Drift correction (linear between base occupations, no extrapolation), repeat-station statistics | ✅ | exact recovery in tests |
| WGS 84 normal gravity, 2nd-order free-air, atmospheric, Bouguer slab | ✅ | TR8350.2 constants, Somigliana original form |
| Prism terrain correction from a DEM (near zone re-gridded around the station, inner/outer zones that partition the ground, Earth-curvature drop), station–DEM misfit check | ✅ | slab limit, point mass, symmetric cases; plane slopes 10–35° vs exact integral within ±0.35 % for any station position; zone partition exact; curvature vs analytic |
| `gravity.reduce` → station layer with every term, registered for gridding | ✅ | synthetic model recovered to 0.026 mGal |
| Gravity UI (registration, reduction, summary), demo (CBA grid + section profile) | ☑️ | E2E |
| Spherical-cap Bouguer correction (slab + Bullard B, 166.735 km arc; exact integral of the shell segment) with the terrain correction measured from the sphere | ✅ | complete shell vs closed form (10⁻¹⁰); thin-layer limit S/2R; sign change between 4100 and 4200 m (Argast et al. 2009); table interpolation < 10⁻⁶ mGal; API test (Bullard B field, consistency of terms) |
| Regional terrain correction to 166.735 km with the spherical cap (radial line masses on the sphere from a regional terrain model; edge and near cells subdivided; coverage check) | ✅ | line mass vs quadrature (10⁻¹⁰); uniform ring vs exact shell segment within 0.5 % (above/below, 5 or 20 km to 166.7 km); far layer below the horizon (negative); local prisms vs regional columns for a hill within 1 %; API test (sum of zones, one station recomputed, coverage warning) |
| Earth tide for relative readings (Moon and Sun as point masses, exact to all degrees, vertical component × gravimetric factor 1.16; astropy built-in ephemerides, offline; date/UTC offset for hour-of-day times) | ✅ | point-mass limits (10⁻¹²) and degree-2 limits; 2016 perigee 356 509 km within 5 km and 20 min; M2 at 12.42 h; synthetic survey with the tide added gives back the tide-free reduction (2 × 10⁻⁴ mGal); E2E |
| Geoid undulation from the built-in EGM96 grid or an imported geoid raster; ellipsoidal heights h = H + N and the indirect effect (classical − ellipsoidal) on FAA and SBA | ✅ | EGM96 = PROJ vgridshift (1e-9 m) at 3 000 points and across 180°; planar UTM grid exact; ie_FAA = −0.3086 N; E2E |
| Survey type ground / marine / airborne (from the platform); marine Bouguer (water replaced by rock) and airborne Bouguer (terrain seen from the aircraft), slab and spherical cap | ✅ | cap → flat disc as 1/R; point-mass limit; marine slab exact; API |
| Ocean tide loading from BLQ coefficients (method of IERS HARDISP: admittance spline to 342 tides; ERFA Doodson arguments; nearest site per station; Onsala/SPOTL sign) | ✅ | HARDISP Onsala test case within 3.2 × 10⁻⁶ m; M2 amplitude/phase incl. nodal satellite (0.5 %, 0.3°); survey round trip 2 × 10⁻⁴ mGal; E2E |
| Terrain correction for marine and airborne surveys (assumed uniform layer replaced by the DEM / bathymetry, signed; same zones and curvature) | ✅ | exact prism block (aircraft) and trench (ship) 1e-12; equals the ground correction on land; API |
| Engine selection and licence audit (SimPEG 0.26 MIT + discretize/pymatsolver/geoana MIT, libdlf BSD-3) | ✅ | pyGIMLi (Apache-2.0) evaluated, not used |
| ERT import (unified format, A/B/M/N position tables), explicit georeferencing, elevations from file/DEM/flat, electrode map layer | ✅ | |
| Geometric factor (Wenner, dipole–dipole, Schlumberger, pole arrays), Edwards median depth | ✅ | closed forms; Edwards table 0.519 / 0.416 / 0.867 |
| QC: negative/out-of-range ρa, large k, reciprocal errors, repeats | ✅ | planted problems exactly |
| Pseudosection viewer with QC flags | ☑️ | E2E |
| 2.5-D DC inversion (SimPEG), topography, χ² target, coverage, mesh modelling-error check | ✅ | synthetic fault zone recovered |
| Linear IP inversion (η ≥ 0) | ✅ | fault-zone η 0.094 vs 0.08 |
| Model viewer (ρ with coverage fading, η, misfit, convergence), SVG and model CSV export | ☑️ | E2E |
| Blocky (ℓ1 on gradient components, IRLS) regularisation; depth-of-investigation index from two reference models (Oldenburg & Li 1999) with DOI depth, viewer fade, dashed line and index tab | ✅ | blocky closer to a blocky synthetic than smooth (0.204 vs 0.277); R 0.08 shallow / 1.0 deep; DOI column rule; API (smooth DOI on the demo line); E2E |
| Time-lapse inversion of two surveys of a line: difference inversion (LaBrecque & Yang 2001, smallness and smoothness on m − m₀, repeat error) or independent inversions; % change view; demo repeat survey | ✅ | difference artefacts 0.70 % vs 1.64 % independent, zone −40.5 % (true −40); sample line −60.0 % (true −60), 0.19 % far; API; E2E |
| 3-D inversion of 2–8 lines (SimPEG Simulation3DNodal, tensor mesh, topography from the electrodes, smooth L2, coverage); plan-slice and line-section views; VTK/CSV export; demo lines | ✅ | synthetic lens 15→20 Ω·m, dyke 500→580, host 120→135, χ² ≤ 1.5; API; E2E |
| 4-D (more than two surveys), 3-D blocky/DOI/IP | ⬜ | |
| Radiometrics registration (K/eU/eTh fields, per-channel units %/ppm/cps, stated corrections), per-channel QC | ✅ | |
| Per-channel gridding; QC exclusion strictly from the gridded channel's own QC | ✅ | refusal tested |
| IAEA (2003) dose rate and masked ratios (`radiometrics.derived`), grid ratios | ✅ | coefficients and masking tested |
| Ternary K–eTh–eU RGBA composite (percentile stretch, transparent NoData) | ✅ | granite bright / quartzite dark; alpha tile test |
| Radiometrics UI (registration, channel QC/grid, products) and demo | ☑️ | E2E |
| Spectral processing of multichannel spectra (`radiometrics.spectral`): live time, NASVD, standard windows with partial channels, aircraft + cosmic background, radon constant, stripping at the STP height (eq. 5.11, Table 5.1), attenuation to the nominal height, sensitivities; system (calibration) file; output registered in %/ppm; spectra/NASVD viewer; synthetic 256-channel sample with calibration, demo and tour step | ✅ | noise-free spectra recover the truth within 1 % (K, eTh) / 3 % (eU); NASVD 3 components: eU error 0.99 → 0.25 ppm, eTh 1.65 → 0.51 ppm; stripping inverts the mixing exactly; API; E2E |
| Radon estimation (upward detectors, spectral ratio), NASVD clustering / MNF, energy drift correction, footprint deconvolution, levelling of concentrations | ⬜ | |
| SEG-Y import (segyio): CDP/source/manual positions with coordinate scalar, stated CRS and domain, line layer, original preserved | ✅ | scalar −100 sample |
| Zero-phase Butterworth band-pass, RMS AGC, clip, amplitude spectrum | ✅ | 3 Hz swell removed; 1/t equalised |
| Section viewer (display filters, CDP/distance/time axes, spectrum, headers, SVG) | ☑️ | E2E |
| `seismic.filter` → new SEG-Y with copied headers and processing history | ✅ | round trip tested |
| Horizon picking on 2-D lines: peak/trough/zero-crossing events with sub-sample refinement; seeds, manual picks, range erase; best-first tracking by similarity (normalised cross-correlation) and amplitude ratio on band-passed traces; versioned horizons stored apart from the traces (`seismic_horizons`), in project files and duplicates; overlay in the section viewer; CSV and `seismic.horizon_export` (interpreted TWT points); demo (4 horizons) and tour step | ✅ | sample line against the true reflector times: R1/R3/R5 whole line from 2 seeds, RMS 0.8–1.0 ms, max 5.1 ms; R2 with 5 seeds; no cycle skip or fault crossing; weakest reflector stops; API, project file, E2E |
| Time–depth conversion (`seismic.time_to_depth`, `seismic.horizons_to_depth`): constant, linear v0 + k·z (closed form), checkshot table (piecewise, last-interval extrapolation with warning), least-squares linear fit to a checkshot, layer cake with interval velocities (crossings flagged); DEPTH_M, ELEV_M, VAVG_MS; model in metadata and history; synthetic checkshot sample, demo | ✅ | closed form = numerical integration (1e-12); 50 m table error < 0.11 m; fit v0 1800.0 / k 0.599 from 0.5 ms noisy checkshot; demo horizons ~1 m RMS to R3; layer cake exact; API |
| 3-D volumes, well ties (synthetic seismograms), horizon ties between intersecting lines, fault interpretation, velocity maps | ⬜ | |
| EM registration: FDEM channels (f, HCP/VCP, separation, I/Q, units, quadrature sign), TDEM gates (times, normalised units, loop, ramp), height, system-description JSON | ✅ | refusals tested |
| HCP half-space response: Key (2009) Hankel filter and W&H closed form (series at small γr) | ✅ | agree to 1e-8 |
| FDEM σa: exact half-space (rising branch, sensor height) and McNeill LIN with induction number | ✅ | synthetic σ recovered (median 1.000); LIN bias −(16/15)B verified |
| TDEM central-loop response (3·P(5/2, x²)); late-time and exact late-branch ρa | ✅ | matches SimPEG 1-D to 1e-4; exact recovery 1e-8 |
| EM profiles/soundings viewer, per-channel QC, log10 gridding, demo | ☑️ | E2E |
| Layered-earth FDEM kernel (HCP and VCP, any height, layer susceptibility) and VCP exact half-space σa | ✅ | kernel = SimPEG 1-D to 1e-6 (6 cases); VCP LIN limit; σa round trip 1e-8 |
| 1-D EM inversion per sounding (FDEM HCP/VCP with height and fixed susceptibility; TDEM central loop, step-off or ramp-off), section viewer, CSV, demo | ✅ | layered FDEM synthetic from the own kernel: conductive layer at 6.5 m (true 5–12), 110 vs 100 mS/m; sample TDEM: regolith ×1.03, bedrock ×0.94, interface ×1.22; sample FDEM ×1.03; E2E |
| TDEM system geometry and waveforms for the 1-D inversion: polygonal wire loop or vertical-dipole transmitter at a height (field or constant), receiver offset (constant or per sample), z or in-line x component, data sign, piecewise-linear waveform; registration form, system JSON, error floor in the panel, demo airborne line | ✅ | VMD closed form 1e-3 (incl. sign reversal); loop vs dipole, 72-gon vs circle; waveform vs independent quadrature 1e-3; sample airborne line: cover ×1.07, bedrock ×0.98, none χ² > 2; geometry ignored → cover ×15 wrong; E2E |
| Laterally constrained 1-D EM inversion (LCI) along lines: smooth layered models tied between neighbouring soundings, segments at gaps, lateral weight; panel option, demo LCI models and tour step | ✅ | Stacked-simulation Jvec vs finite differences 1e-6, adjoint 1e-10; synthetic line: ln σ error 0.46 vs 0.50, lateral roughness 0.07 vs 0.27 (independent); TDEM sample: 0.236 vs 0.253; E2E |
| FDEM magnetic susceptibility inverted with the conductivities (one uniform χ per sounding, bounded projected Gauss-Newton; independent and LCI), χ strip in the viewer, CSV/API; synthetic helicopter FDEM sample line with a susceptible segment, demo and tour step; airborne FDEM: half-space start and 100 m default depth; bounded retry after an unbounded failure | ✅ | Jvec vs finite differences 1e-5, adjoint 1e-8; uniform χ 0.02 recovered ±0.004; no χ → < 0.005; buried χ layer → apparent smaller value (documented); sample line: χ 0.031–0.035 in the segment (true 0.03), χ² 0.88; E2E |
| Spatially constrained inversion across lines, few-layer sharp-interface LCI, layered (depth-resolved) susceptibility, system low-pass filters, gate-window integration, waveform repetition, loop pitch/roll | ⬜ | |

## Phase 6 — 3-D geological modelling
| Feature | Status | Notes |
|---|---|---|
| Engine audit: GemPy 2026.0.3 / gempy_engine (EUPL-1.2, NumPy backend), LoopStructural (MIT) evaluated | ✅ | used as an unmodified library; EUPL notices kept |
| GemPy weight cache kept private: `<data dir>/cache/gempy` (0700) instead of the shared `<tmp>/gempy_cache`; in-memory cache mode pinned (pickles never read back) | ✅ | fixes the 3-D model failing for every user but the first on multi-user Linux/macOS (found by building the demo in the installed 0.42.0); test checks the folder, its mode and that nothing lands in the shared one |
| Adapter: series (erode/onlap/fault), basement, dense grid, topography (air), geological map, lithology ids | ✅ | analytic planes, fault and unconformity tests |
| Surface extraction (marching cubes per fault block, unit-contact filter) | ✅ | ≤ 0.05 m on planes; area within 1 % (no holes); no triangle across faults |
| Constraints: map-unit contacts, contact lines, points, orientations (true→grid), drillhole contacts, section interpretations, fault traces | ✅ | drillhole contact z exact; map agreement 97 % |
| Preview with refusals/warnings; job with provenance of every source | ✅ | |
| Outputs: model.npz, VTI, OBJ, inputs.json, modelled geological map layer | ✅ | |
| UI: builder, models panel, three.js viewer (topography, surfaces, slices, points, orientations, drillholes, V.E., PNG) | ☑️ | E2E (canvas rendering checked) |
| Monte Carlo uncertainty: σ per source class (points z/xy, orientations), recorded seed, P(unit) per cell, Shannon entropy, most probable unit, unit volume ranges, surface-entropy GeoTIFF, VTI; entropy/probability slices in the viewer | ✅ | P = Φ(Δz/σ) at a data column (120 realisations); zero-σ and seed determinism; perturbation statistics; API + E2E |
| Bayesian conditioning (geophysics), correlated errors, finite faults, intrusions, fault–fault relation editor | ⬜ | |

## Phase 7 — Point clouds and advanced processing
| Feature | Status | Notes |
|---|---|---|
| Engine audit: PDAL (native library unavailable) → laspy 2.7 (BSD-2) + lazrs 0.9 (MIT) | ✅ | licence report 0 to review |
| LAS/LAZ inspection and import: CRS rules, original preserved, streamed statistics, reproducible preview, footprint layer | ✅ | CRS refusals tested |
| Low-noise outliers (k-NN) and PMF ground filter (Zhang 2003) → new LAZ | ✅ | 60/60 outliers, 0 false positives; 99.998 % ground, 0 % commission |
| DTM (TIN/IDW), DSM, height above ground, density, intensity rasters | ✅ | DTM RMSE 2.2 cm vs true bare earth |
| Point-cloud panel and three.js viewer (colour by elevation/class/intensity/return, class filter, V.E., PNG) | ☑️ | E2E (rendering checked) |
| Vegetation/building classification, high noise, tiling of very large clouds, PDAL pipelines | ⬜ | |
| Raster calculator (whitelisted expression engine, A–F, alignment by warping with warning) | ✅ | injection attempts rejected; plane tests |
| Clip by polygons, resample (kernels and aggregations), contours (marching squares), zonal statistics | ✅ | analytic tests (exact cells, plane, cone) |
| Processing menu entries, optional inputs in the generic form; boolean categories in vector styles fixed | ☑️ | E2E raster tools |
| Focal statistics (mean, median, min, max, range, std, sum, count, majority; square/circle; NoData-aware; row blocks with halo), polygonise (4/8-connectivity, classes only), mosaic (A's grid, union extent, first/last/min/max/mean, other grids/CRS warped with warning) | ✅ | focal vs direct computation (1e-10) on random raster with NoData; plane analytic; blocks seamless; every valid cell in one polygon; mosaic cell by cell; E2E |
| Histogram matching (empirical CDF, NoData ignored) and viewshed (R3 line of sight, several observers counted, curvature and refraction, target height) | ✅ | matching = scikit-image (1e-12); viewshed: analytic wall shadow and curvature horizon, ≥ 97 % agreement with 20×-dense line of sight; E2E |

## Phase 8 — Production readiness
| Feature | Status | Notes |
|---|---|---|
| Auth modes `none` (single-user workstation) / `local` (accounts); compose defaults to `local` | ✅ | invalid modes rejected at start-up |
| Accounts: scrypt passwords, length policy, admin bootstrap from env, CLI (create/reset/activate/deactivate/list) | ✅ | CLI exercised in the container |
| Sessions: random token (SHA-256 stored), HttpOnly SameSite=Strict cookie, Bearer for scripts, absolute expiry, revocation on logout/password change/reset/deactivation | ✅ | expiry and revocation tested |
| Login throttling per address and per account (429 + Retry-After); identical answers for unknown accounts | ✅ | |
| Origin check on state-changing cookie requests | ✅ | |
| Project roles viewer/editor/owner; admins reach all; 404 for inaccessible objects; last owner/admin protected | ✅ | |
| Whole-API authorisation sweep (every OpenAPI route with a non-member) | ✅ | ≥ 60 route/method pairs |
| Private uploads; project-file import cannot overwrite foreign projects; lineage hides foreign projects | ✅ | the import overwrite was a real hole found in review |
| Audit log (all state-changing requests + auth/account events), admin viewer with filters; `submitted_by` in provenance | ✅ | no secrets recorded (tested) |
| Web UI: sign-in screen, session-expiry handling, user menu, password change, sharing & members, administration (accounts, audit) | ☑️ | E2E multi-user workflow |
| Security headers + strict CSP (`script-src 'self'`); unknown `/api` paths 404 instead of the SPA | ✅ | E2E fails on any CSP violation |
| Docker image + Compose actually run: build (incl. behind TLS-intercepting proxy), migrations, health check, persistence, demo seed, auth, upgrade of an existing DB | ✅ | found and fixed: missing `libexpat1`, seeder needing `httpx`, SPA swallowing API 404s |
| Backup/verify/restore (`scripts/backup.py`, compose and bare modes, SHA-256 manifest, schema-version guard, files-then-DB restore) | ☑️ | backup → delete → restore of the demo verified in compose; bare round trip and tamper detection verified |
| Dependency vulnerability audit (npm audit, pip-audit of the image) | ☑️ | 0 known vulnerabilities on 2026-11-25 |
| Fixed: multi-file source checksums (drillhole tables, shapefile parts) falsely reported as mismatches | ✅ | regression tests incl. tamper detection |
| Operations guide, security policy, configuration reference | ☑️ | docs/operations.md, SECURITY.md |
| Documentation set: documentation home and index, getting-started tutorial, features page, scientific reference index with validation summary, glossary, generated processing-operations reference (every parameter described, kept current by a test), changelog, contributing guide, code of conduct, support page, issue and pull-request templates; uniform page standard (breadcrumb, summary, table of contents) | ✅ | `scripts/docs.py check` in CI: links, anchors, page headers, tables of contents, index |
| Private vulnerability reporting enabled on GitHub (SECURITY.md points to it) | ⬜ | needs the repository owner (Settings ▸ Code security) |
| SSO (OIDC/LDAP), MFA, shared rate limiting across processes, audit retention tooling | ⬜ | documented limitations |
| Desktop application (Tauri): bundled conda-forge runtime (Windows: EDB PostgreSQL + OSGeo PostGIS) with a private PostgreSQL/PostGIS cluster, launcher (initdb, SCRAM, 127.0.0.1, migrations, clean shutdown on stdin close), per-session access token, navigation and download handling, licence manifest with copyleft source URLs/checksums; installers for Linux (.deb/AppImage), Windows (NSIS), macOS arm64/x64 (.dmg) | ✅ | Desktop CI on all 4 platforms: runtime build, launcher smoke test twice as an ordinary user (cluster, migrations, server, token guard, API), Rust tests, installer. Linux also installs the .deb and starts the app under Xvfb (screenshot, clean PostgreSQL shutdown). Full backend suite passes with the bundled Python (Linux). GUI start on Windows/macOS is not automated yet |
| Windows PostgreSQL composition: only the postgis extension and its PE-import DLL closure taken from the OSGeo bundle; EnterpriseDB DLLs win name clashes (newer OpenSSL); every bundle DLL reviewed in a component table with version check; smoke test runs `postgis_full_version()` and a reprojection checked against PROJ to 1 cm | ✅ | unit tests on synthetic PE images; real archives checked locally (16 DLLs, 5 components with source obligations) |
| Release workflow: tag → version consistency check; build jobs upload package manifests; release job fetches every copyleft source once (recipe checksums, recipe/GNU/Savannah mirrors, PyPI sdists or upstream tags for wheel-only packages), merges and deduplicates them, refuses to publish if any is missing, writes SHA256SUMS and creates the GitHub release; manual dry run | ✅ | **v0.22.0 published** 2026-12-01 (run 46567208406): 7 assets; downloaded copies match SHA256SUMS; sources archive holds 34 copyleft components, 0 missing. Empty-response retry added after git.kernel.org served an empty snapshot once |
| macOS ad-hoc code signature (allows "Open Anyway" in Gatekeeper) | ✅ | `codesign --verify --deep --strict` in CI |
| Installer signing (Windows certificate, Apple notarization), automatic updates | ⬜ | |

## Deployment
| Item | Status | Notes |
|---|---|---|
| Native install (PostgreSQL/PostGIS + uvicorn) | ✅ | tested |
| Dockerfile + docker-compose.yml | ✅ | executed end to end (Docker 29 / Compose 2), see Phase 8 |
| Backups and restore | ☑️ | `scripts/backup.py`, docs/operations.md |
| Synthetic sample data + demo project seeder | ✅ | |
| In-app demo project: start screen ▸ Build/Open demo project, progress per stage; built by the server through its own API in-process with the caller's session (same validation, audit and provenance as a user); 19 stages including kriging with standard deviation, diurnal + tie-line levelling, a labelled section interpretation (fault and contact with their basis), a fitted drillhole variogram and an A3 layout; sample data shipped in the desktop runtime and the Docker image | ✅ | API test builds the whole demo (every dataset named synthetic, levelling and kriging results checked, rebuild replaces); `scripts/seed_demo.py` uses the same builder |
| Guided demo tour (17 steps, Show me: layers, zoom, panel or viewer; unavailable steps flagged) | ✅ | unit tests; E2E builds the demo from the start screen and walks every step |

## Known limitations (current)
- Map display uses Web Mercator (EPSG:3857). Data storage, editing and processing use native CRSs. Polar areas above ~85° cannot be displayed.
- Vector tiles are regenerated on every request (no tile cache yet).
- Attribute labels use the fonts installed on the computer (first of Inter, Segoe UI, Helvetica Neue, Arial, DejaVu Sans), so their typeface can differ between machines. A polygon gets one label per map tile it crosses.
- Fixed in session 4: `features.geom_native` was created 2D-only, so 3D sources failed to import (migration 0004; regression test added).
- Cross-sections: data are projected orthogonally to the nearest segment; at sharp bends of a polyline section a point may project onto either segment (the nearest is used). Vertical datums of DEM and collars are assumed identical (a misfit warning is raised above 5 m).
- Undo history is lost on page reload. The audit log on the server is permanent.
