type Sills = { nugget: number[][]; structures: { sill: number[][] }[] };

/** Correlation of one component of a two-variable LMC (b12 / √(b11 b22)), or null when either variable has under 1 % of
 * its total sill in that component — a correlation of ±1 from a near-zero matrix means nothing. */
export function componentCorrelation(m: Sills, B: number[][]): number | null {
  const comps = [m.nugget, ...m.structures.map((s) => s.sill)];
  const tot = [0, 1].map((i) => comps.reduce((a, C) => a + C[i][i], 0));
  if (B[0][0] <= 0 || B[1][1] <= 0 || B[0][0] < 0.01 * tot[0] || B[1][1] < 0.01 * tot[1]) return null;
  return B[0][1] / Math.sqrt(B[0][0] * B[1][1]);
}
