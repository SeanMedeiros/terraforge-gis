import type { Fence } from '../utils/fence';
import type {
  DemoStatus,
  SurveyVariogram,
  BhHoleDetail, BhHoleSummary, BhIssue,
  GeoSchema, QcReport, StereonetResult,
  CrsSearchItem, Dataset, WmsInfoResult, FeaturePage, IdentifyResult, OperationDef, ProjectFull, ProjectStateDoc,
  ProjectSummary, Run, UploadResult, InspectItem, AuthStatus, AuthUser, MembersDoc, AuditRow, ProjectRole,
  LasInspectFile, LasImportResult, BhCurve, BhEditResult, BhHistoryEntry,
  EmProfile, EmSounding, GmPreview, GmScene, GmSpec, ErtModel, ErtPseudo, GeoProfile, GeoQC, GeoSurveyMeta, SectionData, SectionTies, SectionDoc, SectionDisplay, SectionSettings, InterpFeature,
  OgcCredential, OgcKind, VectorTileLayer, OgcService, StacSearchResult, IgrfPoint,
} from './types';

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function req<T>(method: string, url: string, body?: unknown, raw = false): Promise<T> {
  const init: RequestInit = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    (init.headers as Record<string, string>)['Content-Type'] = 'application/json';
  }
  const r = await fetch(url, init);
  if (r.status === 401 && !url.startsWith('/api/auth/')) {
    // Session expired or revoked: the auth gate shows the sign-in screen; the open project stays in memory.
    window.dispatchEvent(new Event('tf:unauthorized'));
  }
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const j = await r.json();
      msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* not json */ }
    throw new ApiError(r.status, msg);
  }
  if (raw) return r as unknown as T;
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

const q = (o: Record<string, string | number | boolean | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
};

export interface Horizon {
  id: string; dataset_id: string; name: string; colour: string; event: 'peak' | 'trough' | 'zero_pos' | 'zero_neg'; notes: string; version: number;
  picks: { trace: number[]; t_ms: number[]; kind: ('seed' | 'manual' | 'auto')[]; corr: (number | null)[] };
  settings: Record<string, unknown>; n_picks: number; n_seeds: number; n_manual: number;
}

