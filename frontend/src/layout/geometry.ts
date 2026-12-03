/** Pure layout geometry helpers (page sizes, template, scale bar, grid labels). Units: millimetres. */

export type PageSize = 'A4' | 'A3' | 'A2' | 'A1' | 'Letter';
export type Orientation = 'landscape' | 'portrait';

export const PAGE_MM: Record<PageSize, [number, number]> = {
  A4: [210, 297], A3: [297, 420], A2: [420, 594], A1: [594, 841], Letter: [215.9, 279.4],
};

/** CSS pixel size used by browsers/MapLibre: 1/96 inch. */
export const CSS_PX_MM = 25.4 / 96;
export const CSS_PX_M = CSS_PX_MM / 1000;

export function pageSize(size: PageSize, o: Orientation): { w: number; h: number } {
  const [a, b] = PAGE_MM[size];
  return o === 'landscape' ? { w: b, h: a } : { w: a, h: b };
}

export interface Rect { x: number; y: number; w: number; h: number }

export interface Template { page: { w: number; h: number }; frame: Rect; panel: Rect; columns: 1 | 2 }

/** Standard template: map frame plus an information panel (right in landscape, bottom in portrait). */
export function template(size: PageSize, o: Orientation): Template {
  const page = pageSize(size, o);
  const m = Math.max(8, Math.min(page.w, page.h) * 0.045); // outer margin
  const lab = 7; // room for grid labels around the frame
  if (o === 'landscape') {
    const pw = Math.max(62, page.w * 0.24);
    const frame = { x: m + lab, y: m + lab, w: page.w - 2 * m - pw - 2 * lab - 4, h: page.h - 2 * m - 2 * lab };
    return { page, frame, panel: { x: frame.x + frame.w + lab + 4, y: m, w: pw, h: page.h - 2 * m }, columns: 1 };
  }
  const frame = { x: m + lab, y: m + lab, w: page.w - 2 * m - 2 * lab, h: (page.h - 2 * m) * 0.66 };
  const py = frame.y + frame.h + lab + 2;
  return { page, frame, panel: { x: m, y: py, w: page.w - 2 * m, h: page.h - m - py }, columns: 2 };
}

/** MapLibre zoom that renders `scale` (denominator) at latitude `lat` when 1 CSS px = 0.2646 mm on paper. */
export function zoomForPrintScale(lat: number, scale: number): number {
  const mpp = scale * CSS_PX_M;
  return Math.log2((2 * Math.PI * 6378137 * Math.cos((lat * Math.PI) / 180)) / (512 * mpp));
}

/** Web Mercator scale varies as 1/cos(lat): relative error at the frame's top/bottom vs. the centre. */
export function mercatorScaleVariation(latCentre: number, latTop: number, latBottom: number): number {
  const c = Math.cos((latCentre * Math.PI) / 180);
  const r = (l: number) => Math.abs(Math.cos((l * Math.PI) / 180) / c - 1);
  return Math.max(r(latTop), r(latBottom));
}

export interface ScaleBar { groundM: number; mm: number; segments: number; label: (i: number) => string; unit: string }

/** Graphic scale bar: round ground length (1-2-5 series) not longer than maxMm on paper. */
export function scaleBar(scale: number, maxMm: number): ScaleBar {
  const maxGround = (maxMm / 1000) * scale;
  const exp = Math.floor(Math.log10(maxGround));
  let ground = 10 ** exp;
  for (const f of [5, 2, 1]) {
    if (f * 10 ** exp <= maxGround) { ground = f * 10 ** exp; break; }
  }
  const segments = ground / 10 ** Math.floor(Math.log10(ground)) === 2 ? 4 : ground / 10 ** Math.floor(Math.log10(ground)) === 5 ? 5 : 4;
  const km = ground >= 1000;
  const unit = km ? 'km' : 'm';
  const fmt = (v: number) => {
    const x = km ? v / 1000 : v;
    return Number.isInteger(x) ? String(x) : x.toFixed(x < 1 ? 2 : 1).replace(/\.?0+$/, '');
  };
  return { groundM: ground, mm: (ground / scale) * 1000, segments, unit, label: (i) => fmt((ground * i) / segments) };
}

/** Round a scale denominator to a "nice" value (1, 1.25, 2, 2.5, 5 x 10^n). */
export function niceScale(den: number): number {
  const e = 10 ** Math.floor(Math.log10(den));
  const cands = [1, 1.25, 2, 2.5, 5, 10].map((m) => m * e);
  return cands.reduce((a, b) => (Math.abs(Math.log(b / den)) < Math.abs(Math.log(a / den)) ? b : a));
}

