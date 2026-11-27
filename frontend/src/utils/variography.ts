/** Variogram model evaluation — mirrors terraforge.geology.variography (same rotation convention). Pure functions. */

export type StructureType = 'spherical' | 'exponential' | 'gaussian';
export type VStructure = { type: StructureType; sill: number; ranges: [number, number, number] };
export type VModel = { nugget: number; structures: VStructure[]; azimuth: number; dip: number; rake: number };
type V3 = [number, number, number];

const rad = (d: number) => (d * Math.PI) / 180;
const cross = (a: V3, b: V3): V3 => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

/** Unit vector (east, north, up) of an azimuth (clockwise from north) and a dip (positive down). */
export function directionVector(azimuth: number, dip: number): V3 {
  const a = rad(azimuth), d = rad(dip);
  return [Math.sin(a) * Math.cos(d), Math.cos(a) * Math.cos(d), -Math.sin(d)];
}

/** Downward-pointing (azimuth, dip) of a vector. */
export function vectorToDirection(v: V3): { azimuth: number; dip: number } {
  const n = Math.hypot(...v);
  let u = v.map((x) => x / n) as V3;
  if (u[2] > 0) u = u.map((x) => -x) as V3;
  const dip = (Math.asin(Math.max(-1, Math.min(1, -u[2]))) * 180) / Math.PI;
  const az = (((Math.atan2(u[0], u[1]) * 180) / Math.PI) % 360 + 360) % 360;
  return { azimuth: az, dip };
}

/** Rows: major, semi-major and minor axis unit vectors. */
export function axes(azimuth: number, dip: number, rake: number): [V3, V3, V3] {
  const u1 = directionVector(azimuth, dip);
  const s0 = directionVector(azimuth + 90, 0);
  const n0 = cross(u1, s0);
  const t = rad(rake);
  const u2 = s0.map((x, i) => Math.cos(t) * x + Math.sin(t) * n0[i]) as V3;
  return [u1, u2, cross(u2, u1)];
}

export function unitStructure(type: StructureType, r: number): number {
  if (type === 'spherical') { const q = Math.min(r, 1); return 1.5 * q - 0.5 * q ** 3; }
  if (type === 'exponential') return 1 - Math.exp(-3 * r);
  return 1 - Math.exp(-3 * r * r);
}

export const totalSill = (m: VModel) => m.nugget + m.structures.reduce((s, x) => s + x.sill, 0);

export function gammaVec(m: VModel, h: V3): number {
  const R = axes(m.azimuth, m.dip, m.rake);
  const loc = R.map((u) => dot(u, h));
  let g = Math.hypot(...h) > 1e-12 ? m.nugget : 0;
  for (const s of m.structures) {
    const r = Math.sqrt(loc.reduce((acc, c, i) => acc + (c / s.ranges[i]) ** 2, 0));
    g += s.sill * unitStructure(s.type, r);
  }
  return g;
}

export function gammaAlong(m: VModel, azimuth: number, dip: number, dist: number): number {
  const u = directionVector(azimuth, dip);
  return gammaVec(m, u.map((x) => x * dist) as V3);
}

/** Range of one structure in direction u (distance at which its anisotropic distance is 1). */
export function rangeIn(s: VStructure, R: [V3, V3, V3], u: V3): number {
  const q = Math.sqrt(R.reduce((acc, ax, i) => acc + (dot(ax, u) / s.ranges[i]) ** 2, 0));
  return 1 / q;
}

/** Range ellipse of a structure in the plane spanned by unit vectors pu, pv: points (along pu, along pv). */
export function rangeEllipse(m: VModel, k: number, pu: V3, pv: V3, n = 72): [number, number][] {
  const R = axes(m.azimuth, m.dip, m.rake);
  const s = m.structures[k];
  const out: [number, number][] = [];
  for (let i = 0; i <= n; i++) {
    const t = (2 * Math.PI * i) / n;
    const u = pu.map((x, j) => Math.cos(t) * x + Math.sin(t) * pv[j]) as V3;
    const r = rangeIn(s, R, u);
    out.push([r * Math.cos(t), r * Math.sin(t)]);
  }
  return out;
}

/** Unit vectors spanning a named variogram-map plane (same names as the API). */
export function planeAxes(plane: string, m: VModel): [V3, V3] {
  if (plane === 'horizontal') return [[1, 0, 0], [0, 1, 0]];
  if (plane === 'vertical_ns') return [[0, 1, 0], [0, 0, 1]];
  if (plane === 'vertical_ew') return [[1, 0, 0], [0, 0, 1]];
  const R = axes(m.azimuth, m.dip, m.rake);
  const pick: Record<string, [number, number]> = { major_semi: [1, 0], major_minor: [0, 2], semi_minor: [1, 2] };
  const [a, b] = pick[plane] ?? [1, 0];
  return [R[a], R[b]];
}
