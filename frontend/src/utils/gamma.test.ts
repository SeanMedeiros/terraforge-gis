import { describe, expect, it } from 'vitest';
import { spectrumPrefixes } from './gamma';

describe('spectrumPrefixes', () => {
  it('finds zero-padded and plain channel fields', () => {
    const names = ['LINE', 'FID', 'X', ...Array.from({ length: 256 }, (_, i) => `CH${String(i).padStart(3, '0')}`), ...Array.from({ length: 70 }, (_, i) => `s_${i}`)];
    expect(spectrumPrefixes(names)).toEqual([{ prefix: 'CH', n: 256 }, { prefix: 's_', n: 70 }]);
  });
  it('rejects gaps, too few channels and series not starting at 0', () => {
    const gap = Array.from({ length: 100 }, (_, i) => `C${i}`).filter((n) => n !== 'C50');
    expect(spectrumPrefixes(gap)).toEqual([]);
    expect(spectrumPrefixes(Array.from({ length: 32 }, (_, i) => `C${i}`))).toEqual([]);
    expect(spectrumPrefixes(Array.from({ length: 100 }, (_, i) => `C${i + 1}`))).toEqual([]);
  });
});
