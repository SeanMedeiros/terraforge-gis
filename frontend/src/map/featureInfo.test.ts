import { describe, expect, it } from 'vitest';
import { FRAME_PX, RES_Z0, featureInfoFrame, queryableWms } from './featureInfo';
import type { LayerItem } from '../api/types';

describe('featureInfoFrame', () => {
  it('centres a north-up frame on the point, at the map resolution', () => {
    const f = featureInfoFrame(0, 0, 0);
    expect(f.width).toBe(FRAME_PX);
    expect(f.i).toBe(50);
    expect(f.j).toBe(50);
    expect(f.res).toBeCloseTo(RES_Z0, 9);
    // pixel 50 (0-based) covers [minx + 50 res, minx + 51 res]: its centre is the point
    expect(f.bbox[0] + 50.5 * f.res).toBeCloseTo(0, 6);
    expect(f.bbox[3] - 50.5 * f.res).toBeCloseTo(0, 6);
    expect(f.bbox[2] - f.bbox[0]).toBeCloseTo(FRAME_PX * f.res, 6);
  });
  it('uses spherical Web Mercator coordinates', () => {
    const f = featureInfoFrame(-45, -23, 12);
    const cx = (f.bbox[0] + f.bbox[2]) / 2;
    const cy = (f.bbox[1] + f.bbox[3]) / 2;
    expect(cx).toBeCloseTo(-5009377.085697, 3);
    expect(cy).toBeCloseTo(-2632018.637586, 3); // EPSG:3857 of 23° S (pyproj)
    expect(f.res).toBeCloseTo(RES_Z0 / 4096, 9);
  });
});

describe('queryableWms', () => {
  const base = { id: 'a', type: 'layer', kind: 'wms', name: 'A', visible: true, opacity: 1 } as const;
  it('skips layers known not to be queryable, keeps unknown (older) ones', () => {
    const layers = [
      { ...base, id: 'q', service: { url: 'u', layers: 'x', info: { url: 'i', formats: [] } } },
      { ...base, id: 'n', service: { url: 'u', layers: 'x', info: null } },
      { ...base, id: 'old', service: { url: 'u', layers: 'x' } },
      { ...base, id: 'hidden', effectiveVisible: false, service: { url: 'u', layers: 'x', info: { url: 'i', formats: [] } } },
      { ...base, id: 'xyz', kind: 'xyz', service: { url: 'u' } },
    ] as (LayerItem & { effectiveVisible?: boolean })[];
    expect(queryableWms(layers).map((l) => l.id)).toEqual(['q', 'old']);
  });
});
