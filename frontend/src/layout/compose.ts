import type { LayoutDoc } from '../api/types';
import { crossingsX, crossingsY, formatGridValue, scaleBar, wrap, type Rect, type Template } from './geometry';
import type { LegendGroup, LegendSymbol } from './legend';

export interface GridData {
  crs: { name: string; code: string | null; units: string | null; is_geographic: boolean };
  interval: number;
  lines: { axis: 'x' | 'y'; value: number; coords: [number, number][] }[];
  centre: { meridian_convergence_deg: number | null; point_scale_factor: number | null };
}

export interface ComposeInput {
  layout: LayoutDoc;
  t: Template;
  mapImage: string;
  toFrameMm: (lon: number, lat: number) => [number, number];
  grid: GridData | null;
  legend: LegendGroup[];
  scaleVariation: number;
  projectCrs: string;
  software: string;
  synthetic: boolean;
  warnings: string[];
}

const FONT = 'Helvetica, Arial, sans-serif';
const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const n = (v: number) => (Math.round(v * 1000) / 1000).toString();

function text(x: number, y: number, s: string, size: number, opts: { weight?: string; anchor?: string; fill?: string; rotate?: number } = {}) {
  const tr = opts.rotate ? ` transform="rotate(${opts.rotate} ${n(x)} ${n(y)})"` : '';
  return `<text x="${n(x)}" y="${n(y)}" font-family="${FONT}" font-size="${n(size)}" font-weight="${opts.weight ?? 'normal'}" text-anchor="${opts.anchor ?? 'start'}" fill="${opts.fill ?? '#1d1d1d'}"${tr}>${esc(s)}</text>`;
}

function symbolSvg(sym: LegendSymbol, x: number, y: number, w: number, h: number): string {
  switch (sym.kind) {
    case 'fill': {
      let s = `<rect x="${n(x)}" y="${n(y)}" width="${n(w)}" height="${n(h)}" fill="${sym.color}" fill-opacity="${sym.opacity}" stroke="${sym.stroke}" stroke-width="0.2"/>`;
      if (sym.pattern) s += `<image x="${n(x)}" y="${n(y)}" width="${n(w)}" height="${n(h)}" preserveAspectRatio="none" href="${patternTile(sym.pattern, w, h)}"/>`;
      return s;
    }
    case 'line': {
      const dash = sym.dash ? ` stroke-dasharray="${sym.dash.map((d) => n(d * 0.35)).join(' ')}"` : '';
      let s = `<line x1="${n(x)}" y1="${n(y + h / 2)}" x2="${n(x + w)}" y2="${n(y + h / 2)}" stroke="${sym.color}" stroke-width="${n(Math.max(0.25, sym.width * 0.26))}"${dash}/>`;
      if (sym.decoration) s += `<image x="${n(x + w / 2 - 1.6)}" y="${n(y + h / 2 - 3.2)}" width="4.2" height="6.4" href="${sym.decoration}"/>`;
      return s;
    }
    case 'point':
      return `<circle cx="${n(x + w / 2)}" cy="${n(y + h / 2)}" r="${n(Math.min(h / 2, sym.radius * 0.26))}" fill="${sym.color}" stroke="${sym.stroke}" stroke-width="0.2"/>`;
    case 'image':
      return `<image x="${n(x + w / 2 - h * 0.75)}" y="${n(y - h * 0.25)}" width="${n(h * 1.5)}" height="${n(h * 1.5)}" href="${sym.src}"/>`;
    case 'ramp': {
      const k = sym.colors.length;
      return sym.colors.map((c, i) => `<rect x="${n(x + (w * i) / k)}" y="${n(y)}" width="${n(w / k + 0.05)}" height="${n(h)}" fill="${c}"/>`).join('') +
        `<rect x="${n(x)}" y="${n(y)}" width="${n(w)}" height="${n(h)}" fill="none" stroke="#555" stroke-width="0.15"/>`;
    }
  }
}

