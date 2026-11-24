import { describe, expect, it } from 'vitest';
import { dipSegment, displayedAngle, fitFrame, fromX, fromY, niceStep, padZ, profileAt, runs, ticks, toX, toY } from './sectionGeom';

describe('section frame', () => {
  it('keeps vertical exaggeration exact and round-trips coordinates', () => {
    const f = fitFrame(4000, 100, 600, 2, 1000, 600, 50, 20);
    expect(f.sz / f.sx).toBeCloseTo(2, 12);
    expect(f.w).toBeLessThanOrEqual(1000 + 1e-9);
    expect(f.h).toBeLessThanOrEqual(600 + 1e-9);
    expect(toX(f, 0)).toBe(50);
    expect(toY(f, 600)).toBe(20);
    expect(toY(f, 100)).toBeCloseTo(20 + f.h, 9);
    expect(fromX(f, toX(f, 1234.5))).toBeCloseTo(1234.5, 9);
    expect(fromY(f, toY(f, 321))).toBeCloseTo(321, 9);
  });
  it('a 45° slope is drawn at atan(VE) — exaggeration applies to angles', () => {
    const f = fitFrame(1000, 0, 1000, 3, 800, 2400);
    const dy = toY(f, 0) - toY(f, 100);
    const dx = toX(f, 100) - toX(f, 0);
    expect((Math.atan2(dy, dx) * 180) / Math.PI).toBeCloseTo(displayedAngle(45, 3), 9);
    expect(displayedAngle(45, 1)).toBeCloseTo(45, 12);
    expect(displayedAngle(-30, 2)).toBeLessThan(-30);
  });
  it('dip symbols go down towards A′ for positive apparent dip', () => {
    const [x1, y1, x2, y2] = dipSegment(100, 100, 30, 1, 20);
    expect(x2).toBeGreaterThan(x1);
    expect(y2).toBeGreaterThan(y1);
    expect(Math.hypot(x2 - x1, y2 - y1)).toBeCloseTo(20, 9);
    const [, a, , b] = dipSegment(0, 0, -30, 1, 20);
    expect(b).toBeLessThan(a);
  });
  it('pads small z ranges symmetrically', () => {
    const [a, b] = padZ(500, 510, 4000, 1, 1000, 200);
    expect((b - a) * 1000 / 4000).toBeCloseTo(200, 9);
    expect((a + b) / 2).toBeCloseTo(505, 9);
    expect(padZ(0, 1000, 1000, 1, 500, 100)).toEqual([0, 1000]);
  });
});

describe('ticks and profiles', () => {
  it('produces 1-2-5 ticks', () => {
    expect(niceStep(4000, 5)).toBe(1000);
    expect(niceStep(370, 6)).toBe(50);
    expect(ticks(0, 4000, 5)).toEqual([0, 1000, 2000, 3000, 4000]);
    expect(ticks(-130, 620, 6)).toEqual([-100, 0, 100, 200, 300, 400, 500, 600]);
  });
  it('never bridges NoData gaps', () => {
    expect(runs([0, 10, 20, 30, 40], [1, 2, null, 4, 5])).toEqual([[[0, 1], [10, 2]], [[30, 4], [40, 5]]]);
    expect(profileAt([0, 10, 20], [0, 10, null], 5)).toBeCloseTo(5, 12);
    expect(profileAt([0, 10, 20], [0, 10, null], 15)).toBeNull();
    expect(profileAt([0, 10], [0, 10], 11)).toBeNull();
  });
});
