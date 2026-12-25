export interface CRSRef {
  wkt: string | null;
  epsg: number | null;
  name: string | null;
  origin: string | null;
  code: string | null;
}

export interface FieldDef { name: string; type: string; source_dtype?: string; added_by_user?: boolean }

export interface BandStats {
  band: number; min?: number; max?: number; mean?: number; std?: number; p2?: number; p98?: number;
  valid_count: number; nodata_count?: number; approximate: boolean;
}

export interface Dataset {
  id: string;
  project_id: string;
  name: string;
  kind: 'vector' | 'raster' | 'boreholes' | 'ert' | 'ert_model' | 'ert_model3d' | 'em_model' | 'seismic' | 'geomodel' | 'geomodel_uncertainty' | 'pointcloud' | 'block_model';
  data_status: 'raw' | 'corrected' | 'processed' | 'interpreted';
  source_filename: string | null;
  source_format: string | null;
  source_layer: string | null;
  source_sha256: string | null;
  crs: CRSRef;
  geometry_type: string | null;
  feature_count: number | null;
  bounds_native: number[] | null;
  bounds_wgs84: [number, number, number, number] | null;
  metadata: {
    fields?: FieldDef[];
    validation?: { invalid_count: number; invalid: { row: number; reason: string }[] };
    count?: number;
    dtypes?: string[];
    nodata?: (number | null)[];
    descriptions?: (string | null)[];
    stats?: BandStats[];
    resolution?: number[];
    width?: number;
    height?: number;
    crs_units?: string;
    [k: string]: unknown;
  };
  produced_by_run_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectSummary {
  id: string;
  name: string;
  description: string;
  crs: string;
  created_at: string;
  updated_at: string;
  autosave_at: string | null;
  dataset_count?: number;
  your_role?: ProjectRole | null;
}

export type ProjectRole = 'viewer' | 'editor' | 'owner';

export interface AuthUser { id: string | null; email: string; display_name: string; is_admin: boolean; is_active?: boolean; created_at?: string | null; last_login_at?: string | null }
export interface AuthStatus { mode: 'none' | 'local'; authenticated: boolean; setup_required?: boolean; user?: AuthUser }
export interface ProjectMemberRow { user_id: string; email: string; display_name: string; role: ProjectRole; is_active: boolean }
export interface MembersDoc { mode: 'none' | 'local'; your_role: ProjectRole | null; members: ProjectMemberRow[] }
export interface AuditRow { id: number; at: string; user_email: string | null; action: string; method: string | null; path: string | null; status: number | null; project_id: string | null; ip: string | null; details: Record<string, unknown> }

export interface ProjectFull extends ProjectSummary {
  state: ProjectStateDoc;
  has_recovery: boolean;
  datasets: Dataset[];
  metadata: Record<string, unknown>;
}

export interface Run {
  id: string;
  operation: string;
  operation_version: string;
  software_version: string;
  library_versions: Record<string, string>;
  parameters: Record<string, unknown>;
  input_dataset_ids: string[];
  output_dataset_ids: string[];
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'interrupted';
  progress: number;
  message: string;
  warnings: string[];
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface OperationDef {
  id: string;
  title: string;
  category: string;
  description: string;
  version: string;
  inputs: { name: string; kind: 'raster' | 'vector' | 'pointcloud'; description: string; optional?: boolean; geometry_types?: string[] | null }[];
  parameters_schema: { properties: Record<string, JsonSchemaProp>; required?: string[] };
  output_kind: string;
  references: string[];
  limitations: string[];
}

export interface JsonSchemaProp {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: string[];
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  anyOf?: JsonSchemaProp[];
}

export interface InspectItem {
  kind: 'vector' | 'raster' | 'table' | 'ert' | 'seismic' | 'pointcloud' | 'welllog';
  well?: string; curves?: string[];
  point_count?: number; version?: string; point_format?: number; mins?: number[]; maxs?: number[]; system_identifier?: string;
  n_traces?: number; n_samples?: number; dt_ms?: number; has_cdp_xy?: boolean; has_source_xy?: boolean; textual_header?: string;
  n_electrodes?: number; n_data?: number; x_range?: [number, number]; has_topography?: boolean;
  file: string;
  path: string;
  driver?: string;
  layers?: string[];
  layer?: string;
  geometry_type?: string;
  feature_count?: number;
  fields?: FieldDef[];
  columns?: string[];
  numeric_columns?: string[];
  guess_x?: string | null;
  guess_y?: string | null;
  guess_z?: string | null;
  crs: { name: string; epsg: number | null; auth: string | null } | null;
  crs_missing: boolean;
  preview?: Record<string, unknown>[];
  bands?: { index: number; dtype: string; nodata: number | null; description: string | null }[];
  width?: number;
  height?: number;
  count?: number;
  note?: string;
}

export interface UploadResult { upload_id: string; items: InspectItem[]; errors: { file: string; error: string }[] }

export interface FeatureRow { id: number; properties: Record<string, unknown>; geometry_type: string | null; valid: boolean | null; geometry: GeoJSON.Geometry | null }

export interface FeaturePage { total: number; offset: number; limit: number; fields: FieldDef[]; features: FeatureRow[] }

export interface CrsSearchItem { code: string; name: string; type: string; area: string | null }

export interface IdentifyResult {
  dataset_id: string;
  dataset_name: string;
  kind: 'vector' | 'raster';
  feature_id?: number;
  properties?: Record<string, unknown>;
  geometry_type?: string;
  distance_m?: number;
  bands?: { band: number; value: number | null; nodata: boolean; description: string | null }[];
  x?: number; y?: number; row?: number; col?: number;
}

/** Answer of a WMS layer to a GetFeatureInfo query at the identify point. */
export interface WmsInfoResult {
  layer_id: string;
  layer_name: string;
  service: string;
  /** WMS or WMTS */
  protocol?: string;
  format?: string;
  features: { layer: string | null; type: string | null; id?: string | number | null; properties: Record<string, unknown> }[];
  text?: string | null;
  error?: string;
}

/* ---------- project state (persisted) ---------- */

export type VectorStyleMode = 'single' | 'categorized' | 'graduated' | 'structural' | 'fault';

export interface VectorStyle {
  mode: VectorStyleMode;
  fill: string;
  fillOpacity: number;
  stroke: string;
  strokeWidth: number;
  pointRadius: number;
  field?: string;
  categories?: { value: string | number | boolean | null; color: string; label?: string; pattern?: string }[];
  /** Where category colours came from when applied from a standard table (e.g. the ICS chart), for the legend. */
  colorSource?: string;
  classes?: { min: number; max: number; color: string }[];
  ramp?: string;
  /** Lithological pattern taken from an attribute holding pattern names (overrides category patterns). */
  patternField?: string;
  patternColor?: string;
  structural?: StructuralSymbology;
  fault?: FaultSymbology;
  /** Attribute labels (absent or field '' = no labels). */
  label?: LabelStyle;
}

export interface LabelStyle {
  field: string;
  /** Text size in CSS pixels. */
  size: number;
  color: string;
  /** White halo around the text. */
  halo: boolean;
  /** Fixed number of decimals for numeric values; null = as stored. */
  decimals: number | null;
  /** Draw every label even where labels collide (otherwise overlapping labels are dropped). */
  allowOverlap: boolean;
  /** Labels only at scales larger than 1:maxScale; null = at every scale. */
  maxScale: number | null;
}

export interface StructuralSymbology {
  convention: 'dip_direction/dip' | 'strike_rhr/dip' | 'trend/plunge';
  azimuthField: string;
  inclinationField: string;
  typeField?: string;
  /** Facing (younging) attribute; value "overturned" on a bedding record selects the overturned-bedding symbol. */
  facingField?: string;
  color: string;
  size: number;
  labels: boolean;
}

export interface FaultSymbology {
  typeField?: string;
  certaintyField?: string;
  sideField?: string;
  color: string;
  width: number;
}

export interface RasterStyle {
  mode: 'pseudocolor' | 'rgb';
  bands: number[];
  cmap: string;
  vmin: number[];
  vmax: number[];
  resampling: 'nearest' | 'bilinear';
}

export interface AttrFilter { field: string; op: 'eq' | 'ne' | 'lt' | 'le' | 'gt' | 'ge' | 'contains' | 'is_null' | 'not_null'; value?: string }

export interface LayerItem {
  id: string;
  type: 'layer';
  kind: 'vector' | 'raster' | 'xyz' | 'wms' | 'mvt';
  datasetId?: string;
  name: string;
  visible: boolean;
  opacity: number;
  vectorStyle?: VectorStyle;
  rasterStyle?: RasterStyle;
  filter?: AttrFilter | null;
  /** Visibility range as scale denominators: hidden when zoomed out beyond minScale or in beyond maxScale. */
  minScale?: number | null;
  maxScale?: number | null;
  service?: {
    url: string; layers?: string; styles?: string; format?: string; attribution?: string; version?: string;
    minzoom?: number; maxzoom?: number; tileSize?: number; bounds?: number[] | null;
    /** Feature-info request from the capabilities: WMS GetFeatureInfo endpoint and formats, or WMTS GetFeatureInfo
     *  URL templates per format ({z} {x} {y} tile, {i} {j} pixel); null when the layer is not queryable (absent for
     *  WMS layers added before 0.32: then the GetMap URL is tried). */
    info?: { url: string; formats: string[] } | { kind: 'wmts'; templates: Record<string, string> } | null;
    /** Saved credential of an authenticated service: tiles and feature info then go through the server, which adds
     *  it (the secret never reaches the browser). */
    credential_id?: string | null;
    /** Vector tiles (kind 'mvt'): the source layers, each drawn in its colour unless hidden. */
    vector_layers?: VectorTileLayer[];
    /** Where the layer came from, when added from a service's capabilities. */
    origin?: { kind: string; capabilities: string; layer: string; title?: string | null; api?: string };
  };
}

/** A source layer of a vector-tile service: name, geometry kinds present, attribute keys, and how it is drawn. */
export interface VectorTileLayer { id: string; title?: string | null; geometry: string[]; fields: string[]; color?: string; visible?: boolean }

export interface GroupNode { id: string; type: 'group'; name: string; visible: boolean; expanded: boolean; children: LayerItem[] }

export type LayerNode = LayerItem | GroupNode;

export interface ViewState { center: [number, number]; zoom: number; bearing: number; pitch: number }

export interface Bookmark { id: string; name: string; view: ViewState }

/** A saved web-service connection (kept in the project file). `credential_id` names a credential stored encrypted on
 *  the server; the secret itself is never in the project. */
export interface ServiceConnection { id: string; name: string; url: string; kind: OgcKind; credential_id?: string | null }

/** A saved service credential as the API lists it: never the secret. */
export interface OgcCredential {
  id: string; label: string; origin: string; auth_type: 'basic' | 'bearer' | 'header' | 'query';
  username: string | null; name: string | null; created_by: string | null; created_at: string; last_used_at: string | null;
}

export type OgcKind = 'auto' | 'wms' | 'wmts' | 'wfs' | 'ogcapi' | 'stac';

export interface OgcLayer {
  id: string; title: string; abstract: string | null; bbox_wgs84: number[] | null; crs: string[]; formats: string[];
  styles: { name: string | null; title: string | null; default?: boolean }[]; keywords: string[];
  add: (Record<string, unknown> & { kind: 'wms' | 'xyz' | 'mvt'; url: string }) | null;
  imports: { kind: 'wfs' | 'ogcapi-features' | 'stac-search'; type_name?: string; crs?: string | null; format?: string | null; items_url?: string; paging?: boolean; page_size?: number | null }[];
  unsupported: string | null; extra: Record<string, unknown>;
}

export interface OgcService {
  kind: 'wms' | 'wmts' | 'wfs' | 'ogcapi' | 'stac'; url: string; version: string | null; title: string | null;
  abstract: string | null; provider: string | null; access_constraints: string | null; fees: string | null;
  layers: OgcLayer[]; warnings: string[]; extra: Record<string, unknown>;
}

export interface StacAsset { key: string; href: string; type: string | null; title: string | null; roles: string[]; size: number | null; importable: 'raster' | 'vector' | null; cloud_optimized: boolean }
export interface StacItem { id: string; collection: string | null; bbox: number[] | null; datetime: string | null; properties: Record<string, unknown>; self: string; assets: StacAsset[] }
export interface StacSearchResult { items: StacItem[]; matched: number | null; more: boolean; request: Record<string, unknown> }

export interface LayoutDoc {
  id: string;
  name: string;
  page: { size: 'A4' | 'A3' | 'A2' | 'A1' | 'Letter'; orientation: 'landscape' | 'portrait' };
  center: [number, number];
  scale: number;
  title: string;
  subtitle: string;
  author: string;
  organization: string;
  date: string;
  notes: string;
  sources: string;
  grid: { show: boolean; crs: string; interval: number | null };
  show: { legend: boolean; northArrow: boolean; scaleBar: boolean; crsInfo: boolean; inset?: boolean };
  /** Location (inset) map: the same layers at a smaller scale, with the main frame's extent outlined. null = automatic. */
  inset?: { scale: number | null; /** Project layer ids drawn in the location map; absent/null = the layers visible in the map frame. */ layerIds?: string[] | null };
  exportDpi: number;
  /** Positions chosen by the user (mm from the page's top-left); absent elements use the template's arrangement. */
  items?: Partial<Record<'frame' | 'title' | 'legend' | 'info' | 'northArrow' | 'scaleBar' | 'inset', { x: number; y: number; w: number; h: number }>>;
  annotations?: LayoutAnnotation[];
  /** Atlas: one page per feature of a coverage layer. */
  atlas?: LayoutAtlas;
}

export interface LayoutAtlas {
  enabled: boolean;
  /** Project layer (vector) whose features define the pages. */
  layerId: string | null;
  /** Page order (empty = feature id). */
  sortField: string | null;
  /** fit: scale chosen so the feature fits with the margin; fixed: the layout's scale, centred on the feature. */
  scaleMode: 'fit' | 'fixed';
  /** Margin around the feature, % of its extent on each side (fit mode). */
  margin: number;
  /** Round the fitted scale up to 1, 1.25, 2, 2.5 or 5 × 10^n. */
  roundScale: boolean;
  /** Mark the page's feature: outline, outline and lighten the rest, or nothing (absent = outline). */
  highlight?: 'outline' | 'dim' | 'none';
}

export interface LayoutAnnotation { id: string; text: string; x: number; y: number; size: number; bold: boolean; color: string; rotate: number }

/** Additional map view shown beside the main map, with its own visible layers. */
export interface MapPane {
  id: string;
  name: string;
  /** Ids of the project layers drawn in this view (draw order and styles follow the main layer tree). */
  layerIds: string[];
  /** linked: same centre, zoom and rotation as the main map; center: same centre, own zoom; independent: own view. */
  sync: 'linked' | 'center' | 'independent';
  view?: ViewState;
}

export interface ProjectStateDoc {
  layouts?: LayoutDoc[];
  /** Additional map views (0–3). */
  mapViews?: MapPane[];
  layers?: LayerNode[];
  view?: ViewState;
  bookmarks?: Bookmark[];
  /** Saved OGC / STAC service connections. */
  connections?: ServiceConnection[];
  displayCrs?: string;
  coordFormat?: 'dd' | 'dms' | 'crs';
}

/* ---------- geology ---------- */

export interface GeoFieldDef { name: string; type: string; label?: string | null; description?: string | null; required?: boolean; unit?: string | null; min?: number | null; max?: number | null; domain?: string[] | null; role?: string | null }

export interface GeoSchema {
  id: string; name: string; object_type: string; version: number; geometry: 'Point' | 'LineString' | 'Polygon';
  description: string; fields: GeoFieldDef[]; rules: { field: string; in: string[]; require: string[]; message?: string }[];
  custom: boolean;
}

export interface StereoItem { id: number; trend: number; plunge: number; dip_direction?: number; dip?: number; strike_rhr?: number; type?: string | null; xy: [number, number]; great_circle?: [number, number][] }

export interface StereoDensity {
  method: 'kamb' | 'exponential_kamb'; units: 'sigma' | 'mud'; sigma: number; n: number; expected_uniform: number;
  counting_angle_deg: number | null; counting_area_percent: number | null; max: number; max_trend: number; max_plunge: number;
  levels: number[]; contours: { level: number; paths: [number, number][][] }[];
  grid: { min: number; max: number; size: number; values: number[][] }; note: string;
}

export interface StereonetResult {
  n_records: number; n_plotted: number; kind: 'poles_to_planes' | 'lines'; projection: 'equal_area' | 'equal_angle'; convention: string;
  skipped: { id: number; reason: string }[]; warnings: string[];
  items: StereoItem[];
  stats: null | {
    fisher: { n: number; mean_trend: number; mean_plunge: number; resultant_length: number; mean_resultant_length: number; kappa: number | null; alpha95: number | null; xy: [number, number]; cone?: [number, number][]; mean_plane?: { dip_direction: number; dip: number } };
    eigen?: { eigenvalues: number[]; eigenvectors: [number, number][]; K: number | null; C: number | null; xy: [number, number][]; pi_axis?: { trend: number; plunge: number }; girdle?: { dip_direction: number; dip: number; xy: [number, number][] } };
    density?: StereoDensity;
    bingham?: { n: number; eigenvalues: number[]; axes: [number, number][]; k: number[]; confidence: number; xy: [number, number][];
      ellipses: { axis: string; toward: string[]; semi_angles_deg: [number, number] | null; segments?: [number, number][][] }[] };
  };
  rose: null | { edges: number[]; counts: number[]; bin_size: number; quantity: string; n: number };
  rose_dip_direction?: { edges: number[]; counts: number[]; bin_size: number; n: number };
}

export interface QcReport {
  dataset_id: string; schema_id: string; schema_name: string; feature_count: number; features_with_issues: number;
  issue_counts: Record<string, number>; issues: { feature_id: number; rule: string; field: string | null; message: string }[]; truncated: boolean; unmapped_fields: string[];
}

/* ---------- boreholes ---------- */

export interface BhIssue { level: 'error' | 'warning' | 'info'; rule: string; table?: string; hole_id?: string; row?: number; from?: number; to?: number; message: string }

export interface BhHoleSummary { hole_id: string; x: number; y: number; z: number; total_depth: number; lon: number | null; lat: number | null; desurveyed: boolean; issues: { error: number; warning: number; info: number } }

export interface BhHoleDetail {
  hole_id: string;
  collar: { x: number; y: number; z: number; total_depth: number; azimuth: number | null; dip: number | null; properties: Record<string, unknown> };
  surveys: { depth: number; azimuth: number; dip: number }[];
  trace: { md: number[]; xyz: [number, number, number][]; warnings: string[]; dogleg_severity: number[] } | null;
  method: string | null;
  intervals: Record<string, { from: number; to: number; properties: Record<string, unknown> }[]>;
  tables: Record<string, { fields: { name: string; type: string; unit?: string | null }[]; full_coverage: boolean; source_file: string }>;
  issues: BhIssue[];
  conventions: Record<string, string> | null;
  logs?: { log_set: string; mnemonic: string; unit: string; description: string }[];
  revision?: number;
}

export interface BhEditResult { hole_id: string; action: string; revision: number; run_id: string; issues: BhIssue[]; updated_layers: string[]; data_status: string }
export interface BhHistoryEntry { id: number; hole_id: string; action: 'create' | 'update' | 'delete'; revision: number; reason: string; user: string; at: string; run_id: string | null; before: Record<string, unknown> | null; after: Record<string, unknown> | null }

export interface LasCurveInfo { mnemonic: string; unit: string; description: string; api_code: string; n_valid: number; min: number | null; max: number | null }
export interface LasInspectFile {
  /** path#data_set for LAS 3.0 data sections and DLIS frames */
  key: string; data_set: string | null; data_set_label: string; format: 'LAS' | 'LAS3' | 'DLIS'; importable: boolean; refused: string | null;
  path: string; file: string; version: string; wrapped: boolean; well: Record<string, string>;
  index: { mnemonic: string; unit: string }; depth_unit: string | null; /** metres per file depth unit */ depth_factor?: number | null; start: number | null; stop: number | null; step: number | null;
  null: number | null; samples: number; curves: LasCurveInfo[]; params: Record<string, { value: string; unit: string; descr: string }>;
  depth_reference_hint: { reference: string | null; datum_minus_ground_m?: number };
  suggested_hole: string | null; match: string; hole_total_depth: number | null; other: string; warnings: string[];
}
export interface LasImportResult {
  log_set: string; run_id: string;
  files: { file: string; data_set?: string | null; sha256: string; hole_id: string; depth_unit_source: string; depth_offset_m: number; samples: number; md_range_m: [number, number]; curves: string[]; warnings: string[] }[];
}
export interface BhCurve {
  id: number; log_set: string; mnemonic: string; unit: string; description: string; source_file: string; depth_offset_m: number | null;
  resampled_step_m: number | null; md: number[]; value: (number | null)[]; min: number | null; max: number | null;
}

/* ---------- cross-sections ---------- */

export interface SectionSettings {
  dem_id: string | null; layer_ids: string[]; borehole_dataset_ids: string[];
  interval_table: string | null; interval_field: string | null; profile_step: number | null;
  azimuth_reference_default: 'true_north' | 'grid_north' | 'magnetic_north'; use_declination_field: boolean;
  profile_raster_ids?: string[];
  log_curve?: string | null; log_set?: string | null;
}

export interface SectionDisplay { ve: number; z_min: number | null; z_max: number | null; [k: string]: unknown }

export type InterpRole = 'contact' | 'fault' | 'unit' | 'horizon' | 'other';

export interface InterpFeature {
  id: string; kind: 'line' | 'polygon'; role: InterpRole; coords: [number, number][];
  properties: { label?: string; unit_code?: string; color?: string; certainty?: string; notes?: string; [k: string]: unknown };
}

export interface SectionDoc {
  id: string; project_id: string; name: string; crs: string | null; crs_name: string; line: [number, number][]; width: number;
  line_wgs84: [number, number][] | null; corridor_wgs84: [number, number][][] | null; settings: SectionSettings; display: SectionDisplay;
  interpretation: { features: InterpFeature[]; data_status?: string }; interpretation_version: number; length: number;
  created_at: string; updated_at: string;
}

interface SecItemBase { dataset_id: string; layer: string; feature_id: number; label: unknown; properties: Record<string, unknown> }

export interface SectionMistie { role: InterpRole; name: string; z_a: number[]; z_b: number[]; dz: number | null }
export interface SectionTie {
  a: string; b: string; a_name: string; b_name: string; d_a: number; d_b: number; x: number; y: number; crs: string;
  lon: number; lat: number; angle: number; misties: SectionMistie[];
}
export interface SectionTies { ties: SectionTie[]; overlaps: { a: string; b: string }[]; warnings: string[]; notes: string[] }

export interface SectionData {
  section: SectionDoc; length: number; crs_name: string; width: number;
  segments: { d0: number; d1: number; azimuth_grid: number }[];
  vertices: { d: number; x: number; y: number }[];
  topography: null | { dem_id: string; dem_name: string; step: number; method: string; d: number[]; z: (number | null)[]; decimation: number };
  surface_units: (SecItemBase & { d0: number; d1: number; unit: unknown; color: unknown; lithology: unknown })[];
  line_crossings: (SecItemBase & { d: number; z_surface: number | null; coincident: boolean; trace_section_angle: number | null; dip_direction?: number; dip?: number; apparent_dip?: number; azimuth_uncorrected?: boolean })[];
  structures: (SecItemBase & { d: number; offset: number; z: number | null; z_source: string | null; kind: 'planar' | 'linear';
    dip_direction?: number; dip?: number; apparent_dip?: number; strike_section_angle?: number;
    trend?: number; plunge?: number; apparent_plunge?: number; angle_to_section?: number; azimuth_reference: string; azimuth_uncorrected?: boolean })[];
  points: (SecItemBase & { d: number; offset: number; z: number | null; z_source: string | null })[];
  boreholes: {
    dataset_id: string; hole_id: string; total_depth: number;
    collar: { d: number; z: number; offset: number; dem_z?: number | null };
    trace: [number, number, number, boolean][]; md: number[];
    min_abs_offset: number; max_abs_offset: number; fraction_in_corridor: number;
    intervals: { from: number; to: number; value: unknown; path: [number, number][]; offset_mean: number; properties: Record<string, unknown> }[];
    /** downhole log, block-averaged: [d, z, value, md] */
    log?: { mnemonic: string; unit: string; log_set: string; step_m: number; points: [number, number, number, number][] };
  }[];
  profiles?: { dataset_id: string; name: string; quantity: string | null; units: string | null; data_status: string; d: number[]; v: (number | null)[] }[];
  auto_z: [number, number]; interval_tables: string[]; warnings: string[]; assumptions: string[];
  provenance: { software: string; computed_at: string; operation: string; operation_version: string; inputs: string[]; parameters: Record<string, unknown> };
}

/* ---------- geophysics ---------- */

export interface GravityInfo {
  survey_type?: 'ground' | 'marine' | 'airborne' | null; water_depth_field?: string | null; terrain_height_field?: string | null;
  elevation_field: string; height_type: 'ellipsoidal' | 'orthometric'; geoid_field: string | null; station_field: string | null;
  time_field: string | null; base_field: string | null; base_gravity_mgal: number | null; calibration_factor: number; datum: string | null;
}

export interface FdemChannel { label?: string | null; frequency_hz: number; coil: 'HCP' | 'VCP'; separation_m: number; inphase_field?: string | null; quadrature_field?: string | null; units: 'ppm' | 'ppt' | 'percent' | 'fraction'; sigma_field?: string }
export interface TdemGate { field: string; time_s: number; source_field?: string }
export interface EmInfo {
  system: 'fdem' | 'tdem'; fdem_channels: FdemChannel[]; quadrature_sign: 1 | -1; tdem_gates: TdemGate[];
  tdem_units: 'V/(A·m⁴)' | 'µV/(A·m⁴)' | 'nV/(A·m⁴)' | 'pV/(A·m⁴)' | null;
  configuration: 'central_loop' | 'coincident_loop' | 'offset_loop' | 'airborne' | 'other';
  tx_loop_side_m?: number | null; tx_loop_radius_m?: number | null; tx_loop_area_m2?: number | null; turn_off_ramp_s?: number | null;
  height_field?: string | null; height_m?: number | null; station_field?: string | null; instrument_notes?: string | null; derived_kind?: string;
  tdem_sign?: 1 | -1; tx_model?: 'loop' | 'dipole'; tx_loop_vertices_m?: [number, number][] | null; rx_offset_m?: [number, number, number] | null;
  rx_dx_field?: string | null; rx_dz_field?: string | null; rx_component?: 'z' | 'x'; waveform?: { time_s: number; current: number }[] | null;
}
export interface EmChannelData { field: string; component: 'inphase' | 'quadrature' | 'sigma_a' | 'dbdt' | 'rho_a'; units: string | null; frequency_hz?: number; coil?: string; separation_m?: number; label?: string | null; time_s?: number; gate?: number }
export interface EmProfile { line: string | null; system: 'fdem' | 'tdem'; channel_kind: string; ids: number[]; distance: number[]; station: (string | number)[] | null; channels: (EmChannelData & { values: (number | null)[] })[] }
export interface EmSounding { fid: number; x: number; y: number; system: 'fdem' | 'tdem'; channel_kind: string; station: string | number | null; line: string | null; channels: (EmChannelData & { value: number | null })[] }

export interface GeoSurveyMeta {
  method: 'magnetics' | 'gravity' | 'radiometrics' | 'electromagnetics'; channel: string;
  channel_kind: 'total_field' | 'anomaly' | 'observed_gravity' | 'relative_reading' | 'free_air_anomaly' | 'bouguer_anomaly' | 'concentration' | 'count_rate' | 'dose_rate'
    | 'em_response' | 'apparent_conductivity' | 'apparent_resistivity'; units: string;
  em?: EmInfo | null;
  derived?: Record<string, any> | null;
  gravity?: GravityInfo | null;
  radiometrics?: { k_field: string; u_field: string; th_field: string; tc_field: string | null; k_units: '%' | 'cps'; u_units: 'ppm' | 'cps'; th_units: 'ppm' | 'cps'; tc_units: string | null; corrections_applied: string | null } | null;
  qc_by_channel?: Record<string, { run_id: string; flagged_ids: number[]; counts: Record<string, number> }>; reduction?: Record<string, any> | null; quantity?: string;
  line_field: string | null; order_field: string | null; data_status: 'raw' | 'corrected' | 'processed';
  survey: { name?: string | null; platform: string; instrument?: string | null; acquisition_date?: string | null; sensor_height_m?: number | null;
    line_spacing_m?: number | null; line_direction_deg?: number | null; contractor?: string | null; processing_applied?: string | null; notes?: string | null };
  field: { inclination: number; declination: number; intensity_nt?: number | null; model?: string | null; epoch?: string | null; latitude?: number | null; longitude?: number | null; height_m?: number | null } | null;
  registered_at?: string;
  qc?: GeoQC;
}

export interface GeoQCLine {
  line: string; n: number; length_m: number; median_spacing_m: number | null; heading_deg: number | null;
  stats: { min: number | null; max: number | null; mean: number | null; std: number | null };
  spikes: number[]; gaps: { after: number; before: number; length_m: number }[]; noise_d4_mad: number | null; n_missing: number; n_out_of_range: number;
}

export interface DemoStatus {
  available: boolean; steps: string[];
  state: 'idle' | 'running' | 'succeeded' | 'failed';
  step?: number; total?: number; label?: string; project_id?: string; error?: string; started?: number; finished?: number;
}
export interface SurveyVariogramFit { type: 'spherical' | 'exponential' | 'gaussian'; nugget?: number; sill?: number; range?: number; weighted_mse?: number; warnings?: string[]; error?: string }
export interface SurveyVariogram {
  channel: string; transform: string; samples: number; block_means: number; excluded_flagged: number; notes: string[];
  experimental: { lag: number; h: number; pairs: number; gamma: number }[];
  curves: { type: string; h: number[]; gamma: number[] }[];
  lag: number; n_lags: number; data_variance: number; subset: { points: number; seed: number } | null;
  fits: SurveyVariogramFit[]; chosen: SurveyVariogramFit;
}

export interface GeoQC {
  run_id: string; at: string; parameters: Record<string, unknown>; n_records: number; n_lines: number;
  counts: { missing: number; out_of_range: number; spikes: number; bad_coordinates: number; repeated_positions: number; gaps: number; flagged: number };
  flagged_ids: number[]; lines: GeoQCLine[]; notes: string[];
}

export interface GeoProfile {
  line: string; channel: string; units: string | null; ids: number[]; distance: (number | null)[]; value: (number | null)[];
  fourth_difference: (number | null)[]; x: (number | null)[]; y: (number | null)[]; flagged: number[]; spikes: number[]; qc_run: string | null;
}

/* ---------- resistivity / IP ---------- */

export interface ErtPseudo {
  x: (number | null)[]; depth: (number | null)[]; rhoa: (number | null)[]; ip: (number | null)[]; r: (number | null)[];
  type: string[]; flags: string[]; reciprocal_error_pct: (number | null)[]; electrodes: { x: number[]; z: number[] }; has_ip: boolean;
}

export interface ErtModel {
  x_nodes: number[]; z_nodes: number[]; rho: (number | null)[][]; coverage: (number | null)[][]; eta: (number | null)[][] | null;
  electrodes: { x: number[]; z: number[] }; observed_rhoa: number[]; predicted_rhoa: number[]; pseudo_x: number[]; median_depth: number[];
  meta: { settings: Record<string, any>; chi2_history: number[]; ip: Record<string, any> | null; warnings: string[]; n_data_used: number; line: Record<string, any>; crs_name: string;
    timelapse?: { method: string; baseline_name: string; monitor_name: string; n_common: number; baseline_chi2: number; monitor_chi2: number; change_range: number[] | null; change_rel_error: number | null } | null;
    doi?: { factor: number; cutoff: number; reference_rho: number[]; chi2: number[]; depth_median: number | null; depth_range: number[] | null } | null };
  doi_index?: (number | null)[][] | null; doi_depth?: (number | null)[] | null;
  change?: (number | null)[][] | null; rho_baseline?: (number | null)[][] | null;
}

export interface GmSeries { name: string; kind: 'stratigraphic' | 'fault'; relation: 'erode' | 'onlap'; units: string[] }
export type GmSource =
  | { type: 'map_units'; dataset_id: string; unit_field: string; spacing_m: number }
  | { type: 'contact_lines'; dataset_id: string; unit_field?: string | null; unit?: string | null; spacing_m: number }
  | { type: 'points'; dataset_id: string; unit_field?: string | null; unit?: string | null; z_field?: string | null }
  | { type: 'orientations'; dataset_id: string; unit: string; convention: 'dip_direction' | 'strike_rhr'; azimuth_field: string; dip_field: string;
      azimuth_reference: 'true_north' | 'grid_north'; filter_field?: string | null; filter_values: string[] }
  | { type: 'drillholes'; dataset_id: string; table: string; field: string; mapping: Record<string, string> }
  | { type: 'section'; section_id: string; unit_property: string; spacing_m: number }
  | { type: 'fault_traces'; dataset_id: string; fault: string; dip_direction?: number | null; dip?: number | null; azimuth_reference: 'true_north' | 'grid_north';
      filter_field?: string | null; filter_values: string[]; spacing_m: number };
export interface GmSpec { name: string; extent: number[]; resolution: number[]; series: GmSeries[]; basement: string; colors: Record<string, string>; sources: GmSource[] }
export interface GmPreview { ok: boolean; error: string | null; warnings: string[]; constraints: { points: Record<string, number>; orientations: Record<string, number>; by_source: Record<string, number> } | null;
  points?: { x: number; y: number; z: number; surface: string; source: string }[] }
export interface GmScene {
  name: string; extent: number[]; resolution: number[]; cell_size: number[]; units: Record<string, string>; colors: Record<string, string>; crs: string; crs_code?: string | null;
  axes: { x: number[]; y: number[]; z: number[] };
  surfaces: { name: string; series: string; kind: 'interface' | 'fault'; vertices: number[]; faces: number[] }[];
  points: { x: number; y: number; z: number; surface: string; source: string }[];
  orientations: { x: number; y: number; z: number; gx: number; gy: number; gz: number; surface: string; source: string }[];
  topography: { x: number[]; y: number[]; z: (number | null)[][] } | null;
  boreholes: { hole_id: string; trace: number[][]; intervals: { unit: string | null; value: unknown; from: number; to: number; xyz: number[][] }[] }[];
}

export interface GmUncertaintyMeta {
  model_id: string; unit_ids: Record<string, string>; colors: Record<string, string>; resolution: number[]; extent: number[]; seed: number;
  stats: {
    realizations: number; failed: number; units: number; max_entropy_bits: number; mean_entropy_bits: number; fraction_uncertain: number;
    fraction_below_90pct: number; reference_agreement: number; reference_matches_stored_model: number | null; cell_volume_m3: number;
    probability_standard_error_max: number; volumes_m3: Record<string, { reference: number; mean: number; sd: number; p05: number; p95: number }>;
  };
  parameters: { n_realizations: number; points: { source: string; sigma_z: number; sigma_xy: number }[]; orientations: { source: string; sigma_deg: number }[] };
  surface_entropy_id?: string; warnings: string[];
}

export interface IgrfElements { x: number; y: number; z: number; f: number; h: number; d: number; i: number }
export interface IgrfPoint { model: string; date: number; definitive: boolean; warnings: string[]; field: IgrfElements; secular_variation: IgrfElements }
