/**
 * Perceptual colour ramps for scientific grids (pure).
 * `turbo` uses the polynomial approximation published by Google (Mikhailov, 2019, Apache-2.0).
 */

const clamp01 = (t: number) => Math.min(1, Math.max(0, t));

export function turbo(t: number): [number, number, number] {
  const x = clamp01(t);
  const r = 0.13572138 + x * (4.6153926 + x * (-42.66032258 + x * (132.13108234 + x * (-152.94239396 + x * 59.28637943))));
  const g = 0.09140261 + x * (2.19418839 + x * (4.84296658 + x * (-14.18503333 + x * (4.27729857 + x * 2.82956604))));
  const b = 0.1066733 + x * (12.64194608 + x * (-60.58204836 + x * (110.36276771 + x * (-89.90310912 + x * 27.34824973))));
  return [clamp01(r), clamp01(g), clamp01(b)].map((v) => Math.round(v * 255)) as [number, number, number];
}

/** Diverging blue–white–red ramp (0 blue, 0.5 white, 1 red), for signed changes. */
export function diverging(t: number): [number, number, number] {
  const x = clamp01(t);
  const lo: [number, number, number] = [33, 102, 172];
  const hi: [number, number, number] = [178, 24, 43];
  const [c, f] = x < 0.5 ? [lo, 1 - x / 0.5] : [hi, (x - 0.5) / 0.5];
  return c.map((v) => Math.round(255 + (v - 255) * f)) as [number, number, number];
}

export const rgb = (c: [number, number, number]) => `rgb(${c[0]},${c[1]},${c[2]})`;

/** Position (0..1) of v in a log10 range [lo, hi]; NaN for non-positive values. */
export function logPos(v: number, lo: number, hi: number): number {
  if (!(v > 0) || !(lo > 0) || !(hi > lo)) return NaN;
  return (Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo));
}

/** Robust colour limits (2nd/98th percentiles) of the finite values, in log space if `log`. */
export function robustRange(values: number[], log: boolean): [number, number] {
  const v = values.filter((x) => Number.isFinite(x) && (!log || x > 0)).sort((a, b) => a - b);
  if (!v.length) return log ? [1, 10] : [0, 1];
  const q = (p: number) => v[Math.min(v.length - 1, Math.max(0, Math.round(p * (v.length - 1))))];
  let [lo, hi] = [q(0.02), q(0.98)];
  if (hi <= lo) hi = lo * (log ? 10 : 1) + (log ? 0 : 1);
  return [lo, hi];
}

/** Log ticks at 1-2-5 × 10^n within [lo, hi]. */
export function logTicks(lo: number, hi: number): number[] {
  const out: number[] = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) {
    for (const m of [1, 2, 5]) {
      const v = m * 10 ** e;
      if (v >= lo * 0.999 && v <= hi * 1.001) out.push(v);
    }
  }
  return out;
}
