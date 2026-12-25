/** Text forms of a TDEM system description (loop polygon, waveform) and checks that mirror the server's. */

export type Pt = [number, number];

const nums = (line: string) => line.split(/[,;\s]+/).filter(Boolean).map(Number);

/** "x, y" per line (m, relative to the loop centre) → vertices; throws on bad input. */
export function parseVertices(text: string): Pt[] {
  const v = text.split(/\n/).map((l) => l.trim()).filter(Boolean).map((l) => {
    const n = nums(l);
    if (n.length !== 2 || n.some((x) => !Number.isFinite(x))) throw new Error(`"${l}": expected x, y`);
    return [n[0], n[1]] as Pt;
  });
  if (v.length < 3) throw new Error('At least 3 vertices');
  if (polygonArea(v) <= 0) throw new Error('The vertices enclose no area');
  return v;
}

export function polygonArea(v: Pt[]): number {
  let s = 0;
  for (let i = 0; i < v.length; i++) {
    const [x1, y1] = v[i];
    const [x2, y2] = v[(i + 1) % v.length];
    s += x1 * y2 - x2 * y1;
  }
  return Math.abs(s) / 2;
}

export const verticesText = (v: Pt[] | null | undefined) => (v ?? []).map(([x, y]) => `${x}, ${y}`).join('\n');

/** "time (µs), current" per line → waveform points in seconds; times strictly increasing, last point (0, 0). */
export function parseWaveform(text: string): { time_s: number; current: number }[] {
  const w = text.split(/\n/).map((l) => l.trim()).filter(Boolean).map((l) => {
    const n = nums(l);
    if (n.length !== 2 || n.some((x) => !Number.isFinite(x))) throw new Error(`"${l}": expected time (µs), current`);
    return { time_s: n[0] * 1e-6, current: n[1] };
  });
  if (w.length < 2) throw new Error('At least two points');
  for (let i = 1; i < w.length; i++) if (!(w[i].time_s > w[i - 1].time_s)) throw new Error('Times must increase');
  const last = w[w.length - 1];
  if (Math.abs(last.time_s) > 1e-12 || last.current !== 0) throw new Error('The last point must be 0 µs with zero current (gates are timed from the end of the turn-off)');
  if (w.some((p) => p.time_s > 0)) throw new Error('Times must be ≤ 0 (on-time and turn-off before the gates)');
  return w;
}

export const waveformText = (w: { time_s: number; current: number }[] | null | undefined) =>
  (w ?? []).map((p) => `${+(p.time_s * 1e6).toPrecision(6)}, ${p.current}`).join('\n');

/** One-line summary: on-time and turn-off duration (from the last point at the peak current to the end). */
export function waveformSummary(w: { time_s: number; current: number }[]): string {
  const peak = Math.max(...w.map((p) => Math.abs(p.current)));
  let k = w.length - 1;
  while (k > 0 && Math.abs(w[k].current) < peak * (1 - 1e-9)) k--;
  const off = -w[k].time_s;
  const fmt = (s: number) => (s >= 1e-3 ? `${+(s * 1e3).toPrecision(3)} ms` : `${+(s * 1e6).toPrecision(3)} µs`);
  return `${w.length} points, ${fmt(-w[0].time_s)} long, turn-off ${fmt(off)}`;
}
