import { describe, expect, it } from 'vitest';
import { expression, type StylePropertySpecification } from '@maplibre/maplibre-gl-style-spec';
import { DEFAULT_LABEL, labelLayers, labelText } from './labels';
import { buildLayer } from './layerSync';
import type { Dataset, LayerItem } from '../api/types';

function text(expr: unknown, props: Record<string, unknown>) {
  const spec = { type: 'string', 'property-type': 'data-driven', expression: { interpolated: false, parameters: ['zoom', 'feature'] } } as unknown as StylePropertySpecification;
  const e = (expression.createExpression as unknown as (x: unknown, s: unknown) => { result: string; value: { evaluate: (g: unknown, f: unknown) => unknown } })(expr, spec);
  if (e.result !== 'success') throw new Error(JSON.stringify(e.value));
  return e.value.evaluate({ zoom: 10 }, { type: 1, properties: props } as never);
}

describe('attribute labels', () => {
  it('formats numbers to a fixed number of decimals and leaves other values as stored', () => {
    const l = { ...DEFAULT_LABEL, field: 'au', decimals: 2 };
    expect(text(labelText(l), { au: 1.23456 })).toBe('1.23');
    expect(text(labelText(l), { au: 1234.5 })).toBe('1,234.50');
    expect(text(labelText(l), { au: 'n.d.' })).toBe('n.d.');
    expect(text(labelText(l), {})).toBe('');
    expect(text(labelText({ ...l, decimals: null }), { au: 0.1 })).toBe('0.1');
    expect(text(labelText({ ...l, decimals: 0 }), { au: 2.5 })).toBe('3');
  });
  it('builds one label layer per geometry kind, filtered like the layer', () => {
    const ls = labelLayers('x', { ...DEFAULT_LABEL, field: 'name' }, { source: 's', 'source-layer': 'features' }, ['==', ['get', 'a'], 1], { point: true, line: true, poly: true }, 4, 1);
    expect(ls.map((l) => l.id)).toEqual(['lyr-x-label-poly', 'lyr-x-label-line', 'lyr-x-label-point']);
    expect((ls[1].layout as Record<string, unknown>)['symbol-placement']).toBe('line');
    expect(JSON.stringify((ls[2] as { filter?: unknown }).filter)).toContain('"a"');
    expect(labelLayers('x', DEFAULT_LABEL, { source: 's', 'source-layer': 'features' }, null, { point: true, line: false, poly: false }, 4, 1)).toEqual([]);
  });
  it('is added above the symbols, with its scale limit, and needs no glyph server', () => {
    (globalThis as unknown as { location: { origin: string } }).location ??= { origin: 'http://localhost' };
    const ds = { id: 'd', geometry_type: 'Point', bounds_wgs84: [-45, -13, -44, -12] } as unknown as Dataset;
    const layer = { id: 'p', type: 'layer', kind: 'vector', datasetId: 'd', name: 'p', visible: true, opacity: 1, filter: null,
      vectorStyle: { mode: 'single', fill: '#000000', fillOpacity: 1, stroke: '#ffffff', strokeWidth: 1, pointRadius: 4, label: { ...DEFAULT_LABEL, field: 'id', maxScale: 50000 } } } as LayerItem;
    const b = buildLayer(layer, ds, 0)!;
    const last = b.layers[b.layers.length - 1] as { id: string; minzoom?: number; layout: Record<string, unknown> };
    expect(last.id).toBe('lyr-p-label-point');
    expect(last.minzoom).toBeGreaterThan(12);
    expect(last.minzoom).toBeLessThan(14);
    expect(last.layout['text-font']).toContain('sans-serif');
  });
});
