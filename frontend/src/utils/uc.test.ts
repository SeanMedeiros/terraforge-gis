import { describe, expect, it } from 'vitest';
import { defaultCutoffs, smuCheck } from './uc';

describe('smuCheck', () => {
  it('counts SMUs per panel and flags non-whole divisions', () => {
    expect(smuCheck([10, 10, 5], [100, 100, 20])).toEqual({ perPanel: 400, errors: [], whole: true });
    const r = smuCheck([15, 10, 5], [100, 100, 20]);
    expect(r.perPanel).toBeCloseTo(266.67, 2);
    expect(r.whole).toBe(false);
  });
  it('refuses an SMU larger than the panel, and bad sizes', () => {
    expect(smuCheck([120, 10, 5], [100, 100, 20]).errors[0]).toMatch(/larger than the panel along X/);
    expect(smuCheck([0, 10, 5], [100, 100, 20]).errors[0]).toMatch(/positive/);
    expect(smuCheck([NaN, 10, 5], [100, 100, 20]).perPanel).toBeNull();
  });
});

describe('defaultCutoffs', () => {
  it('gives half, one and two times the mean', () => {
    expect(defaultCutoffs(0.0234)).toEqual([0.012, 0.023, 0.047]);
    expect(defaultCutoffs(1)).toEqual([0.5, 1, 2]);
    expect(defaultCutoffs(null)).toEqual([]);
    expect(defaultCutoffs(-1)).toEqual([]);
  });
});