let patternCache: Record<string, string> = {};
let patternFactory: ((id: string, wPx: number, hPx: number) => string | null) | null = null;
export function setPatternFactory(f: (id: string, wPx: number, hPx: number) => string | null) { patternFactory = f; patternCache = {}; }
/** Swatch image already tiled to the swatch aspect ratio (no reliance on preserveAspectRatio, unsupported by svg2pdf). */
function patternTile(id: string, wMm: number, hMm: number): string {
  // map millimetres to the pattern's CSS-pixel scale so the legend matches the map at 96 dpi
  const k = `${id}|${wMm.toFixed(2)}|${hMm.toFixed(2)}`;
  if (!(k in patternCache)) patternCache[k] = patternFactory?.(id, wMm / (25.4 / 96), hMm / (25.4 / 96)) ?? '';
  return patternCache[k];
}

export type ElementKey = 'frame' | 'title' | 'legend' | 'info' | 'northArrow' | 'scaleBar';
export const ELEMENT_LABEL: Record<ElementKey, string> = {
  frame: 'Map frame', title: 'Title', legend: 'Legend', info: 'Information', northArrow: 'North arrow', scaleBar: 'Scale bar',
};
export const MIN_SIZE: Record<ElementKey, [number, number]> = {
  frame: [30, 30], title: [20, 8], legend: [20, 15], info: [20, 8], northArrow: [5, 10], scaleBar: [25, 8],
};

export interface Composed { svg: string; rects: Record<ElementKey, Rect>; warnings: string[] }

/** Keep a rectangle on the page with at least the element's minimum size. */
export function clampRect(r: Rect, page: { w: number; h: number }, min: [number, number] = [5, 5]): Rect {
  const w = Math.min(page.w, Math.max(min[0], r.w));
  const h = Math.min(page.h, Math.max(min[1], r.h));
  return { x: Math.min(page.w - w, Math.max(0, r.x)), y: Math.min(page.h - h, Math.max(0, r.y)), w, h };
}

/** Effective map-frame rectangle (needed before the map is rendered). */
export function frameRect(L: LayoutDoc, t: Template): Rect {
  const o = L.items?.frame;
  return o ? clampRect(o, t.page, MIN_SIZE.frame) : t.frame;
}

type Line = { s: string; size: number; weight?: string; fill?: string };

function infoLines(c: ComposeInput, width: number): Line[] {
  const L = c.layout;
  const out: Line[] = [];
  const add = (s: string, size = 2.3, weight?: string, fill?: string) => wrap(s, width, size).forEach((ln) => out.push({ s: ln, size, weight, fill }));
  if (L.show.crsInfo) {
    add(`Scale 1:${Math.round(L.scale).toLocaleString('en-US').replace(/,/g, ' ')} at the map centre`, 2.6, 'bold');
    add(`Display projection: Web Mercator (EPSG:3857). Scale varies by up to ${(c.scaleVariation * 100).toFixed(2)} % within the frame.`);
    add(`Project CRS: ${c.projectCrs}`);
    if (c.grid && L.grid.show) {
      add(`Grid: ${c.grid.crs.name}${c.grid.crs.code ? ` (${c.grid.crs.code})` : ''}, interval ${c.grid.interval.toLocaleString('en-US')} ${c.grid.crs.units === 'metre' ? 'm' : c.grid.crs.units ?? ''}`);
      if (c.grid.centre.meridian_convergence_deg !== null && !c.grid.crs.is_geographic) {
        add(`Meridian convergence at centre: ${c.grid.centre.meridian_convergence_deg.toFixed(3)}° · point scale factor ${c.grid.centre.point_scale_factor?.toFixed(6) ?? '—'} (PROJ)`);
      }
    }
  }
  if (L.author || L.organization || L.date) add([L.author, L.organization, L.date].filter(Boolean).join(' · '));
  if (L.sources) { add('Data sources', 2.4, 'bold'); add(L.sources, 2.1); }
  if (L.notes) { add('Notes', 2.4, 'bold'); add(L.notes, 2.1); }
  if (c.synthetic) add('This map contains SYNTHETIC data. It does not represent real observations.', 2.4, 'bold', '#b00020');
  add(c.software, 1.9, undefined, '#666666');
  return out;
}

const linesH = (ls: Line[]) => ls.reduce((a, l) => a + l.size * 1.3, 0);

