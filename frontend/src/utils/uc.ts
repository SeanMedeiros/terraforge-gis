/** Helpers for the uniform-conditioning dialog (pure, tested). */

/** SMUs per panel and the problems that stop the run: an SMU larger than the panel along an axis, or sizes that are
 * not positive numbers. `whole` is false when the panel is not a whole number of SMUs along some axis. */
export function smuCheck(smu: number[], panel: number[]): { perPanel: number | null; errors: string[]; whole: boolean } {
  const errors: string[] = [];
  if (smu.length !== 3 || smu.some((v) => !Number.isFinite(v) || v <= 0)) return { perPanel: null, errors: ['SMU sizes must be positive numbers'], whole: false };
  const axes = ['X', 'Y', 'Z'];
  smu.forEach((v, i) => { if (v > panel[i] + 1e-9) errors.push(`The SMU is larger than the panel along ${axes[i]} (${v} > ${panel[i]} m)`); });
  const ratio = smu.map((v, i) => panel[i] / v);
  const whole = ratio.every((q) => Math.abs(q - Math.round(q)) < 1e-6);
  return { perPanel: errors.length ? null : ratio.reduce((a, b) => a * b, 1), errors, whole };
}

/** Three starting cut-offs around a mean grade (½, 1 and 2 times, two significant figures). */
export function defaultCutoffs(mean: number | null | undefined): number[] {
  if (mean == null || !Number.isFinite(mean) || mean <= 0) return [];
  const r = (x: number) => Number(x.toPrecision(2));
  return [...new Set([r(mean / 2), r(mean), r(mean * 2)])];
}

type VgLike = { id: string; dataset_id?: string | null; source: Record<string, unknown> };
const SAME = ['table', 'field', 'domain_table', 'domain_field', 'domain_value', 'bdl', 'negative_is_bdl', 'top_cut'];

/** Variograms of the grades (not of indicators) on the same data as an indicator model's source. */
export function gradeVariograms<T extends VgLike>(list: T[], src: Record<string, unknown>): T[] {
  const norm = (v: unknown) => (v === undefined || v === '' ? null : v);
  return list.filter((v) => v.source.indicator_threshold == null
    && (!v.dataset_id || v.dataset_id === src.borehole_dataset_id)
    && SAME.every((k) => norm(v.source[k]) === norm(src[k])));
}
