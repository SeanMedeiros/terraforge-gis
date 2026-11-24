import type { GeoJSONSource, Map as MLMap, MapMouseEvent } from 'maplibre-gl';
import { create } from 'zustand';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { pointSegmentDistance } from '../utils/geo';
import { styleLayerIds } from './layerSync';

type LL = [number, number];

/** Undoable edit commands. `fid` is mutable because re-creating a deleted feature yields a new id. */
type Cmd =
  | { kind: 'create'; datasetId: string; ref: { fid: number }; geometry: GeoJSON.Geometry; properties: Record<string, unknown> }
  | { kind: 'update'; datasetId: string; ref: { fid: number }; before: { geometry: GeoJSON.Geometry; properties: Record<string, unknown> }; after: { geometry: GeoJSON.Geometry; properties: Record<string, unknown> } }
  | { kind: 'delete'; datasetId: string; ref: { fid: number }; geometry: GeoJSON.Geometry; properties: Record<string, unknown> };

interface EditUi {
  undo: Cmd[];
  redo: Cmd[];
  busy: boolean;
  sketchCount: number;
  modifying: number | null;
  set: (p: Partial<EditUi>) => void;
}
export const useEditUi = create<EditUi>((set) => ({ undo: [], redo: [], busy: false, sketchCount: 0, modifying: null, set: (p) => set(p) }));

const SNAP_PX = 10;
export const EDIT_SOURCE = 'ovl-edit';

function baseType(gt: string | null): 'Point' | 'LineString' | 'Polygon' {
  const g = gt ?? '';
  if (g.includes('Polygon')) return 'Polygon';
  if (g.includes('Line')) return 'LineString';
  return 'Point';
}

/** Collect editable vertex paths for a geometry: each path is an array of [lon,lat] (rings open, i.e. without closing vertex). */
function paths(g: GeoJSON.Geometry): { coords: LL[]; closed: boolean }[] {
  switch (g.type) {
    case 'Point': return [{ coords: [g.coordinates as LL], closed: false }];
    case 'MultiPoint': return (g.coordinates as LL[]).map((c) => ({ coords: [c], closed: false }));
    case 'LineString': return [{ coords: g.coordinates as LL[], closed: false }];
    case 'MultiLineString': return (g.coordinates as LL[][]).map((c) => ({ coords: c, closed: false }));
    case 'Polygon': return (g.coordinates as LL[][]).map((r) => ({ coords: r.slice(0, -1), closed: true }));
    case 'MultiPolygon': return (g.coordinates as LL[][][]).flat().map((r) => ({ coords: r.slice(0, -1), closed: true }));
    default: return [];
  }
}

function rebuild(g: GeoJSON.Geometry, ps: { coords: LL[]; closed: boolean }[]): GeoJSON.Geometry {
  const close = (c: LL[]) => [...c, c[0]];
  switch (g.type) {
    case 'Point': return { type: 'Point', coordinates: ps[0].coords[0] };
    case 'MultiPoint': return { type: 'MultiPoint', coordinates: ps.map((p) => p.coords[0]) };
    case 'LineString': return { type: 'LineString', coordinates: ps[0].coords };
    case 'MultiLineString': return { type: 'MultiLineString', coordinates: ps.map((p) => p.coords) };
    case 'Polygon': return { type: 'Polygon', coordinates: ps.map((p) => close(p.coords)) };
    case 'MultiPolygon': {
      let k = 0;
      return { type: 'MultiPolygon', coordinates: (g.coordinates as LL[][][]).map((poly) => poly.map(() => close(ps[k++].coords))) };
    }
    default: return g;
  }
}

export class EditController {
  private sketch: LL[] = [];
  private hover: LL | null = null;
  private snapVertices: LL[] = [];
  private target: { fid: number; geometry: GeoJSON.Geometry; properties: Record<string, unknown> } | null = null;
  private working: { coords: LL[]; closed: boolean }[] | null = null;
  private drag: { path: number; index: number } | null = null;
  private snapPoint: LL | null = null;

  constructor(private map: MLMap) {}

  private get session() { return useStore.getState().edit; }
  private get dataset() {
    const s = this.session;
    return s ? useStore.getState().datasets[s.datasetId] : undefined;
  }

  async refreshSnapCache() {
    const s = this.session;
    if (!s) return;
    const b = this.map.getBounds();
    try {
      const page = await api.features(s.datasetId, { bbox: `${b.getWest()},${b.getSouth()},${b.getEast()},${b.getNorth()}`, geometry: true, limit: 5000 });
      const v: LL[] = [];
      for (const f of page.features) if (f.geometry) for (const p of paths(f.geometry)) v.push(...p.coords);
      this.snapVertices = v;
    } catch { this.snapVertices = []; }
  }

