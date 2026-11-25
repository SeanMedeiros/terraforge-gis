import { describe, expect, it } from 'vitest';
import { colorExpression, equalIntervalClasses, filterToExpression } from './styleExpr';

describe('filterToExpression', () => {
  it('numeric comparisons are type-guarded', () => {
    expect(filterToExpression({ field: 'dip', op: 'gt', value: '50' })).toEqual(
      ['all', ['==', ['typeof', ['get', 'dip']], 'number'], ['>', ['to-number', ['get', 'dip']], 50]],
    );
  });
  it('string equality', () => {
    expect(filterToExpression({ field: 'unit', op: 'eq', value: 'Pmq' })).toEqual(['==', ['to-string', ['get', 'unit']], 'Pmq']);
  });
  it('null checks and empty filter', () => {
    expect(filterToExpression({ field: 'x', op: 'is_null' })).toEqual(['!', ['has', 'x']]);
    expect(filterToExpression(null)).toBeNull();
  });
});

describe('colorExpression', () => {
  const base = { mode: 'single' as const, fill: '#111111', fillOpacity: 1, stroke: '#222222', strokeWidth: 1, pointRadius: 3 };
  it('wraps with selection highlight', () => {
    const e = colorExpression(base, 'fill') as unknown[];
    expect(e[0]).toBe('case');
    expect(e[3]).toBe('#111111');
  });
  it('categorized builds a match expression and skips duplicates', () => {
    const e = colorExpression({ ...base, mode: 'categorized', field: 'u', categories: [{ value: 'a', color: '#f00' }, { value: 'a', color: '#0f0' }, { value: 'b', color: '#00f' }] }, 'fill') as unknown[];
    expect(e[3]).toEqual(['match', ['get', 'u'], 'a', '#f00', 'b', '#00f', '#111111']);
  });
  it('boolean categories are matched as strings (MapLibre labels cannot be booleans)', () => {
    const e = colorExpression({ ...base, mode: 'categorized', field: 'index', categories: [{ value: true, color: '#000' }, { value: false, color: '#999' }] }, 'fill') as unknown[];
    expect(e[3]).toEqual(['match', ['to-string', ['get', 'index']], 'true', '#000', 'false', '#999', '#111111']);
  });
  it('graduated builds step thresholds', () => {
    const classes = equalIntervalClasses(0, 90, 3, ['#000', '#888', '#fff']);
    expect(classes.map((c) => c.min)).toEqual([0, 30, 60]);
    const e = colorExpression({ ...base, mode: 'graduated', field: 'dip', classes }, 'fill') as unknown[];
    expect(e[3]).toEqual(['case', ['!=', ['typeof', ['get', 'dip']], 'number'], '#111111', ['step', ['to-number', ['get', 'dip']], '#000', 30, '#888', 60, '#fff']]);
  });
});
