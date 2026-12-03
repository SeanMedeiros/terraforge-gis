import { Map as MapLibreMap, ScaleControl, type Map as MLMap, type StyleSpecification } from 'maplibre-gl';
import { useEffect, useRef, useState } from 'react';
import type { MapPane } from '../api/types';
import { flattenLayers, paneLayers, useStore } from '../store/store';
import { installGeoSymbols } from './geoSymbols';
import { syncLayers } from './layerSync';
import { mapHolder } from './mapHolder';
import { linkedCamera, type Cam } from './paneSync';

const BLANK_STYLE: StyleSpecification = {
  version: 8,
  sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#eef0ec' } }],
};


const camera = (m: MLMap): Cam => {
  const c = m.getCenter();
  return { center: [c.lng, c.lat], zoom: m.getZoom(), bearing: m.getBearing(), pitch: m.getPitch() };
};

/**
 * An additional map view beside the main map. It shares the project's layers and styles but has its own
 * visible-layer list, and follows the main map according to its synchronisation mode. Editing, selection and
 * the measuring/identify tools stay on the main map.
 */
export function MapPaneView({ pane }: { pane: MapPane }) {
  const ref = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MLMap | null>(null);
  const [ready, setReady] = useState(false);
  const [hover, setHover] = useState(false);
  const [showLayers, setShowLayers] = useState(false);
  const [, setFrame] = useState(0);
  const layers = useStore((s) => s.layers);
  const datasets = useStore((s) => s.datasets);
  const tileVersion = useStore((s) => s.tileVersion);
  const cursor = useStore((s) => s.cursor);
  const update = useStore((s) => s.updateMapView);
  const remove = useStore((s) => s.removeMapView);
  const sync = pane.sync;

  /* ---------- init ---------- */
  useEffect(() => {
    if (!ref.current) return;
    const main = mapHolder.current;
    const own = pane.view ?? useStore.getState().view;
    const start = !main || pane.sync === 'independent' ? own : pane.sync === 'center' ? { ...own, center: camera(main).center } : camera(main);
    const map = new MapLibreMap({
      container: ref.current,
      style: BLANK_STYLE,
      center: start.center,
      zoom: start.zoom,
      bearing: start.bearing ?? 0,
      pitch: start.pitch ?? 0,
      boxZoom: false,
      attributionControl: { compact: true },
      maxPitch: 70,
      canvasContextAttributes: { preserveDrawingBuffer: true },
    });
    installGeoSymbols(map);
    map.addControl(new ScaleControl({ maxWidth: 110, unit: 'metric' }), 'bottom-left');
    mapRef.current = map;
    (window as unknown as { __tfPanes?: Record<string, MLMap> }).__tfPanes = { ...((window as unknown as { __tfPanes?: Record<string, MLMap> }).__tfPanes ?? {}), [pane.id]: map };
    map.on('load', () => setReady(true));
    map.on('mousemove', (e) => useStore.getState().setCursor({ lon: e.lngLat.lng, lat: e.lngLat.lat }));
    map.on('mouseout', () => useStore.getState().setCursor(null));
    map.on('move', () => setFrame((n) => n + 1));
    return () => {
      const w = window as unknown as { __tfPanes?: Record<string, MLMap> };
      if (w.__tfPanes) delete w.__tfPanes[pane.id];
      map.remove();
      mapRef.current = null;
    };
  }, [pane.id]); // eslint-disable-line react-hooks/exhaustive-deps

  /* ---------- layers (own visibility list) ---------- */
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    syncLayers(map, paneLayers(layers, pane), datasets, tileVersion);
  }, [layers, datasets, tileVersion, ready, pane.layerIds]); // eslint-disable-line react-hooks/exhaustive-deps

  /* ---------- synchronisation with the main map ---------- */
  useEffect(() => {
    const map = mapRef.current;
    const main = mapHolder.current;
    if (!map || !main || !ready) return;
    let applying = false; // this view is being moved from the main map
    let pushing = false; // the main map is being moved from this view
    const follow = () => {
      if (pushing) return;
      const cam = linkedCamera(sync, camera(main));
      if (!cam) return;
      applying = true;
      map.jumpTo(cam);
      applying = false;
    };
    const push = () => {
      if (applying) return;
      const cam = linkedCamera(sync, camera(map));
      if (!cam) return;
      pushing = true;
      main.jumpTo(cam);
      pushing = false;
    };
    const save = () => {
      if (sync !== 'linked') update(pane.id, { view: camera(map) }, false);
    };
    follow();
    main.on('move', follow);
    map.on('move', push);
    map.on('moveend', save);
    return () => { main.off('move', follow); map.off('move', push); map.off('moveend', save); };
  }, [sync, ready, pane.id, update]);

  const leaves = flattenLayers(layers);
  const on = new Set(pane.layerIds);
  const toggle = (id: string) => update(pane.id, { layerIds: on.has(id) ? pane.layerIds.filter((x) => x !== id) : [...pane.layerIds, id] });
  const map = mapRef.current;
  const cross = !hover && cursor && map && ready ? map.project([cursor.lon, cursor.lat]) : null;
  const size = map && ready ? { w: map.getContainer().clientWidth, h: map.getContainer().clientHeight } : null;
  const inside = cross && size && cross.x >= 0 && cross.y >= 0 && cross.x <= size.w && cross.y <= size.h;

  return (
    <div className="map-area map-pane" data-testid={`map-pane-${pane.name}`} onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      <div className="map-pane-bar">
        <input className="small" value={pane.name} onChange={(e) => update(pane.id, { name: e.target.value })} aria-label="View name" data-testid="pane-name" />
        <select className="small" value={pane.sync} onChange={(e) => update(pane.id, { sync: e.target.value as MapPane['sync'] })} data-testid="pane-sync"
          title="linked: same centre, scale and rotation as the main map · same centre: own scale · independent: own view">
          <option value="linked">linked</option>
          <option value="center">same centre</option>
          <option value="independent">independent</option>
        </select>
        <button className={showLayers ? 'btn small active' : 'btn small'} onClick={() => setShowLayers((v) => !v)} data-testid="pane-layers-btn">Layers ({pane.layerIds.filter((id) => leaves.some((l) => l.id === id)).length})</button>
        <button className="btn small" onClick={() => remove(pane.id)} title="Close this map view" aria-label="Close map view" data-testid="pane-close">×</button>
      </div>
      {showLayers && (
        <div className="map-pane-layers" data-testid="pane-layers">
          {leaves.length === 0 && <span className="muted small">The project has no layers.</span>}
          {leaves.map((l) => (
            <label key={l.id} className="check small">
              <input type="checkbox" checked={on.has(l.id)} onChange={() => toggle(l.id)} data-testid={`pane-layer-${l.name}`} /> {l.name}
            </label>
          ))}
          <span className="muted small">Order and styles follow the main layer list.</span>
        </div>
      )}
      <div className="map-pane-canvas">
        <div ref={ref} className="map" data-testid="pane-map" />
        {inside && <div className="pane-cursor" style={{ left: cross.x, top: cross.y }} data-testid="pane-cursor" />}
      </div>
    </div>
  );
}
