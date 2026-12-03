import { api } from '../api/client';
import type { Dataset, LayerItem } from '../api/types';
import { flattenLayers, useStore } from './store';

export async function openProject(id: string) {
  const p = await api.getProject(id);
  useStore.getState().loadProject(p);
  if (p.has_recovery) {
    useStore.getState().openDialog('recovery', { projectId: id, at: p.autosave_at });
  }
}

export async function recoverProject(id: string) {
  const [p, rec] = await Promise.all([api.getProject(id), api.getRecovery(id)]);
  useStore.getState().loadProject(p, rec.state);
  useStore.getState().toast('success', `Recovered autosaved state from ${new Date(rec.autosave_at).toLocaleString()}. Save to keep it.`);
}

export async function saveProject() {
  const st = useStore.getState();
  if (!st.project) return;
  try {
    const r = await api.saveState(st.project.id, st.serialize());
    st.markSaved(r.updated_at);
    st.toast('success', 'Project saved');
  } catch (e) {
    st.toast('error', `Save failed: ${(e as Error).message}`);
  }
}

let autosaveTimer: ReturnType<typeof setTimeout> | null = null;
let lastAutosaved = '';

/** Debounced autosave into the project's recovery slot (never overwrites the saved state). */
export function startAutosave() {
  return useStore.subscribe((s, prev) => {
    if (!s.project || !s.dirty) return;
    if (s.layers === prev.layers && s.view === prev.view && s.bookmarks === prev.bookmarks && s.connections === prev.connections && s.layouts === prev.layouts && s.mapViews === prev.mapViews && s.displayCrs === prev.displayCrs && s.dirty === prev.dirty) return;
    if (autosaveTimer) clearTimeout(autosaveTimer);
    autosaveTimer = setTimeout(async () => {
      const st = useStore.getState();
      if (!st.project || !st.dirty) return;
      const doc = JSON.stringify(st.serialize());
      if (doc === lastAutosaved) return;
      try {
        const r = await api.autosave(st.project.id, st.serialize());
        lastAutosaved = doc;
        useStore.setState({ lastAutosaveAt: r.autosave_at });
      } catch { /* offline: keep trying on next change */ }
    }, 2500);
  });
}

export function zoomToDataset(ds: Dataset | undefined) {
  if (!ds?.bounds_wgs84) { useStore.getState().toast('info', 'Layer has no extent'); return; }
  useStore.getState().requestJump({ bounds: ds.bounds_wgs84 });
}

export function zoomToFullExtent() {
  const st = useStore.getState();
  let b: [number, number, number, number] | null = null;
  for (const l of flattenLayers(st.layers)) {
    const bb = l.datasetId ? st.datasets[l.datasetId]?.bounds_wgs84 : null;
    if (!bb) continue;
    b = b ? [Math.min(b[0], bb[0]), Math.min(b[1], bb[1]), Math.max(b[2], bb[2]), Math.max(b[3], bb[3])] : [...bb];
  }
  if (b) st.requestJump({ bounds: b });
  else st.requestJump({ view: { center: [0, 0], zoom: 1.5 } });
}

export async function refreshDatasets() {
  const st = useStore.getState();
  if (!st.project) return;
  const all = await api.listDatasets(st.project.id);
  for (const d of all) st.upsertDataset(d);
}

export function addDatasetsAsLayers(ds: Dataset[], zoom = true) {
  const st = useStore.getState();
  const mapable = ds.filter((d) => d.kind === 'raster' || d.kind === 'vector');
  for (const d of ds) st.upsertDataset(d);
  for (const d of mapable) st.addDatasetLayer(d);
  // attribute tables (no geometry) get a layer, so their table can be opened, but there is nothing to zoom to
  const zoomable = mapable.find((d) => d.kind === 'raster' || d.geometry_type !== 'None');
  if (zoom && zoomable) zoomToDataset(zoomable);
}

export function activeLayer(): LayerItem | undefined {
  const st = useStore.getState();
  return flattenLayers(st.layers).find((l) => l.id === st.activeLayerId);
}

export function startEditing(layer: LayerItem) {
  const st = useStore.getState();
  if (layer.kind !== 'vector' || !layer.datasetId) { st.toast('info', 'Only vector layers can be edited'); return; }
  const ds = st.datasets[layer.datasetId];
  st.setEdit({ layerId: layer.id, datasetId: layer.datasetId, mode: 'modify', snapping: true });
  st.setTool('edit');
  st.setActiveLayer(layer.id);
  if (ds?.data_status === 'raw') st.toast('warning', `Editing "${ds.name}". Edits are stored in the project database and logged; the original source file is never modified.`);
}

export function stopEditing() {
  const st = useStore.getState();
  st.setEdit(null);
  st.setTool('pan');
}
