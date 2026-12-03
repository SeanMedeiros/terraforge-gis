import { describe, expect, it } from 'vitest';
import type { StyleSpecification } from 'maplibre-gl';
import { styleForLayers } from './styleFilter';

const style = {
  version: 8,
  sources: { 'src-a': { type: 'vector', tiles: [] }, 'src-b': { type: 'vector', tiles: [] }, 'src-c': { type: 'raster', tiles: [] } },
  layers: [
    { id: 'background', type: 'background' },
    { id: 'lyr-c-raster', type: 'raster', source: 'src-c' },
    { id: 'lyr-b-fill', type: 'fill', source: 'src-b', 'source-layer': 'features', layout: { visibility: 'none' } },
    { id: 'lyr-a-line', type: 'line', source: 'src-a', 'source-layer': 'features', layout: { visibility: 'visible', 'line-cap': 'round' } },
    { id: 'lyr-a-label-line', type: 'symbol', source: 'src-a', 'source-layer': 'features' },
  ],
} as unknown as StyleSpecification;

describe('location map layer selection', () => {
  it('keeps only the chosen layers, in draw order, made visible, with their sources', () => {
    const s = styleForLayers(style, ['b', 'a']);
    expect(s.layers.map((l) => l.id)).toEqual(['background', 'lyr-b-fill', 'lyr-a-line', 'lyr-a-label-line']);
    expect(s.layers.filter((l) => l.id.startsWith('lyr-')).every((l) => (l as { layout?: { visibility?: string } }).layout?.visibility === 'visible')).toBe(true);
    expect((s.layers[2] as { layout: Record<string, string> }).layout['line-cap']).toBe('round');
    expect(Object.keys(s.sources).sort()).toEqual(['src-a', 'src-b']);
  });
  it('does not confuse layer ids that share a prefix', () => {
    const s2 = { ...style, layers: [...style.layers, { id: 'lyr-ab-fill', type: 'fill', source: 'src-a', 'source-layer': 'features' }] } as unknown as StyleSpecification;
    expect(styleForLayers(s2, ['ab']).layers.map((l) => l.id)).toEqual(['background', 'lyr-ab-fill']);
    expect(styleForLayers(style, []).layers.map((l) => l.id)).toEqual(['background']);
  });
});