function titleLines(L: LayoutDoc, width: number): Line[] {
  const out: Line[] = wrap(L.title || 'Untitled map', width, 6).map((s) => ({ s, size: 6, weight: 'bold' }));
  if (L.subtitle) out.push(...wrap(L.subtitle, width, 3.4).map((s) => ({ s, size: 3.4, fill: '#333' })));
  return out;
}
const titleH = (ls: Line[]) => ls.reduce((a, l) => a + (l.size === 6 ? 6.6 : 4.4), 0) + 3;

/** Element rectangles: the template's automatic arrangement, replaced by the layout's stored positions where present. */
export function layoutRects(c: ComposeInput): Record<ElementKey, Rect> {
  const { layout: L, t } = c;
  const p = t.panel;
  const cols = t.columns === 2 ? [{ x: p.x, w: p.w * 0.56 - 3 }, { x: p.x + p.w * 0.56 + 3, w: p.w * 0.44 - 3 }] : [{ x: p.x, w: p.w }, { x: p.x, w: p.w }];
  const ic = cols[1];
  const lc = cols[0];
  const graphicsH = L.show.northArrow || L.show.scaleBar ? 26 : 0;
  const textH = linesH(infoLines(c, L.items?.info?.w ?? ic.w)) + 2;
  const infoH = graphicsH + textH;
  const iy = t.columns === 2 ? p.y : p.y + p.h - infoH;
  const ty = p.y + (t.columns === 2 ? 0 : 1);
  const tH = titleH(titleLines(L, L.items?.title?.w ?? lc.w));
  const legendBottom = t.columns === 2 ? p.y + p.h : p.y + p.h - infoH - 3;
  const def: Record<ElementKey, Rect> = {
    frame: t.frame,
    title: { x: lc.x, y: ty, w: lc.w, h: tH },
    legend: { x: lc.x, y: ty + tH, w: lc.w, h: Math.max(15, legendBottom - ty - tH) },
    info: { x: ic.x, y: iy + graphicsH, w: ic.w, h: textH },
    northArrow: { x: ic.x + 2, y: iy, w: 10, h: 24 },
    scaleBar: { x: ic.x + (L.show.northArrow ? 18 : 2), y: iy + 3, w: Math.min(70, ic.w - 4) + 12, h: 10 },
  };
  const out = {} as Record<ElementKey, Rect>;
  for (const k of Object.keys(def) as ElementKey[]) {
    const o = L.items?.[k];
    out[k] = o ? clampRect(o, t.page, MIN_SIZE[k]) : def[k];
  }
  return out;
}

export function composeSvg(c: ComposeInput): string {
  return composeLayout(c).svg;
}

