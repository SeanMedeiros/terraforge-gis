import { describe, expect, it } from 'vitest';
import { compareFrames, ML, MR, MT, PROF_H, VW } from './sectionGeom';

describe('compareFrames', () => {
  it('uses one horizontal scale, one V.E. and one elevation window for all sections', () => {
    const fr = compareFrames([{ length: 4000, profiles: 0 }, { length: 2000, profiles: 1 }, { length: 1000, profiles: 0 }], 200, 600, 2);
    expect(new Set(fr.map((f) => f.sx)).size).toBe(1);
    for (const f of fr) {
      expect(f.sz).toBeCloseTo(2 * f.sx, 12);
      expect([f.z0, f.z1]).toEqual([200, 600]);
      expect(f.h).toBeCloseTo(fr[0].h, 9);
    }
    // the longest section fills the width; the others are proportionally shorter
    expect(fr[0].w).toBeCloseTo(VW - ML - MR, 9);
    expect(fr[1].w).toBeCloseTo(fr[0].w / 2, 9);
    expect(fr[2].w).toBeCloseTo(fr[0].w / 4, 9);
    // grid profiles above a section push only that section's plot down
    expect(fr[1].y0).toBe(MT + PROF_H);
    expect(fr[0].y0).toBe(MT);
  });

  it('lets a tall window or a large V.E. set the scale instead of the width', () => {
    const [f] = compareFrames([{ length: 1000, profiles: 0 }], 0, 2000, 5);
    expect(f.h).toBeCloseTo(520, 9);
    expect(f.w).toBeLessThan(VW - ML - MR);
  });

  it('rejects an empty window', () => {
    expect(() => compareFrames([{ length: 1000, profiles: 0 }], 10, 10, 1)).toThrow();
  });
});
