import type { ExpressionSpecification, FilterSpecification, LayerSpecification } from 'maplibre-gl';
import type { LabelStyle } from '../api/types';

/**
 * Attribute labels. Text is drawn by MapLibre from local fonts (no glyph server; the style has no `glyphs`
 * URL), so the application keeps working offline. The font stack lists common sans-serif families; the
 * first one installed is used.
 */
export const LABEL_FONT = ['Inter', 'Segoe UI', 'Helvetica Neue', 'Arial', 'DejaVu Sans', 'sans-serif'];

export const DEFAULT_LABEL: LabelStyle = { field: '', size: 12, color: '#1d2a33', halo: true, decimals: null, allowOverlap: false, maxScale: null };

/** Text of a label: numbers with a fixed number of decimals when asked, everything else as stored (null → no label). */
export function labelText(l: LabelStyle): ExpressionSpecification {
  const v: ExpressionSpecification = ['get', l.field];
  if (l.decimals == null) return ['to-string', ['coalesce', v, '']];
  const d = Math.max(0, Math.min(10, Math.round(l.decimals)));
  // number-format treats 0 digits as "unset", so whole numbers are rounded first (half away from zero)
  const fmt = (d === 0 ? ['number-format', ['round', v], { locale: 'en-US' }]
    : ['number-format', v, { 'min-fraction-digits': d, 'max-fraction-digits': d, locale: 'en-US' }]) as unknown as ExpressionSpecification;
  return ['case', ['==', ['typeof', v], 'number'], fmt,
    ['to-string', ['coalesce', v, '']]] as ExpressionSpecification;
}

type Common = { source: string; 'source-layer': 'features' };
const geom = (types: string[]): FilterSpecification => ['in', ['geometry-type'], ['literal', types]] as FilterSpecification;

/** Label layers for the geometry kinds present: points beside the symbol, lines along the line, polygons inside. */
export function labelLayers(id: string, l: LabelStyle, common: Common, f: FilterSpecification | null, kinds: { point: boolean; line: boolean; poly: boolean },
  pointRadius: number, opacity: number): LayerSpecification[] {
  if (!l.field) return [];
  const base = {
    'text-field': labelText(l) as never,
    'text-font': LABEL_FONT,
    'text-size': l.size,
    'text-allow-overlap': l.allowOverlap,
    'text-ignore-placement': l.allowOverlap,
    'text-max-width': 12,
  };
  const paint = { 'text-color': l.color, 'text-halo-color': '#ffffff', 'text-halo-width': l.halo ? Math.max(1, l.size / 9) : 0, 'text-opacity': opacity };
  const filt = (g: FilterSpecification) => (f ? ['all', g, f] : g) as FilterSpecification;
  const out: LayerSpecification[] = [];
  if (kinds.poly) out.push({ id: `lyr-${id}-label-poly`, type: 'symbol', ...common, filter: filt(geom(['Polygon', 'MultiPolygon'])), layout: { ...base, 'symbol-placement': 'point' }, paint });
  if (kinds.line) out.push({ id: `lyr-${id}-label-line`, type: 'symbol', ...common, filter: filt(geom(['LineString', 'MultiLineString'])), layout: { ...base, 'symbol-placement': 'line', 'text-offset': [0, -0.7], 'symbol-spacing': 300 }, paint });
  if (kinds.point) out.push({ id: `lyr-${id}-label-point`, type: 'symbol', ...common, filter: filt(geom(['Point', 'MultiPoint'])),
    layout: { ...base, 'text-variable-anchor': ['left', 'right', 'top', 'bottom'], 'text-radial-offset': (pointRadius + 4) / l.size, 'text-justify': 'auto' }, paint });
  return out;
}
