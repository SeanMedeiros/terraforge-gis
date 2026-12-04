import { jsPDF } from 'jspdf';
import 'svg2pdf.js';
import { api } from '../api/client';
import type { LayoutDoc } from '../api/types';
import { patternSwatchDataUrl } from '../map/geoSymbols';
import { effectiveLayers, useStore } from '../store/store';
import { autoInsetScale, composeLayout, frameRect, insetRect, setPatternFactory, type ElementKey, type GridData } from './compose';
import { mercatorScaleVariation, template, type Rect } from './geometry';
import { buildLegend } from './legend';
import { printableStyle, renderMap } from './mapRender';
import { styleForLayers } from './styleFilter';

setPatternFactory(patternSwatchDataUrl);

export interface RenderResult { svg: string; warnings: string[]; effectiveDpi: number; page: { w: number; h: number }; rects: Record<ElementKey, Rect> }

/** Render a layout to a self-contained SVG string (map frame embedded as a PNG at `dpi`). */
export async function renderLayout(layout: LayoutDoc, dpi: number, format: 'png' | 'jpeg' = 'png',
  opts: { highlight?: { geometry: GeoJSON.Geometry; dim: boolean } | null } = {}): Promise<RenderResult> {
  const st = useStore.getState();
  const t = template(layout.page.size, layout.page.orientation);
  const fr = frameRect(layout, t);
  const map = await renderMap({ style: printableStyle(), widthMm: fr.w, heightMm: fr.h, dpi, center: layout.center, scale: layout.scale, format });
  const warnings = [...map.warnings];
  let insetMap: Awaited<ReturnType<typeof renderMap>> | null = null;
  try {
    let inset = null;
    if (layout.show.inset) {
      const ir = insetRect(layout, t);
      const scale = layout.inset?.scale || autoInsetScale(layout.scale, fr.w, ir.w);
      const ids = layout.inset?.layerIds;
      insetMap = await renderMap({ style: ids ? styleForLayers(printableStyle(), ids) : printableStyle(), widthMm: ir.w, heightMm: ir.h, dpi: Math.min(dpi, 300), center: layout.center, scale, format });
      warnings.push(...insetMap.warnings.map((w) => `Location map: ${w}`));
      const [w, s, e, nth] = map.bounds;
      const [x0, y0] = insetMap.toFrameMm(w, nth);
      const [x1, y1] = insetMap.toFrameMm(e, s);
      inset = { image: insetMap.dataUrl, box: [x0, y0, x1, y1] as [number, number, number, number], scale };
    }
    let grid: GridData | null = null;
    if (layout.grid.show) {
      try {
        const r = await fetch('/api/cartography/grid', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ crs: layout.grid.crs, bounds_wgs84: map.bounds, interval: layout.grid.interval }),
        });
        if (!r.ok) throw new Error((await r.json()).detail ?? r.statusText);
        grid = await r.json();
      } catch (e) { warnings.push(`Grid not drawn: ${(e as Error).message}`); }
    }
    const visible = effectiveLayers(st.layers).filter((l) => l.effectiveVisible);
    const legend = layout.show.legend ? await buildLegend(visible, st.datasets) : [];
    const used = visible.map((l) => (l.datasetId ? st.datasets[l.datasetId] : undefined)).filter(Boolean);
    const synthetic = used.some((d) => /synthetic/i.test(`${d!.name} ${d!.source_filename ?? ''}`)) || /synthetic/i.test(st.project?.name ?? '');
    const health = await api.health().catch(() => null);
    const comp = composeLayout({
      layout, t, mapImage: map.dataUrl, toFrameMm: map.toFrameMm, grid, legend,
      scaleVariation: mercatorScaleVariation(layout.center[1], map.latTop, map.latBottom),
      projectCrs: st.project?.crs ?? '',
      software: `Produced with TerraForge GIS ${health?.version ?? ''} on ${new Date().toISOString().slice(0, 16).replace('T', ' ')} UTC · map frame ${map.effectiveDpi} dpi${format === 'jpeg' ? ' (JPEG q95)' : ''}`,
      synthetic, warnings, inset, highlight: opts.highlight ?? null,
    });
    warnings.push(...comp.warnings);
    return { svg: comp.svg, warnings, effectiveDpi: map.effectiveDpi, page: t.page, rects: comp.rects };
  } finally {
    map.dispose();
    insetMap?.dispose();
  }
}

