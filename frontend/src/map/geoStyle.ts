import type { ExpressionSpecification, FilterSpecification, LayerSpecification } from 'maplibre-gl';
import type { FaultSymbology, StructuralSymbology, VectorStyle } from '../api/types';
import { SHAPE_FOR_TYPE, hexNoHash } from './geoSymbols';
import { SELECTED_COLOR } from './styleExpr';

type Common = { source: string; 'source-layer': 'features' };

const num = (f: string): ExpressionSpecification => ['to-number', ['get', f], -1];

/** Features that carry a valid, numeric orientation (others are not drawn as oriented symbols). */
export function orientationFilter(s: StructuralSymbology): FilterSpecification {
  return ['all',
    ['==', ['typeof', ['get', s.azimuthField]], 'number'], ['==', ['typeof', ['get', s.inclinationField]], 'number'],
    ['>=', num(s.azimuthField), 0], ['<=', num(s.azimuthField), 360],
    ['>=', num(s.inclinationField), 0], ['<=', num(s.inclinationField), 90],
  ] as FilterSpecification;
}

/** Icon rotation = RHR strike for planes (symbol drawn with strike up, dip tick to the right) or trend for lines. */
export function rotationExpression(s: StructuralSymbology): ExpressionSpecification {
  const az = num(s.azimuthField);
  return s.convention === 'dip_direction/dip' ? ['-', az, 90] : az;
}

export function shapeExpression(s: StructuralSymbology): ExpressionSpecification {
  const linear = s.convention === 'trend/plunge';
  const pairs: string[] = [];
  for (const [t, shape] of Object.entries(SHAPE_FOR_TYPE)) {
    const isLinear = shape === 'lineation' || shape === 'fold_axis';
    if (isLinear === linear) pairs.push(t, shape);
  }
  const byType: ExpressionSpecification = s.typeField
    ? (['match', ['to-string', ['get', s.typeField]], ...pairs, linear ? 'lineation' : 'bedding'] as unknown as ExpressionSpecification)
    : ((linear ? 'lineation' : 'bedding') as unknown as ExpressionSpecification);
  if (linear) return byType;
  const inc = num(s.inclinationField);
  // Overturned bedding (facing = "overturned") has its own symbol; facing is ignored for other structure types.
  const shape: ExpressionSpecification = s.facingField
    ? (['case', ['all', ['==', ['downcase', ['to-string', ['get', s.facingField]]], 'overturned'], ['==', byType, 'bedding']], 'bedding_overturned', byType] as ExpressionSpecification)
    : byType;
  return ['case', ['==', inc, 0], 'horizontal', ['==', inc, 90], 'vertical', shape] as ExpressionSpecification;
}

export function structuralLayers(id: string, s: StructuralSymbology, common: Common, f: FilterSpecification | null, opacity: number): LayerSpecification[] {
  const hex = hexNoHash(s.color);
  const filt = (f ? ['all', ['==', ['geometry-type'], 'Point'], orientationFilter(s), f] : ['all', ['==', ['geometry-type'], 'Point'], orientationFilter(s)]) as FilterSpecification;
  const size = s.size;
  const layers: LayerSpecification[] = [
    {
      id: `lyr-${id}-sym`, type: 'symbol', ...common, filter: filt,
      layout: {
        'icon-image': ['concat', 'tf-sym|', shapeExpression(s), '|', hex] as never,
        'icon-rotate': rotationExpression(s) as never,
        'icon-rotation-alignment': 'map',
        'icon-size': size,
        // Scientific data must never be hidden by label collision
        'icon-allow-overlap': true, 'icon-ignore-placement': true,
      },
      paint: { 'icon-opacity': opacity },
    },
  ];
  // A data-driven icon-image cannot read feature-state; selection is shown with a halo circle instead.
  layers.push({
    id: `lyr-${id}-selhalo`, type: 'circle', ...common, filter: ['==', ['geometry-type'], 'Point'] as FilterSpecification,
    paint: { 'circle-radius': 17 * size, 'circle-color': 'rgba(0,0,0,0)', 'circle-stroke-width': ['case', ['boolean', ['feature-state', 'selected'], false], 2.5, 0], 'circle-stroke-color': SELECTED_COLOR },
  });
  // Unoriented / invalid points still render as a small hollow circle so no record silently disappears
  layers.push({
    id: `lyr-${id}-unoriented`, type: 'circle', ...common,
    filter: (f ? ['all', ['==', ['geometry-type'], 'Point'], ['!', orientationFilter(s)], f] : ['all', ['==', ['geometry-type'], 'Point'], ['!', orientationFilter(s)]]) as FilterSpecification,
    paint: { 'circle-radius': 3.5, 'circle-color': '#ffffff', 'circle-stroke-color': s.color, 'circle-stroke-width': 1.5, 'circle-opacity': opacity },
  });
  if (s.labels) {
    const dd: ExpressionSpecification = s.convention === 'strike_rhr/dip' ? ['%', ['+', num(s.azimuthField), 90], 360] : num(s.azimuthField);
    layers.push({
      id: `lyr-${id}-lbl`, type: 'symbol', ...common,
      filter: (s.convention === 'trend/plunge' ? filt : ['all', filt, ['>', num(s.inclinationField), 0], ['<', num(s.inclinationField), 90]]) as FilterSpecification,
      layout: {
        'icon-image': ['concat', 'tf-num|', ['to-string', ['round', num(s.inclinationField)]], '|', hex] as never,
        // put the value on the dip-direction (or trend) side of the symbol
        'icon-anchor': ['step', ['%', ['+', dd, 45], 360], 'bottom', 90, 'left', 180, 'top', 270, 'right'] as never,
        'icon-rotation-alignment': 'viewport',
        'icon-size': Math.max(0.8, size * 0.9),
        'icon-allow-overlap': true, 'icon-ignore-placement': true,
      },
      paint: { 'icon-opacity': opacity },
    });
  }
  return layers;
}

