import { api } from '../api/client';
import type { LayerItem, WmsInfoResult } from '../api/types';

const R = 6378137;
/** Web Mercator metres per pixel at MapLibre zoom 0 (512-pixel tiles). */
export const RES_Z0 = (2 * Math.PI * R) / 512;
/** Size (pixels) of the small map frame sent with a GetFeatureInfo query. */
export const FRAME_PX = 101;

/** A FRAME_PX x FRAME_PX EPSG:3857 map frame at the map's current resolution, centred on the clicked point, which is
 *  the centre pixel (i = j = 50). Querying a small north-up frame around the point, rather than the whole view,
 *  keeps the request independent of map rotation and pitch. */
export function featureInfoFrame(lng: number, lat: number, zoom: number, size = FRAME_PX) {
  const res = RES_Z0 / 2 ** zoom;
  const x = (R * lng * Math.PI) / 180;
  const y = R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
  const half = (size / 2) * res;
  const c = Math.floor(size / 2);
  return { bbox: [x - half, y - half, x + half, y + half], width: size, height: size, i: c, j: c, res };
}

/** The tile and the pixel in it under a point, on the Web Mercator tile grid at the zoom MapLibre would display for
 *  this tile size (clamped to the layer's zoom range); rows count from the north, pixels from the tile's top left. */
export function wmtsTilePixel(lng: number, lat: number, zoom: number, tileSize = 256, minzoom = 0, maxzoom = 22) {
  const z = Math.max(minzoom, Math.min(maxzoom, Math.round(zoom + Math.log2(512 / tileSize))));
  const x = (R * lng * Math.PI) / 180;
  const y = R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
  const world = tileSize * 2 ** z;
  const wx = ((x + Math.PI * R) / (2 * Math.PI * R)) * world;
  const wy = ((Math.PI * R - y) / (2 * Math.PI * R)) * world;
  const n = 2 ** z;
  const col = Math.min(n - 1, Math.max(0, Math.floor(wx / tileSize)));
  const row = Math.min(n - 1, Math.max(0, Math.floor(wy / tileSize)));
  const i = Math.min(tileSize - 1, Math.max(0, Math.floor(wx - col * tileSize)));
  const j = Math.min(tileSize - 1, Math.max(0, Math.floor(wy - row * tileSize)));
  return { z, x: col, y: row, i, j };
}

const isWmtsInfo = (info: unknown): info is { kind: 'wmts'; templates: Record<string, string> } =>
  !!info && (info as { kind?: string }).kind === 'wmts';

/** Layers to query: visible WMS layers with a known GetFeatureInfo endpoint (or added before endpoints were recorded),
 *  and visible WMTS layers whose capabilities offer GetFeatureInfo. */
export function queryableWms(layers: (LayerItem & { effectiveVisible?: boolean })[]): LayerItem[] {
  return layers.filter((l) => l.effectiveVisible !== false && (
    (l.kind === 'wms' && l.service?.layers && l.service.info !== null) || (l.kind === 'xyz' && isWmtsInfo(l.service?.info))));
}

/** Vector-tile layers to identify: visible layers of kind 'mvt'. */
export function queryableMvt(layers: (LayerItem & { effectiveVisible?: boolean })[]): LayerItem[] {
  return layers.filter((l) => l.effectiveVisible !== false && l.kind === 'mvt');
}

/** Features of rendered vector tiles around a screen point (the tiles are already in the browser: no request). */
export function mvtFeatureInfo(
  layers: LayerItem[], styleIds: (layerId: string) => string[],
  query: (ids: string[]) => { sourceLayer?: string; id?: string | number; geometry: { type: string }; properties: Record<string, unknown> | null }[],
): WmsInfoResult[] {
  return layers.map((l) => {
    const ids = styleIds(l.id);
    const seen = new Set<string>();
    const features: WmsInfoResult['features'] = [];
    for (const f of ids.length ? query(ids) : []) {
      const key = `${f.sourceLayer}|${f.id ?? JSON.stringify(f.properties)}`;
      if (seen.has(key)) continue;  // a polygon is rendered by its fill and its outline
      seen.add(key);
      features.push({ layer: f.sourceLayer ?? null, type: f.geometry.type, id: f.id ?? null, properties: f.properties ?? {} });
      if (features.length >= 20) break;
    }
    return { layer_id: l.id, layer_name: l.name, service: l.service?.origin?.title || (l.service ? new URL(l.service.url, 'http://x').host : ''),
      protocol: 'Vector tiles', format: 'rendered tiles (as drawn, possibly simplified at this zoom)', features };
  });
}

export async function queryWmsLayers(layers: LayerItem[], lng: number, lat: number, zoom: number): Promise<WmsInfoResult[]> {
  const f = featureInfoFrame(lng, lat, zoom);
  return Promise.all(layers.map(async (l): Promise<WmsInfoResult> => {
    const s = l.service!;
    const base = { layer_id: l.id, layer_name: l.name, service: s.origin?.title || new URL(s.url, window.location.href).host,
      protocol: isWmtsInfo(s.info) ? 'WMTS' : 'WMS' };
    try {
      if (isWmtsInfo(s.info)) {
        const t = wmtsTilePixel(lng, lat, zoom, s.tileSize ?? 256, s.minzoom ?? 0, s.maxzoom ?? 22);
        const r = await api.ogcWmtsFeatureInfo({ templates: s.info.templates, ...t, credential_id: s.credential_id ?? null });
        return { ...base, format: r.format, features: r.features, text: r.text };
      }
      const r = await api.ogcFeatureInfo({
        url: (s.info as { url?: string } | undefined)?.url ?? s.url, version: s.version === '1.1.1' ? '1.1.1' : '1.3.0', layers: s.layers, styles: s.styles ?? '',
        credential_id: s.credential_id ?? null,
        bbox: f.bbox, width: f.width, height: f.height, i: f.i, j: f.j, formats: (s.info as { formats?: string[] } | undefined)?.formats?.length ? (s.info as { formats: string[] }).formats : null,
      });
      return { ...base, format: r.format, features: r.features, text: r.text };
    } catch (e) {
      return { ...base, features: [], error: (e as Error).message };
    }
  }));
}
