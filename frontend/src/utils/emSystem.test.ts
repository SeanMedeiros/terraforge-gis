import { describe, expect, it } from 'vitest';
import { parseVertices, parseWaveform, polygonArea, verticesText, waveformSummary, waveformText } from './emSystem';

describe('TDEM system text forms', () => {
  it('parses a loop polygon and computes its area', () => {
    const v = parseVertices('12.5, -4.5\n12.5 4.5\n9.5;7.5\n-9.5, 7.5\n-12.5, 4.5\n-12.5, -4.5\n-9.5, -7.5\n9.5, -7.5');
    expect(v).toHaveLength(8);
    expect(polygonArea(v)).toBeCloseTo(357, 9); // 25 × 15 minus four 3 × 3 / 2 corners
    expect(parseVertices(verticesText(v))).toEqual(v);
    expect(() => parseVertices('0,0\n1,1')).toThrow('3 vertices');
    expect(() => parseVertices('0,0\n1,1\n2,2')).toThrow('no area');
    expect(() => parseVertices('0,0\n1\n2,2')).toThrow('expected x, y');
  });
  it('parses a waveform in µs and checks it ends at (0, 0)', () => {
    const w = parseWaveform('-4000, 0\n-3600, 1\n-40, 1\n-10, 0.2\n0, 0');
    expect(w[0].time_s).toBeCloseTo(-4e-3, 12);
    expect(waveformSummary(w)).toBe('5 points, 4 ms long, turn-off 40 µs');
    expect(parseWaveform(waveformText(w))).toEqual(w);
    expect(() => parseWaveform('-100, 1\n-10, 0')).toThrow('0 µs');
    expect(() => parseWaveform('-100, 1\n-200, 1\n0, 0')).toThrow('increase');
    expect(() => parseWaveform('-100, 1\n0, 0\n10, 0')).toThrow();
  });
});
