import { describe, expect, it } from 'vitest';
import { metersPerPixel } from '../utils/geo';
import {
  CSS_PX_M, crossingsY, formatGridValue, mercatorScaleVariation, niceScale, scaleBar, template, wrap, zoomForPrintScale,
} from './geometry';

describe('print scale', () => {
  it('zoom for a print scale reproduces the scale on paper (1 CSS px = 0.2646 mm)', () => {
    for (const [lat, s] of [[-19.9, 25000], [0, 1000000], [60, 5000]]) {
      const z = zoomForPrintScale(lat, s);
      // ground metres per CSS pixel divided by paper metres per CSS pixel = scale denominator
      expect(metersPerPixel(lat, z) / CSS_PX_M).toBeCloseTo(s, 4);
    }
  });
  it('Mercator scale variation over a frame', () => {
    expect(mercatorScaleVariation(-20, -20, -20)).toBe(0);
    const v = mercatorScaleVariation(-20, -19.9, -20.1);
    expect(v).toBeGreaterThan(0.0005);
    expect(v).toBeLessThan(0.0007);
  });
});

describe('scale bar', () => {
  it('chooses round ground lengths that fit', () => {
    const b = scaleBar(25000, 50); // 50 mm = 1250 m max
    expect(b.groundM).toBe(1000);
    expect(b.mm).toBeCloseTo(40, 10);
    expect(b.unit).toBe('km');
    expect(b.label(b.segments)).toBe('1');
    const c = scaleBar(10000, 60); // 600 m max -> 500 m
    expect(c.groundM).toBe(500);
    expect(c.unit).toBe('m');
    expect(c.label(c.segments)).toBe('500');
  });
  it('nice scales', () => {
    expect(niceScale(26060)).toBe(25000);
    expect(niceScale(11800)).toBe(12500);
    expect(niceScale(9100)).toBe(10000);
  });
});

describe('grid labels and template', () => {
  it('formats projected and geographic values', () => {
    expect(formatGridValue(7795000, 'y', false)).toBe('7 795 000');
    expect(formatGridValue(-44.5, 'x', true)).toBe('44°30′W');
    expect(formatGridValue(-20, 'y', true)).toBe('20°S');
  });
  it('finds crossings', () => {
    expect(crossingsY([[0, 0], [10, 10]], 5)).toEqual([5]);
    expect(crossingsY([[0, 0], [10, 0]], 5)).toEqual([]);
  });
  it('landscape template keeps frame and panel inside the page without overlap', () => {
    const t = template('A3', 'landscape');
    expect(t.page).toEqual({ w: 420, h: 297 });
    expect(t.frame.x + t.frame.w).toBeLessThan(t.panel.x);
    expect(t.panel.x + t.panel.w).toBeLessThanOrEqual(t.page.w);
    expect(t.frame.y + t.frame.h).toBeLessThanOrEqual(t.page.h);
    const p = template('A4', 'portrait');
    expect(p.frame.y + p.frame.h).toBeLessThan(p.panel.y);
    expect(p.panel.y + p.panel.h).toBeLessThanOrEqual(p.page.h);
  });
  it('wraps text', () => {
    expect(wrap('aaa bbb ccc ddd', 10, 3).length).toBeGreaterThan(1);
  });
});
