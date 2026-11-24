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
  kind: 'vector' | 'raster';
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
}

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
  inputs: { name: string; kind: 'raster' | 'vector'; description: string }[];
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
  kind: 'vector' | 'raster' | 'table';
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

/* ---------- project state (persisted) ---------- */

export type VectorStyleMode = 'single' | 'categorized' | 'graduated';

export interface VectorStyle {
  mode: VectorStyleMode;
  fill: string;
  fillOpacity: number;
  stroke: string;
  strokeWidth: number;
  pointRadius: number;
  field?: string;
  categories?: { value: string | number | boolean | null; color: string; label?: string }[];
  classes?: { min: number; max: number; color: string }[];
  ramp?: string;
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
  kind: 'vector' | 'raster' | 'xyz' | 'wms';
  datasetId?: string;
  name: string;
  visible: boolean;
  opacity: number;
  vectorStyle?: VectorStyle;
  rasterStyle?: RasterStyle;
  filter?: AttrFilter | null;
  service?: { url: string; layers?: string; format?: string; attribution?: string; version?: string };
}

export interface GroupNode { id: string; type: 'group'; name: string; visible: boolean; expanded: boolean; children: LayerItem[] }

export type LayerNode = LayerItem | GroupNode;

export interface ViewState { center: [number, number]; zoom: number; bearing: number; pitch: number }

export interface Bookmark { id: string; name: string; view: ViewState }

export interface ProjectStateDoc {
  layers?: LayerNode[];
  view?: ViewState;
  bookmarks?: Bookmark[];
  displayCrs?: string;
  coordFormat?: 'dd' | 'dms' | 'crs';
}
