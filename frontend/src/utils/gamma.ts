/** Multichannel gamma-ray spectra: field detection and the system (calibration) file. */

export interface PerWindow { K: number; U: number; Th: number; TC?: number }

export interface GammaSystem {
  spectrum_prefix?: string; n_channels?: number; gain_kev: number; offset_kev?: number;
  live_time_field?: string; live_time_s?: number; cosmic_field?: string; cosmic_units?: 'counts' | 'cps'; height_field?: string;
  temperature_field?: string; temperature_c?: number; pressure_field?: string; pressure_kpa?: number;
  aircraft_cps: PerWindow; cosmic_per_cps: PerWindow; radon_cps: PerWindow;
  stripping: { alpha: number; beta: number; gamma: number; a?: number; b?: number; g?: number; d_alpha?: number; d_beta?: number; d_gamma?: number };
  attenuation_per_m: PerWindow; sensitivity: { K: number; U: number; Th: number }; nominal_height_m: number;
}

export const CALIB_KEYS = ['aircraft_cps', 'cosmic_per_cps', 'radon_cps', 'stripping', 'attenuation_per_m', 'sensitivity', 'nominal_height_m'] as const;

/** Prefixes P such that the fields P0 … P(n−1) exist without gaps (zero-padded or not), with at least 64 channels. */
export function spectrumPrefixes(names: string[], minChannels = 64): { prefix: string; n: number }[] {
  const by = new Map<string, Set<number>>();
  for (const n of names) {
    const m = /^(.*?\D)(\d+)$/.exec(n);
    if (!m) continue;
    if (!by.has(m[1])) by.set(m[1], new Set());
    by.get(m[1])!.add(parseInt(m[2], 10));
  }
  const out: { prefix: string; n: number }[] = [];
  for (const [prefix, set] of by) {
    let n = 0;
    while (set.has(n)) n += 1;
    if (n >= minChannels && n === set.size) out.push({ prefix, n });
  }
  return out.sort((a, b) => b.n - a.n);
}
