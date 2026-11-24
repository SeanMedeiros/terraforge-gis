import type {
  CrsSearchItem, Dataset, FeaturePage, IdentifyResult, OperationDef, ProjectFull, ProjectStateDoc,
  ProjectSummary, Run, UploadResult, InspectItem,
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

export const api = {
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
  validateJob: (projectId: string, operation: string, inputs: Record<string, string>, parameters: Record<string, unknown>) =>
    req<{ valid: boolean; errors: string[]; warnings: string[] }>('POST', `/api/projects/${projectId}/jobs/validate`, { operation, inputs, parameters }),
  submitJob: (projectId: string, operation: string, inputs: Record<string, string>, parameters: Record<string, unknown>) =>
    req<Run>('POST', `/api/projects/${projectId}/jobs`, { operation, inputs, parameters }),
  jobs: (projectId: string) => req<Run[]>('GET', `/api/projects/${projectId}/jobs`),
  job: (id: string) => req<Run>('GET', `/api/jobs/${id}`),
  colormaps: () => req<{ name: string; colors: string[] }[]>('GET', '/api/tiles/colormaps'),
};
