import { describe, expect, it } from 'vitest';
import type { OgcLayer, OgcService } from '../api/types';
import { validBounds } from '../map/layerSync';
import { serviceLayerItem } from './OgcBrowser';

const svc: OgcService = {
  kind: 'wmts', url: 'https://example.org/wmts', version: '1.0.0', title: 'Synthetic WMTS', abstract: null, provider: null,
  access_constraints: 'CC-BY 4.0', fees: null, layers: [], warnings: [], extra: {},
};
const layer: OgcLayer = {
  id: 'hillshade', title: 'Hillshade', abstract: null, bbox_wgs84: [-50, -25, -40, -15], crs: [], formats: [], styles: [], keywords: [],
  add: null, imports: [], unsupported: null, extra: {},
};

describe('serviceLayerItem', () => {
  it('keeps zoom range, tile size, bounds, attribution and origin of a WMTS layer', () => {
    const item = serviceLayerItem(svc, layer, { kind: 'xyz', url: 'https://example.org/t/{z}/{y}/{x}.png', minzoom: 2, maxzoom: 14, tileSize: 256, bounds: null });
    expect(item.kind).toBe('xyz');
    expect(item.name).toBe('Hillshade');
    expect(item.service).toMatchObject({
      url: 'https://example.org/t/{z}/{y}/{x}.png', minzoom: 2, maxzoom: 14, tileSize: 256, bounds: [-50, -25, -40, -15],
      attribution: 'Synthetic WMTS — CC-BY 4.0', origin: { kind: 'wmts', capabilities: 'https://example.org/wmts', layer: 'hillshade' },
    });
  });
  it('passes the chosen WMS style and omits "none" constraints from the attribution', () => {
    const wms = { ...svc, kind: 'wms' as const, access_constraints: 'none' };
    const item = serviceLayerItem(wms, layer, { kind: 'wms', url: 'https://e/wms', layers: 'geo:units', styles: '', format: 'image/png', version: '1.3.0' }, 'lithology');
    expect(item.service).toMatchObject({ layers: 'geo:units', styles: 'lithology', version: '1.3.0', attribution: 'Synthetic WMTS' });
  });
});

describe('validBounds', () => {
  it('accepts a WGS 84 box and rejects degenerate or out-of-range ones', () => {
    expect(validBounds([-50, -25, -40, -15])).toBe(true);
    expect(validBounds([-40, -25, -50, -15])).toBe(false);
    expect(validBounds([-190, -25, -40, -15])).toBe(false);
    expect(validBounds(null)).toBe(false);
    expect(validBounds([0, 0, 1])).toBe(false);
  });
});