export const api = {
  authStatus: () => req<AuthStatus>('GET', '/api/auth/status'),
  login: (email: string, password: string) => req<{ user: AuthUser }>('POST', '/api/auth/login', { email, password }),
  logout: () => req<void>('POST', '/api/auth/logout'),
  changePassword: (current_password: string, new_password: string) => req<void>('POST', '/api/auth/password', { current_password, new_password }),
  listUsers: () => req<AuthUser[]>('GET', '/api/admin/users'),
  createUser: (body: { email: string; display_name: string; password: string; is_admin: boolean }) => req<AuthUser>('POST', '/api/admin/users', body),
  patchUser: (id: string, body: { display_name?: string; is_admin?: boolean; is_active?: boolean; password?: string }) => req<AuthUser>('PATCH', `/api/admin/users/${id}`, body),
  auditLog: (params: { limit?: number; offset?: number; action?: string; user_email?: string; project_id?: string }) => req<AuditRow[]>('GET', `/api/admin/audit${q(params)}`),
  members: (pid: string) => req<MembersDoc>('GET', `/api/projects/${pid}/members`),
  putMember: (pid: string, email: string, role: ProjectRole) => req<{ members: MembersDoc['members'] }>('PUT', `/api/projects/${pid}/members`, { email, role }),
  removeMember: (pid: string, userId: string) => req<{ members: MembersDoc['members'] }>('DELETE', `/api/projects/${pid}/members/${userId}`),

  health: () => req<{ status: string; version: string; postgis: string; libraries: Record<string, string> }>('GET', '/api/system/health'),

  listProjects: () => req<ProjectSummary[]>('GET', '/api/projects'),
  createProject: (name: string, crs: string, description = '') => req<ProjectFull>('POST', '/api/projects', { name, crs, description }),
  getProject: (id: string) => req<ProjectFull>('GET', `/api/projects/${id}`),
  updateProject: (id: string, body: { name?: string; crs?: string; description?: string }) => req<ProjectFull>('PATCH', `/api/projects/${id}`, body),
  deleteProject: (id: string) => req<void>('DELETE', `/api/projects/${id}`),
  saveState: (id: string, state: ProjectStateDoc) => req<ProjectFull>('PUT', `/api/projects/${id}/state`, { state }),
  autosave: (id: string, state: ProjectStateDoc) => req<{ autosave_at: string }>('PUT', `/api/projects/${id}/autosave`, { state }),
  getRecovery: (id: string) => req<{ state: ProjectStateDoc; autosave_at: string }>('GET', `/api/projects/${id}/recovery`),
  discardRecovery: (id: string) => req<void>('DELETE', `/api/projects/${id}/recovery`),
  validateProject: (id: string) => req<{ valid: boolean; issues: { level: string; message: string }[] }>('GET', `/api/projects/${id}/validate?verify_checksums=true`),
  duplicateProject: (id: string) => req<ProjectFull>('POST', `/api/projects/${id}/duplicate`),
  importProjectFile: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return req<ProjectFull & { missing_datasets: unknown[] }>('POST', '/api/projects/import', fd);
  },
  projectExportUrl: (id: string) => `/api/projects/${id}/export`,

  upload: (files: File[]) => {
    const fd = new FormData();
    for (const f of files) fd.append('files', f, f.name);
    return req<UploadResult>('POST', '/api/uploads', fd);
  },
  inspect: (uploadId: string, path: string, layer?: string) => req<InspectItem>('GET', `/api/uploads/${uploadId}/inspect${q({ path, layer })}`),
  ogcInspect: (url: string, kind: OgcKind = 'auto', credentialId?: string | null) =>
    req<OgcService>('POST', '/api/ogc/inspect', { url, kind, credential_id: credentialId || null }),
  ogcCredentials: (projectId: string) => req<OgcCredential[]>('GET', `/api/projects/${projectId}/ogc/credentials`),
  ogcCreateCredential: (projectId: string, body: { label: string; url: string; auth_type: OgcCredential['auth_type']; username?: string | null; name?: string | null; secret: string }) =>
    req<OgcCredential>('POST', `/api/projects/${projectId}/ogc/credentials`, body),
  ogcDeleteCredential: (projectId: string, id: string) => req<void>('DELETE', `/api/projects/${projectId}/ogc/credentials/${id}`),
  ogcFeatureInfo: (body: Record<string, unknown>) =>
    req<{ format: string; url: string; features: WmsInfoResult['features']; text: string | null }>('POST', '/api/ogc/featureinfo', body),
  ogcWmtsFeatureInfo: (body: Record<string, unknown>) =>
    req<{ format: string; url: string; features: WmsInfoResult['features']; text: string | null }>('POST', '/api/ogc/wmts-featureinfo', body),
  ogcTiles: (tilesetsUrl: string, credentialId?: string | null, dataType: 'map' | 'vector' = 'map', center?: number[] | null) =>
    req<Record<string, unknown> & { kind: 'xyz' | 'mvt'; url: string }>('POST', '/api/ogc/tiles', { tilesets_url: tilesetsUrl, credential_id: credentialId || null, data_type: dataType, center: center ?? null }),
  ogcVectorLayers: (body: { url: string; center?: number[] | null; minzoom?: number; maxzoom?: number; credential_id?: string | null }) =>
    req<{ vector_layers: VectorTileLayer[]; layers_from: string }>('POST', '/api/ogc/vector-layers', body),
  stacSearch: (body: Record<string, unknown>) => req<StacSearchResult>('POST', '/api/ogc/stac/search', body),
  ogcImport: (projectId: string, body: Record<string, unknown>) =>
    req<Dataset & { import_warnings: string[] }>('POST', `/api/projects/${projectId}/ogc/import`, body),
  importDataset: (projectId: string, uploadId: string, body: Record<string, unknown>) =>
    req<Dataset>('POST', `/api/projects/${projectId}/datasets/import?upload_id=${uploadId}`, body),
  listDatasets: (projectId: string) => req<Dataset[]>('GET', `/api/projects/${projectId}/datasets`),
  getDataset: (id: string) => req<Dataset>('GET', `/api/datasets/${id}`),
  updateDataset: (id: string, body: { name?: string; data_status?: string }) => req<Dataset>('PATCH', `/api/datasets/${id}`, body),
  deleteDataset: (id: string) => req<void>('DELETE', `/api/datasets/${id}`),
  stats: (id: string) => req<Record<string, unknown>>('GET', `/api/datasets/${id}/stats`),
  uniqueValues: (id: string, field: string) => req<{ value: unknown; count: number }[]>('GET', `/api/datasets/${id}/unique-values${q({ field })}`),
  histogram: (id: string, band = 1, bins = 64) => req<{ counts: number[]; edges: number[]; approximate: boolean }>('GET', `/api/datasets/${id}/histogram${q({ band, bins })}`),
  lineage: (id: string) => req<{ datasets: Record<string, { name: string; kind: string; source_filename?: string; source_sha256?: string; missing?: boolean }>; runs: Run[] }>('GET', `/api/datasets/${id}/lineage`),
  exportUrl: (id: string, format: string, crs?: string) => `/api/datasets/${id}/export${q({ format, crs })}`,
  sourceUrl: (id: string) => `/api/datasets/${id}/source`,
  provenanceUrl: (id: string) => `/api/datasets/${id}/provenance.json`,

  features: (id: string, p: { offset?: number; limit?: number; sort?: string; order?: string; filter_field?: string; filter_op?: string; filter_value?: string; ids?: string; geometry?: boolean; bbox?: string }) =>
    req<FeaturePage>('GET', `/api/datasets/${id}/features${q(p)}`),
  feature: (id: string, fid: number) => req<{ id: number; properties: Record<string, unknown>; geometry: GeoJSON.Geometry | null; geometry_native: GeoJSON.Geometry | null; native_crs: string; validity: { valid: boolean; reason: string | null } | null; measures: Record<string, unknown> | null }>('GET', `/api/datasets/${id}/features/${fid}`),
  createFeature: (id: string, geometry: GeoJSON.Geometry | null, properties: Record<string, unknown>) =>
    req<{ id: number; properties: Record<string, unknown>; geometry: GeoJSON.Geometry; warnings: string[] }>('POST', `/api/datasets/${id}/features`, { geometry, properties }),
  patchFeature: (id: string, fid: number, body: { geometry?: GeoJSON.Geometry; properties?: Record<string, unknown>; replace_properties?: boolean }) =>
    req<{ id: number; properties: Record<string, unknown>; geometry: GeoJSON.Geometry; warnings: string[] }>('PATCH', `/api/datasets/${id}/features/${fid}`, body),
  deleteFeature: (id: string, fid: number) => req<{ deleted: number; feature: { geometry: GeoJSON.Geometry; properties: Record<string, unknown> } }>('DELETE', `/api/datasets/${id}/features/${fid}`),
  addField: (id: string, name: string, type: string) => req<{ fields: unknown[] }>('POST', `/api/datasets/${id}/fields`, { name, type }),
  extent: (id: string, ids?: number[]) => req<{ bounds_wgs84: [number, number, number, number] | null }>('GET', `/api/datasets/${id}/extent${q({ ids: ids?.join(',') })}`),
  select: (id: string, geometry: GeoJSON.Geometry, predicate = 'intersects') => req<{ ids: number[] }>('POST', `/api/datasets/${id}/select`, { geometry, predicate }),
  identify: (projectId: string, lon: number, lat: number, tolerance_m: number, ids: string[]) =>
    req<{ results: IdentifyResult[] }>('GET', `/api/projects/${projectId}/identify${q({ lon, lat, tolerance_m, dataset_ids: ids.join(',') })}`),

  crsSearch: (query: string) => req<CrsSearchItem[]>('GET', `/api/crs/search${q({ q: query, limit: 80 })}`),
  crsInfo: (code: string) => req<{ name: string; epsg: number | null; proj4: string | null; units: string | null; is_geographic: boolean; area_of_use: number[] | null }>('GET', `/api/crs/info${q({ code })}`),
  transform: (source_crs: string, target_crs: string, coordinates: number[][]) =>
    req<{ coordinates: number[][]; pipeline: string; accuracy_m: number | null; source_crs: string; target_crs: string }>('POST', '/api/crs/transform', { source_crs, target_crs, coordinates }),

  operations: () => req<OperationDef[]>('GET', '/api/processing/operations'),
  bmSamples: (id: string) => req<{ x: number[]; y: number[]; z: number[]; value: number[]; hole: string[] }>('GET', `/api/datasets/${id}/blockmodel/samples`),
  bmSwath: <T,>(id: string, axis: string, bands = 15) => req<T>('GET', `/api/datasets/${id}/blockmodel/swath${q({ axis, bands })}`),
  bmCutoff: <T,>(id: string, n = 30) => req<T>('GET', `/api/datasets/${id}/blockmodel/cutoff${q({ n })}`),
  vgExperimental: (datasetId: string, body: Record<string, unknown>) =>
    req<import('../components/Variography').ExperimentalResult>('POST', `/api/datasets/${datasetId}/boreholes/variogram/experimental`, body),
  vgMap: (datasetId: string, body: Record<string, unknown>) =>
    req<import('../components/Variography').MapResult>('POST', `/api/datasets/${datasetId}/boreholes/variogram/map`, body),
  vgFit: (projectId: string, body: Record<string, unknown>) =>
    req<import('../components/Variography').FitResult>('POST', `/api/projects/${projectId}/variograms/fit`, body),
  /** Saved single-variable variograms (coregionalisations are listed by coregList). */
  vgList: (projectId: string) => req<import('../components/Variography').SavedModel[]>('GET', `/api/projects/${projectId}/variograms`)
    .then((l) => l.filter((v) => (v.model as { kind?: string }).kind !== 'lmc')),
  coregList: (projectId: string) => req<import('../components/Variography').SavedModel[]>('GET', `/api/projects/${projectId}/variograms`)
    .then((l) => l.filter((v) => (v.model as { kind?: string }).kind === 'lmc')),
  coregExperimental: (datasetId: string, body: Record<string, unknown>) =>
    req<import('../components/Coregionalisation').CoExperimental>('POST', `/api/datasets/${datasetId}/boreholes/coregionalisation/experimental`, body),
  coregFit: (projectId: string, body: Record<string, unknown>) => req<any>('POST', `/api/projects/${projectId}/coregionalisation/fit`, body),
  coregSave: (projectId: string, body: Record<string, unknown>) => req<import('../components/Variography').SavedModel>('POST', `/api/projects/${projectId}/coregionalisations`, body),
  vgSave: (projectId: string, body: Record<string, unknown>) => req<import('../components/Variography').SavedModel>('POST', `/api/projects/${projectId}/variograms`, body),
  vgVersions: (id: string) => req<import('../components/Variography').SavedModel[]>('GET', `/api/variograms/${id}/versions`),
  vgDelete: (id: string) => req<void>('DELETE', `/api/variograms/${id}`),
  validateJob: (projectId: string, operation: string, inputs: Record<string, string>, parameters: Record<string, unknown>) =>
    req<{ valid: boolean; errors: string[]; warnings: string[] }>('POST', `/api/projects/${projectId}/jobs/validate`, { operation, inputs, parameters }),
  submitJob: (projectId: string, operation: string, inputs: Record<string, string>, parameters: Record<string, unknown>) =>
    req<Run>('POST', `/api/projects/${projectId}/jobs`, { operation, inputs, parameters }),
  jobs: (projectId: string) => req<Run[]>('GET', `/api/projects/${projectId}/jobs`),
  job: (id: string) => req<Run>('GET', `/api/jobs/${id}`),
  geoSchemas: (projectId: string) => req<GeoSchema[]>('GET', `/api/projects/${projectId}/geology/schemas`),
  createGeoSchema: (projectId: string, definition: unknown) => req<GeoSchema>('POST', `/api/projects/${projectId}/geology/schemas`, { definition }),
  createGeoLayer: (projectId: string, schema_id: string, name: string, crs?: string) => req<Dataset>('POST', `/api/projects/${projectId}/geology/layers`, { schema_id, name, crs }),
  bindSchema: (datasetId: string, schema_id: string, field_map?: Record<string, string>) => req<Dataset & { warnings: string[] }>('PUT', `/api/datasets/${datasetId}/geology`, { schema_id, field_map }),
  unbindSchema: (datasetId: string) => req<Dataset>('DELETE', `/api/datasets/${datasetId}/geology`),
  qc: (datasetId: string) => req<QcReport>('GET', `/api/datasets/${datasetId}/geology/qc`),
  structuralFields: (datasetId: string) => req<{ planar: { dip_direction: string | null; dip: string | null; strike_rhr: string | null }; linear: { trend: string | null; plunge: string | null }; type_field: string | null; azimuth_reference: string | null; declination: string | null; schema_bound: boolean }>('GET', `/api/datasets/${datasetId}/structural/fields`),
  stereonet: (datasetId: string, body: Record<string, unknown>) => req<StereonetResult>('POST', `/api/datasets/${datasetId}/structural/stereonet`, body),
  convertOrientation: (body: Record<string, unknown>) => req<Record<string, any>>('POST', '/api/geology/orientation/convert', body),
  planeIntersection: (plane1: [number, number], plane2: [number, number]) => req<{ trend: number; plunge: number; angle_between_planes: number }>('POST', '/api/geology/orientation/intersection', { plane1, plane2 }),
  importBoreholes: (projectId: string, uploadId: string, body: unknown) => req<Dataset>('POST', `/api/projects/${projectId}/boreholes/import?upload_id=${uploadId}`, body),
  boreholeSets: (projectId: string) => req<Dataset[]>('GET', `/api/projects/${projectId}/boreholes`),
  holes: (datasetId: string) => req<BhHoleSummary[]>('GET', `/api/datasets/${datasetId}/boreholes/holes`),
  hole: (datasetId: string, holeId: string) => req<BhHoleDetail>('GET', `/api/datasets/${datasetId}/boreholes/holes/${encodeURIComponent(holeId)}`),
  bhValidation: (datasetId: string) => req<{ issues: BhIssue[]; counts: Record<string, number>; errors: number }>('GET', `/api/datasets/${datasetId}/boreholes/validation`),
  bhExportUrl: (datasetId: string) => `/api/datasets/${datasetId}/boreholes/export`,
  bhEditHole: (datasetId: string, holeId: string, body: unknown) => req<BhEditResult>('PATCH', `/api/datasets/${datasetId}/boreholes/holes/${encodeURIComponent(holeId)}`, body),
  bhCreateHole: (datasetId: string, body: unknown) => req<BhEditResult>('POST', `/api/datasets/${datasetId}/boreholes/holes`, body),
  bhDeleteHole: (datasetId: string, holeId: string, reason: string, baseRevision: number) => req<BhEditResult>('DELETE', `/api/datasets/${datasetId}/boreholes/holes/${encodeURIComponent(holeId)}${q({ reason, base_revision: baseRevision })}`),
  bhBulkPreview: (datasetId: string, body: Record<string, unknown>) => req<any>('POST', `/api/datasets/${datasetId}/boreholes/bulk-edit/preview`, body),
  bhBulkApply: (datasetId: string, body: Record<string, unknown>) => req<any>('POST', `/api/datasets/${datasetId}/boreholes/bulk-edit`, body),
  bhRevert: (datasetId: string, holeId: string, body: { revision: number; reason: string; base_revision: number }) =>
    req<BhEditResult & { reverted_to: number; logs_not_restored?: number }>('POST', `/api/datasets/${datasetId}/boreholes/holes/${encodeURIComponent(holeId)}/revert`, body),
  bhEdits: (datasetId: string, holeId?: string) => req<BhHistoryEntry[]>('GET', `/api/datasets/${datasetId}/boreholes/edits${q({ hole_id: holeId })}`),
  bhLogsInspect: (datasetId: string, uploadId: string) => req<{ files: LasInspectFile[]; errors: { path: string; error: string }[]; holes: string[] }>('GET', `/api/datasets/${datasetId}/boreholes/logs/inspect${q({ upload_id: uploadId })}`),
  bhLogsImport: (datasetId: string, uploadId: string, body: unknown) => req<LasImportResult>('POST', `/api/datasets/${datasetId}/boreholes/logs/import${q({ upload_id: uploadId })}`, body),
  bhLogsDelete: (datasetId: string, logSet: string) => req<void>('DELETE', `/api/datasets/${datasetId}/boreholes/logs/${encodeURIComponent(logSet)}`),
  holeLogs: (datasetId: string, holeId: string, step?: number) => req<BhCurve[]>('GET', `/api/datasets/${datasetId}/boreholes/holes/${encodeURIComponent(holeId)}/logs${q({ step })}`),
  sections: (projectId: string) => req<SectionDoc[]>('GET', `/api/projects/${projectId}/sections`),
  createSection: (projectId: string, body: { name: string; crs: string; line: number[][]; line_crs: string; width: number; settings: Partial<SectionSettings>; display: Partial<SectionDisplay> }) =>
    req<SectionDoc>('POST', `/api/projects/${projectId}/sections`, body),
  section: (id: string) => req<SectionDoc>('GET', `/api/sections/${id}`),
  patchSection: (id: string, body: { name?: string; width?: number; settings?: SectionSettings; display?: SectionDisplay }) => req<SectionDoc>('PATCH', `/api/sections/${id}`, body),
  deleteSection: (id: string) => req<void>('DELETE', `/api/sections/${id}`),
  sectionData: (id: string) => req<SectionData>('GET', `/api/sections/${id}/data`),
  fence: (pid: string, ids: string[], opts: { demId?: string | null; crs?: string | null } = {}) =>
    req<Fence>('GET', `/api/projects/${pid}/fence?ids=${ids.map(encodeURIComponent).join(',')}${opts.demId ? `&dem_id=${encodeURIComponent(opts.demId)}` : ''}${opts.crs ? `&crs=${encodeURIComponent(opts.crs)}` : ''}`),
  sectionTies: (pid: string, ids: string[]) => req<SectionTies>('GET', `/api/projects/${pid}/sections/ties?ids=${ids.map(encodeURIComponent).join(',')}`),
  saveInterpretation: (id: string, base_version: number, features: InterpFeature[]) =>
    req<{ interpretation_version: number; warnings: string[]; n_features: number }>('PUT', `/api/sections/${id}/interpretation`, { base_version, features }),
  interpretationUrl: (id: string) => `/api/sections/${id}/interpretation.geojson`,
  registerSurvey: (datasetId: string, body: Omit<GeoSurveyMeta, 'qc' | 'registered_at'>) => req<Dataset & { warnings: string[] }>('PUT', `/api/datasets/${datasetId}/geophysics`, body),
  chronoMatch: (values: string[]) => req<{ version: string; source: string; matches: Record<string, { id: string; name_en: string; rank: string; color: string; notation: string } | null> }>('POST', '/api/geology/chronostratigraphy/match', { values }),
  igrf: (body: { latitude: number; longitude: number; height_m: number; date: string }) => req<IgrfPoint>('POST', '/api/geomag/igrf', body),
  unregisterSurvey: (datasetId: string) => req<Dataset>('DELETE', `/api/datasets/${datasetId}/geophysics`),
  runQc: (datasetId: string, body: Record<string, unknown>) => req<GeoQC>('POST', `/api/datasets/${datasetId}/geophysics/qc`, body),
  demoStatus: () => req<DemoStatus>('GET', '/api/demo'),
  startDemo: (replace = false) => req<DemoStatus>('POST', '/api/demo', { replace }),
  surveyVariogram: (datasetId: string, body: Record<string, unknown>) => req<SurveyVariogram>('POST', `/api/datasets/${datasetId}/geophysics/variogram`, body),
  geoProfile: (datasetId: string, line: string) => req<GeoProfile>('GET', `/api/datasets/${datasetId}/geophysics/profile${q({ line })}`),
  importErt: (projectId: string, uploadId: string, body: Record<string, unknown>) => req<Dataset>('POST', `/api/projects/${projectId}/ert/import?upload_id=${uploadId}`, body),
  ertQc: (datasetId: string, body: Record<string, unknown>) => req<Record<string, any>>('POST', `/api/datasets/${datasetId}/ert/qc`, body),
  ertPseudo: (datasetId: string) => req<ErtPseudo>('GET', `/api/datasets/${datasetId}/ert/pseudosection`),
  ertModel: (datasetId: string) => req<ErtModel>('GET', `/api/datasets/${datasetId}/ert/model`),
  geoLines: (datasetId: string) => req<{ line: string; n: number; min: number | null; max: number | null }[]>('GET', `/api/datasets/${datasetId}/geophysics/lines`),
  emProfile: (datasetId: string, line: string | null) => req<EmProfile>('GET', `/api/datasets/${datasetId}/em/profile${q({ line })}`),
  emSounding: (datasetId: string, fid: number) => req<EmSounding>('GET', `/api/datasets/${datasetId}/em/sounding${q({ fid })}`),
  gmDefaults: (projectId: string, demId: string) => req<{ extent: number[]; resolution: number[]; crs: string }>('GET', `/api/projects/${projectId}/geomodels/defaults${q({ dem_id: demId })}`),
  gmPreview: (projectId: string, demId: string, spec: GmSpec) => req<GmPreview>('POST', `/api/projects/${projectId}/geomodels/preview${q({ dem_id: demId })}`, spec),
  gmScene: (datasetId: string) => req<GmScene>('GET', `/api/datasets/${datasetId}/geomodel/scene`),
  gmBlockUrl: (datasetId: string) => `/api/datasets/${datasetId}/geomodel/block.bin`,
  gmSources: (datasetId: string) => req<{ points: Record<string, number>; orientations: Record<string, number> }>('GET', `/api/datasets/${datasetId}/geomodel/sources`),
  gmUncBinUrl: (datasetId: string, field: string) => `/api/datasets/${datasetId}/geomodel/uncertainty.bin${q({ field })}`,
  gmUncDownloadUrl: (datasetId: string, name: 'uncertainty.vti' | 'uncertainty.npz') => `/api/datasets/${datasetId}/geomodel/uncertainty/download/${name}`,
  gmDownloadUrl: (datasetId: string, name: 'model.vti' | 'surfaces.obj' | 'inputs.json') => `/api/datasets/${datasetId}/geomodel/download/${name}`,
  changeOfSupport: (variogramId: string, body: Record<string, unknown>) =>
    req<import('../components/ChangeOfSupport').SupportResult>('POST', `/api/variograms/${variogramId}/change-of-support`, body),
  bhStats: (datasetId: string, params: Record<string, string | number | boolean | undefined>) =>
    req<import('../components/GradeStats').GradeStatsResult>('GET', `/api/datasets/${datasetId}/boreholes/stats${q(params)}`),
  bhValues: (datasetId: string, table: string, field: string) => req<{ value: string; count: number }[]>('GET', `/api/datasets/${datasetId}/boreholes/values${q({ table, field })}`),
  importSeismic: (projectId: string, uploadId: string, body: Record<string, unknown>) => req<Dataset>('POST', `/api/projects/${projectId}/seismic/import?upload_id=${uploadId}`, body),
  seismicAxes: (datasetId: string) => req<{ distance_m: number[]; cdp: number[]; dt_ms: number; n_samples: number; domain: 'time' | 'depth' }>('GET', `/api/datasets/${datasetId}/seismic/axes`),
  seismicSpectrum: (datasetId: string, p: Record<string, string | number | null | undefined>) => req<{ frequency_hz: number[]; amplitude_db: number[] }>('GET', `/api/datasets/${datasetId}/seismic/spectrum${q(p)}`),
  seismicImageUrl: (datasetId: string, p: Record<string, string | number | null | undefined>) => `/api/datasets/${datasetId}/seismic/image.png${q(p)}`,
  seismicSegyUrl: (datasetId: string) => `/api/datasets/${datasetId}/seismic/download.sgy`,
  horizons: (datasetId: string) => req<Horizon[]>('GET', `/api/datasets/${datasetId}/seismic/horizons`),
  createHorizon: (datasetId: string, body: { name: string; event: string; colour: string; notes?: string }) => req<Horizon>('POST', `/api/datasets/${datasetId}/seismic/horizons`, body),
  patchHorizon: (id: string, body: { base_version: number; name?: string; colour?: string; notes?: string }) => req<Horizon>('PATCH', `/api/seismic/horizons/${id}`, body),
  deleteHorizon: (id: string) => req<void>('DELETE', `/api/seismic/horizons/${id}`),
  trackHorizon: (id: string, body: Record<string, unknown>) => req<Horizon & { notes: string[] }>('POST', `/api/seismic/horizons/${id}/track`, body),
  editHorizon: (id: string, body: { base_version: number; ops: Record<string, unknown>[] }) => req<Horizon & { notes: string[] }>('POST', `/api/seismic/horizons/${id}/edit`, body),
  horizonCsvUrl: (id: string) => `/api/seismic/horizons/${id}/picks.csv`,
  ertModelCsvUrl: (datasetId: string) => `/api/datasets/${datasetId}/ert/model.csv`,
  ert3dModel: (datasetId: string) => req<Record<string, any>>('GET', `/api/datasets/${datasetId}/ert3d/model`),
  ert3dVtiUrl: (datasetId: string) => `/api/datasets/${datasetId}/ert3d/model.vti`,
  ert3dCsvUrl: (datasetId: string) => `/api/datasets/${datasetId}/ert3d/model.csv`,
  emModel: (datasetId: string, line?: string) => req<Record<string, any>>('GET', `/api/datasets/${datasetId}/em/model${line !== undefined ? `?line=${encodeURIComponent(line)}` : ''}`),
  emModelCsvUrl: (datasetId: string) => `/api/datasets/${datasetId}/em/model.csv`,
  gammaSpectra: (datasetId: string, sample?: number) => req<Record<string, any>>('GET', `/api/datasets/${datasetId}/gamma/spectra${sample !== undefined ? `?sample=${sample}` : ''}`),
  colormaps: () => req<{ name: string; colors: string[] }[]>('GET', '/api/tiles/colormaps'),
};
