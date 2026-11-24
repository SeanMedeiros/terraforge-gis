import { Geodesic } from 'geographiclib-geodesic';

/** MapLibre uses 512-px tiles: ground resolution (m/px) at a latitude and zoom. */
export const EARTH_CIRCUMFERENCE = 2 * Math.PI * 6378137;

export function metersPerPixel(lat: number, zoom: number): number {
  return (EARTH_CIRCUMFERENCE * Math.cos((lat * Math.PI) / 180)) / (512 * 2 ** zoom);
}

/** Nominal map scale denominator for a CSS pixel of 0.28 mm (OGC standardized rendering pixel). */
export const OGC_PIXEL_M = 0.00028;

export function scaleDenominator(lat: number, zoom: number, pixelM = OGC_PIXEL_M): number {
  return metersPerPixel(lat, zoom) / pixelM;
}

export function zoomForScale(lat: number, denominator: number, pixelM = OGC_PIXEL_M): number {
  const mpp = denominator * pixelM;
  return Math.log2((EARTH_CIRCUMFERENCE * Math.cos((lat * Math.PI) / 180)) / (512 * mpp));
}

/** Geodesic (WGS84 ellipsoid, Karney 2013) length of a polyline of [lon, lat] vertices, in metres. */
export function geodesicLength(coords: [number, number][]): number {
  let total = 0;
  for (let i = 1; i < coords.length; i++) {
    const [lon1, lat1] = coords[i - 1];
    const [lon2, lat2] = coords[i];
    const r = Geodesic.WGS84.Inverse(lat1, lon1, lat2, lon2);
    total += r.s12 ?? 0;
  }
  return total;
}

/** Geodesic area (m²) and perimeter (m) of a ring of [lon, lat] vertices (ring need not be closed). */
export function geodesicArea(ring: [number, number][]): { area: number; perimeter: number } {
  const poly = Geodesic.WGS84.Polygon(false);
  const pts = ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1]
    ? ring.slice(0, -1) : ring;
  for (const [lon, lat] of pts) poly.AddPoint(lat, lon);
  const r = poly.Compute(false, true);
  return { area: Math.abs(r.area ?? 0), perimeter: r.perimeter };
}

export function formatLength(m: number): string {
  if (m >= 10000) return `${(m / 1000).toFixed(2)} km`;
  if (m >= 1000) return `${(m / 1000).toFixed(3)} km`;
  return `${m.toFixed(2)} m`;
}

export function formatArea(m2: number): string {
  if (m2 >= 1e6) return `${(m2 / 1e6).toFixed(4)} km²`;
  if (m2 >= 1e4) return `${(m2 / 1e4).toFixed(3)} ha`;
  return `${m2.toFixed(1)} m²`;
}

export function toDMS(value: number, isLat: boolean): string {
  const hemi = isLat ? (value < 0 ? 'S' : 'N') : value < 0 ? 'W' : 'E';
  const a = Math.abs(value);
  let d = Math.floor(a);
  let m = Math.floor((a - d) * 60);
  let s = (a - d - m / 60) * 3600;
  if (s >= 59.995) { s = 0; m += 1; }
  if (m >= 60) { m = 0; d += 1; }
  return `${d}°${String(m).padStart(2, '0')}′${s.toFixed(2).padStart(5, '0')}″${hemi}`;
}

export function formatScale(den: number): string {
  const r = den > 1000 ? Math.round(den / 10) * 10 : Math.round(den);
  return `1:${r.toLocaleString('en-US')}`;
}

/** Distance in pixels from point p to segment ab. */
export function pointSegmentDistance(p: [number, number], a: [number, number], b: [number, number]): number {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const l2 = dx * dx + dy * dy;
  let t = l2 === 0 ? 0 : ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
}
