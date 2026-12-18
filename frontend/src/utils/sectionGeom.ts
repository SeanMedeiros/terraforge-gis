/**
 * Section view geometry (pure). Section coordinates: chainage d (m, along A→A′) and elevation z (m).
 * The vertical exaggeration (VE) is applied ONLY here, for display: pixels per metre vertically = VE × pixels per metre
 * horizontally, exactly. Stored geometry (topography, interpretation) is always in true metres.
 */

export interface Frame {
  x0: number; y0: number; w: number; h: number; // plot rectangle (px)
  d0: number; d1: number; z0: number; z1: number; // data window (m); z0 = bottom, z1 = top
  sx: number; sz: number; ve: number; // px per metre horizontally / vertically
}

/** Drawing layout of a section (SVG user units): width, left/right/top margins, height of a grid profile strip. */
export const VW = 1500;
export const ML = 78;
export const MR = 78;
export const MT = 92;
export const PROF_H = 96;
/** Sections that can be drawn together in the comparison window. */
export const MAX_COMPARE = 4;
/** Sections in one fence diagram (the server's limit). */
export const MAX_FENCE = 12;
const MAX_COMPARE_PLOT_H = 520;

/**
 * One frame per section with the SAME horizontal scale, vertical exaggeration and elevation window, so that the
 * drawings can be compared directly. The scale is set by the longest section (or by the height limit).
 */
export function compareFrames(items: { length: number; profiles: number }[], z0: number, z1: number, ve: number): Frame[] {
  const Lmax = Math.max(...items.map((i) => i.length));
  if (!(Lmax > 0) || !(z1 > z0) || !(ve > 0)) throw new Error('Invalid comparison window');
  const s = Math.min((VW - ML - MR) / Lmax, MAX_COMPARE_PLOT_H / ((z1 - z0) * ve));
  return items.map((i) => ({
    x0: ML, y0: MT + i.profiles * PROF_H, w: i.length * s, h: (z1 - z0) * s * ve, d0: 0, d1: i.length, z0, z1, sx: s, sz: s * ve, ve,
  }));
}

/** Fit a data window into at most maxW × maxH px keeping sz = ve·sx exactly. */
export function fitFrame(length: number, zMin: number, zMax: number, ve: number, maxW: number, maxH: number, x0 = 0, y0 = 0): Frame {
  if (!(length > 0) || !(zMax > zMin) || !(ve > 0)) throw new Error('Invalid section window');
  const s = Math.min(maxW / length, maxH / ((zMax - zMin) * ve));
  return { x0, y0, w: length * s, h: (zMax - zMin) * s * ve, d0: 0, d1: length, z0: zMin, z1: zMax, sx: s, sz: s * ve, ve };
}

export const toX = (f: Frame, d: number) => f.x0 + (d - f.d0) * f.sx;
export const toY = (f: Frame, z: number) => f.y0 + (f.z1 - z) * f.sz;
export const fromX = (f: Frame, x: number) => f.d0 + (x - f.x0) / f.sx;
export const fromY = (f: Frame, y: number) => f.z1 - (y - f.y0) / f.sz;

/** 1-2-5 step close to span/target. */
export function niceStep(span: number, target = 6): number {
  if (!(span > 0)) return 1;
  const raw = span / target;
  const p = 10 ** Math.floor(Math.log10(raw));
  const m = raw / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}

export function ticks(min: number, max: number, target = 6): number[] {
  const st = niceStep(max - min, target);
  const out: number[] = [];
  for (let v = Math.ceil(min / st - 1e-9) * st; v <= max + 1e-9 * st; v += st) out.push(Math.abs(v) < st * 1e-9 ? 0 : +v.toFixed(10));
  return out;
}

/** Angle (degrees, sign kept) as drawn with vertical exaggeration. */
export function displayedAngle(deg: number, ve: number): number {
  if (Math.abs(deg) >= 90) return deg;
  return (Math.atan(ve * Math.tan((deg * Math.PI) / 180)) * 180) / Math.PI;
}

/**
 * Screen segment for an apparent dip symbol centred at (x, y): positive apparent dip = dipping towards A′
 * (down to the right on screen, y grows downward).
 */
export function dipSegment(x: number, y: number, apparentDip: number, ve: number, len: number): [number, number, number, number] {
  const a = (displayedAngle(apparentDip, ve) * Math.PI) / 180;
  const dx = (Math.cos(a) * len) / 2;
  const dy = (Math.sin(a) * len) / 2;
  return [x - dx, y - dy, x + dx, y + dy];
}

/** Split a sampled profile into runs of finite values (gaps are not bridged). */
export function runs(d: number[], z: (number | null)[]): [number, number][][] {
  const out: [number, number][][] = [];
  let cur: [number, number][] = [];
  d.forEach((dv, i) => {
    const zv = z[i];
    if (zv === null || zv === undefined || !Number.isFinite(zv)) {
      if (cur.length) out.push(cur);
      cur = [];
    } else cur.push([dv, zv]);
  });
  if (cur.length) out.push(cur);
  return out;
}

export function pathOf(f: Frame, pts: [number, number][], close = false): string {
  if (!pts.length) return '';
  const s = pts.map(([d, z], i) => `${i ? 'L' : 'M'}${toX(f, d).toFixed(2)},${toY(f, z).toFixed(2)}`).join('');
  return close ? `${s}Z` : s;
}

/** Linear interpolation of a sampled profile at chainage d (null in gaps or outside). */
export function profileAt(d: number[], z: (number | null)[], x: number): number | null {
  if (!d.length || x < d[0] || x > d[d.length - 1]) return null;
  let i = 0;
  while (i < d.length - 2 && d[i + 1] < x) i++;
  const za = z[i];
  const zb = i + 1 < z.length ? z[i + 1] : za;
  if (za === null || zb === null || za === undefined || zb === undefined) return null;
  if (d.length === 1 || d[i + 1] === d[i]) return za;
  const t = (x - d[i]) / (d[i + 1] - d[i]);
  return za + t * (zb - za);
}

/** Graphic scale bar length (m) that is ~1/5 of the section and a round number. */
export function scaleBarLength(length: number): number {
  return niceStep(length, 5);
}

/** Pad an automatic z range so the plot is at least minH px tall at the given width/VE. */
export function padZ(zMin: number, zMax: number, length: number, ve: number, plotW: number, minH: number): [number, number] {
  const h = ((zMax - zMin) * ve * plotW) / length;
  if (h >= minH) return [zMin, zMax];
  const need = (minH * length) / (ve * plotW);
  const mid = (zMin + zMax) / 2;
  return [mid - need / 2, mid + need / 2];
}

/** Squared distance from p to segment ab (px), for hit-testing. */
export function distToSegment(px: number, py: number, ax: number, ay: number, bx: number, by: number): number {
  const vx = bx - ax;
  const vy = by - ay;
  const L = vx * vx + vy * vy;
  const t = L ? Math.max(0, Math.min(1, ((px - ax) * vx + (py - ay) * vy) / L)) : 0;
  const qx = ax + t * vx - px;
  const qy = ay + t * vy - py;
  return Math.sqrt(qx * qx + qy * qy);
}
