import { describe, expect, it } from 'vitest';
import { componentCorrelation } from './coreg';

describe('componentCorrelation', () => {
  const m = { nugget: [[0.0962, 0.1809], [0.1809, 143.93]], structures: [{ sill: [[0.0106, -6.53e-4], [-6.53e-4, 4.0e-5]] }] };
  it('gives b12 / √(b11 b22) for a substantial component', () => {
    expect(componentCorrelation(m, m.nugget)).toBeCloseTo(0.1809 / Math.sqrt(0.0962 * 143.93), 10);
  });
  it('gives null when a variable has under 1 % of its sill in the component (the −1 here is meaningless)', () => {
    expect(componentCorrelation(m, m.structures[0].sill)).toBeNull();
  });
});
