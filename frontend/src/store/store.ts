import { create } from 'zustand';
import type {
  LayoutDoc, MapPane, SectionDoc, Bookmark, ServiceConnection, Dataset, GroupNode, LayerItem, LayerNode, ProjectFull, ProjectStateDoc, RasterStyle, VectorStyle, ViewState,
} from '../api/types';

export type Tool = 'pan' | 'identify' | 'measure-line' | 'measure-area' | 'select' | 'edit' | 'section-line';

export interface Toast { id: number; kind: 'info' | 'error' | 'success' | 'warning'; text: string }

export interface EditSession {
  layerId: string;
  datasetId: string;
  mode: 'idle' | 'add' | 'modify';
  snapping: boolean;
}

export interface ProjectMeta { id: string; name: string; crs: string; description: string }

const uid = () => Math.random().toString(36).slice(2, 10);

export const PALETTE = ['#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f', '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#bab0ac'];

export function defaultVectorStyle(geomType: string | null, index: number): VectorStyle {
  const c = PALETTE[index % PALETTE.length];
  const isLine = (geomType ?? '').includes('Line');
  return { mode: 'single', fill: c, fillOpacity: 0.45, stroke: isLine ? c : '#2b2b2b', strokeWidth: isLine ? 2 : 0.8, pointRadius: 5 };
}

export function defaultRasterStyle(ds: Dataset): RasterStyle {
  const st = ds.metadata.stats ?? [];
  const count = ds.metadata.count ?? 1;
  const desc = (ds.metadata.descriptions?.[0] ?? '').toLowerCase();
  if (count >= 3 && (ds.metadata.dtypes?.[0] === 'uint8')) {
    return { mode: 'rgb', bands: [1, 2, 3], cmap: 'gray', vmin: [0, 0, 0], vmax: [255, 255, 255], resampling: 'bilinear' };
  }
  const isHs = desc.includes('hillshade');
  if (ds.metadata.geophysics && st[0]) {
    return { mode: 'pseudocolor', bands: [1], cmap: 'turbo', vmin: [st[0].p2 ?? st[0].min ?? 0], vmax: [st[0].p98 ?? st[0].max ?? 1], resampling: 'bilinear' };
  }
  const s = st[0];
  return {
    mode: 'pseudocolor',
    bands: [1],
    cmap: isHs ? 'gray' : desc.includes('aspect') ? 'twilight' : desc.includes('elev') ? 'terrain' : 'viridis',
    vmin: [isHs ? 1 : desc.includes('aspect') ? 0 : s?.p2 ?? 0],
    vmax: [isHs ? 255 : desc.includes('aspect') ? 360 : s?.p98 ?? 1],
    resampling: 'bilinear',
  };
}

export function layerForDataset(ds: Dataset, index: number): LayerItem {
  return ds.kind === 'raster'
    ? { id: uid(), type: 'layer', kind: 'raster', datasetId: ds.id, name: ds.name, visible: true, opacity: 1, rasterStyle: defaultRasterStyle(ds) }
    : { id: uid(), type: 'layer', kind: 'vector', datasetId: ds.id, name: ds.name, visible: true, opacity: 1, vectorStyle: defaultVectorStyle(ds.geometry_type, index), filter: null };
}

export const MAX_MAP_VIEWS = 3;

/** Layers in draw order for an additional map view: visibility comes from the view's own layer list. */
export function paneLayers(nodes: LayerNode[], pane: MapPane): (LayerItem & { effectiveVisible: boolean })[] {
  const on = new Set(pane.layerIds);
  return effectiveLayers(nodes).map((l) => ({ ...l, effectiveVisible: on.has(l.id) }));
}

export function flattenLayers(nodes: LayerNode[]): LayerItem[] {
  const out: LayerItem[] = [];
  for (const n of nodes) {
    if (n.type === 'group') out.push(...n.children);
    else out.push(n);
  }
  return out;
}

