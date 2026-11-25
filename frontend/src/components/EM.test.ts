import { describe, expect, it } from 'vitest';
import type { Dataset } from '../api/types';
import { emInfoDefaults, logTicks } from './EM';

describe('EM log ticks', () => {
  it('uses decades when the range spans several', () => {
    expect(logTicks(0.5, 2000)).toEqual([1, 10, 100, 1000]);
  });
  it('adds 2x and 5x, then every multiple, on short ranges', () => {
    expect(logTicks(1.5, 60)).toEqual([2, 5, 10, 20, 50]);
    expect(logTicks(3.9, 10.5)).toEqual([4, 5, 6, 7, 8, 9, 10]);
  });
});

describe('EM defaults never guess frequencies', () => {
  const ds = (names: string[]) => ({ metadata: { fields: names.map((name) => ({ name, type: 'real' })) } }) as unknown as Dataset;
  it('pairs FDEM in-phase/quadrature columns and reads separations, leaving frequency unset', () => {
    const e = emInfoDefaults(ds(['X', 'Y', 'I_10M_PPM', 'Q_10M_PPM', 'Q_20M_PPM']));
    expect(e.system).toBe('fdem');
    expect(e.fdem_channels.map((c) => [c.quadrature_field, c.inphase_field, c.separation_m, c.frequency_hz])).toEqual([
      ['Q_10M_PPM', 'I_10M_PPM', 10, 0], ['Q_20M_PPM', null, 20, 0]]);
  });
  it('detects TDEM gate columns without inventing times', () => {
    const e = emInfoDefaults(ds(['X', 'Y', 'G01', 'G02', 'G03']));
    expect(e.system).toBe('tdem');
    expect(e.tdem_gates).toEqual([{ field: 'G01', time_s: 0 }, { field: 'G02', time_s: 0 }, { field: 'G03', time_s: 0 }]);
  });
});
