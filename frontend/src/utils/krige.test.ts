import { describe, expect, it } from 'vitest';
import { KRIGE_DEFAULTS, krigeParams } from './krige';

describe('krigeParams', () => {
  it('lets the backend fit the variogram by default', () => {
    expect(krigeParams(KRIGE_DEFAULTS)).toEqual({ neighbours: 24, quadrant_search: true });
  });
  it('fits only the chosen type while sill or range is empty', () => {
    expect(krigeParams({ ...KRIGE_DEFAULTS, type: 'gaussian', sill: '4' })).toEqual({ neighbours: 24, quadrant_search: true, variogram_type: 'gaussian' });
  });
  it('sends a model entered by hand, nugget 0 when empty, anisotropy when given', () => {
    expect(krigeParams({ ...KRIGE_DEFAULTS, type: 'spherical', sill: '5.5', range: '1200', azimuth: '45', rangeMinor: '600', neighbours: 16, quadrant: false }))
      .toEqual({ neighbours: 16, quadrant_search: false, variogram_type: 'spherical', sill: 5.5, range_major: 1200, nugget: 0, azimuth: 45, range_minor: 600 });
  });
});
