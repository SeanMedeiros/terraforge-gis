import type { ExpressionSpecification, FilterSpecification } from 'maplibre-gl';
import type { AttrFilter, VectorStyle } from '../api/types';

export const SELECTED_COLOR = '#ffd400';

/** Parse a filter value as number when it looks numeric (mirrors the backend rule). */
function parseValue(v: string | undefined): string | number {
  if (v === undefined) return '';
  const n = Number(v);
  return v.trim() !== '' && Number.isFinite(n) ? n : v;
}

/** Convert an attribute filter to a MapLibre filter expression. */
export function filterToExpression(f: AttrFilter | null | undefined): FilterSpecification | null {
  if (!f || !f.field) return null;
  const get: ExpressionSpecification = ['get', f.field];
  switch (f.op) {
    case 'is_null': return ['!', ['has', f.field]] as FilterSpecification;
    case 'not_null': return ['has', f.field] as FilterSpecification;
    case 'contains':
      return ['in', String(f.value ?? '').toLowerCase(), ['downcase', ['to-string', get]]] as FilterSpecification;
    default: {
      const v = parseValue(f.value);
      const op = { eq: '==', ne: '!=', lt: '<', le: '<=', gt: '>', ge: '>=' }[f.op];
      if (typeof v === 'number') {
        return ['all', ['==', ['typeof', get], 'number'], [op, ['to-number', get], v]] as FilterSpecification;
      }
      return [op, ['to-string', get], v] as FilterSpecification;
    }
  }
}

/** Fill/stroke colour expression for a vector style (with selection highlight via feature-state). */
export function colorExpression(style: VectorStyle, base: 'fill' | 'stroke'): ExpressionSpecification | string {
  const fallback = base === 'fill' ? style.fill : style.stroke;
  let expr: ExpressionSpecification | string = fallback;
  if (style.mode === 'categorized' && style.field && style.categories?.length && base === 'fill') {
    const pairs: (string | number | boolean)[] = [];
    const seen = new Set<string>();
    for (const c of style.categories) {
      if (c.value === null || c.value === undefined) continue;
      const key = `${typeof c.value}:${c.value}`;
      if (seen.has(key)) continue;
      seen.add(key);
      pairs.push(c.value as string | number | boolean, c.color);
    }
    if (pairs.length) {
      // MapLibre match labels must be strings or numbers: boolean categories are compared as strings
      const hasBool = pairs.some((v, i) => i % 2 === 0 && typeof v === 'boolean');
      expr = (hasBool
        ? ['match', ['to-string', ['get', style.field]], ...pairs.map((v, i) => (i % 2 === 0 ? String(v) : v)), fallback]
        : ['match', ['get', style.field], ...pairs, fallback]) as unknown as ExpressionSpecification;
    }
  } else if (style.mode === 'graduated' && style.field && style.classes?.length && base === 'fill') {
    const cls = style.classes;
    const steps: (number | string)[] = [cls[0].color];
    for (let i = 1; i < cls.length; i++) steps.push(cls[i].min, cls[i].color);
    expr = [
      'case',
      ['!=', ['typeof', ['get', style.field]], 'number'], fallback,
      ['step', ['to-number', ['get', style.field]], ...steps],
    ] as unknown as ExpressionSpecification;
  }
  return ['case', ['boolean', ['feature-state', 'selected'], false], SELECTED_COLOR, expr] as ExpressionSpecification;
}

/** Equal-interval classes between min and max. */
export function equalIntervalClasses(min: number, max: number, n: number, colors: string[]): { min: number; max: number; color: string }[] {
  const out = [];
  const w = (max - min) / n;
  for (let i = 0; i < n; i++) {
    out.push({ min: min + i * w, max: i === n - 1 ? max : min + (i + 1) * w, color: colors[Math.round((i / Math.max(1, n - 1)) * (colors.length - 1))] });
  }
  return out;
}
