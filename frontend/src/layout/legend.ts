import { api } from '../api/client';
import type { Dataset, LayerItem } from '../api/types';
import { SHAPE_FOR_TYPE, hexNoHash, symbolDataUrl } from '../map/geoSymbols';
import { MVT_PALETTE } from '../map/layerSync';

export type LegendSymbol =
  | { kind: 'fill'; color: string; stroke: string; opacity: number; pattern?: string | null }
  | { kind: 'line'; color: string; width: number; dash?: number[] | null; decoration?: string | null }
  | { kind: 'point'; color: string; stroke: string; radius: number }
  | { kind: 'image'; src: string }
  | { kind: 'ramp'; colors: string[]; min: string; max: string };

export interface LegendItem { symbol: LegendSymbol; label: string }
export interface LegendGroup { title: string; items: LegendItem[]; note?: string }

const MAX_ITEMS = 24;
const DASH: Record<string, number[] | null> = { observed: null, approximate: [6, 2], inferred: [4, 3], concealed: [1, 2.5], unknown: [2, 2] };

function geomOf(ds: Dataset): 'fill' | 'line' | 'point' {
  const g = ds.geometry_type ?? '';
  return g.includes('Polygon') ? 'fill' : g.includes('Line') ? 'line' : 'point';
}

const fmt = (v: number) => (Math.abs(v) >= 1000 || Number.isInteger(v) ? v.toLocaleString('en-US', { maximumFractionDigits: 0 }) : v.toPrecision(3));

let cmaps: { name: string; colors: string[] }[] | null = null;