export function composeLayout(c: ComposeInput): Composed {
  const { layout: L, t } = c;
  const { w: W, h: H } = t.page;
  const R = layoutRects(c);
  const f = R.frame;
  const warnings: string[] = [];
  const parts: string[] = [];
  parts.push(`<rect x="0" y="0" width="${n(W)}" height="${n(H)}" fill="#ffffff"/>`);
  parts.push(`<defs><clipPath id="frameclip"><rect x="${n(f.x)}" y="${n(f.y)}" width="${n(f.w)}" height="${n(f.h)}"/></clipPath></defs>`);
  parts.push(`<image x="${n(f.x)}" y="${n(f.y)}" width="${n(f.w)}" height="${n(f.h)}" preserveAspectRatio="none" href="${c.mapImage}"/>`);

  // ---- coordinate grid
  if (c.grid && L.grid.show) {
    const g = c.grid;
    const lines: string[] = [];
    const labels: string[] = [];
    for (const ln of g.lines) {
      const pts = ln.coords.map(([lo, la]) => c.toFrameMm(lo, la));
      lines.push(`<polyline fill="none" stroke="#1d2a33" stroke-opacity="0.55" stroke-width="0.15" points="${pts.map(([x, y]) => `${n(x + f.x)},${n(y + f.y)}`).join(' ')}"/>`);
      const lab = formatGridValue(ln.value, ln.axis, g.crs.is_geographic);
      if (ln.axis === 'x') {
        for (const x of crossingsY(pts, 0)) if (x >= 0 && x <= f.w) labels.push(text(f.x + x, f.y - 1.4, lab, 2.1, { anchor: 'middle' }));
        for (const x of crossingsY(pts, f.h)) if (x >= 0 && x <= f.w) labels.push(text(f.x + x, f.y + f.h + 3.2, lab, 2.1, { anchor: 'middle' }));
      } else {
        for (const y of crossingsX(pts, 0)) if (y >= 0 && y <= f.h) labels.push(text(f.x - 1.4, f.y + y, lab, 2.1, { anchor: 'middle', rotate: -90 }));
        for (const y of crossingsX(pts, f.w)) if (y >= 0 && y <= f.h) labels.push(text(f.x + f.w + 1.4, f.y + y, lab, 2.1, { anchor: 'middle', rotate: 90 }));
      }
    }
    parts.push(`<g clip-path="url(#frameclip)">${lines.join('')}</g>`, ...labels);
  }
  parts.push(`<rect x="${n(f.x)}" y="${n(f.y)}" width="${n(f.w)}" height="${n(f.h)}" fill="none" stroke="#1d1d1d" stroke-width="0.4"/>`);

  // ---- north arrow (drawn for a 10 × 24 mm box, scaled to its rectangle's height)
  const info: string[] = [];
  if (L.show.northArrow) {
    const r = R.northArrow;
    const k = r.h / 24;
    const ax = r.x + r.w / 2;
    const ay = r.y + 2 * k;
    info.push(`<g data-element="northArrow">`, text(ax, ay + 3.2 * k, 'N', 3.4 * k, { anchor: 'middle', weight: 'bold' }),
      `<path d="M${n(ax)},${n(ay + 4.5 * k)} L${n(ax + 4 * k)},${n(ay + 18 * k)} L${n(ax)},${n(ay + 15 * k)} L${n(ax - 4 * k)},${n(ay + 18 * k)} Z" fill="#ffffff" stroke="#1d1d1d" stroke-width="0.35"/>`,
      `<path d="M${n(ax)},${n(ay + 4.5 * k)} L${n(ax)},${n(ay + 15 * k)} L${n(ax - 4 * k)},${n(ay + 18 * k)} Z" fill="#1d1d1d"/>`,
      text(ax, ay + 21 * k, 'true north', 1.8 * Math.max(0.8, Math.min(1.5, k)), { anchor: 'middle', fill: '#555' }), '</g>');
  }
  // ---- scale bar (round length that fits the rectangle)
  if (L.show.scaleBar) {
    const r = R.scaleBar;
    const sb = scaleBar(L.scale, Math.max(8, r.w - 12));
    const sx = r.x + 2;
    const sy = r.y + 6;
    const seg = sb.mm / sb.segments;
    info.push('<g data-element="scaleBar">');
    for (let i = 0; i < sb.segments; i++) {
      info.push(`<rect x="${n(sx + i * seg)}" y="${n(sy)}" width="${n(seg)}" height="1.6" fill="${i % 2 ? '#ffffff' : '#1d1d1d'}" stroke="#1d1d1d" stroke-width="0.2"/>`);
    }
    for (const i of [0, sb.segments / 2, sb.segments].filter((v) => Number.isInteger(v))) info.push(text(sx + i * seg, sy - 1.2, sb.label(i), 2.1, { anchor: 'middle' }));
    info.push(text(sx + sb.mm + 2, sy + 1.5, sb.unit, 2.1), '</g>');
  }
  // ---- information text
  {
    const r = R.info;
    const ls = infoLines(c, r.w);
    let iy = r.y;
    info.push('<g data-element="info">');
    for (const l of ls) { iy += l.size * 1.3; info.push(text(r.x, iy, l.s, l.size, { weight: l.weight, fill: l.fill })); }
    info.push('</g>');
    if (iy > r.y + r.h + 1) warnings.push(`The information block needs ${(iy - r.y).toFixed(0)} mm but its box is ${r.h.toFixed(0)} mm high: text runs past the box.`);
  }

  // ---- title
  const head: string[] = ['<g data-element="title">'];
  {
    const r = R.title;
    let y = r.y;
    for (const l of titleLines(L, r.w)) { y += l.size === 6 ? 6.6 : 4.4; head.push(text(r.x, y, l.s, l.size, { weight: l.weight, fill: l.fill })); }
    y += 3;
    head.push(`<line x1="${n(r.x)}" y1="${n(y)}" x2="${n(r.x + r.w)}" y2="${n(y)}" stroke="#1d1d1d" stroke-width="0.3"/>`, '</g>');
    if (y > r.y + r.h + 1) warnings.push('The title does not fit its box: make the box taller or the title shorter.');
  }

  // ---- legend (fitted to its rectangle: row height shrinks to 3.4 mm, then entries are omitted with a notice)
  const leg: string[] = ['<g data-element="legend">'];
  if (L.show.legend && c.legend.length) {
    const r = R.legend;
    const legendBottom = r.y + r.h;
    let y = r.y;
    const rows = c.legend.reduce((a, g) => a + 1 + g.items.length + (g.note ? 1 : 0), 0);
    const avail = legendBottom - y - 8;
    const rowH = Math.min(5.2, Math.max(3.4, avail / Math.max(1, rows)));
    const fs = Math.min(2.6, rowH * 0.55);
    y += 5.5;
    leg.push(text(r.x, y, 'Legend', 3.4, { weight: 'bold' }));
    let truncated = 0;
    outer: for (const g of c.legend) {
      if (y + rowH * 1.2 > legendBottom) { truncated += g.items.length + 1; continue; }
      y += rowH * 1.1;
      if (g.items.length === 1 && !g.items[0].label) {
        leg.push(symbolSvg(g.items[0].symbol, r.x + 1, y - rowH * 0.62, 8, rowH * 0.62));
        leg.push(text(r.x + 11, y - rowH * 0.12, g.title, fs));
        if (g.note && y + rowH <= legendBottom) { y += rowH * 0.85; leg.push(text(r.x + 11, y, g.note, fs * 0.85, { fill: '#555' })); }
        continue;
      }
      leg.push(text(r.x, y, g.title, fs + 0.3, { weight: 'bold' }));
      for (const it of g.items) {
        if (y + rowH > legendBottom) { truncated += 1; continue outer; }
        y += rowH;
        leg.push(symbolSvg(it.symbol, r.x + 1, y - rowH * 0.62, 8, rowH * 0.62));
        for (const [k, ln] of wrap(it.label, r.w - 12, fs).slice(0, 2).entries()) leg.push(text(r.x + 11, y - (k ? -fs * 1.1 : 0) - rowH * 0.12, ln, fs));
      }
      if (g.note && y + rowH <= legendBottom) { y += rowH * 0.85; leg.push(text(r.x + 1, y, g.note, fs * 0.85, { fill: '#555' })); }
    }
    if (truncated) {
      leg.push(text(r.x, Math.min(legendBottom, y + 4), `… ${truncated} legend entries omitted (too many for the panel)`, 2, { fill: '#b00020' }));
      warnings.push(`${truncated} legend entries do not fit the legend box and were omitted.`);
    }
  }
  leg.push('</g>');

  // ---- free text annotations
  const ann: string[] = [];
  for (const a of L.annotations ?? []) {
    const size = Math.max(4, Math.min(72, a.size)) * PT_MM;
    const linesA = (a.text || '').split('\n');
    const g = linesA.map((s, i) => text(a.x, a.y + size + i * size * 1.25, s, size, { weight: a.bold ? 'bold' : 'normal', fill: a.color || '#1d1d1d' })).join('');
    ann.push(a.rotate ? `<g data-annotation="${esc(a.id)}" transform="rotate(${n(a.rotate)} ${n(a.x)} ${n(a.y)})">${g}</g>` : `<g data-annotation="${esc(a.id)}">${g}</g>`);
  }

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${n(W)}mm" height="${n(H)}mm" viewBox="0 0 ${n(W)} ${n(H)}">` +
    `<title>${esc(L.title)}</title>${parts.join('')}${head.join('')}${leg.join('')}${info.join('')}${ann.join('')}</svg>`;
  return { svg, rects: R, warnings };
}

/** Typographic point in millimetres. */
export const PT_MM = 25.4 / 72;

/** Approximate box of an annotation (for the composer's drag handles). */
export function annotationBox(a: { x: number; y: number; text: string; size: number }): Rect {
  const size = a.size * PT_MM;
  const lines = (a.text || ' ').split('\n');
  return { x: a.x, y: a.y, w: Math.max(4, Math.max(...lines.map((l) => l.length)) * size * 0.55), h: lines.length * size * 1.25 + size * 0.3 };
}
