import { describe, expect, it } from 'vitest';
import { buildBulkBody, parseHoles, typedValue, type BulkForm } from './bulkEdit';

const base: BulkForm = { target: 'intervals', table: 'lithology', holes: '', whereField: '', whereOp: 'eq', whereValue: '',
  kind: 'replace', field: 'LITH', value: 'mica-schist', old: 'mica schist', factor: '', unit: '' };

describe('bulk edit form', () => {
  it('types values: numbers stay numbers, text stays text', () => {
    expect(typedValue(' 0.5 ')).toBe(0.5);
    expect(typedValue('1e3')).toBe(1000);
    expect(typedValue('GRN')).toBe('GRN');
    expect(typedValue('')).toBe('');
  });
  it('parses hole lists', () => {
    expect(parseHoles(' DH-1, DH-2;DH-1  DH-3 ')).toEqual(['DH-1', 'DH-2', 'DH-3']);
    expect(parseHoles('  ')).toBeNull();
  });
  it('builds a replace in all holes', () => {
    expect(buildBulkBody(base)).toEqual({ target: 'intervals', table: 'lithology', holes: null,
      action: { kind: 'replace', field: 'LITH', old: 'mica schist', value: 'mica-schist' } });
  });
  it('builds a scale with unit and a numeric condition', () => {
    const b = buildBulkBody({ ...base, table: 'assay', kind: 'scale', field: 'Au_ppm', factor: '1000', unit: 'ppb', whereField: 'Au_ppm', whereOp: 'ge', whereValue: '0.1' });
    expect(b).toEqual({ target: 'intervals', table: 'assay', holes: null, action: { kind: 'scale', field: 'Au_ppm', factor: 1000, unit: 'ppb' },
      where: { field: 'Au_ppm', op: 'ge', value: 0.1 } });
  });
  it('builds collar offsets for chosen holes, without a table', () => {
    expect(buildBulkBody({ ...base, target: 'collars', kind: 'offset', field: 'z', value: '2.5', holes: 'A, B' }))
      .toEqual({ target: 'collars', holes: ['A', 'B'], action: { kind: 'offset', field: 'z', value: 2.5 } });
  });
  it('builds deletes, "one of" and "empty" conditions', () => {
    expect(buildBulkBody({ ...base, kind: 'delete', whereField: 'LITH', whereOp: 'in', whereValue: 'soil, fill' }))
      .toMatchObject({ action: { kind: 'delete' }, where: { field: 'LITH', op: 'in', value: ['soil', 'fill'] } });
    expect(buildBulkBody({ ...base, kind: 'clear', whereField: 'UNIT', whereOp: 'empty' })).toMatchObject({ where: { field: 'UNIT', op: 'empty', value: null } });
  });
  it('reports what is missing', () => {
    expect(buildBulkBody({ ...base, old: '' })).toBe('Give the value to replace');
    expect(buildBulkBody({ ...base, kind: 'scale', factor: '0' })).toMatch(/non-zero/);
    expect(buildBulkBody({ ...base, kind: 'offset', value: 'x' })).toMatch(/number/);
    expect(buildBulkBody({ ...base, whereField: 'LITH', whereOp: 'eq', whereValue: '' })).toMatch(/condition/);
  });
});
