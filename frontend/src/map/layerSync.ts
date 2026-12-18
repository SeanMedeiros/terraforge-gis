import type { LayerSpecification, Map as MLMap, SourceSpecification, FilterSpecification } from 'maplibre-gl';
import type { Dataset, LayerItem } from '../api/types';
import { colorExpression, filterToExpression } from './styleExpr';
import { faultLayers, patternLayer, structuralLayers } from './geoStyle';
import { zoomForScale } from '../utils/geo';
import { labelLayers } from './labels';

export const OVERLAY_PREFIX = 'ovl-';

/** Default colours of vector-tile source layers (distinguishable, colour-blind aware order). */
export const MVT_PALETTE = ['#0072b2', '#d55e00', '#009e73', '#cc79a7', '#e69f00', '#56b4e9', '#7f3c8d', '#3d6b20', '#b23a48', '#5e4fa2'];

type Built = { sourceId: string; source: SourceSpecification; layers: LayerSpecification[] };

const geomFilter = (types: string[]): FilterSpecification => ['in', ['geometry-type'], ['literal', types]] as FilterSpecification;

function combine(a: FilterSpecification, b: FilterSpecification | null): FilterSpecification {
  return b ? (['all', a, b] as FilterSpecification) : a;
}

/** Build MapLibre source + style layers for one project layer. Pure function. */
export function buildLayer(l: LayerItem, ds: Dataset | undefined, tileVersion: number): Built | null {
  const sid = `src-${l.id}`;
  if (l.kind === 'vector' && ds && l.vectorStyle) {
    const s = l.vectorStyle;
    const op = l.opacity;
    const f = filterToExpression(l.filter);
    const gt = ds.geometry_type ?? '';
    const hasPoly = gt.includes('Polygon') || gt.startsWith('Mixed');
    const hasLine = gt.includes('Line') || gt.startsWith('Mixed');
    const hasPoint = gt.includes('Point') || gt.startsWith('Mixed') || gt === 'None' || gt === '';
    const layers: LayerSpecification[] = [];
    const common = { source: sid, 'source-layer': 'features' } as const;
    const polyF = combine(geomFilter(['Polygon', 'MultiPolygon']), f);
    if (hasPoly) {
      layers.push({ id: `lyr-${l.id}-fill`, type: 'fill', ...common, filter: polyF,
        paint: { 'fill-color': colorExpression(s, 'fill') as never, 'fill-opacity': s.fillOpacity * op } });
      const pat = patternLayer(l.id, s, common, polyF, op);
      if (pat) layers.push(pat);
      layers.push({ id: `lyr-${l.id}-outline`, type: 'line', ...common, filter: polyF,
        paint: { 'line-color': colorExpression(s, 'stroke') as never, 'line-width': s.strokeWidth, 'line-opacity': op } });
    }
    if (hasLine) {
      if (s.mode === 'fault' && s.fault) layers.push(...faultLayers(l.id, s.fault, common, f, op));
      else layers.push({ id: `lyr-${l.id}-line`, type: 'line', ...common, filter: combine(geomFilter(['LineString', 'MultiLineString']), f),
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': s.mode === 'single' ? (colorExpression(s, 'stroke') as never) : (colorExpression(s, 'fill') as never), 'line-width': s.strokeWidth, 'line-opacity': op } });
    }
    if (hasPoint) {
      if (s.mode === 'structural' && s.structural) layers.push(...structuralLayers(l.id, s.structural, common, f, op));
      else layers.push({ id: `lyr-${l.id}-point`, type: 'circle', ...common, filter: combine(geomFilter(['Point', 'MultiPoint']), f),
        paint: { 'circle-color': colorExpression(s, 'fill') as never, 'circle-radius': s.pointRadius,
          'circle-stroke-color': s.stroke, 'circle-stroke-width': Math.max(0.5, s.strokeWidth), 'circle-opacity': op, 'circle-stroke-opacity': op } });
    }
    // Attribute labels, drawn above the layer's symbols
    const lat = ds.bounds_wgs84 ? (ds.bounds_wgs84[1] + ds.bounds_wgs84[3]) / 2 : 0;
    if (s.label?.field) {
      const lbl = labelLayers(l.id, s.label, common, f, { point: hasPoint && gt !== 'None', line: hasLine, poly: hasPoly }, s.mode === 'structural' ? 12 : s.pointRadius, op);
      if (s.label.maxScale) for (const ly of lbl) (ly as { minzoom?: number }).minzoom = Math.max(0, zoomForScale(lat, s.label.maxScale));
      layers.push(...lbl);
    }
    // Scale-dependent visibility (scale denominators converted at the layer's latitude)
    if (l.minScale || l.maxScale) {
      for (const ly of layers) {
        if (l.minScale) (ly as { minzoom?: number }).minzoom = Math.max((ly as { minzoom?: number }).minzoom ?? 0, zoomForScale(lat, l.minScale));
        if (l.maxScale) (ly as { maxzoom?: number }).maxzoom = Math.min(24, zoomForScale(lat, l.maxScale));
      }
    }
    return {
      sourceId: sid,
      source: { type: 'vector', tiles: [`${location.origin}/api/tiles/vector/${ds.id}/{z}/{x}/{y}.pbf?v=${tileVersion}`], minzoom: 0, maxzoom: 22 },
      layers,
    };
  }
  if (l.kind === 'raster' && ds && l.rasterStyle) {
    const r = l.rasterStyle;
    const p = new URLSearchParams({ bands: r.bands.join(','), vmin: r.vmin.join(','), vmax: r.vmax.join(','), cmap: r.cmap, resampling: r.resampling, v: String(tileVersion) });
    const b = ds.bounds_wgs84 ?? undefined;
    return {
      sourceId: sid,
      source: { type: 'raster', tiles: [`${location.origin}/api/tiles/raster/${ds.id}/{z}/{x}/{y}.png?${p}`], tileSize: 256, bounds: b, maxzoom: 22 },
      layers: [{ id: `lyr-${l.id}-raster`, type: 'raster', source: sid, paint: { 'raster-opacity': l.opacity, 'raster-resampling': r.resampling === 'nearest' ? 'nearest' : 'linear', 'raster-fade-duration': 0 } }],
    };
  }
  if (l.kind === 'mvt' && l.service) {
    let url = l.service.url;
    if (l.service.credential_id) url = proxiedTileUrl(l.service.credential_id, url);
    const layers: LayerSpecification[] = [];
    (l.service.vector_layers ?? []).forEach((vl, k) => {
      if (vl.visible === false) return;
      const color = vl.color ?? MVT_PALETTE[k % MVT_PALETTE.length];
      const geom = vl.geometry.length ? vl.geometry : ['point', 'line', 'polygon'];
      const common = { source: sid, 'source-layer': vl.id } as const;
      const base = `lyr-${l.id}-mvt${k}`;
      if (geom.includes('polygon')) {
        layers.push({ id: `${base}-fill`, type: 'fill', ...common, filter: geomFilter(['Polygon', 'MultiPolygon']), paint: { 'fill-color': color, 'fill-opacity': 0.35 * l.opacity } });
        layers.push({ id: `${base}-outline`, type: 'line', ...common, filter: geomFilter(['Polygon', 'MultiPolygon']), paint: { 'line-color': color, 'line-width': 1, 'line-opacity': l.opacity } });
      }
      if (geom.includes('line')) {
        layers.push({ id: `${base}-line`, type: 'line', ...common, filter: geomFilter(['LineString', 'MultiLineString']), paint: { 'line-color': color, 'line-width': 1.6, 'line-opacity': l.opacity } });
      }
      if (geom.includes('point')) {
        layers.push({ id: `${base}-point`, type: 'circle', ...common, filter: geomFilter(['Point', 'MultiPoint']), paint: { 'circle-color': color, 'circle-radius': 3.5, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 0.8, 'circle-opacity': l.opacity, 'circle-stroke-opacity': l.opacity } });
      }
    });
    return {
      sourceId: sid,
      source: {
        type: 'vector', tiles: [url], attribution: l.service.attribution,
        minzoom: l.service.minzoom ?? 0, maxzoom: l.service.maxzoom ?? 22,
        ...(validBounds(l.service.bounds) ? { bounds: l.service.bounds as [number, number, number, number] } : {}),
      },
      layers,
    };
  }
  if ((l.kind === 'xyz' || l.kind === 'wms') && l.service) {
    let url = l.service.url;
    if (l.kind === 'wms') {
      const v = l.service.version ?? '1.3.0';
      const crsKey = v === '1.3.0' ? 'CRS' : 'SRS';
      const params = new URLSearchParams({ SERVICE: 'WMS', REQUEST: 'GetMap', VERSION: v, LAYERS: l.service.layers ?? '', STYLES: l.service.styles ?? '',
        FORMAT: l.service.format ?? 'image/png', TRANSPARENT: 'true', WIDTH: '256', HEIGHT: '256', [crsKey]: 'EPSG:3857' });
      url = `${url}${url.includes('?') ? '&' : '?'}${params.toString()}&BBOX={bbox-epsg-3857}`;
    }
    if (url.startsWith('/api/')) {
      // Reprojected on this server (WMTS on a grid other than Web Mercator): same origin; the credential, if any, is
      // named and the server adds it to its own requests.
      url = `${location.origin}${url}${l.service.credential_id ? `&cred=${encodeURIComponent(l.service.credential_id)}` : ''}`;
    } else if (l.service.credential_id) url = proxiedTileUrl(l.service.credential_id, url);
    return {
      sourceId: sid,
      source: {
        type: 'raster', tiles: [url], tileSize: l.service.tileSize ?? 256, attribution: l.service.attribution,
        ...(l.service.minzoom != null ? { minzoom: l.service.minzoom } : {}),
        ...(l.service.maxzoom != null ? { maxzoom: l.service.maxzoom } : {}),
        ...(validBounds(l.service.bounds) ? { bounds: l.service.bounds as [number, number, number, number] } : {}),
      },
      layers: [{ id: `lyr-${l.id}-raster`, type: 'raster', source: sid, paint: { 'raster-opacity': l.opacity, 'raster-fade-duration': 0 } }],
    };
  }
  return null;
}

/** base64url without padding, of the UTF-8 bytes (what the server's proxy decodes). */
export function base64Url(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** Tile URL of an authenticated service: the server fills the template and adds the saved credential, so the secret
 *  never reaches the browser. MapLibre substitutes only the {z}/{x}/{y} of the path; the template travels encoded. */
export function proxiedTileUrl(credentialId: string, template: string): string {
  return `${location.origin}/api/ogc/proxy/${encodeURIComponent(credentialId)}/{z}/{x}/{y}?t=${base64Url(template)}`;
}

/** A WGS 84 [w, s, e, n] box MapLibre accepts as source bounds (tiles outside it are not requested). */
export function validBounds(b: number[] | null | undefined): boolean {
  return !!b && b.length === 4 && b.every(Number.isFinite) && b[0] < b[2] && b[1] < b[3] && b[0] >= -180 && b[2] <= 180 && b[1] >= -90 && b[3] <= 90;
}

const applied = new WeakMap<MLMap, Map<string, string>>();

/**
 * Reconcile the MapLibre style with the project layer list.
 * `ordered` is top-first. Layers whose spec changed are re-created; order is re-applied each call.
 */
export function syncLayers(
  map: MLMap,
  ordered: (LayerItem & { effectiveVisible: boolean })[],
  datasets: Record<string, Dataset>,
  tileVersion: Record<string, number>,
): void {
  // Called only after the map 'load' event. (isStyleLoaded() is not used as a guard: it is
  // false while any GeoJSON overlay source is still parsing, which would silently skip a sync.)
  let state = applied.get(map);
  if (!state) { state = new Map(); applied.set(map, state); }
  const wanted = new Set<string>();
  const bottomFirst = ordered.slice().reverse();
  for (const l of bottomFirst) {
    const ds = l.datasetId ? datasets[l.datasetId] : undefined;
    const built = buildLayer(l, ds, ds ? tileVersion[ds.id] ?? 0 : 0);
    if (!built) continue;
    wanted.add(l.id);
    const sig = JSON.stringify([built.source, built.layers]);
    if (state.get(l.id) !== sig) {
      removeOne(map, l.id);
      map.addSource(built.sourceId, built.source);
      for (const ly of built.layers) map.addLayer(ly);
      state.set(l.id, sig);
    }
    for (const ly of built.layers) {
      map.setLayoutProperty(ly.id, 'visibility', l.effectiveVisible ? 'visible' : 'none');
    }
  }
  for (const id of Array.from(state.keys())) {
    if (!wanted.has(id)) { removeOne(map, id); state.delete(id); }
  }
  // Re-apply order: bottom first -> each moved to top; overlays last.
  const styleLayers = map.getStyle().layers ?? [];
  for (const l of bottomFirst) {
    for (const sl of styleLayers) if (sl.id.startsWith(`lyr-${l.id}-`)) map.moveLayer(sl.id);
  }
  for (const sl of styleLayers) if (sl.id.startsWith(OVERLAY_PREFIX)) map.moveLayer(sl.id);
}

function removeOne(map: MLMap, layerId: string) {
  const style = map.getStyle();
  for (const sl of style.layers ?? []) if (sl.id.startsWith(`lyr-${layerId}-`)) map.removeLayer(sl.id);
  if (map.getSource(`src-${layerId}`)) map.removeSource(`src-${layerId}`);
}

export function styleLayerIds(map: MLMap, layerId: string): string[] {
  return (map.getStyle().layers ?? []).map((l) => l.id).filter((id) => id.startsWith(`lyr-${layerId}-`));
}
