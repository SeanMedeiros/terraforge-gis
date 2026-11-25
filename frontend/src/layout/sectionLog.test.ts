import { describe, expect, it } from 'vitest';
import type { SectionData } from '../api/types';
import { logOffset, logScaleOf } from './sectionLog';

const hole = (vals: number[]) => ({
  dataset_id: 'd', hole_id: 'h', total_depth: 10, collar: { d: 0, z: 0, offset: 0 }, trace: [], md: [], min_abs_offset: 0, max_abs_offset: 0,
  fraction_in_corridor: 1, intervals: [],
  log: { mnemonic: 'RES', unit: 'OHMM', log_set: 's', step_m: 1, points: vals.map((v, i) => [i, -i, v, i] as [number, number, number, number]) },
});

describe('section log scale', () => {
  it('is shared by all holes, robust to spikes, and logarithmic only for values spanning > 2 decades', () => {
    const vals = Array.from({ length: 200 }, (_, i) => 10 + i);
    const d = { boreholes: [hole(vals), hole([...vals.slice(0, 99), 1e9])] } as unknown as SectionData;
    const s = logScaleOf(d)!;
    expect(s.log).toBe(false);
    expect(s.hi).toBeLessThan(1000); // the 1e9 spike is above the 99th percentile
    expect(logOffset(s.lo, s)).toBe(0);
    expect(logOffset(1e9, s)).toBe(36); // clipped to full scale
    const r = logScaleOf({ boreholes: [hole(Array.from({ length: 300 }, (_, i) => 10 ** (1 + (3 * i) / 299)))] } as unknown as SectionData)!;
    expect(r.log).toBe(true);
    expect(logOffset(Math.sqrt(r.lo * r.hi), r)).toBeCloseTo(18, 5); // geometric mean at mid-track
    expect(logScaleOf({ boreholes: [{ ...hole([1]), log: undefined }] } as unknown as SectionData)).toBeNull();
  });
});
