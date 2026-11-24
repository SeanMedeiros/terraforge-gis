/** Suggestions for drillhole table roles and columns. Suggestions are shown to the user, never applied silently. */

const ALIASES: Record<string, string[]> = {
  hole_id: ['hole_id', 'holeid', 'bhid', 'hole', 'drillhole', 'dhid', 'id_furo', 'furo'],
  x: ['x', 'east', 'easting', 'e', 'x_coord', 'xcollar', 'leste'],
  y: ['y', 'north', 'northing', 'n', 'y_coord', 'ycollar', 'norte'],
  z: ['z', 'rl', 'elev', 'elevation', 'zcollar', 'cota', 'altitude'],
  total_depth: ['max_depth', 'maxdepth', 'td', 'eoh', 'total_depth', 'depth', 'length', 'profundidade'],
  azimuth: ['azi', 'azimuth', 'az', 'azim', 'brg', 'bearing', 'azimute'],
  dip: ['dip', 'inclination', 'incl', 'inc', 'mergulho'],
  depth: ['depth', 'at', 'md', 'distance', 'surv_depth', 'profundidade'],
  depth_from: ['from', 'depth_from', 'from_m', 'de', 'mfrom'],
  depth_to: ['to', 'depth_to', 'to_m', 'ate', 'mto'],
};

export function guessColumn(columns: string[], role: keyof typeof ALIASES): string | undefined {
  const lower = new Map(columns.map((c) => [c.toLowerCase().replace(/[\s-]+/g, '_'), c]));
  for (const a of ALIASES[role]) {
    const hit = lower.get(a);
    if (hit) return hit;
  }
  return undefined;
}

export type TableRole = 'collar' | 'survey' | 'interval' | 'ignore';

export function guessRole(file: string, columns: string[]): TableRole {
  const f = file.toLowerCase();
  if (/collar|boca|header/.test(f)) return 'collar';
  if (/surv|desvio/.test(f)) return 'survey';
  if (guessColumn(columns, 'depth_from') && guessColumn(columns, 'depth_to')) return 'interval';
  if (guessColumn(columns, 'x') && guessColumn(columns, 'y')) return 'collar';
  if (guessColumn(columns, 'azimuth') && guessColumn(columns, 'dip')) return 'survey';
  return 'ignore';
}

export function tableNameFromFile(file: string): string {
  const stem = file.replace(/\.[^.]+$/, '').toLowerCase();
  const last = stem.split(/[_\-\s]+/).filter(Boolean).pop() ?? 'intervals';
  const n = last.replace(/[^a-z0-9_]/g, '');
  return /^[a-z_]/.test(n) ? n : `t_${n}`;
}

/** Describe the sign pattern of dip values to help (not decide) the convention choice. */
export function dipHint(values: number[]): string {
  const v = values.filter((x) => Number.isFinite(x));
  if (!v.length) return '';
  const min = Math.min(...v);
  const max = Math.max(...v);
  if (max <= 0) return `Preview dips are all ≤ 0 (${min} … ${max}): typical of the “negative = downward” convention.`;
  if (min >= 0 && max <= 90) return `Preview dips are 0…90 (${min} … ${max}): either “positive = downward” or inclination from vertical — check your survey records.`;
  if (max > 90) return `Preview contains values > 90 (${max}): consistent with inclination measured from vertical.`;
  return `Preview dips have mixed signs (${min} … ${max}): may include upward holes.`;
}
