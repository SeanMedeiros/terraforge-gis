/** Lower-hemisphere stereographic projections (mirror of backend terraforge.geology.orientation.project). */

export type Projection = 'equal_area' | 'equal_angle';

const rad = (d: number) => (d * Math.PI) / 180;
const deg = (r: number) => (r * 180) / Math.PI;

/** (trend, plunge) -> unit-circle (x east, y north). */
export function projectLine(trend: number, plunge: number, kind: Projection): [number, number] {
  const half = rad(90 - plunge) / 2;
  const r = kind === 'equal_area' ? Math.SQRT2 * Math.sin(half) : Math.tan(half);
  return [r * Math.sin(rad(trend)), r * Math.cos(rad(trend))];
}

/** Direction cosines (north, east, down) -> (trend, plunge), lower hemisphere. */
export function vecToLine(v: [number, number, number]): [number, number] {
  let [n, e, d] = v;
  const l = Math.hypot(n, e, d);
  n /= l; e /= l; d /= l;
  if (d < 0) { n = -n; e = -e; d = -d; }
  const p = deg(Math.asin(Math.min(1, d)));
  let t = deg(Math.atan2(e, n));
  if (t < 0) t += 360;
  return [t, p];
}

/** Great circle of a plane (dip direction, dip) as projected points. */
export function greatCircle(dd: number, dip: number, kind: Projection, n = 61): [number, number][] {
  const s = [Math.cos(rad(dd - 90)), Math.sin(rad(dd - 90)), 0];
  const d = [Math.cos(rad(dip)) * Math.cos(rad(dd)), Math.cos(rad(dip)) * Math.sin(rad(dd)), Math.sin(rad(dip))];
  const out: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const a = rad((180 * i) / (n - 1));
    const v: [number, number, number] = [Math.cos(a) * s[0] + Math.sin(a) * d[0], Math.cos(a) * s[1] + Math.sin(a) * d[1], Math.cos(a) * s[2] + Math.sin(a) * d[2]];
    const [t, p] = vecToLine(v);
    out.push(projectLine(t, p, kind));
  }
  return out;
}

/** Small circle of given angular radius around a horizontal N-S axis (net graticule latitude lines). */
export function smallCircleNS(angle: number, kind: Projection, n = 61): [number, number][] {
  // points at angular distance `angle` from the north horizontal axis, lower hemisphere only
  const out: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const th = rad((180 * i) / (n - 1));
    const v: [number, number, number] = [Math.cos(rad(angle)), Math.sin(rad(angle)) * Math.cos(th), Math.sin(rad(angle)) * Math.sin(th)];
    const [t, p] = vecToLine(v);
    out.push(projectLine(t, p, kind));
  }
  return out;
}

// Sequential ramp for density bands (light → dark); band k = values between levels[k-1] and levels[k]
const BAND = ['#fff7d6', '#fee391', '#fec44f', '#fe9929', '#ec7014', '#cc4c02', '#993404', '#662506'];
export const bandColor = (k: number) => BAND[Math.min(BAND.length - 1, Math.max(0, k))];

/** Index of the band a value falls in: 0 below the first level (left unfilled), k ≥ 1 above levels[k-1]. */
export function bandOf(v: number, levels: number[]): number {
  let k = 0;
  while (k < levels.length && v >= levels[k]) k++;
  return k;
}

