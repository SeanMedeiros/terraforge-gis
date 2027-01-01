import { describe, expect, it } from 'vitest';
import { coverage, runs, toTraceTime } from './horizons';

describe('horizon helpers', () => {
  it('splits picks at gaps', () => {
    expect(runs([0, 1, 2, 5, 6, 9], [10, 11, 12, 15, 16, 19])).toEqual([
      { trace: [0, 1, 2], t: [10, 11, 12] }, { trace: [5, 6], t: [15, 16] }, { trace: [9], t: [19] }]);
    expect(runs([], [])).toEqual([]);
    expect(runs([0, 1, 2, 3], [100, 101, 160, 161], 16)).toEqual([{ trace: [0, 1], t: [100, 101] }, { trace: [2, 3], t: [160, 161] }]);
  });
  it('maps plot coordinates to trace and time', () => {
    const box = { left: 70, top: 64, width: 1000, height: 500 };
    expect(toTraceTime(70, 64, box, 101, 1500)).toEqual({ trace: 0, t: 0 });
    expect(toTraceTime(1070, 314, box, 101, 1500)).toEqual({ trace: 100, t: 750 });
    expect(toTraceTime(575, 64, box, 101, 1500)?.trace).toBe(51); // 50.5 rounds up
    expect(toTraceTime(60, 100, box, 101, 1500)).toBeNull();
  });
  it('lists gaps', () => {
    expect(coverage([0, 1, 4, 5, 9], 10)).toEqual({ picked: 5, gaps: [[2, 3], [6, 8]] });
  });
});
