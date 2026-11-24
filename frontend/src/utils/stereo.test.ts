import { describe, expect, it } from 'vitest';
import { greatCircle, projectLine, smallCircleNS } from './stereo';

describe('stereonet projections', () => {
  it('matches backend reference radii', () => {
    expect(projectLine(0, 0, 'equal_area')[1]).toBeCloseTo(1, 12);
    expect(Math.hypot(...projectLine(0, 90, 'equal_area'))).toBeCloseTo(0, 12);
    expect(Math.hypot(...projectLine(77, 45, 'equal_area'))).toBeCloseTo(Math.SQRT2 * Math.sin(Math.PI / 8), 12);
    expect(Math.hypot(...projectLine(77, 45, 'equal_angle'))).toBeCloseTo(Math.tan(Math.PI / 8), 12);
    const [x, y] = projectLine(90, 0, 'equal_area');
    expect(x).toBeCloseTo(1, 12);
    expect(y).toBeCloseTo(0, 12);
  });
  it('great circle of a vertical N-S plane is the N-S diameter', () => {
    for (const [x] of greatCircle(90, 90, 'equal_area', 11)) expect(Math.abs(x)).toBeLessThan(1e-9);
  });
  it('great circle of a horizontal plane is the primitive', () => {
    for (const p of greatCircle(0, 0, 'equal_area', 11)) expect(Math.hypot(...p)).toBeCloseTo(1, 9);
  });
  it('small circles about the N axis are symmetric about the N-S line', () => {
    const c = smallCircleNS(60, 'equal_angle', 31);
    expect(c[0][0]).toBeCloseTo(-c[30][0], 9);
    expect(c[0][1]).toBeCloseTo(c[30][1], 9);
  });
});