/** Layers in draw order, top first, with effective visibility (group visibility applied). */
export function effectiveLayers(nodes: LayerNode[]): (LayerItem & { effectiveVisible: boolean })[] {
  const out: (LayerItem & { effectiveVisible: boolean })[] = [];
  for (const n of nodes) {
    if (n.type === 'group') for (const c of n.children) out.push({ ...c, effectiveVisible: n.visible && c.visible });
    else out.push({ ...n, effectiveVisible: n.visible });
  }
  return out;
}

interface State {
  project: ProjectMeta | null;
  datasets: Record<string, Dataset>;
  layers: LayerNode[];
  view: ViewState;
  bookmarks: Bookmark[];
  connections: ServiceConnection[];
  /** West, south, east, north of the visible map (WGS 84); not saved. */
  viewBounds: [number, number, number, number] | null;
  layouts: LayoutDoc[];
  mapViews: MapPane[];
  displayCrs: string;
  coordFormat: 'dd' | 'dms' | 'crs';
  dirty: boolean;
  lastSavedAt: string | null;
  lastAutosaveAt: string | null;

  activeLayerId: string | null;
  tool: Tool;
  selection: { layerId: string; ids: number[] } | null;
  edit: EditSession | null;
  panels: { attributes: string | null; identify: boolean; processing: boolean; history: boolean; bookmarks: boolean; structural: boolean; boreholes: boolean; sections: boolean; geophysics: boolean; ert: boolean; seismic: boolean; geomodels: boolean; pointclouds: boolean; tour: boolean };
  dialog: { kind: string; payload?: unknown } | null;
  toasts: Toast[];
  tileVersion: Record<string, number>;
  cursor: { lon: number; lat: number } | null;
  jumpRequest: { bounds?: [number, number, number, number]; view?: Partial<ViewState>; n: number } | null;
  /** Survey the Geophysics panel is asked to show (demo tour). */
  geoFocus: { id: string; n: number } | null;
  focusGeophysics: (datasetId: string) => void;
  sections: SectionDoc[];
  setSections: (s: SectionDoc[]) => void;

  loadProject: (p: ProjectFull, stateOverride?: ProjectStateDoc) => void;
  closeProject: () => void;
  serialize: () => ProjectStateDoc;
  markSaved: (at: string) => void;
  setProjectMeta: (m: Partial<ProjectMeta>) => void;

  upsertDataset: (d: Dataset) => void;
  removeDataset: (id: string) => void;
  addDatasetLayer: (d: Dataset) => LayerItem;
  addLayer: (l: LayerItem) => void;
  updateLayer: (id: string, patch: Partial<LayerItem>) => void;
  removeLayer: (id: string) => void;
  addGroup: (name: string) => void;
  updateGroup: (id: string, patch: Partial<GroupNode>) => void;
  moveNode: (id: string, dir: -1 | 1) => void;
  dropNode: (dragId: string, targetId: string, position: 'before' | 'after' | 'into') => void;
  setActiveLayer: (id: string | null) => void;

  setView: (v: ViewState) => void;
  requestJump: (j: { bounds?: [number, number, number, number]; view?: Partial<ViewState> }) => void;
  addBookmark: (name: string) => void;
  removeBookmark: (id: string) => void;
  saveLayout: (l: LayoutDoc) => void;
  removeLayout: (id: string) => void;
  /** Adds a map view showing the layers currently visible in the main map (at most MAX_MAP_VIEWS). */
  addMapView: () => void;
  updateMapView: (id: string, patch: Partial<MapPane>, markDirty?: boolean) => void;
  removeMapView: (id: string) => void;