export function defaultSources(): string {
  const st = useStore.getState();
  return effectiveLayers(st.layers).filter((l) => l.effectiveVisible && l.datasetId).map((l) => {
    const d = st.datasets[l.datasetId!];
    return d ? `${d.name}: ${d.source_filename ?? 'derived (see provenance)'}${d.crs.code ? `, ${d.crs.code}` : ''}` : '';
  }).filter(Boolean).join('; ');
}

function download(blob: Blob, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

const safe = (s: string) => (s || 'map').replace(/[^\w-]+/g, '_').slice(0, 80);

export function exportSvg(svg: string, name: string) {
  download(new Blob([`<?xml version="1.0" encoding="UTF-8"?>\n${svg}`], { type: 'image/svg+xml' }), `${safe(name)}.svg`);
}

export async function svgToPng(svg: string, page: { w: number; h: number }, dpi: number): Promise<Blob> {
  const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
  try {
    const img = new Image();
    await new Promise<void>((res, rej) => { img.onload = () => res(); img.onerror = () => rej(new Error('SVG could not be rasterised')); img.src = url; });
    const c = document.createElement('canvas');
    c.width = Math.round((page.w / 25.4) * dpi);
    c.height = Math.round((page.h / 25.4) * dpi);
    const ctx = c.getContext('2d')!;
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.drawImage(img, 0, 0, c.width, c.height);
    return await new Promise<Blob>((res, rej) => c.toBlob((b) => (b ? res(b) : rej(new Error('PNG encoding failed'))), 'image/png'));
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function exportPng(svg: string, page: { w: number; h: number }, dpi: number, name: string) {
  download(await svgToPng(svg, page, dpi), `${safe(name)}.png`);
}

/** Draw an SVG page into a PDF (a new document, or a new page of `doc`). */
async function addSvgPage(doc: jsPDF | null, svg: string, layout: LayoutDoc, page: { w: number; h: number }): Promise<jsPDF> {
  const el = new DOMParser().parseFromString(svg, 'image/svg+xml').documentElement;
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;left:-30000px;top:0';
  host.appendChild(el);
  document.body.appendChild(host);
  try {
    const orientation = page.w > page.h ? 'landscape' : 'portrait';
    if (!doc) {
      doc = new jsPDF({ orientation, unit: 'mm', format: [page.w, page.h], compress: true });
      doc.setProperties({ title: layout.title, subject: layout.subtitle, author: layout.author, creator: 'TerraForge GIS', keywords: 'geology map' });
    } else doc.addPage([page.w, page.h], orientation);
    await doc.svg(el, { x: 0, y: 0, width: page.w, height: page.h });
    return doc;
  } finally {
    host.remove();
  }
}

export async function svgToPdf(svg: string, layout: LayoutDoc, page: { w: number; h: number }): Promise<Blob> {
  return (await addSvgPage(null, svg, layout, page)).output('blob');
}

/** Multi-page PDF of an atlas: each page rendered at the export resolution, one after the other (memory stays flat). */
export async function atlasPdf(pages: { doc: LayoutDoc; highlight: { geometry: GeoJSON.Geometry; dim: boolean } | null }[], dpi: number,
  progress?: (i: number, n: number) => void): Promise<{ blob: Blob; warnings: string[] }> {
  let doc: jsPDF | null = null;
  const warnings: string[] = [];
  for (let i = 0; i < pages.length; i++) {
    progress?.(i + 1, pages.length);
    const r = await renderLayout(pages[i].doc, dpi, 'jpeg', { highlight: pages[i].highlight });
    warnings.push(...r.warnings.map((w) => `Page ${i + 1}: ${w}`));
    doc = await addSvgPage(doc, r.svg, pages[i].doc, r.page);
  }
  if (!doc) throw new Error('The atlas has no pages');
  return { blob: doc.output('blob'), warnings };
}

export function downloadPdf(blob: Blob, name: string) {
  download(blob, `${safe(name)}.pdf`);
}

export async function exportPdf(svg: string, layout: LayoutDoc, page: { w: number; h: number }) {
  download(await svgToPdf(svg, layout, page), `${safe(layout.name || layout.title)}.pdf`);
}