  /** Snap a screen point to the nearest existing vertex within SNAP_PX. */
  private snap(e: MapMouseEvent): LL {
    const raw: LL = [e.lngLat.lng, e.lngLat.lat];
    this.snapPoint = null;
    if (!this.session?.snapping) return raw;
    let best: LL | null = null;
    let bestD = SNAP_PX;
    const candidates = [...this.snapVertices, ...this.sketch, ...(this.working?.flatMap((p) => p.coords) ?? [])];
    for (const c of candidates) {
      const p = this.map.project(c);
      const d = Math.hypot(p.x - e.point.x, p.y - e.point.y);
      if (d < bestD) { bestD = d; best = c; }
    }
    if (best) { this.snapPoint = best; return [best[0], best[1]]; }
    return raw;
  }

  render() {
    const src = this.map.getSource(EDIT_SOURCE) as GeoJSONSource | undefined;
    if (!src) return;
    const feats: GeoJSON.Feature[] = [];
    const gt = baseType(this.dataset?.geometry_type ?? null);
    if (this.sketch.length) {
      const pts = this.hover ? [...this.sketch, this.hover] : this.sketch;
      if (gt === 'Polygon' && pts.length >= 3) feats.push({ type: 'Feature', properties: { role: 'sketch-poly' }, geometry: { type: 'Polygon', coordinates: [[...pts, pts[0]]] } });
      if (pts.length >= 2) feats.push({ type: 'Feature', properties: { role: 'sketch-line' }, geometry: { type: 'LineString', coordinates: gt === 'Polygon' && pts.length >= 3 ? [...pts, pts[0]] : pts } });
      for (const c of this.sketch) feats.push({ type: 'Feature', properties: { role: 'vertex' }, geometry: { type: 'Point', coordinates: c } });
    }
    if (this.working && this.target) {
      const g = rebuild(this.target.geometry, this.working);
      if (g.type.includes('Polygon')) feats.push({ type: 'Feature', properties: { role: 'sketch-poly' }, geometry: g });
      if (g.type !== 'Point' && g.type !== 'MultiPoint') feats.push({ type: 'Feature', properties: { role: 'sketch-line' }, geometry: g.type.includes('Polygon') ? { type: 'MultiLineString', coordinates: this.working.map((p) => p.closed ? [...p.coords, p.coords[0]] : p.coords) } : g });
      this.working.forEach((p, pi) => {
        p.coords.forEach((c, i) => {
          feats.push({ type: 'Feature', properties: { role: 'vertex', path: pi, index: i }, geometry: { type: 'Point', coordinates: c } });
          const nxt = p.closed ? p.coords[(i + 1) % p.coords.length] : p.coords[i + 1];
          if (nxt && p.coords.length > 1) feats.push({ type: 'Feature', properties: { role: 'mid', path: pi, index: i + 1 }, geometry: { type: 'Point', coordinates: [(c[0] + nxt[0]) / 2, (c[1] + nxt[1]) / 2] } });
        });
      });
    }
    if (this.snapPoint) feats.push({ type: 'Feature', properties: { role: 'snap' }, geometry: { type: 'Point', coordinates: this.snapPoint } });
    src.setData({ type: 'FeatureCollection', features: feats });
    useEditUi.getState().set({ sketchCount: this.sketch.length, modifying: this.target?.fid ?? null });
  }

  /* ---------------- events ---------------- */

  onMove(e: MapMouseEvent) {
    if (!this.session) return;
    if (this.drag && this.working) {
      const ll = this.snap(e);
      this.working[this.drag.path].coords[this.drag.index] = ll;
      this.render();
      return;
    }
    if (this.session.mode === 'add') {
      this.hover = this.snap(e);
      this.render();
    } else if (this.snapPoint) {
      this.snapPoint = null;
      this.render();
    }
  }

