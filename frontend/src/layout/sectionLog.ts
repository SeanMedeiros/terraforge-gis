import type { SectionData } from '../api/types';

export const LOG_W = 36;

export interface LogScale { lo: number; hi: number; log: boolean; label: string }

/** One scale for every hole so curves can be compared; logarithmic when the values span > 2 decades. */
export function logScaleOf(data: SectionData): LogScale | null {
  const logs = data.boreholes.map((h) => h.log).filter((l): l is NonNullable<typeof l> => !!l);
  if (!logs.length) return null;
  const vals = logs.flatMap((l) => l.points.map((p) => p[2])).filter((v) => Number.isFinite(v)).sort((a, b) => a - b);
  if (!vals.length) return null;
  const q = (f: number) => vals[Math.min(vals.length - 1, Math.max(0, Math.round(f * (vals.length - 1))))];
  let lo = q(0.01);
  let hi = q(0.99);  // robust to spikes
  const log = lo > 0 && hi / lo > 100;
  if (hi <= lo) hi = lo + 1;
  const l0 = logs[0];
  return { lo, hi, log, label: `${l0.mnemonic}${l0.unit ? ` (${l0.unit})` : ''}` };
}

export function logOffset(v: number, s: LogScale): number {
  const t = s.log ? (Math.log10(Math.max(v, s.lo)) - Math.log10(s.lo)) / (Math.log10(s.hi) - Math.log10(s.lo)) : (v - s.lo) / (s.hi - s.lo);
  return Math.max(0, Math.min(1, t)) * LOG_W;
}

