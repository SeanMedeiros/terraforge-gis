import { describe, expect, it } from 'vitest';
import { dipHint, guessColumn, guessRole, tableNameFromFile } from './bhColumns';

describe('drillhole column suggestions', () => {
  const collar = ['HOLE_ID', 'EAST', 'NORTH', 'RL', 'MAX_DEPTH', 'AZI', 'DIP'];
  it('guesses collar columns', () => {
    expect(guessColumn(collar, 'hole_id')).toBe('HOLE_ID');
    expect(guessColumn(collar, 'x')).toBe('EAST');
    expect(guessColumn(collar, 'z')).toBe('RL');
    expect(guessColumn(collar, 'total_depth')).toBe('MAX_DEPTH');
  });
  it('guesses roles from file names and columns', () => {
    expect(guessRole('synthetic_dh_collar.csv', collar)).toBe('collar');
    expect(guessRole('x_survey.csv', ['HOLE_ID', 'DEPTH', 'AZI', 'DIP'])).toBe('survey');
    expect(guessRole('lith.csv', ['BHID', 'FROM', 'TO', 'LITH'])).toBe('interval');
    expect(guessRole('notes.csv', ['a', 'b'])).toBe('ignore');
  });
  it('table names and dip hints', () => {
    expect(tableNameFromFile('synthetic_dh_assay.csv')).toBe('assay');
    expect(dipHint([-60, -55])).toContain('negative');
    expect(dipHint([60, 120])).toContain('vertical');
  });
});