  onMouseDown(e: MapMouseEvent): boolean {
    if (!this.session || this.session.mode !== 'modify' || !this.working) return false;
    const hits = this.map.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ['ovl-edit-vertex', 'ovl-edit-mid'] });
    const h = hits.find((f) => f.properties?.role === 'vertex') ?? hits.find((f) => f.properties?.role === 'mid');
    if (!h) return false;
    const pi = Number(h.properties!.path);
    const idx = Number(h.properties!.index);
    if (h.properties!.role === 'mid') {
      this.working[pi].coords.splice(idx, 0, [e.lngLat.lng, e.lngLat.lat]);
    } else if (e.originalEvent.altKey) {
      const p = this.working[pi];
      const min = p.closed ? 3 : 2;
      if (p.coords.length > min) { p.coords.splice(idx, 1); this.render(); void this.commitModify(); }
      else useStore.getState().toast('warning', `A ${p.closed ? 'ring' : 'line'} needs at least ${min} vertices`);
      return true;
    }
    this.drag = { path: pi, index: idx };
    this.map.dragPan.disable();
    return true;
  }

  onMouseUp() {
    if (this.drag) {
      this.drag = null;
      this.map.dragPan.enable();
      void this.commitModify();
    }
  }

  async onClick(e: MapMouseEvent) {
    const s = this.session;
    if (!s) return;
    if (s.mode === 'add') {
      const ll = this.snap(e);
      const gt = baseType(this.dataset?.geometry_type ?? null);
      if (gt === 'Point') { await this.create({ type: 'Point', coordinates: ll }); return; }
      this.sketch.push(ll);
      this.render();
    } else if (s.mode === 'modify') {
      if (this.drag) return;
      const layer = useStore.getState().edit!.layerId;
      const ids = styleLayerIds(this.map, layer);
      const hits = this.map.queryRenderedFeatures([[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]], { layers: ids });
      const vertexHit = this.map.queryRenderedFeatures([[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]], { layers: ['ovl-edit-vertex', 'ovl-edit-mid'] });
      if (vertexHit.length) return;
      if (!hits.length) { this.clearTarget(); return; }
      const fid = Number(hits[0].id);
      const f = await api.feature(s.datasetId, fid);
      if (!f.geometry) return;
      this.target = { fid, geometry: f.geometry, properties: f.properties };
      this.working = paths(f.geometry).map((p) => ({ coords: p.coords.map((c) => [c[0], c[1]] as LL), closed: p.closed }));
      useStore.getState().setSelection({ layerId: layer, ids: [fid] });
      this.render();
    }
  }

  async finishSketch() {
    const gt = baseType(this.dataset?.geometry_type ?? null);
    const pts = this.sketch;
    if (gt === 'LineString' && pts.length >= 2) await this.create({ type: 'LineString', coordinates: pts });
    else if (gt === 'Polygon' && pts.length >= 3) await this.create({ type: 'Polygon', coordinates: [[...pts, pts[0]]] });
    else useStore.getState().toast('warning', gt === 'Polygon' ? 'A polygon needs at least 3 vertices' : 'A line needs at least 2 vertices');
  }

  removeLastVertex() { this.sketch.pop(); this.render(); }

  cancel() {
    this.sketch = [];
    this.hover = null;
    this.clearTarget();
  }

  clearTarget() {
    this.target = null;
    this.working = null;
    this.drag = null;
    this.render();
  }

  /* ---------------- persistence ---------------- */

  private bump() {
    const s = this.session;
    if (s) useStore.getState().bumpTiles(s.datasetId);
    void this.refreshSnapCache();
  }

  private async refreshDataset(id: string) {
    try { useStore.getState().upsertDataset(await api.getDataset(id)); } catch { /* ignore */ }
  }

  private async create(geometry: GeoJSON.Geometry) {
    const s = this.session!;
    const st = useStore.getState();
    try {
      useEditUi.getState().set({ busy: true });
      const r = await api.createFeature(s.datasetId, geometry, {});
      const cmd: Cmd = { kind: 'create', datasetId: s.datasetId, ref: { fid: r.id }, geometry: r.geometry, properties: r.properties };
      useEditUi.getState().set({ undo: [...useEditUi.getState().undo, cmd], redo: [] });
      this.sketch = [];
      this.hover = null;
      this.render();
      this.bump();
      void this.refreshDataset(s.datasetId);
      st.setSelection({ layerId: s.layerId, ids: [r.id] });
      for (const w of r.warnings ?? []) st.toast('warning', `Topology: ${w}`);
      st.openDialog('feature-form', { datasetId: s.datasetId, fid: r.id });
    } catch (err) {
      st.toast('error', `Feature not created: ${(err as Error).message}`);
    } finally {
      useEditUi.getState().set({ busy: false });
    }
  }

  private async commitModify() {
    const s = this.session;
    if (!s || !this.target || !this.working) return;
    const after = rebuild(this.target.geometry, this.working);
    if (JSON.stringify(after) === JSON.stringify(this.target.geometry)) return;
    try {
      const r = await api.patchFeature(s.datasetId, this.target.fid, { geometry: after });
      const cmd: Cmd = { kind: 'update', datasetId: s.datasetId, ref: { fid: this.target.fid },
        before: { geometry: this.target.geometry, properties: this.target.properties }, after: { geometry: r.geometry, properties: r.properties } };
      useEditUi.getState().set({ undo: [...useEditUi.getState().undo, cmd], redo: [] });
      this.target = { ...this.target, geometry: r.geometry };
      for (const w of r.warnings ?? []) useStore.getState().toast('warning', `Topology: ${w}`);
      this.bump();
    } catch (err) {
      useStore.getState().toast('error', `Edit rejected: ${(err as Error).message}`);
      this.working = paths(this.target.geometry).map((p) => ({ coords: p.coords.slice(), closed: p.closed }));
      this.render();
    }
  }

  async deleteSelected() {
    const st = useStore.getState();
    const s = this.session;
    const sel = st.selection;
    if (!s || !sel || sel.layerId !== s.layerId || !sel.ids.length) { st.toast('info', 'Select a feature to delete'); return; }
    for (const fid of sel.ids) {
      try {
        const r = await api.deleteFeature(s.datasetId, fid);
        const cmd: Cmd = { kind: 'delete', datasetId: s.datasetId, ref: { fid }, geometry: r.feature.geometry, properties: r.feature.properties };
        useEditUi.getState().set({ undo: [...useEditUi.getState().undo, cmd], redo: [] });
      } catch (err) { st.toast('error', `Delete failed: ${(err as Error).message}`); }
    }
    st.setSelection(null);
    this.clearTarget();
    this.bump();
    void this.refreshDataset(s.datasetId);
  }

  /** Record an attribute edit made elsewhere (attribute table / form) so it can be undone. */
  static recordAttributeEdit(datasetId: string, fid: number, geometry: GeoJSON.Geometry, before: Record<string, unknown>, after: Record<string, unknown>) {
    const cmd: Cmd = { kind: 'update', datasetId, ref: { fid }, before: { geometry, properties: before }, after: { geometry, properties: after } };
    useEditUi.getState().set({ undo: [...useEditUi.getState().undo, cmd], redo: [] });
  }

  async undo() { await this.step('undo'); }
  async redo() { await this.step('redo'); }

  private async step(dir: 'undo' | 'redo') {
    const ui = useEditUi.getState();
    const stack = dir === 'undo' ? ui.undo : ui.redo;
    const cmd = stack[stack.length - 1];
    if (!cmd) return;
    const rest = stack.slice(0, -1);
    try {
      ui.set({ busy: true });
      const reverse = dir === 'undo';
      // Re-creating a feature yields a new id: remap every command referring to the old one.
      const recreate = async () => {
        const old = cmd.ref.fid;
        const nid = (await api.createFeature(cmd.datasetId, (cmd as { geometry: GeoJSON.Geometry }).geometry, (cmd as { properties: Record<string, unknown> }).properties)).id;
        const all = [...useEditUi.getState().undo, ...useEditUi.getState().redo];
        for (const c of all) if (c.datasetId === cmd.datasetId && c.ref.fid === old) c.ref.fid = nid;
        cmd.ref.fid = nid;
      };
      if (cmd.kind === 'create') {
        if (reverse) await api.deleteFeature(cmd.datasetId, cmd.ref.fid);
        else await recreate();
      } else if (cmd.kind === 'delete') {
        if (reverse) await recreate();
        else await api.deleteFeature(cmd.datasetId, cmd.ref.fid);
      } else {
        const t = reverse ? cmd.before : cmd.after;
        await api.patchFeature(cmd.datasetId, cmd.ref.fid, { geometry: t.geometry, properties: t.properties, replace_properties: true });
      }
      if (dir === 'undo') ui.set({ undo: rest, redo: [...ui.redo, cmd] });
      else ui.set({ redo: rest, undo: [...ui.undo, cmd] });
      this.clearTarget();
      useStore.getState().bumpTiles(cmd.datasetId);
      void this.refreshDataset(cmd.datasetId);
      void this.refreshSnapCache();
    } catch (err) {
      useStore.getState().toast('error', `${dir} failed: ${(err as Error).message}`);
    } finally {
      useEditUi.getState().set({ busy: false });
    }
  }
}

export function nearestSegmentIndex(pts: LL[], p: LL): number {
  let best = -1;
  let bd = Infinity;
  for (let i = 1; i < pts.length; i++) {
    const d = pointSegmentDistance(p, pts[i - 1], pts[i]);
    if (d < bd) { bd = d; best = i; }
  }
  return best;
}

export const editorHolder: { current: EditController | null } = { current: null };