const DASH: Record<string, number[]> = { observed: [1, 0], approximate: [6, 2], inferred: [4, 3], concealed: [1, 2.5], unknown: [2, 2] };

export function faultLayers(id: string, s: FaultSymbology, common: Common, f: FilterSpecification | null, opacity: number): LayerSpecification[] {
  const lineF = ['in', ['geometry-type'], ['literal', ['LineString', 'MultiLineString']]] as FilterSpecification;
  const base = (extra: FilterSpecification) => (f ? ['all', lineF, extra, f] : ['all', lineF, extra]) as FilterSpecification;
  const color = ['case', ['boolean', ['feature-state', 'selected'], false], SELECTED_COLOR, s.color] as never;
  const layers: LayerSpecification[] = [];
  const cf = s.certaintyField;
  const certs = Object.keys(DASH);
  for (const c of certs) {
    // line-dasharray is not data-driven: one layer per certainty class
    const sel: FilterSpecification = cf
      ? (c === 'observed'
        ? (['!', ['in', ['to-string', ['get', cf]], ['literal', certs.filter((x) => x !== 'observed')]]] as FilterSpecification)
        : (['==', ['to-string', ['get', cf]], c] as FilterSpecification))
      : (c === 'observed' ? (['boolean', true] as FilterSpecification) : (['boolean', false] as FilterSpecification));
    layers.push({
      id: `lyr-${id}-fault-${c}`, type: 'line', ...common, filter: base(sel),
      layout: { 'line-cap': c === 'observed' ? 'round' : 'butt', 'line-join': 'round' },
      paint: { 'line-color': color, 'line-width': s.width, 'line-opacity': opacity, ...(c !== 'observed' ? { 'line-dasharray': DASH[c] } : {}) },
    });
  }
  if (s.typeField) {
    const side = s.sideField ? (['case', ['==', ['get', s.sideField], 'left'], 'left', 'right'] as ExpressionSpecification) : 'right';
    layers.push({
      id: `lyr-${id}-fault-dec`, type: 'symbol', ...common,
      filter: base(['in', ['to-string', ['get', s.typeField]], ['literal', ['normal', 'thrust', 'reverse']]] as FilterSpecification),
      layout: {
        'symbol-placement': 'line', 'symbol-spacing': 70,
        'icon-image': ['concat', 'tf-dec|', ['match', ['get', s.typeField], 'normal', 'tick', 'tooth'], '|', side, '|', hexNoHash(s.color)] as never,
        'icon-rotation-alignment': 'map', 'icon-keep-upright': false, 'icon-allow-overlap': true, 'icon-ignore-placement': true,
      },
      paint: { 'icon-opacity': opacity },
    });
  }
  return layers;
}

/** Pattern fill (on top of the colour fill) from a pattern attribute or per-category patterns. */
export function patternLayer(id: string, style: VectorStyle, common: Common, polyFilter: FilterSpecification, opacity: number): LayerSpecification | null {
  const hex = hexNoHash(style.patternColor ?? '#333333');
  let expr: ExpressionSpecification | null = null;
  if (style.patternField) {
    expr = ['concat', 'tf-pat|', ['coalesce', ['get', style.patternField], 'none'], '|', hex];
  } else if (style.mode === 'categorized' && style.field && style.categories?.some((c) => c.pattern && c.pattern !== 'none')) {
    const pairs: (string | number | boolean)[] = [];
    const seen = new Set<string>();
    for (const c of style.categories) {
      if (c.value === null || c.value === undefined) continue;
      const k = `${typeof c.value}:${c.value}`;
      if (seen.has(k)) continue;
      seen.add(k);
      pairs.push(c.value as string | number | boolean, c.pattern ?? 'none');
    }
    expr = ['concat', 'tf-pat|', ['match', ['get', style.field], ...pairs, 'none'], '|', hex] as unknown as ExpressionSpecification;
  }
  if (!expr) return null;
  return { id: `lyr-${id}-pattern`, type: 'fill', ...common, filter: polyFilter, paint: { 'fill-pattern': expr as never, 'fill-opacity': opacity } };
}
