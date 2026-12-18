import { Map as MapLibreMap, ScaleControl, setWorkerUrl, type GeoJSONSource, type Map as MLMap, type MapMouseEvent, type StyleSpecification } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import maplibreWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { mvtFeatureInfo, queryableMvt, queryableWms, queryWmsLayers } from './featureInfo';
import { effectiveLayers, useStore } from '../store/store';
import { formatArea, formatLength, geodesicArea, geodesicLength, metersPerPixel } from '../utils/geo';
import { EDIT_SOURCE, EditController, editorHolder } from './editor';
import { styleLayerIds, syncLayers } from './layerSync';
import { installGeoSymbols } from './geoSymbols';
import { mapHolder, extentHistory } from './mapHolder';
import { sectionOverlay } from './sectionOverlay';

// MapLibre 6 runs its worker from a separate module; let Vite emit it and point MapLibre at it.
setWorkerUrl(maplibreWorkerUrl);

const BLANK_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#eef0ec' } }],
};

const EMPTY_FC: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] };

function addOverlays(map: MLMap) {
  map.addSource('ovl-measure', { type: 'geojson', data: EMPTY_FC });
  map.addLayer({ id: 'ovl-measure-fill', type: 'fill', source: 'ovl-measure', filter: ['==', ['geometry-type'], 'Polygon'], paint: { 'fill-color': '#d9480f', 'fill-opacity': 0.12 } });
  map.addLayer({ id: 'ovl-measure-line', type: 'line', source: 'ovl-measure', filter: ['!=', ['geometry-type'], 'Point'], paint: { 'line-color': '#d9480f', 'line-width': 2, 'line-dasharray': [3, 2] } });
  map.addLayer({ id: 'ovl-measure-pt', type: 'circle', source: 'ovl-measure', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-radius': 4, 'circle-color': '#fff', 'circle-stroke-color': '#d9480f', 'circle-stroke-width': 2 } });
  map.addSource(EDIT_SOURCE, { type: 'geojson', data: EMPTY_FC });
  map.addLayer({ id: 'ovl-edit-poly', type: 'fill', source: EDIT_SOURCE, filter: ['==', ['get', 'role'], 'sketch-poly'], paint: { 'fill-color': '#1c7ed6', 'fill-opacity': 0.15 } });
  map.addLayer({ id: 'ovl-edit-line', type: 'line', source: EDIT_SOURCE, filter: ['==', ['get', 'role'], 'sketch-line'], paint: { 'line-color': '#1c7ed6', 'line-width': 2 } });
  map.addLayer({ id: 'ovl-edit-mid', type: 'circle', source: EDIT_SOURCE, filter: ['==', ['get', 'role'], 'mid'], paint: { 'circle-radius': 3.5, 'circle-color': '#fff', 'circle-stroke-color': '#1c7ed6', 'circle-stroke-width': 1, 'circle-opacity': 0.8 } });
  map.addLayer({ id: 'ovl-edit-vertex', type: 'circle', source: EDIT_SOURCE, filter: ['==', ['get', 'role'], 'vertex'], paint: { 'circle-radius': 5, 'circle-color': '#1c7ed6', 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
  map.addLayer({ id: 'ovl-edit-snap', type: 'circle', source: EDIT_SOURCE, filter: ['==', ['get', 'role'], 'snap'], paint: { 'circle-radius': 8, 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': '#e8590c', 'circle-stroke-width': 2 } });
  map.addSource('ovl-sections', { type: 'geojson', data: EMPTY_FC });
  map.addLayer({ id: 'ovl-sections-corridor', type: 'fill', source: 'ovl-sections', filter: ['==', ['get', 'role'], 'corridor'], paint: { 'fill-color': '#5f3dc4', 'fill-opacity': 0.12 } });
  map.addLayer({ id: 'ovl-sections-corridor-edge', type: 'line', source: 'ovl-sections', filter: ['==', ['get', 'role'], 'corridor'], paint: { 'line-color': '#7950f2', 'line-width': 1, 'line-dasharray': [2, 2] } });
  map.addLayer({ id: 'ovl-sections-line', type: 'line', source: 'ovl-sections', filter: ['==', ['get', 'role'], 'line'], paint: { 'line-color': '#5f3dc4', 'line-width': 2.5 } });
  map.addLayer({ id: 'ovl-sections-end', type: 'circle', source: 'ovl-sections', filter: ['==', ['get', 'role'], 'end'], paint: { 'circle-radius': 4, 'circle-color': '#5f3dc4', 'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
  map.addSource('ovl-identify', { type: 'geojson', data: EMPTY_FC });
  map.addLayer({ id: 'ovl-identify-pt', type: 'circle', source: 'ovl-identify', paint: { 'circle-radius': 6, 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-color': '#c2255c', 'circle-stroke-width': 2 } });
}

export interface MeasureResult { kind: 'line' | 'area'; text: string; detail: string }

export function MapView() {
  const ref = useRef<HTMLDivElement>(null);
  const [ready, setReady] = useState(false);
  const [measure, setMeasure] = useState<MeasureResult | null>(null);
  const [box, setBox] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const measurePts = useRef<[number, number][]>([]);
  const measureDone = useRef(false);

  const layers = useStore((s) => s.layers);
  const datasets = useStore((s) => s.datasets);
  const tileVersion = useStore((s) => s.tileVersion);
  const selection = useStore((s) => s.selection);
  const tool = useStore((s) => s.tool);
  const edit = useStore((s) => s.edit);
  const jump = useStore((s) => s.jumpRequest);

  /* ---------- init ---------- */
  useEffect(() => {
    if (!ref.current) return;
    const v = useStore.getState().view;
    const map = new MapLibreMap({
      container: ref.current,
      style: BLANK_STYLE,
      center: v.center,
      zoom: v.zoom,
      bearing: v.bearing,
      pitch: v.pitch,
      boxZoom: false,
      attributionControl: { compact: true },
      maxPitch: 70,
      canvasContextAttributes: { preserveDrawingBuffer: true },
    });
    installGeoSymbols(map);
    map.addControl(new ScaleControl({ maxWidth: 140, unit: 'metric' }), 'bottom-left');
    mapHolder.current = map;
    // Exposed for automated end-to-end tests and console diagnostics.
    (window as unknown as { __tfMap?: MLMap }).__tfMap = map;
    map.on('load', () => {
      addOverlays(map);
      editorHolder.current = new EditController(map);
      setReady(true);
    });
    map.on('moveend', () => {
      const c = map.getCenter();
      const view = { center: [c.lng, c.lat] as [number, number], zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch() };
      useStore.getState().setView(view);
      const b = map.getBounds();
      useStore.setState({ viewBounds: [Math.max(-180, b.getWest()), Math.max(-85.05, b.getSouth()), Math.min(180, b.getEast()), Math.min(85.05, b.getNorth())] });
      extentHistory.push(view);
      if (useStore.getState().edit) void editorHolder.current?.refreshSnapCache();
    });
    map.on('mousemove', (e: MapMouseEvent) => useStore.getState().setCursor({ lon: e.lngLat.lng, lat: e.lngLat.lat }));
    map.on('mouseout', () => useStore.getState().setCursor(null));
    map.on('error', (e: { error?: unknown }) => {
      const msg = (e.error as Error | undefined)?.message ?? '';
      if (msg && !msg.includes('AbortError')) console.warn('Map error', msg);
    });
    return () => {
      map.remove();
      mapHolder.current = null;
      editorHolder.current = null;
    };
  }, []);

  /* ---------- layer sync ---------- */
  useEffect(() => {
    const map = mapHolder.current;
    if (!map || !ready) return;
    syncLayers(map, effectiveLayers(layers), datasets, tileVersion);
  }, [layers, datasets, tileVersion, ready]);

  /* ---------- selection highlight (feature-state) ---------- */
  const prevSel = useRef<{ src: string; ids: number[] } | null>(null);
  useEffect(() => {
    const map = mapHolder.current;
    if (!map || !ready) return;
    const apply = () => {
      if (prevSel.current && map.getSource(prevSel.current.src)) {
        for (const id of prevSel.current.ids) map.setFeatureState({ source: prevSel.current.src, sourceLayer: 'features', id }, { selected: false });
      }
      prevSel.current = null;
      if (selection && map.getSource(`src-${selection.layerId}`)) {
        const src = `src-${selection.layerId}`;
        for (const id of selection.ids) map.setFeatureState({ source: src, sourceLayer: 'features', id }, { selected: true });
        prevSel.current = { src, ids: selection.ids };
      }
    };
    apply();
    map.on('sourcedata', apply);
    return () => { map.off('sourcedata', apply); };
  }, [selection, ready, layers, tileVersion]);

  /* ---------- jump requests ---------- */
  useEffect(() => {
    const map = mapHolder.current;
    if (!map || !jump) return;
    if (jump.bounds) {
      const [a, b, c, d] = jump.bounds;
      if (a === c && b === d) map.jumpTo({ center: [a, b], zoom: Math.max(map.getZoom(), 14) });
      else map.fitBounds([[a, b], [c, d]], { padding: 40, duration: 0, maxZoom: 18 });
    } else if (jump.view) {
      map.jumpTo(jump.view);
    }
  }, [jump]);

  /* ---------- tool handling ---------- */
  useEffect(() => {
    const map = mapHolder.current;
    if (!map || !ready) return;
    const canvas = map.getCanvas();
    canvas.style.cursor = tool === 'pan' ? '' : 'crosshair';
    const measureSrc = () => map.getSource('ovl-measure') as GeoJSONSource;
    const editing = !!edit && edit.mode !== 'idle';
    const drawing = tool.startsWith('measure') || tool === 'section-line';
    if (drawing || editing) map.doubleClickZoom.disable();
    else map.doubleClickZoom.enable();

    const drawMeasure = (hover?: [number, number]) => {
      const pts = hover && !measureDone.current ? [...measurePts.current, hover] : measurePts.current;
      const feats: GeoJSON.Feature[] = pts.map((p) => ({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: p } }));
      if (tool === 'measure-area' && pts.length >= 3) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [[...pts, pts[0]]] } });
      else if (pts.length >= 2) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: pts } });
      measureSrc()?.setData({ type: 'FeatureCollection', features: feats });
      if ((tool === 'measure-line' || tool === 'section-line') && pts.length >= 2) {
        const segs = geodesicLength(pts.slice(-2));
        setMeasure({ kind: 'line', text: formatLength(geodesicLength(pts)), detail: `${pts.length - 1} segment(s); last ${formatLength(segs)} · geodesic, WGS84 ellipsoid` });
      } else if (tool === 'measure-area' && pts.length >= 3) {
        const r = geodesicArea(pts);
        setMeasure({ kind: 'area', text: formatArea(r.area), detail: `perimeter ${formatLength(r.perimeter)} · geodesic, WGS84 ellipsoid` });
      }
    };

    const onClick = async (e: MapMouseEvent) => {
      const st = useStore.getState();
      if (editing) { await editorHolder.current?.onClick(e); return; }
      if (tool === 'identify') {
        const visible = effectiveLayers(st.layers).filter((l) => l.effectiveVisible);
        const ids = visible.filter((l) => l.datasetId).map((l) => l.datasetId!) as string[];
        const wms = queryableWms(visible);
        const vt = queryableMvt(visible);
        if (!st.project || (!ids.length && !wms.length && !vt.length)) return;
        const tol = metersPerPixel(e.lngLat.lat, map.getZoom()) * 5;
        (map.getSource('ovl-identify') as GeoJSONSource).setData({ type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [e.lngLat.lng, e.lngLat.lat] } }] });
        try {
          const [r, w] = await Promise.all([
            ids.length ? api.identify(st.project.id, e.lngLat.lng, e.lngLat.lat, tol, ids) : Promise.resolve({ results: [] }),
            wms.length ? queryWmsLayers(wms, e.lngLat.lng, e.lngLat.lat, map.getZoom()) : Promise.resolve([]),
          ]);
          const box: [[number, number], [number, number]] = [[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]];
          const v = vt.length ? mvtFeatureInfo(vt, (id) => styleLayerIds(map, id), (layers) => map.queryRenderedFeatures(box, { layers }) as never) : [];
          st.openDialog('identify', { lon: e.lngLat.lng, lat: e.lngLat.lat, results: r.results, wms: [...w, ...v] });
          const first = r.results.find((x) => x.kind === 'vector');
          if (first) {
            const layer = effectiveLayers(st.layers).find((l) => l.datasetId === first.dataset_id);
            if (layer) st.setSelection({ layerId: layer.id, ids: [first.feature_id!] });
          }
        } catch (err) { st.toast('error', (err as Error).message); }
      } else if (tool === 'measure-line' || tool === 'measure-area' || tool === 'section-line') {
        if (measureDone.current) { measurePts.current = []; measureDone.current = false; setMeasure(null); }
        measurePts.current.push([e.lngLat.lng, e.lngLat.lat]);
        drawMeasure();
      } else if (tool === 'select') {
        const lid = st.activeLayerId;
        if (!lid) { st.toast('info', 'Select a vector layer in the Layers panel first'); return; }
        const hits = map.queryRenderedFeatures([[e.point.x - 3, e.point.y - 3], [e.point.x + 3, e.point.y + 3]], { layers: styleLayerIds(map, lid) });
        const ids = [...new Set(hits.map((h) => Number(h.id)))];
        const add = e.originalEvent.shiftKey && st.selection?.layerId === lid ? st.selection.ids : [];
        st.setSelection(ids.length || add.length ? { layerId: lid, ids: [...new Set([...add, ...ids])] } : null);
      }
    };
    const onDbl = async (e: MapMouseEvent) => {
      if (editing && edit?.mode === 'add') { e.preventDefault(); await editorHolder.current?.finishSketch(); return; }
      if (tool.startsWith('measure')) { e.preventDefault(); measureDone.current = true; drawMeasure(); }
      if (tool === 'section-line') {
        e.preventDefault();
        // the double-click also registered a click: drop the duplicate last vertex
        const pts = measurePts.current.filter((p, i, a) => i === 0 || p[0] !== a[i - 1][0] || p[1] !== a[i - 1][1]);
        measureDone.current = true;
        drawMeasure();
        if (pts.length >= 2) useStore.getState().openDialog('section-new', { line: pts });
        else useStore.getState().toast('info', 'A section line needs at least two points');
      }
    };
    const onMove = (e: MapMouseEvent) => {
      if (editing) { editorHolder.current?.onMove(e); return; }
      if (drawing && measurePts.current.length && !measureDone.current) drawMeasure([e.lngLat.lng, e.lngLat.lat]);
    };
    let boxStart: { x: number; y: number } | null = null;
    const onDown = (e: MapMouseEvent) => {
      if (editing) { if (editorHolder.current?.onMouseDown(e)) e.preventDefault(); return; }
      if (tool === 'select' && e.originalEvent.button === 0 && !e.originalEvent.shiftKey) {
        boxStart = { x: e.point.x, y: e.point.y };
        map.dragPan.disable();
      }
    };
    const onBoxMove = (e: MapMouseEvent) => {
      if (boxStart) setBox({ x0: boxStart.x, y0: boxStart.y, x1: e.point.x, y1: e.point.y });
    };
    const onUp = async (e: MapMouseEvent) => {
      if (editing) { editorHolder.current?.onMouseUp(); return; }
      if (!boxStart) return;
      const s0 = boxStart;
      boxStart = null;
      map.dragPan.enable();
      setBox(null);
      if (Math.abs(e.point.x - s0.x) < 4 && Math.abs(e.point.y - s0.y) < 4) return;
      const st = useStore.getState();
      const lid = st.activeLayerId;
      const layer = lid ? effectiveLayers(st.layers).find((l) => l.id === lid) : undefined;
      if (!layer || layer.kind !== 'vector' || !layer.datasetId) { st.toast('info', 'Select a vector layer in the Layers panel first'); return; }
      const a = map.unproject([s0.x, s0.y]);
      const b = map.unproject([e.point.x, e.point.y]);
      const c = map.unproject([s0.x, e.point.y]);
      const d = map.unproject([e.point.x, s0.y]);
      const ring: [number, number][] = [[a.lng, a.lat], [c.lng, c.lat], [b.lng, b.lat], [d.lng, d.lat], [a.lng, a.lat]];
      try {
        const r = await api.select(layer.datasetId, { type: 'Polygon', coordinates: [ring] });
        st.setSelection(r.ids.length ? { layerId: layer.id, ids: r.ids } : null);
        st.toast('info', `${r.ids.length} feature(s) selected`);
      } catch (err) { st.toast('error', (err as Error).message); }
    };
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.target as HTMLElement)?.closest('input, textarea, select')) return;
      if (ev.key === 'Escape') {
        measurePts.current = []; measureDone.current = false; setMeasure(null);
        measureSrc()?.setData(EMPTY_FC);
        editorHolder.current?.cancel();
      } else if (editing && ev.key === 'Enter') void editorHolder.current?.finishSketch();
      else if (editing && ev.key === 'Backspace') editorHolder.current?.removeLastVertex();
      else if (editing && ev.key === 'Delete') void editorHolder.current?.deleteSelected();
    };
    if (!drawing) { measurePts.current = []; measureDone.current = false; measureSrc()?.setData(EMPTY_FC); setMeasure(null); }
    if (tool !== 'identify') (map.getSource('ovl-identify') as GeoJSONSource | undefined)?.setData(EMPTY_FC);
    map.on('click', onClick);
    map.on('dblclick', onDbl);
    map.on('mousemove', onMove);
    map.on('mousemove', onBoxMove);
    map.on('mousedown', onDown);
    map.on('mouseup', onUp);
    window.addEventListener('keydown', onKey);
    return () => {
      map.off('click', onClick);
      map.off('dblclick', onDbl);
      map.off('mousemove', onMove);
      map.off('mousemove', onBoxMove);
      map.off('mousedown', onDown);
      map.off('mouseup', onUp);
      window.removeEventListener('keydown', onKey);
    };
  }, [tool, edit, ready]);

  const sections = useStore((s) => s.sections);
  useEffect(() => {
    if (!ready || !mapHolder.current) return;
    return sectionOverlay(mapHolder.current, sections);
  }, [sections, ready]);

  useEffect(() => {
    if (!edit) editorHolder.current?.cancel();
    else void editorHolder.current?.refreshSnapCache();
  }, [edit?.datasetId, edit?.mode, edit]);

  return (
    <div className="map-wrap">
      <div ref={ref} className="map" data-testid="map" />
      {box && (
        <div className="select-box" style={{ left: Math.min(box.x0, box.x1), top: Math.min(box.y0, box.y1), width: Math.abs(box.x1 - box.x0), height: Math.abs(box.y1 - box.y0) }} />
      )}
      {measure && (
        <div className="measure-panel" data-testid="measure-result">
          <div className="measure-value">{measure.text}</div>
          <div className="measure-detail">{measure.detail}</div>
          <div className="measure-hint">{tool === 'section-line' ? 'Section line A→A′: click vertices, double-click to finish · Esc to clear' : 'Double-click to finish · Esc to clear'}</div>
        </div>
      )}
    </div>
  );
}
