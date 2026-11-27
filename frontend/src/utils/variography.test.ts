import { describe, expect, it } from 'vitest';
import { axes, gammaAlong, rangeEllipse, totalSill, vectorToDirection, type VModel } from './variography';

// reference values computed with terraforge.geology.variography (backend) for the same model
const m: VModel = {
  nugget: 0.1, azimuth: 40, dip: 25, rake: 15,
  structures: [{ type: 'spherical', sill: 0.5, ranges: [80, 40, 20] }, { type: 'exponential', sill: 0.4, ranges: [200, 100, 30] }],
};

describe('variogram model (mirror of the backend)', () => {
  it('axes match the backend convention', () => {
    const R = axes(40, 25, 15);
    const ref = [[0.5825634161, 0.694272044, -0.4226182617], [0.6696329392, -0.704676362, -0.234569716], [0.4606642954, 0.1463473737, 0.8754260981]];
    R.forEach((row, i) => row.forEach((v, j) => expect(v).toBeCloseTo(ref[i][j], 9)));
    expect(axes(0, 0, 0)).toEqual([[0, 1, -0], [1, 6.123233995736766e-17, -0], expect.any(Array)]);
    const d = vectorToDirection(R[0]);
    expect(d.azimuth).toBeCloseTo(40, 9);
    expect(d.dip).toBeCloseTo(25, 9);
  });
  it('gamma matches the backend', () => {
    expect(gammaAlong(m, 40, 25, 30)).toBeCloseTo(0.5130151456012907, 12);
    expect(gammaAlong(m, 130, 0, 25)).toBeCloseTo(0.7819353415348482, 12);
    expect(gammaAlong(m, 0, 90, 12)).toBeCloseTo(0.7232366330725117, 12);
    expect(gammaAlong(m, 310, -10, 150)).toBeCloseTo(0.996455215459342, 12);
    expect(gammaAlong(m, 10, 10, 0)).toBe(0);
    expect(totalSill(m)).toBeCloseTo(1, 12);
  });
  it('range ellipse passes through the axis ranges', () => {
    const R = axes(m.azimuth, m.dip, m.rake);
    const e = rangeEllipse(m, 0, R[0], R[1], 4); // t = 0, 90°, 180°…
    expect(e[0][0]).toBeCloseTo(80, 9);
    expect(e[1][1]).toBeCloseTo(40, 9);
  });
});
