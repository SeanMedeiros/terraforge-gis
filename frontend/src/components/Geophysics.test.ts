import { describe, expect, it } from 'vitest';
import { igrfDateGuess, manual } from './Geophysics';

describe('igrfDateGuess', () => {
  it('keeps single dates and decimal years', () => {
    expect(igrfDateGuess('2024-08-14')).toBe('2024-08-14');
    expect(igrfDateGuess(' 2024.62 ')).toBe('2024.62');
    expect(igrfDateGuess('2024-08-14T10:30:00Z')).toBe('2024-08-14T10:30:00Z');
  });
  it('does not guess from ranges or free text', () => {
    expect(igrfDateGuess('2024-08-14/2024-08-20')).toBe('');
    expect(igrfDateGuess('August 2024')).toBe('');
    expect(igrfDateGuess('')).toBe('');
  });
});

describe('manual field edits', () => {
  it('drop the IGRF attribution', () => {
    const v = { inclination: -38.9, declination: -23, intensity_nt: 23322, model: 'IGRF-14 (computed by TerraForge)', epoch: '2024.540', latitude: -19.9, longitude: -43.9, height_m: 800 };
    expect(manual(v)).toEqual({ ...v, model: '', epoch: null, latitude: null, longitude: null, height_m: null });
    const w = { inclination: -36.5, declination: -22, model: 'NOAA calculator' };
    expect(manual(w)).toBe(w);
  });
});
