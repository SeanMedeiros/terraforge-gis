import { describe, expect, it } from 'vitest';
import type { LayerItem } from '../api/types';
import { mvtFeatureInfo, queryableMvt } from './featureInfo';

describe('vector-tile identify', () => {
  const layer: LayerItem = { id: 'v', type: 'layer', kind: 'mvt', name: 'Geology tiles', visible: true, opacity: 1,
    service: { url: 'https://t.example/{z}/{y}/{x}', origin: { kind: 'ogcapi', capabilities: 'x', layer: 'units', title: 'Survey API' } } };

  it('keeps only visible mvt layers', () => {
    const other: LayerItem = { ...layer, id: 'w', kind: 'xyz' };
    expect(queryableMvt([{ ...layer, effectiveVisible: true }, { ...layer, id: 'h', effectiveVisible: false }, other]).map((l) => l.id)).toEqual(['v']);
  });

  it('reports each feature once even when drawn by fill and outline', () => {
    const poly = { sourceLayer: 'units', id: 7, geometry: { type: 'Polygon' }, properties: { unit: 'Granite' } };
    let asked: string[] = [];
    const out = mvtFeatureInfo([layer], () => ['lyr-v-mvt0-fill', 'lyr-v-mvt0-outline'], (ids) => { asked = ids; return [poly, { ...poly }]; });
    expect(asked).toEqual(['lyr-v-mvt0-fill', 'lyr-v-mvt0-outline']);
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ layer_id: 'v', protocol: 'Vector tiles', service: 'Survey API' });
    expect(out[0].features).toEqual([{ layer: 'units', type: 'Polygon', id: 7, properties: { unit: 'Granite' } }]);
  });
});