  setTool: (t: Tool) => void;
  setSelection: (s: { layerId: string; ids: number[] } | null) => void;
  setEdit: (e: EditSession | null) => void;
  togglePanel: (k: keyof State['panels'], value?: boolean | string | null) => void;
  processingOp: string | null;
  /** inputs to preselect when the toolbox opens on processingOp */
  processingInputs: Record<string, string> | null;
  openOperation: (id: string | null, inputs?: Record<string, string>) => void;
  openDialog: (kind: string, payload?: unknown) => void;
  saveConnection: (c: ServiceConnection) => void;
  removeConnection: (id: string) => void;
  closeDialog: () => void;
  toast: (kind: Toast['kind'], text: string) => void;
  dismissToast: (id: number) => void;
  bumpTiles: (datasetId: string) => void;
  setCursor: (c: { lon: number; lat: number } | null) => void;
  setDisplay: (crs: string, fmt: 'dd' | 'dms' | 'crs') => void;
}

const DEFAULT_VIEW: ViewState = { center: [0, 0], zoom: 1.5, bearing: 0, pitch: 0 };
let toastSeq = 1;
let jumpSeq = 1;

function mapNodes(nodes: LayerNode[], fn: (l: LayerItem) => LayerItem | null): LayerNode[] {
  const out: LayerNode[] = [];
  for (const n of nodes) {
    if (n.type === 'group') {
      out.push({ ...n, children: n.children.map(fn).filter((x): x is LayerItem => x !== null) });
    } else {
      const r = fn(n);
      if (r) out.push(r);
    }
  }
  return out;
}

function detach(nodes: LayerNode[], id: string): [LayerNode[], LayerNode | null] {
  let found: LayerNode | null = null;
  const out: LayerNode[] = [];
  for (const n of nodes) {
    if (n.id === id) { found = n; continue; }
    if (n.type === 'group') {
      const idx = n.children.findIndex((c) => c.id === id);
      if (idx >= 0) {
        found = n.children[idx];
        out.push({ ...n, children: n.children.filter((c) => c.id !== id) });
        continue;
      }
    }
    out.push(n);
  }
  return [out, found];
}

