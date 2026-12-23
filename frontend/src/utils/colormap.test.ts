import { describe, expect, it } from 'vitest';
import { diverging, logPos, logTicks, robustRange, turbo } from './colormap';

describe('colormaps', () => {
  it('turbo spans dark blue to dark red', () => {
    const a = turbo(0.15);
    const b = turbo(0.9);
    expect(a[2]).toBeGreaterThan(a[0]); // blue for low values
    expect(b[0]).toBeGreaterThan(b[2]); // red for high values
    expect(Math.max(...turbo(0))).toBeLessThan(80); // dark ends
    expect(turbo(-1)).toEqual(turbo(0));
  });
  it('log positions and ticks', () => {
    expect(logPos(10, 1, 100)).toBeCloseTo(0.5, 12);
    expect(Number.isNaN(logPos(-1, 1, 100))).toBe(true);
    expect(logTicks(8, 600)).toEqual([10, 20, 50, 100, 200, 500]);
  });
  it('robust range ignores outliers and non-positive values in log mode', () => {
    const v = [...Array(100).keys()].map((i) => i + 1).concat([1e9, -5]);
    const [lo, hi] = robustRange(v, true);
    expect(lo).toBeGreaterThan(1);
    expect(hi).toBeLessThan(1e9);
  });
});

describe('diverging', () => {
  it('runs blue → white → red and clamps', () => {
    expect(diverging(0)).toEqual([33, 102, 172]);
    expect(diverging(0.5)).toEqual([255, 255, 255]);
    expect(diverging(1)).toEqual([178, 24, 43]);
    expect(diverging(-3)).toEqual(diverging(0));
    expect(diverging(0.25)).toEqual([144, 179, 214]);
  });
});
