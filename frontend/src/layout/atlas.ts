import type { LayoutAtlas, LayoutDoc } from '../api/types';

/**
 * Atlas: one page of a layout per feature of a coverage layer (map sheets, prospects, drill targets…). Each page is
 * the layout with its map frame centred on the feature and, in "fit" mode, at the scale that shows the feature with
 * a margin; `{field}` in the title, subtitle and notes is replaced by the feature's attribute values.
 */

export const MAX_ATLAS_PAGES = 200;
const R = 6378137;
const D2R = Math.PI / 180;

export type Bounds = [number, number, number, number]; // west, south, east, north (degrees)

/** Longitude/latitude bounding box of a GeoJSON geometry (null when empty). */
export function geometryBounds(g: GeoJSON.Geometry | null | undefined): Bounds | null {
  if (!g) return null;
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  const walk = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === 'number') {
      const [x, y] = c as number[];
      w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y);
    } else if (Array.isArray(c)) c.forEach(walk);
  };
  if (g.type === 'GeometryCollection') g.geometries.forEach((x) => { const b = geometryBounds(x); if (b) { walk([b[0], b[1]]); walk([b[2], b[3]]); } });
  else walk((g as { coordinates: unknown }).coordinates);
  return Number.isFinite(w) ? [w, s, e, n] : null;
}

const mercY = (lat: number) => R * Math.log(Math.tan(Math.PI / 4 + (lat * D2R) / 2));
const latFromMercY = (y: number) => (2 * Math.atan(Math.exp(y / R)) - Math.PI / 2) / D2R;

/** Next "nice" scale denominator at or above `den` (1, 1.25, 2, 2.5, 5 × 10^k), so the feature still fits. */
export function niceScaleUp(den: number): number {
  const e = 10 ** Math.floor(Math.log10(den));
  for (const m of [1, 1.25, 2, 2.5, 5, 10]) if (m * e >= den * (1 - 1e-12)) return m * e;
  return 10 * e;
}

/**
 * Centre and scale that show `b` inside a frame of `frameMm` with `marginPct` % added on every side. The layout's
 * scale is exact at the frame centre (Web Mercator rendering), so the extent is measured in Mercator metres times
 * cos(latitude of the centre), as the renderer does. A point feature (no extent) keeps `fallbackScale`.
 */
export function fitFrame(b: Bounds, frameMm: { w: number; h: number }, marginPct: number, round: boolean, fallbackScale: number): { center: [number, number]; scale: number } {
  const y0 = mercY(b[1]), y1 = mercY(b[3]);
  const cy = (y0 + y1) / 2;
  const center: [number, number] = [(b[0] + b[2]) / 2, latFromMercY(cy)];
  const k = Math.cos(center[1] * D2R);
  const f = 1 + (2 * marginPct) / 100;
  const sx = (R * (b[2] - b[0]) * D2R * k * f) / (frameMm.w / 1000);
  const sy = ((y1 - y0) * k * f) / (frameMm.h / 1000);
  const s = Math.max(sx, sy);
  if (!(s > 0)) return { center, scale: fallbackScale };
  return { center, scale: round ? niceScaleUp(s) : Math.ceil(s) };
}

/** `{field}` → attribute value (and `{page}`, `{pages}`); unknown names are left as typed. */
export function substitute(text: string, props: Record<string, unknown>, page: number, pages: number): string {
  return text.replace(/\{([^{}]+)\}/g, (m, k: string) => {
    if (k === 'page') return String(page);
    if (k === 'pages') return String(pages);
    if (!(k in props)) return m;
    const v = props[k];
    return v === null || v === undefined ? '' : String(v);
  });
}

export interface AtlasFeature { id: number; properties: Record<string, unknown>; geometry: GeoJSON.Geometry | null }

/** Order of the pages: by the sort field (numbers numerically, text naturally), then by feature id. */
export function sortFeatures(fs: AtlasFeature[], field: string | null | undefined): AtlasFeature[] {
  const coll = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  return [...fs].sort((a, b) => {
    if (field) {
      const x = a.properties[field], y = b.properties[field];
      if (x !== y) {
        if (x === null || x === undefined) return 1;
        if (y === null || y === undefined) return -1;
        const c = typeof x === 'number' && typeof y === 'number' ? x - y : coll.compare(String(x), String(y));
        if (c) return c;
      }
    }
    return a.id - b.id;
  });
}

/** The layout of one atlas page. */
export function atlasPage(L: LayoutDoc, a: LayoutAtlas, f: AtlasFeature, page: number, pages: number, frameMm: { w: number; h: number }): { doc: LayoutDoc; warning: string | null } {
  const b = geometryBounds(f.geometry);
  let warning: string | null = null;
  let center = L.center, scale = L.scale;
  if (!b) warning = `Feature ${f.id} has no geometry: page drawn at the layout's own view.`;
  else if (a.scaleMode === 'fit') ({ center, scale } = fitFrame(b, frameMm, a.margin, a.roundScale, L.scale));
  else center = fitFrame(b, frameMm, 0, false, L.scale).center;
  const sub = (t: string) => substitute(t, f.properties, page, pages);
  return { doc: { ...L, center, scale, title: sub(L.title), subtitle: sub(L.subtitle), notes: sub(L.notes) }, warning };
}
