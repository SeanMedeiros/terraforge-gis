import { describe, expect, it } from 'vitest';
import type { LayoutDoc } from '../api/types';
import { atlasPage, fitFrame, geometryBounds, niceScaleUp, sortFeatures, substitute } from './atlas';
import { CSS_PX_MM, zoomForPrintScale } from './geometry';

const R = 6378137;
const mercX = (lon: number) => (R * lon * Math.PI) / 180;
const mercY = (lat: number) => R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));

/** Mercator metres shown across a frame of `mm` at `scale`, by the renderer's own rule (zoomForPrintScale). */
function shownMercator(mm: number, lat: number, scale: number) {
  const z = zoomForPrintScale(lat, scale);
  const mercPerPx = (2 * Math.PI * R) / (512 * 2 ** z);
  return (mm / CSS_PX_MM) * mercPerPx;
}

describe('atlas', () => {
  it('fits a feature exactly in the frame as the renderer draws it (width- and height-limited)', () => {
    const frame = { w: 300, h: 200 };
    for (const b of [[-45.2, -23.1, -44.9, -23.0], [-45.05, -23.4, -45.0, -22.9], [10, 60, 10.4, 60.3]] as [number, number, number, number][]) {
      const { center, scale } = fitFrame(b, frame, 0, false, 1);
      const w = shownMercator(frame.w, center[1], scale), h = shownMercator(frame.h, center[1], scale);
      const bw = mercX(b[2]) - mercX(b[0]), bh = mercY(b[3]) - mercY(b[1]);
      expect(w).toBeGreaterThanOrEqual(bw * (1 - 1e-6));
      expect(h).toBeGreaterThanOrEqual(bh * (1 - 1e-6));
      expect(Math.min(w / bw, h / bh)).toBeLessThan(1 + 1e-5); // tight on the limiting side (scale rounded up to 1)
      expect((mercY(center[1]) - mercY(b[1])) / bh).toBeCloseTo(0.5, 9); // centred in the projected frame
      expect(center[0]).toBeCloseTo((b[0] + b[2]) / 2, 12);
    }
  });
  it('adds the margin on each side and rounds the scale up to a nice value', () => {
    const b: [number, number, number, number] = [-45.2, -23.1, -44.9, -23.0];
    const s0 = fitFrame(b, { w: 300, h: 200 }, 0, false, 1).scale;
    const s10 = fitFrame(b, { w: 300, h: 200 }, 10, false, 1).scale;
    expect(s10 / s0).toBeCloseTo(1.2, 4);
    expect(fitFrame(b, { w: 300, h: 200 }, 10, true, 1).scale).toBe(niceScaleUp(s10));
    expect([niceScaleUp(101_000), niceScaleUp(100_000), niceScaleUp(130_000), niceScaleUp(3_000_000)]).toEqual([125_000, 100_000, 200_000, 5_000_000]);
    const pt = fitFrame([5, 5, 5, 5], { w: 300, h: 200 }, 10, true, 50_000); // a point keeps the layout scale
    expect(pt.scale).toBe(50_000);
    expect(pt.center[1]).toBeCloseTo(5, 9);
  });
  it('reads bounds of any geometry type and substitutes attributes', () => {
    expect(geometryBounds({ type: 'MultiPolygon', coordinates: [[[[0, 0], [2, 1], [1, 3], [0, 0]]], [[[5, -1], [6, 0], [5, 0], [5, -1]]]] })).toEqual([0, -1, 6, 3]);
    expect(geometryBounds({ type: 'Point', coordinates: [1, 2] })).toEqual([1, 2, 1, 2]);
    expect(geometryBounds(null)).toBeNull();
    expect(substitute('Sheet {sheet} – {name} ({page}/{pages}) {missing}', { sheet: 'SF-23-Y', name: null }, 2, 9)).toBe('Sheet SF-23-Y –  (2/9) {missing}');
  });
  it('orders pages by a field (numbers numerically, text naturally) then by id, blanks last', () => {
    const f = (id: number, v: unknown) => ({ id, properties: { k: v }, geometry: null });
    expect(sortFeatures([f(1, 'A10'), f(2, 'A2'), f(3, null), f(4, 'a2')], 'k').map((x) => x.id)).toEqual([2, 4, 1, 3]);
    expect(sortFeatures([f(5, 10), f(6, 9)], 'k').map((x) => x.id)).toEqual([6, 5]);
    expect(sortFeatures([f(9, 1), f(7, 2)], null).map((x) => x.id)).toEqual([7, 9]);
  });
  it('builds the page layout: fit or fixed scale, texts substituted, position settings kept', () => {
    const L = { center: [0, 0], scale: 25_000, title: 'Prospect {name}', subtitle: 'p. {page}', notes: '', items: { frame: { x: 1, y: 2, w: 3, h: 4 } } } as unknown as LayoutDoc;
    const feat = { id: 3, properties: { name: 'Alpha' }, geometry: { type: 'Polygon', coordinates: [[[-45.2, -23.1], [-44.9, -23.1], [-44.9, -23.0], [-45.2, -23.1]]] } } as const;
    const a = { enabled: true, layerId: 'x', sortField: null, scaleMode: 'fit', margin: 10, roundScale: true } as const;
    const p = atlasPage(L, a, feat as never, 1, 4, { w: 300, h: 200 });
    expect(p.doc.title).toBe('Prospect Alpha');
    expect(p.doc.subtitle).toBe('p. 1');
    expect(p.doc.scale).toBeGreaterThan(25_000);
    expect(p.doc.items).toBe(L.items);
    const fixed = atlasPage(L, { ...a, scaleMode: 'fixed' }, feat as never, 1, 4, { w: 300, h: 200 });
    expect(fixed.doc.scale).toBe(25_000);
    expect(fixed.doc.center[0]).toBeCloseTo(-45.05, 9);
    expect(atlasPage(L, a, { id: 1, properties: {}, geometry: null }, 1, 1, { w: 300, h: 200 }).warning).toMatch(/no geometry/);
  });
});

describe('atlas page feature in the frame', () => {
  it('draws polygons closed, lines open and points as circles, in page millimetres', async () => {
    const { geometryPath } = await import('./compose');
    const mm = (lon: number, lat: number): [number, number] => [lon * 10, -lat * 10];
    const p = geometryPath({ type: 'MultiPolygon', coordinates: [[[[0, 0], [1, 0], [1, 1], [0, 0]], [[0.2, 0.2], [0.4, 0.2], [0.3, 0.3], [0.2, 0.2]]]] }, mm);
    expect(p.areas).toBe('M0 0L10 0L10 -10L0 0ZM2 -2L4 -2L3 -3L2 -2Z');
    expect(geometryPath({ type: 'LineString', coordinates: [[0, 0], [2, 1]] }, mm).lines).toBe('M0 0L20 -10');
    expect(geometryPath({ type: 'GeometryCollection', geometries: [{ type: 'Point', coordinates: [1, 2] }] }, mm).points).toEqual([[10, -20]]);
  });
});
