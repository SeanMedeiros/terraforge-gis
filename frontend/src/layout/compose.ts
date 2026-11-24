import type { LayoutDoc } from '../api/types';
import { crossingsX, crossingsY, formatGridValue, scaleBar, wrap, type Template } from './geometry';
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

export function composeSvg(c: ComposeInput): string {
  const { layout: L, t } = c;
  const { w: W, h: H } = t.page;
  const f = t.frame;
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

  // ---- panel
  const p = t.panel;
  const cols = t.columns === 2 ? [{ x: p.x, w: p.w * 0.56 - 3 }, { x: p.x + p.w * 0.56 + 3, w: p.w * 0.44 - 3 }] : [{ x: p.x, w: p.w }, { x: p.x, w: p.w }];
  // bottom/info block (column 2 in portrait, bottom of the single column in landscape)
  const info: string[] = [];
  const infoCol = cols[1];
  const infoLines: { s: string; size: number; weight?: string; fill?: string }[] = [];
  const add = (s: string, size = 2.3, weight?: string, fill?: string) => wrap(s, infoCol.w, size).forEach((ln) => infoLines.push({ s: ln, size, weight, fill }));
  const sb = scaleBar(L.scale, Math.min(70, infoCol.w - 4));
  const graphicsH = (L.show.northArrow || L.show.scaleBar ? 26 : 0);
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
  const infoH = graphicsH + infoLines.reduce((a, l) => a + l.size * 1.3, 0) + 2;
  let iy = t.columns === 2 ? p.y : p.y + p.h - infoH;
  if (graphicsH) {
    if (L.show.northArrow) {
      const ax = infoCol.x + 7;
      const ay = iy + 2;
      info.push(text(ax, ay + 3.2, 'N', 3.4, { anchor: 'middle', weight: 'bold' }),
        `<path d="M${n(ax)},${n(ay + 4.5)} L${n(ax + 4)},${n(ay + 18)} L${n(ax)},${n(ay + 15)} L${n(ax - 4)},${n(ay + 18)} Z" fill="#ffffff" stroke="#1d1d1d" stroke-width="0.35"/>`,
        `<path d="M${n(ax)},${n(ay + 4.5)} L${n(ax)},${n(ay + 15)} L${n(ax - 4)},${n(ay + 18)} Z" fill="#1d1d1d"/>`,
        text(ax, ay + 21, 'true north', 1.8, { anchor: 'middle', fill: '#555' }));
    }
    if (L.show.scaleBar) {
      const sx = infoCol.x + (L.show.northArrow ? 18 : 2);
      const sy = iy + 9;
      const seg = sb.mm / sb.segments;
      for (let i = 0; i < sb.segments; i++) {
        info.push(`<rect x="${n(sx + i * seg)}" y="${n(sy)}" width="${n(seg)}" height="1.6" fill="${i % 2 ? '#ffffff' : '#1d1d1d'}" stroke="#1d1d1d" stroke-width="0.2"/>`);
      }
      for (const i of [0, sb.segments / 2, sb.segments].filter((v) => Number.isInteger(v))) info.push(text(sx + i * seg, sy - 1.2, sb.label(i), 2.1, { anchor: 'middle' }));
      info.push(text(sx + sb.mm + 2, sy + 1.5, sb.unit, 2.1));
    }
    iy += graphicsH;
  }
  for (const l of infoLines) {
    iy += l.size * 1.3;
    info.push(text(infoCol.x, iy, l.s, l.size, { weight: l.weight, fill: l.fill }));
  }

  // ---- title + legend (column 1)
  const head: string[] = [];
  const lc = cols[0];
  let y = p.y + (t.columns === 2 ? 0 : 1);
  for (const ln of wrap(L.title || 'Untitled map', lc.w, 6)) { y += 6.6; head.push(text(lc.x, y, ln, 6, { weight: 'bold' })); }
  if (L.subtitle) for (const ln of wrap(L.subtitle, lc.w, 3.4)) { y += 4.4; head.push(text(lc.x, y, ln, 3.4, { fill: '#333' })); }
  y += 3;
  head.push(`<line x1="${n(lc.x)}" y1="${n(y)}" x2="${n(lc.x + lc.w)}" y2="${n(y)}" stroke="#1d1d1d" stroke-width="0.3"/>`);
  const legendBottom = t.columns === 2 ? p.y + p.h : p.y + p.h - infoH - 3;
  const leg: string[] = [];
  if (L.show.legend && c.legend.length) {
    const rows = c.legend.reduce((a, g) => a + 1 + g.items.length + (g.note ? 1 : 0), 0);
    const avail = legendBottom - y - 8;
    let rowH = Math.min(5.2, Math.max(3.4, avail / Math.max(1, rows)));
    const fs = Math.min(2.6, rowH * 0.55);
    y += 5.5;
    leg.push(text(lc.x, y, 'Legend', 3.4, { weight: 'bold' }));
    let truncated = 0;
    outer: for (const g of c.legend) {
      if (y + rowH * 1.2 > legendBottom) { truncated += g.items.length + 1; continue; }
      y += rowH * 1.1;
      if (g.items.length === 1 && !g.items[0].label) {
        // single-symbol layer: symbol and layer name on one row
        leg.push(symbolSvg(g.items[0].symbol, lc.x + 1, y - rowH * 0.62, 8, rowH * 0.62));
        leg.push(text(lc.x + 11, y - rowH * 0.12, g.title, fs));
        if (g.note && y + rowH <= legendBottom) { y += rowH * 0.85; leg.push(text(lc.x + 11, y, g.note, fs * 0.85, { fill: '#555' })); }
        continue;
      }
      leg.push(text(lc.x, y, g.title, fs + 0.3, { weight: 'bold' }));
      for (const it of g.items) {
        if (y + rowH > legendBottom) { truncated += 1; continue outer; }
        y += rowH;
        leg.push(symbolSvg(it.symbol, lc.x + 1, y - rowH * 0.62, 8, rowH * 0.62));
        for (const [k, ln] of wrap(it.label, lc.w - 12, fs).slice(0, 2).entries()) leg.push(text(lc.x + 11, y - (k ? -fs * 1.1 : 0) - rowH * 0.12, ln, fs));
      }
      if (g.note && y + rowH <= legendBottom) { y += rowH * 0.85; leg.push(text(lc.x + 1, y, g.note, fs * 0.85, { fill: '#555' })); }
    }
    if (truncated) { rowH = 3; leg.push(text(lc.x, Math.min(legendBottom, y + 4), `… ${truncated} legend entries omitted (too many for the panel)`, 2, { fill: '#b00020' })); }
  }

  if (c.warnings.length) {
    // shown in the composer UI, not printed
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="${n(W)}mm" height="${n(H)}mm" viewBox="0 0 ${n(W)} ${n(H)}">` +
    `<title>${esc(L.title)}</title>${parts.join('')}${head.join('')}${leg.join('')}${info.join('')}</svg>`;
}
