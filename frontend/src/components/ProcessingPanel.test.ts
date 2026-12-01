import { describe, expect, it } from 'vitest';
import { splitList } from './ProcessingPanel';

describe('splitList', () => {
  it('splits comma-separated list parameters', () => {
    expect(splitList(' 9000, 9010 ,,9020 ')).toEqual(['9000', '9010', '9020']);
    expect(splitList('')).toEqual([]);
  });
});