export function formatGridValue(value: number, axis: 'x' | 'y', geographic: boolean): string {
  if (!geographic) {
    // metres with thin-space thousands grouping, e.g. 7 795 000
    return Math.round(value).toLocaleString('en-US').replace(/,/g, ' ');
  }
  const hemi = axis === 'x' ? (value < 0 ? 'W' : 'E') : value < 0 ? 'S' : 'N';
  const a = Math.abs(value);
  let d = Math.floor(a);
  let m = Math.round((a - d) * 60 * 100) / 100;
  if (m >= 60) { d += 1; m -= 60; }
  const ms = Number.isInteger(m) ? String(m).padStart(2, '0') : m.toFixed(2);
  return m === 0 ? `${d}°${hemi}` : `${d}°${ms}′${hemi}`;
}

/** Points where a polyline (frame coordinates) crosses the horizontal line y = yc. */
export function crossingsY(pts: [number, number][], yc: number): number[] {
  const out: number[] = [];
  for (let i = 1; i < pts.length; i++) {
    const [x0, y0] = pts[i - 1];
    const [x1, y1] = pts[i];
    if ((y0 - yc) * (y1 - yc) <= 0 && y0 !== y1) out.push(x0 + ((yc - y0) / (y1 - y0)) * (x1 - x0));
  }
  return out;
}

export function crossingsX(pts: [number, number][], xc: number): number[] {
  return crossingsY(pts.map(([x, y]) => [y, x]), xc);
}

/** Greedy word wrap by estimated glyph width (Helvetica average ~0.52 em). */
export function wrap(text: string, widthMm: number, fontMm: number): string[] {
  const maxChars = Math.max(8, Math.floor(widthMm / (fontMm * 0.52)));
  const lines: string[] = [];
  for (const para of text.split('\n')) {
    let cur = '';
    for (const w of para.split(/\s+/)) {
      if (!w) continue;
      if ((cur + ' ' + w).trim().length > maxChars && cur) { lines.push(cur); cur = w; } else cur = (cur + ' ' + w).trim();
    }
    lines.push(cur);
  }
  return lines;
}

export interface Guide { axis: 'x' | 'y'; at: number }

/**
 * Snap a rectangle being moved (all edges and the centre) or resized (right and bottom edges) to the edges and centres of
 * other rectangles and of the page, when within `tol` millimetres. Returns the snapped rectangle and the guide lines that
 * caught it (vertical guides: axis 'x' at a page x; horizontal: axis 'y').
 */
export function snapRect(r: Rect, others: Rect[], page: { w: number; h: number }, mode: 'move' | 'resize', tol = 2): { rect: Rect; guides: Guide[] } {
  const targetsX = [0, page.w / 2, page.w, ...others.flatMap((o) => [o.x, o.x + o.w / 2, o.x + o.w])];
  const targetsY = [0, page.h / 2, page.h, ...others.flatMap((o) => [o.y, o.y + o.h / 2, o.y + o.h])];
  const best = (cands: { v: number }[], targets: number[]) => {
    let pick: { d: number; shift: number; at: number } | null = null;
    for (const c of cands) for (const t of targets) {
      const d = Math.abs(t - c.v);
      if (d <= tol && (!pick || d < pick.d)) pick = { d, shift: t - c.v, at: t };
    }
    return pick;
  };
  const out = { ...r };
  const guides: Guide[] = [];
  if (mode === 'move') {
    const bx = best([{ v: r.x }, { v: r.x + r.w / 2 }, { v: r.x + r.w }], targetsX);
    if (bx) { out.x = r.x + bx.shift; guides.push({ axis: 'x', at: bx.at }); }
    const by = best([{ v: r.y }, { v: r.y + r.h / 2 }, { v: r.y + r.h }], targetsY);
    if (by) { out.y = r.y + by.shift; guides.push({ axis: 'y', at: by.at }); }
  } else {
    const bx = best([{ v: r.x + r.w }], targetsX);
    if (bx && r.w + bx.shift > 0) { out.w = r.w + bx.shift; guides.push({ axis: 'x', at: bx.at }); }
    const by = best([{ v: r.y + r.h }], targetsY);
    if (by && r.h + by.shift > 0) { out.h = r.h + by.shift; guides.push({ axis: 'y', at: by.at }); }
  }
  return { rect: out, guides };
}