export const useStore = create<State>((set, get) => ({
  project: null,
  datasets: {},
  layers: [],
  view: DEFAULT_VIEW,
  bookmarks: [],
  connections: [],
  viewBounds: null,
  layouts: [],
  mapViews: [],
  displayCrs: 'EPSG:4326',
  coordFormat: 'dd',
  dirty: false,
  lastSavedAt: null,
  lastAutosaveAt: null,
  activeLayerId: null,
  tool: 'pan',
  selection: null,
  edit: null,
  panels: { attributes: null, identify: false, processing: false, history: false, bookmarks: false, structural: false, boreholes: false, sections: false, geophysics: false, ert: false, seismic: false, geomodels: false, pointclouds: false, tour: false },
  processingOp: null,
  processingInputs: null,
  openOperation: (id, inputs) => set((s) => ({ processingOp: id, processingInputs: id ? (inputs ?? null) : s.processingInputs, panels: { ...s.panels, processing: id ? true : s.panels.processing } })),
  dialog: null,
  toasts: [],
  tileVersion: {},
  cursor: null,
  jumpRequest: null,
  geoFocus: null,
  focusGeophysics: (id) => set({ geoFocus: { id, n: jumpSeq++ } }),
  sections: [],
  setSections: (sections) => set({ sections }),

  loadProject: (p, override) => {
    const st = override ?? p.state ?? {};
    const datasets: Record<string, Dataset> = {};
    for (const d of p.datasets) datasets[d.id] = d;
    set({
      project: { id: p.id, name: p.name, crs: p.crs, description: p.description },
      datasets,
      layers: st.layers ?? [],
      view: st.view ?? DEFAULT_VIEW,
      bookmarks: st.bookmarks ?? [],
      connections: st.connections ?? [],
      layouts: st.layouts ?? [],
      mapViews: st.mapViews ?? [],
      displayCrs: st.displayCrs ?? p.crs,
      coordFormat: st.coordFormat ?? (p.crs === 'EPSG:4326' ? 'dd' : 'crs'),
      dirty: !!override,
      lastSavedAt: p.updated_at,
      activeLayerId: null,
      selection: null,
      edit: null,
      tool: 'pan',
      panels: { attributes: null, identify: false, processing: false, history: false, bookmarks: false, structural: false, boreholes: false, sections: false, geophysics: false, ert: false, seismic: false, geomodels: false, pointclouds: false, tour: false },
      jumpRequest: st.view ? { view: st.view, n: jumpSeq++ } : null,
      sections: [],
    });
  },
  closeProject: () => set({ project: null, datasets: {}, layers: [], mapViews: [], sections: [], selection: null, edit: null, dirty: false, dialog: null }),
  serialize: () => {
    const s = get();
    return { layers: s.layers, view: s.view, bookmarks: s.bookmarks, connections: s.connections, layouts: s.layouts, mapViews: s.mapViews, displayCrs: s.displayCrs, coordFormat: s.coordFormat };
  },
  markSaved: (at) => set({ dirty: false, lastSavedAt: at }),
  setProjectMeta: (m) => set((s) => ({ project: s.project ? { ...s.project, ...m } : null })),

  upsertDataset: (d) => set((s) => ({ datasets: { ...s.datasets, [d.id]: d } })),
  removeDataset: (id) => set((s) => {
    const ds = { ...s.datasets };
    delete ds[id];
    return { datasets: ds, layers: mapNodes(s.layers, (l) => (l.datasetId === id ? null : l)), dirty: true };
  }),
  addDatasetLayer: (d) => {
    const layer = layerForDataset(d, flattenLayers(get().layers).length);
    set((s) => {
      let layers: LayerNode[];
      if (layer.kind === 'raster') {
        // Opaque rasters go beneath vector layers (above older rasters/basemaps) so they never hide vectors.
        const i = s.layers.findIndex((n) => n.type === 'layer' && n.kind !== 'vector');
        layers = i < 0 ? [...s.layers, layer] : [...s.layers.slice(0, i), layer, ...s.layers.slice(i)];
      } else layers = [layer, ...s.layers];
      return { datasets: { ...s.datasets, [d.id]: d }, layers, dirty: true, activeLayerId: layer.id };
    });
    return layer;
  },
  addLayer: (l) => set((s) => ({ layers: [l, ...s.layers], dirty: true, activeLayerId: l.id })),
  updateLayer: (id, patch) => set((s) => ({ layers: mapNodes(s.layers, (l) => (l.id === id ? { ...l, ...patch } as LayerItem : l)), dirty: true })),
  removeLayer: (id) => set((s) => {
    const [rest] = detach(s.layers, id);
    return {
      layers: rest, dirty: true,
      activeLayerId: s.activeLayerId === id ? null : s.activeLayerId,
      selection: s.selection?.layerId === id ? null : s.selection,
      edit: s.edit?.layerId === id ? null : s.edit,
      panels: { ...s.panels, attributes: s.panels.attributes === id ? null : s.panels.attributes },
    };
  }),
  addGroup: (name) => set((s) => ({ layers: [{ id: uid(), type: 'group', name, visible: true, expanded: true, children: [] }, ...s.layers], dirty: true })),
  updateGroup: (id, patch) => set((s) => ({ layers: s.layers.map((n) => (n.id === id && n.type === 'group' ? { ...n, ...patch } : n)), dirty: true })),
  moveNode: (id, dir) => set((s) => {
    const move = <T extends { id: string }>(arr: T[]): T[] | null => {
      const i = arr.findIndex((x) => x.id === id);
      if (i < 0) return null;
      const j = i + dir;
      if (j < 0 || j >= arr.length) return arr;
      const c = arr.slice();
      [c[i], c[j]] = [c[j], c[i]];
      return c;
    };
    const top = move(s.layers);
    if (top) return { layers: top, dirty: true };
    return {
      layers: s.layers.map((n) => (n.type === 'group' ? { ...n, children: move(n.children) ?? n.children } : n)),
      dirty: true,
    };
  }),
  dropNode: (dragId, targetId, position) => set((s) => {
    if (dragId === targetId) return {};
    const [rest, node] = detach(s.layers, dragId);
    if (!node) return {};
    if (position === 'into') {
      if (node.type === 'group') return {};
      return {
        layers: rest.map((n) => (n.id === targetId && n.type === 'group' ? { ...n, children: [node, ...n.children], expanded: true } : n)),
        dirty: true,
      };
    }
    const ti = rest.findIndex((n) => n.id === targetId);
    if (ti >= 0) {
      const c = rest.slice();
      c.splice(position === 'before' ? ti : ti + 1, 0, node);
      return { layers: c, dirty: true };
    }
    if (node.type === 'group') return {};
    return {
      layers: rest.map((n) => {
        if (n.type !== 'group') return n;
        const ci = n.children.findIndex((c) => c.id === targetId);
        if (ci < 0) return n;
        const ch = n.children.slice();
        ch.splice(position === 'before' ? ci : ci + 1, 0, node);
        return { ...n, children: ch };
      }),
      dirty: true,
    };
  }),
  setActiveLayer: (id) => set({ activeLayerId: id }),

  // Navigation alone does not make the project dirty (the current view is stored on save/autosave).
  setView: (v) => set({ view: v }),
  requestJump: (j) => set({ jumpRequest: { ...j, n: jumpSeq++ } }),
  addBookmark: (name) => set((s) => ({ bookmarks: [...s.bookmarks, { id: uid(), name, view: s.view }], dirty: true })),
  removeBookmark: (id) => set((s) => ({ bookmarks: s.bookmarks.filter((b) => b.id !== id), dirty: true })),
  saveConnection: (c) => set((s) => ({ connections: [...s.connections.filter((x) => x.url !== c.url), { ...c, id: c.id || uid() }], dirty: true })),
  removeConnection: (id) => set((s) => ({ connections: s.connections.filter((c) => c.id !== id), dirty: true })),
  addMapView: () => set((s) => {
    if (s.mapViews.length >= MAX_MAP_VIEWS) return {};
    const used = new Set(s.mapViews.map((v) => v.name));
    let n = s.mapViews.length + 2;
    while (used.has(`Map ${n}`)) n++;
    const layerIds = effectiveLayers(s.layers).filter((l) => l.effectiveVisible).map((l) => l.id);
    return { mapViews: [...s.mapViews, { id: uid(), name: `Map ${n}`, layerIds, sync: 'linked', view: s.view }], dirty: true };
  }),
  updateMapView: (id, patch, markDirty = true) => set((s) => ({ mapViews: s.mapViews.map((v) => (v.id === id ? { ...v, ...patch } : v)), ...(markDirty ? { dirty: true } : {}) })),
  removeMapView: (id) => set((s) => ({ mapViews: s.mapViews.filter((v) => v.id !== id), dirty: true })),
  saveLayout: (l) => set((s) => ({ layouts: s.layouts.some((x) => x.id === l.id) ? s.layouts.map((x) => (x.id === l.id ? l : x)) : [...s.layouts, l], dirty: true })),
  removeLayout: (id) => set((s) => ({ layouts: s.layouts.filter((x) => x.id !== id), dirty: true })),

  setTool: (t) => set({ tool: t }),
  setSelection: (sel) => set({ selection: sel }),
  setEdit: (e) => set({ edit: e }),
  togglePanel: (k, value) => set((s) => ({ panels: { ...s.panels, [k]: value === undefined ? !s.panels[k] : value } })),
  openDialog: (kind, payload) => set({ dialog: { kind, payload } }),
  closeDialog: () => set({ dialog: null }),
  toast: (kind, text) => {
    const id = toastSeq++;
    set((s) => ({ toasts: [...s.toasts, { id, kind, text }] }));
    setTimeout(() => get().dismissToast(id), kind === 'error' ? 9000 : 4500);
  },
  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  bumpTiles: (datasetId) => set((s) => ({ tileVersion: { ...s.tileVersion, [datasetId]: (s.tileVersion[datasetId] ?? 0) + 1 } })),
  setCursor: (c) => set({ cursor: c }),
  setDisplay: (crs, fmt) => set({ displayCrs: crs, coordFormat: fmt, dirty: true }),
}));

export const newId = uid;
