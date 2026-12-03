import { describe, expect, it } from 'vitest';
import type { LayoutDoc } from '../api/types';
import { PT_MM, annotationBox, autoInsetScale, clampRect, composeLayout, defaultInsetRect, frameRect, insetRect, layoutRects, type ComposeInput } from './compose';
import { template } from './geometry';
import type { LegendGroup } from './legend';

const base: LayoutDoc = {
  id: 'l', name: 'L', page: { size: 'A3', orientation: 'landscape' }, center: [-45, -20], scale: 25000,
  title: 'Geological map', subtitle: 'Synthetic block', author: 'A', organization: 'O', date: '2026-11-25', notes: '', sources: 'demo',
  grid: { show: false, crs: 'EPSG:31983', interval: null }, show: { legend: true, northArrow: true, scaleBar: true, crsInfo: true }, exportDpi: 300,
};
const legend = (n: number): LegendGroup[] => [{ title: 'Units', items: Array.from({ length: n }, (_, i) => ({ label: `unit ${i}`, symbol: { kind: 'point' as const, color: '#f00', stroke: '#000', radius: 4 } })) }];
const input = (layout: LayoutDoc, nLegend = 3): ComposeInput => ({
  layout, t: template(layout.page.size, layout.page.orientation), mapImage: 'data:,', toFrameMm: () => [0, 0], grid: null,
  legend: legend(nLegend), scaleVariation: 0.001, projectCrs: 'EPSG:31983', software: 'TerraForge test', synthetic: true, warnings: [],
});
// Minimal SVG reader (the test environment has no DOM): the composer emits flat, regular markup.
interface El { tag: string; attrs: Record<string, string>; text: string }
const unesc = (s: string) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&');
function elements(svg: string): El[] {
  const out: El[] = [];
  for (const m of svg.matchAll(/<(\w+)((?:\s+[\w:-]+="[^"]*")*)\s*\/?>(?:([^<]*)<\/\1>)?/g)) {
    const attrs: Record<string, string> = {};
    for (const a of m[2].matchAll(/([\w:-]+)="([^"]*)"/g)) attrs[a[1]] = unesc(a[2]);
    out.push({ tag: m[1], attrs, text: unesc(m[3] ?? '') });
  }
  return out;
}
/** Elements inside <g data-element="key"> (or data-annotation). */
function within(svg: string, attr: string, key: string): El[] {
  const start = svg.indexOf(`<g ${attr}="${key}"`);
  if (start < 0) return [];
  const end = svg.indexOf('</g>', start);
  return elements(svg.slice(svg.indexOf('>', start) + 1, end));
}
const num = (e: El | undefined, a: string) => Number(e?.attrs[a]);

describe('layout arrangement', () => {
  it('without stored positions keeps the template arrangement', () => {
    const c = input(base);
    const r = layoutRects(c);
    expect(r.frame).toEqual(c.t.frame);
    expect(r.legend.y).toBeCloseTo(r.title.y + r.title.h, 6);
    expect(r.info.y + r.info.h).toBeLessThanOrEqual(c.t.panel.y + c.t.panel.h + 1e-6);
    const img = elements(composeLayout(c).svg).find((e) => e.tag === 'image');
    expect(num(img, 'x')).toBeCloseTo(c.t.frame.x, 3);
    expect(num(img, 'width')).toBeCloseTo(c.t.frame.w, 3);
  });

  it('places every element in its stored rectangle', () => {
    const L: LayoutDoc = { ...base, items: { frame: { x: 10, y: 20, w: 200, h: 150 }, title: { x: 230, y: 200, w: 120, h: 20 }, scaleBar: { x: 20, y: 180, w: 60, h: 10 } } };
    const c = input(L);
    expect(frameRect(L, c.t)).toEqual({ x: 10, y: 20, w: 200, h: 150 });
    const { svg, rects } = composeLayout(c);
    const img = elements(svg).find((e) => e.tag === 'image');
    expect([num(img, 'x'), num(img, 'y'), num(img, 'width'), num(img, 'height')]).toEqual([10, 20, 200, 150]);
    const t = within(svg, 'data-element', 'title').find((e) => e.tag === 'text');
    expect(num(t, 'x')).toBe(230);
    expect(num(t, 'y')).toBeGreaterThan(200);
    expect(rects.title).toEqual({ x: 230, y: 200, w: 120, h: 20 });
    // the scale bar is a round length that fits its box
    const bars = within(svg, 'data-element', 'scaleBar').filter((e) => e.tag === 'rect');
    const right = Math.max(...bars.map((b) => num(b, 'x') + num(b, 'width')));
    expect(bars.length).toBeGreaterThan(2);
    expect(num(bars[0], 'x')).toBe(22);
    expect(right).toBeLessThanOrEqual(20 + 60 - 10 + 1e-6);
  });

  it('fits the legend to its box and reports what was omitted', () => {
    const L: LayoutDoc = { ...base, items: { legend: { x: 300, y: 40, w: 80, h: 40 } } };
    const { svg, warnings } = composeLayout(input(L, 40));
    const ys = within(svg, 'data-element', 'legend').filter((e) => e.tag === 'text').map((t) => num(t, 'y'));
    expect(ys.length).toBeGreaterThan(3);
    expect(Math.max(...ys)).toBeLessThanOrEqual(80 + 1e-6);
    expect(warnings.some((w) => /legend entries do not fit/.test(w))).toBe(true);
    expect(composeLayout(input(base, 3)).warnings).toEqual([]);
  });

  it('warns when text overflows a box that is too small', () => {
    const w = composeLayout(input({ ...base, items: { info: { x: 300, y: 200, w: 60, h: 8 }, title: { x: 300, y: 20, w: 25, h: 8 } } })).warnings;
    expect(w.some((x) => /information block/.test(x))).toBe(true);
    expect(w.some((x) => /title does not fit/.test(x))).toBe(true);
  });

  it('keeps boxes on the page with a minimum size', () => {
    expect(clampRect({ x: -20, y: 400, w: 2, h: 900 }, { w: 420, h: 297 }, [20, 8])).toEqual({ x: 0, y: 0, w: 20, h: 297 });
    expect(clampRect({ x: 410, y: 10, w: 50, h: 10 }, { w: 420, h: 297 })).toEqual({ x: 370, y: 10, w: 50, h: 10 });
  });

  it('scales the north arrow to its box', () => {
    const big = composeLayout(input({ ...base, items: { northArrow: { x: 50, y: 50, w: 20, h: 48 } } })).svg;
    const p = within(big, 'data-element', 'northArrow').find((e) => e.tag === 'path')!.attrs.d;
    const ys = [...p.matchAll(/,(-?[\d.]+)/g)].map((m) => Number(m[1]));
    expect(Math.max(...ys) - Math.min(...ys)).toBeCloseTo((18 - 4.5) * 2, 3);
  });

  it('draws annotations in points, escaped, optionally rotated', () => {
    const L: LayoutDoc = { ...base, annotations: [{ id: 'a1', text: 'Fault <F1>\nsecond line', x: 100, y: 60, size: 10, bold: true, color: '#b00020', rotate: -30 }] };
    const svg = composeLayout(input(L)).svg;
    expect(svg).toContain('<g data-annotation="a1" transform="rotate(-30 100 60)">');
    expect(svg).not.toContain('<F1>');
    const ts = within(svg, 'data-annotation', 'a1').filter((e) => e.tag === 'text');
    expect(ts.length).toBe(2);
    expect(ts[0].text).toBe('Fault <F1>');
    expect(num(ts[0], 'font-size')).toBeCloseTo(10 * PT_MM, 3);
    expect(ts[0].attrs['font-weight']).toBe('bold');
    expect(annotationBox(L.annotations![0]).h).toBeCloseTo(2 * 10 * PT_MM * 1.25 + 10 * PT_MM * 0.3, 6);
  });
});

describe('location (inset) map', () => {
  const withInset: LayoutDoc = { ...base, show: { ...base.show, inset: true } };
  it('defaults to the lower-left corner inside the frame and outlines the main frame', () => {
    const c = { ...input(withInset), inset: { image: 'data:,', box: [20, 10, 30, 18] as [number, number, number, number], scale: 250000 } };
    const r = layoutRects(c).inset;
    const f = c.t.frame;
    expect(r.x).toBeGreaterThanOrEqual(f.x);
    expect(r.y + r.h).toBeLessThanOrEqual(f.y + f.h);
    expect(r.w / r.h).toBeCloseTo(4 / 3, 1);
    const { svg, warnings } = composeLayout(c);
    const els = within(svg, 'data-element', 'inset');
    const img = els.find((e) => e.tag === 'image');
    expect(num(img, 'x')).toBeCloseTo(r.x, 3);
    const box = els.find((e) => e.attrs['data-role'] === 'extent');
    expect(num(box, 'x')).toBeCloseTo(r.x + 20, 3);
    expect(num(box, 'width')).toBeCloseTo(10, 3);
    expect(num(box, 'height')).toBeCloseTo(8, 3);
    expect(els.some((e) => e.text.includes('Location · 1:250 000'))).toBe(true);
    expect(warnings).toEqual([]);
  });
  it('is absent unless switched on, follows a stored rectangle, and warns about a useless scale', () => {
    const off = composeLayout({ ...input(base), inset: { image: 'data:,', box: [0, 0, 5, 5], scale: 1e5 } });
    expect(off.svg).not.toContain('data-element="inset"');
    const moved: LayoutDoc = { ...withInset, items: { inset: { x: 300, y: 200, w: 60, h: 45 } } };
    const c = { ...input(moved), inset: { image: 'data:,', box: [1, 1, 59, 44] as [number, number, number, number], scale: 20000 } };
    expect(layoutRects(c).inset).toEqual({ x: 300, y: 200, w: 60, h: 45 });
    const w = composeLayout(c).warnings.join(' ');
    expect(w).toContain('barely shows more than the map frame');
    expect(w).toContain('not at a smaller scale');
  });
  it('marks a frame too small to outline with a cross, and picks an automatic scale', () => {
    const c = { ...input(withInset), inset: { image: 'data:,', box: [30, 20, 30.4, 20.3] as [number, number, number, number], scale: 5e6 } };
    const box = within(composeLayout(c).svg, 'data-element', 'inset').find((e) => e.attrs['data-role'] === 'extent');
    expect(box?.tag).toBe('path');
    // frame 300 mm wide in an inset 75 mm wide at 1:25 000 -> about 1:500 000 (frame a fifth of the inset)
    expect(autoInsetScale(25000, 300, 75)).toBe(500000);
    expect(insetRect(withInset, c.t)).toEqual(defaultInsetRect(frameRect(withInset, c.t)));
  });
});