/** Legend groups for the visible layers, top-most first. Only values actually present in the data are listed. */
export async function buildLegend(layers: LayerItem[], datasets: Record<string, Dataset>): Promise<LegendGroup[]> {
  const out: LegendGroup[] = [];
  for (const l of layers) {
    const ds = l.datasetId ? datasets[l.datasetId] : undefined;
    if (l.kind === 'mvt') {
      const items: LegendItem[] = [];
      (l.service?.vector_layers ?? []).forEach((vl, k) => {
        if (vl.visible === false) return;
        const color = vl.color ?? MVT_PALETTE[k % MVT_PALETTE.length];
        const g = vl.geometry.includes('polygon') ? 'fill' : vl.geometry.includes('line') ? 'line' : 'point';
        items.push({ label: vl.title || vl.id, symbol: g === 'fill' ? { kind: 'fill', color, stroke: color, opacity: 0.35 }
          : g === 'line' ? { kind: 'line', color, width: 1.6 } : { kind: 'point', color, stroke: '#ffffff', radius: 3.5 } });
      });
      out.push({ title: l.name, items, note: l.service?.attribution || 'vector tiles' });
      continue;
    }
    if (l.kind === 'xyz' || l.kind === 'wms') {
      out.push({ title: l.name, items: [], note: l.service?.attribution || 'external map service' });
      continue;
    }
    if (!ds) continue;
    if (l.kind === 'raster' && l.rasterStyle) {
      const r = l.rasterStyle;
      if (r.mode === 'rgb') {
        out.push({ title: l.name, items: [{ symbol: { kind: 'ramp', colors: ['#ff0000', '#00ff00', '#0000ff'], min: '', max: '' }, label: `RGB = bands ${r.bands.join(', ')}` }] });
        continue;
      }
      cmaps ??= await api.colormaps().catch(() => []);
      const colors = cmaps.find((c) => c.name === r.cmap)?.colors ?? ['#000', '#fff'];
      const desc = ds.metadata.descriptions?.[r.bands[0] - 1] ?? `band ${r.bands[0]}`;
      out.push({ title: l.name, items: [{ symbol: { kind: 'ramp', colors, min: fmt(r.vmin[0]), max: fmt(r.vmax[0]) }, label: desc ?? '' }] });
      continue;
    }
    const s = l.vectorStyle;
    if (!s) continue;
    const g = geomOf(ds);
    const items: LegendItem[] = [];
    let note: string | undefined;
    const simple = (color: string, label: string, pattern?: string | null): LegendItem => ({
      label,
      symbol: g === 'fill' ? { kind: 'fill', color, stroke: s.stroke, opacity: s.fillOpacity, pattern: pattern ? `tf-pat|${pattern}|${hexNoHash(s.patternColor ?? '#333333')}` : null }
        : g === 'line' ? { kind: 'line', color, width: s.strokeWidth } : { kind: 'point', color, stroke: s.stroke, radius: s.pointRadius },
    });
    if (s.mode === 'structural' && s.structural) {
      const st = s.structural;
      const linear = st.convention === 'trend/plunge';
      let types: string[] = [];
      if (st.typeField) types = (await api.uniqueValues(ds.id, st.typeField)).map((v) => String(v.value)).filter((v) => v !== 'null');
      const lf = l.filter;
      if (lf && lf.field === st.typeField && lf.op === 'eq') types = types.filter((t) => t === lf.value);
      if (lf && lf.field === st.typeField && lf.op === 'ne') types = types.filter((t) => t !== lf.value);
      const shapes = new Map<string, string[]>();
      for (const t of types.length ? types : [linear ? 'lineation' : 'bedding']) {
        const shape = SHAPE_FOR_TYPE[t] ?? (linear ? 'lineation' : 'plane');
        const isLin = shape === 'lineation' || shape === 'fold_axis';
        if (isLin !== linear) continue;
        shapes.set(shape, [...(shapes.get(shape) ?? []), t.replace(/_/g, ' ')]);
      }
      for (const [shape, names] of shapes) {
        const src = symbolDataUrl(`tf-sym|${shape}|${hexNoHash(st.color)}`);
        if (src) items.push({ symbol: { kind: 'image', src }, label: `${names.join(', ')}${linear ? ' (trend, plunge°)' : ' (strike, dip°)'}` });
      }
      if (!linear && st.facingField && shapes.has('bedding')) {
        const facings = (await api.uniqueValues(ds.id, st.facingField)).map((v) => String(v.value).toLowerCase());
        const ov = symbolDataUrl(`tf-sym|bedding_overturned|${hexNoHash(st.color)}`);
        if (ov && facings.includes('overturned')) items.push({ symbol: { kind: 'image', src: ov }, label: 'overturned bedding (strike, dip°)' });
      }
      if (!linear) {
        const h = symbolDataUrl(`tf-sym|horizontal|${hexNoHash(st.color)}`);
        const v = symbolDataUrl(`tf-sym|vertical|${hexNoHash(st.color)}`);
        if (h) items.push({ symbol: { kind: 'image', src: h }, label: 'horizontal (dip 0°)' });
        if (v) items.push({ symbol: { kind: 'image', src: v }, label: 'vertical (dip 90°)' });
      }
      note = 'Symbols oriented to map north; azimuths as stored.';
    } else if (s.mode === 'fault' && s.fault) {
      const f = s.fault;
      let certs = ['observed'];
      if (f.certaintyField) certs = (await api.uniqueValues(ds.id, f.certaintyField)).map((v) => String(v.value)).filter((v) => v !== 'null');
      for (const c of certs) items.push({ symbol: { kind: 'line', color: f.color, width: f.width, dash: DASH[c] ?? null }, label: c });
      if (f.typeField) {
        const types = (await api.uniqueValues(ds.id, f.typeField)).map((v) => String(v.value));
        if (types.includes('normal')) items.push({ symbol: { kind: 'line', color: f.color, width: f.width, decoration: symbolDataUrl(`tf-dec|tick|right|${hexNoHash(f.color)}`) }, label: 'normal fault (ticks on hanging wall)' });
        if (types.some((t) => t === 'thrust' || t === 'reverse')) items.push({ symbol: { kind: 'line', color: f.color, width: f.width, decoration: symbolDataUrl(`tf-dec|tooth|right|${hexNoHash(f.color)}`) }, label: 'thrust / reverse fault (teeth on hanging wall)' });
      }
    } else if (s.mode === 'categorized' && s.field && s.categories?.length) {
      let pmap: Record<string, string> = {};
      if (s.patternField) {
        const page = await api.features(ds.id, { limit: 2000 });
        for (const f of page.features) pmap[String(f.properties[s.field])] = String(f.properties[s.patternField] ?? 'none');
      } else pmap = Object.fromEntries(s.categories.map((c) => [String(c.value), c.pattern ?? 'none']));
      for (const c of s.categories.slice(0, MAX_ITEMS)) {
        const p = pmap[String(c.value)];
        items.push(simple(c.color, c.label?.replace(/\s\(\d+\)$/, '') ?? String(c.value), p && p !== 'none' ? p : null));
      }
      if (s.categories.length > MAX_ITEMS) note = `… ${s.categories.length - MAX_ITEMS} more categories not listed`;
      if (s.colorSource) note = note ? `${note} · ${s.colorSource}` : s.colorSource;
    } else if (s.mode === 'graduated' && s.field && s.classes?.length) {
      for (const c of s.classes) items.push(simple(c.color, `${fmt(c.min)} – ${fmt(c.max)}`));
      note = `${s.field}`;
    } else {
      items.push(simple(s.fill, ''));
    }
    if (l.filter) note = `${note ? note + ' · ' : ''}filter: ${l.filter.field} ${l.filter.op} ${l.filter.value ?? ''}`.trim();
    out.push({ title: l.name, items, note });
  }
  return out;
}
