import { describe, expect, it } from 'vitest';
import { geodesicArea, geodesicLength, metersPerPixel, scaleDenominator, toDMS, zoomForScale, pointSegmentDistance } from './geo';

describe('map scale', () => {
  it('ground resolution at equator zoom 0 is circumference / 512', () => {
    expect(metersPerPixel(0, 0)).toBeCloseTo(40075016.686 / 512, 3);
  });
  it('halves per zoom level and scales with cos(lat)', () => {
    expect(metersPerPixel(0, 10) / metersPerPixel(0, 11)).toBeCloseTo(2, 12);
    expect(metersPerPixel(60, 5) / metersPerPixel(0, 5)).toBeCloseTo(0.5, 12);
  });
  it('zoomForScale inverts scaleDenominator', () => {
    const z = zoomForScale(-19.9, 50000);
    expect(scaleDenominator(-19.9, z)).toBeCloseTo(50000, 6);
  });
});

describe('geodesics (WGS84)', () => {
  it('one degree of longitude on the equator = a * pi / 180', () => {
    expect(geodesicLength([[0, 0], [1, 0]])).toBeCloseTo((6378137 * Math.PI) / 180, 3);
  });
  it('meridian arc 0..1 deg latitude matches reference 110574.389 m', () => {
    expect(geodesicLength([[0, 0], [0, 1]])).toBeCloseTo(110574.389, 2);
  });
  it('area of a 1x1 degree cell at the equator ≈ 12,308.8 km² (ellipsoidal)', () => {
    const { area } = geodesicArea([[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]);
    expect(area / 1e6).toBeGreaterThan(12300);
    expect(area / 1e6).toBeLessThan(12320);
  });
  it('area independent of ring orientation', () => {
    const a = geodesicArea([[0, 0], [1, 0], [1, 1], [0, 1]]).area;
    const b = geodesicArea([[0, 0], [0, 1], [1, 1], [1, 0]]).area;
    expect(a).toBeCloseTo(b, 3);
  });
});

describe('formatting', () => {
  it('formats DMS with hemisphere', () => {
    expect(toDMS(-19.5, true)).toBe('19°30′00.00″S');
    expect(toDMS(44.25, false)).toBe('44°15′00.00″E');
  });
  it('point-segment distance', () => {
    expect(pointSegmentDistance([0, 1], [-1, 0], [1, 0])).toBeCloseTo(1);
    expect(pointSegmentDistance([3, 0], [-1, 0], [1, 0])).toBeCloseTo(2);
  });
});
