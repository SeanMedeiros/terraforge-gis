import { describe, expect, it } from 'vitest';
import { expression, type StylePropertySpecification } from '@maplibre/maplibre-gl-style-spec';
import { faultLayers, rotationExpression, shapeExpression, structuralLayers } from './geoStyle';
import type { StructuralSymbology } from '../api/types';

const planar: StructuralSymbology = { convention: 'dip_direction/dip', azimuthField: 'dd', inclinationField: 'dip', typeField: 'kind', color: '#112233', size: 1, labels: true };

function evaluate(expr: unknown, props: Record<string, unknown>, type: 'number' | 'string' = 'number') {
  const spec = { type, 'property-type': 'data-driven', expression: { interpolated: false, parameters: ['zoom', 'feature'] } } as unknown as StylePropertySpecification;
  const e = (expression.createExpression as unknown as (x: unknown, s: unknown) => { result: string; value: { evaluate: (g: unknown, f: unknown) => unknown } })(expr, spec);
  if (e.result !== 'success') throw new Error(JSON.stringify(e.value));
  return e.value.evaluate({ zoom: 10 }, { type: 1, properties: props } as never);
}

describe('structural symbology expressions (evaluated with the MapLibre expression engine)', () => {
  it('rotates planar symbols by the RHR strike', () => {
    expect(evaluate(rotationExpression(planar), { dd: 120 })).toBe(30);
    expect(evaluate(rotationExpression({ ...planar, convention: 'strike_rhr/dip', azimuthField: 's' }), { s: 30 })).toBe(30);
    expect(evaluate(rotationExpression({ ...planar, convention: 'trend/plunge', azimuthField: 't' }), { t: 250 })).toBe(250);
  });
  it('chooses symbol shapes by structure type and special dips', () => {
    expect(evaluate(shapeExpression(planar), { kind: 'foliation', dip: 40 }, 'string')).toBe('foliation');
    expect(evaluate(shapeExpression(planar), { kind: 'bedding', dip: 0 }, 'string')).toBe('horizontal');
    expect(evaluate(shapeExpression(planar), { kind: 'joint', dip: 90 }, 'string')).toBe('vertical');
    expect(evaluate(shapeExpression(planar), { kind: 'unknown_thing', dip: 30 }, 'string')).toBe('bedding');
    expect(evaluate(shapeExpression({ ...planar, convention: 'trend/plunge' }), { kind: 'fold_axis' }, 'string')).toBe('fold_axis');
  });
  it('uses the overturned-bedding symbol only for bedding with facing "overturned"', () => {
    const f = { ...planar, facingField: 'facing' };
    expect(evaluate(shapeExpression(f), { kind: 'bedding', dip: 60, facing: 'overturned' }, 'string')).toBe('bedding_overturned');
    expect(evaluate(shapeExpression(f), { kind: 'bedding', dip: 60, facing: 'Overturned' }, 'string')).toBe('bedding_overturned');
    expect(evaluate(shapeExpression(f), { kind: 'bedding', dip: 60, facing: 'upright' }, 'string')).toBe('bedding');
    expect(evaluate(shapeExpression(f), { kind: 'bedding', dip: 60 }, 'string')).toBe('bedding');
    expect(evaluate(shapeExpression(f), { kind: 'foliation', dip: 60, facing: 'overturned' }, 'string')).toBe('foliation');
    expect(evaluate(shapeExpression(f), { kind: 'bedding', dip: 90, facing: 'overturned' }, 'string')).toBe('vertical');
    expect(evaluate(shapeExpression(planar), { kind: 'bedding', dip: 60, facing: 'overturned' }, 'string')).toBe('bedding');
  });
  it('builds symbol, selection halo, unoriented and label layers', () => {
    const ls = structuralLayers('x', planar, { source: 's', 'source-layer': 'features' }, null, 1);
    expect(ls.map((l) => l.id)).toEqual(['lyr-x-sym', 'lyr-x-selhalo', 'lyr-x-unoriented', 'lyr-x-lbl']);
  });
  it('fault layers: one per certainty class plus decorations', () => {
    const ls = faultLayers('f', { typeField: 't', certaintyField: 'c', color: '#ff0000', width: 2 }, { source: 's', 'source-layer': 'features' }, null, 1);
    expect(ls).toHaveLength(6);
    expect(ls[5].type).toBe('symbol');
  });
});
