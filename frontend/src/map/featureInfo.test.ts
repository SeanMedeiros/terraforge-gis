import { describe, expect, it } from 'vitest';
import { FRAME_PX, RES_Z0, featureInfoFrame, queryableWms, wmtsTilePixel } from './featureInfo';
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

describe('wmtsTilePixel', () => {
  it('finds the tile and pixel on the Web Mercator grid', () => {
    // zoom 0 of a 256 px grid at map zoom -1: one tile; (0, 0) is its centre pixel
    expect(wmtsTilePixel(0, 0, -1, 256)).toEqual({ z: 0, x: 0, y: 0, i: 128, j: 128 });
    // 512 px tiles follow the map zoom; 256 px tiles one level more
    expect(wmtsTilePixel(-45, -23, 12, 512).z).toBe(12);
    expect(wmtsTilePixel(-45, -23, 12, 256).z).toBe(13);
    // clamped to the layer's zoom range
    expect(wmtsTilePixel(-45, -23, 12, 256, 2, 9).z).toBe(9);
  });
  it('agrees with the standard slippy-map tile formula', () => {
    const lng = -45.123, lat = -23.456, z = 10;
    const t = wmtsTilePixel(lng, lat, z - 1, 256);
    const n = 2 ** z;
    const fx = ((lng + 180) / 360) * n;
    const r = (lat * Math.PI) / 180;
    const fy = ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n;
    expect(t.z).toBe(z);
    expect(t.x).toBe(Math.floor(fx));
    expect(t.y).toBe(Math.floor(fy));
    expect(t.i).toBe(Math.floor((fx - Math.floor(fx)) * 256));
    expect(t.j).toBe(Math.floor((fy - Math.floor(fy)) * 256));
  });
});

describe('queryableWms with WMTS', () => {
  it('keeps WMTS tile layers that offer feature info', () => {
    const base = { type: 'layer', name: 'T', visible: true, opacity: 1 } as const;
    const layers = [
      { ...base, id: 'w', kind: 'xyz', service: { url: 'u/{z}', info: { kind: 'wmts', templates: { 'application/json': 'x' } } } },
      { ...base, id: 'n', kind: 'xyz', service: { url: 'u/{z}', info: null } },
    ] as unknown as LayerItem[];
    expect(queryableWms(layers).map((l) => l.id)).toEqual(['w']);
  });
});
