import { describe, expect, it } from 'vitest';
import { parseThresholds, viewFields } from './blockFields';

describe('parseThresholds', () => {
  it('sorts, removes duplicates, accepts commas, semicolons and spaces', () => {
    expect(parseThresholds('1, 0.3;0.5  0.3')).toEqual([0.3, 0.5, 1]);
    expect(parseThresholds('  ')).toEqual([]);
    expect(parseThresholds('0.1, x')).toBeNull();
    expect(parseThresholds('1e-2 2')).toEqual([0.01, 2]);
  });
});

describe('viewFields', () => {
  const ranges = { estimate: [0, 1], kriging_variance: [0, 1], p_above_1: [0, 1], n_samples: [1, 9] } as Record<string, [number, number]>;
  it('lists the kriging fields that have a range', () => {
    expect(viewFields({ ranges }).map((f) => f[0])).toEqual(['estimate', 'kriging_variance', 'n_samples']);
  });
  it('lists an indicator model from its metadata, in order, with readable labels', () => {
    const f = viewFields({ ranges, indicator: {}, fields: [
      { name: 'estimate', description: 'E-type estimate (mean of the local distribution)' },
      { name: 'p_above_1', description: 'proportion of the block above 0.5 ppm' },
      { name: 'in_domain', description: 'block in the estimation domain' }, { name: 'n_samples', description: 'number of samples used' }] });
    expect(f).toEqual([['estimate', 'E-type estimate'], ['p_above_1', 'Proportion of the block above 0.5 ppm'], ['n_samples', 'Number of samples used']]);
  });
  it('lists a co-kriging model from its metadata', () => {
    const f = viewFields({ ranges, cokriging: {}, fields: [{ name: 'estimate', description: 'co-kriged Au_ppm' }, { name: 'n_samples', description: 'number of primary samples used' }] });
    expect(f).toEqual([['estimate', 'Co-kriged estimate'], ['n_samples', 'Number of primary samples used']]);
  });
  it('lists a collocated co-kriging model from its metadata', () => {
    const r = { estimate: [0, 1], secondary_weight: [0, 0.2] } as Record<string, [number, number]>;
    const f = viewFields({ ranges: r, collocated: {}, fields: [{ name: 'estimate', description: 'collocated co-kriging estimate' },
      { name: 'secondary_weight', description: 'weight of the secondary value' }, { name: 'n_holes', description: 'number of holes used' }] });
    expect(f).toEqual([['estimate', 'Co-kriged estimate'], ['secondary_weight', 'Weight of the secondary value']]);
  });
  it('lists a uniform-conditioning model from its metadata', () => {
    const r = { estimate: [0, 1], tonnage_1: [0, 1] } as Record<string, [number, number]>;
    const f = viewFields({ ranges: r, uc: {}, fields: [{ name: 'estimate', description: 'panel estimate (ordinary kriging)' },
      { name: 'tonnage_1', description: 'proportion of the panel in SMUs ≥ 0.5' }, { name: 'grade_1', description: 'mean grade of the SMUs ≥ 0.5' }] });
    expect(f).toEqual([['estimate', 'Panel estimate'], ['tonnage_1', 'Proportion of the panel in SMUs ≥ 0.5']]);
  });
});
