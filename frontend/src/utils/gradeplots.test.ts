import { describe, expect, it } from 'vitest';
import { invNorm, logTicks, niceTicks, probabilityTicks, scale } from './gradeplots';

describe('grade plot axes', () => {
  it('inverse normal matches tabulated quantiles', () => {
    expect(invNorm(0.5)).toBeCloseTo(0, 12);
    expect(invNorm(0.975)).toBeCloseTo(1.959963985, 7);
    expect(invNorm(0.001)).toBeCloseTo(-3.090232306, 7);   // lower tail branch
    expect(invNorm(0.9999)).toBeCloseTo(3.719016485, 6);   // upper tail branch
    expect(invNorm(0.1)).toBeCloseTo(-invNorm(0.9), 12);
    expect(() => invNorm(0)).toThrow();
  });
  it('probability ticks stay inside the plotted range', () => {
    const t = probabilityTicks(-2, 2);
    expect(t.map((x) => x.p)).toEqual([5, 10, 25, 50, 75, 90, 95]);
    expect(t[0].z).toBeCloseTo(-1.6449, 4);
  });
  it('log and linear ticks', () => {
    expect(logTicks(0.004, 3.04)).toEqual([0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2]);
    expect(logTicks(0, 1)).toEqual([]);
    expect(niceTicks(0, 0.95, 5)).toEqual([0, 0.2, 0.4, 0.6, 0.8]);
    expect(niceTicks(11.3, 127.2, 5)).toEqual([20, 40, 60, 80, 100, 120]);
    expect(scale(0, 10, 100, 200)(2.5)).toBe(125);
  });
});
