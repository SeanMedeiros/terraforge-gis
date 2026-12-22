/** Labels of the block-model fields (kriging), and helpers shared by the block-model dialogs. */
export const FIELD_LABEL: Record<string, string> = {
  estimate: 'Estimate', kriging_variance: 'Kriging variance', slope: 'Slope of regression', efficiency: 'Kriging efficiency',
  n_samples: 'Samples used', mean_distance: 'Mean distance (m)',
};

type FieldsMeta = { fields?: { name: string; description: string }[]; ranges: Record<string, [number, number]>; indicator?: unknown; cokriging?: unknown; uc?: unknown; smu_support?: unknown; collocated?: unknown };

/** Fields to colour by, with labels: the kriging fields, or those listed in an indicator, co-kriging or
 * uniform-conditioning model's metadata. */
export function viewFields(b: FieldsMeta): [string, string][] {
  if (b.fields?.length && (b.indicator || b.cokriging || b.uc || b.smu_support || b.collocated)) {
    return b.fields.filter((f) => b.ranges[f.name]).map((f) => [f.name, f.name === 'estimate' ? (b.indicator || b.smu_support ? 'E-type estimate' : b.uc ? 'Panel estimate' : 'Co-kriged estimate')
      : f.description.charAt(0).toUpperCase() + f.description.slice(1)]);
  }
  return Object.entries(FIELD_LABEL).filter(([k]) => b.ranges[k]);
}

/** Parse "0.1, 0.5 1.2" into sorted unique numbers ([] when empty, null when something is not a number). */
export function parseThresholds(s: string): number[] | null {
  const parts = s.split(/[\s,;]+/).filter(Boolean);
  if (!parts.length) return [];
  const n = parts.map(Number);
  if (n.some((x) => !Number.isFinite(x))) return null;
  return [...new Set(n)].sort((a, b) => a - b);
}
