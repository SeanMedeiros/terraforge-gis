import { describe, expect, it } from 'vitest';
import { cellIndex, linePoints, planSlice, topLayer, type Ert3DGrid } from './ert3d';

const g: Ert3DGrid = {
  origin: [100, 200, 0], size: [10, 10, 5], shape: [3, 2, 2],
  rho: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, null], coverage: new Array(12).fill(-1),
  electrodes: { e: [105, 115, 125], n: [205, 205, 205], z: [10, 12, 14] },
};

describe('ert3d', () => {
  it('indexes x fastest, then y, then z', () => {
    expect(cellIndex(g, 2, 1, 1)).toBe(11);
    expect(planSlice(g, 0)).toEqual([[1, 2, 3], [4, 5, 6]]);
    expect(planSlice(g, 1)).toEqual([[7, 8, 9], [10, 11, null]]);
    expect(topLayer(g)).toBe(1);
  });
  it('samples a line of electrodes', () => {
    const p = linePoints(g, [0, 1, 2], 5);
    expect(p.map((x) => x.s)).toEqual([0, 5, 10, 15, 20]);
    expect(p[1]).toMatchObject({ e: 110, n: 205, z: 11, col: [1, 0] });
    expect(p[4].col).toEqual([2, 0]);
    const off = linePoints({ ...g, origin: [200, 200, 0] }, [0, 1], 10);
    expect(off[0].col).toBeNull();
  });
});
