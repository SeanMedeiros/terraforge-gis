/** Pure helpers for 3-D resistivity models (cells x fastest, then y, then z ascending; null above the surface). */

export interface Ert3DGrid {
  origin: number[]; size: number[]; shape: number[]; // [nx, ny, nz]
  rho: (number | null)[]; coverage: (number | null)[];
  electrodes: { e: number[]; n: number[]; z: number[] };
}

export const cellIndex = (g: Ert3DGrid, i: number, j: number, k: number) => i + g.shape[0] * (j + g.shape[1] * k);

/** Plan slice at layer k: rows j (south → north), columns i (west → east). */
export function planSlice(g: Ert3DGrid, k: number, field: 'rho' | 'coverage' = 'rho'): (number | null)[][] {
  const [nx, ny] = g.shape;
  const out: (number | null)[][] = [];
  for (let j = 0; j < ny; j++) {
    const row: (number | null)[] = [];
    for (let i = 0; i < nx; i++) row.push(g[field][cellIndex(g, i, j, k)]);
    out.push(row);
  }
  return out;
}

/** Topmost layer index that has any value (the shallowest layer below the highest ground). */
export function topLayer(g: Ert3DGrid): number {
  const [nx, ny, nz] = g.shape;
  for (let k = nz - 1; k >= 0; k--) for (let c = 0; c < nx * ny; c++) if (g.rho[c + nx * ny * k] !== null) return k;
  return 0;
}

/** Points every `step` m along a polyline of electrodes; each with its distance, the column (i, j) containing it
 * (or null outside the grid) and the surface elevation interpolated between the electrodes. */
export function linePoints(g: Ert3DGrid, idx: number[], step: number): { s: number; e: number; n: number; z: number; col: [number, number] | null }[] {
  const E = idx.map((q) => g.electrodes.e[q]), N = idx.map((q) => g.electrodes.n[q]), Z = idx.map((q) => g.electrodes.z[q]);
  const cum = [0];
  for (let q = 1; q < idx.length; q++) cum.push(cum[q - 1] + Math.hypot(E[q] - E[q - 1], N[q] - N[q - 1]));
  const out = [];
  for (let s = 0; s <= cum[cum.length - 1] + 1e-9; s += step) {
    let q = 0;
    while (q < cum.length - 2 && cum[q + 1] < s) q++;
    const t = (s - cum[q]) / ((cum[q + 1] - cum[q]) || 1);
    const e = E[q] + t * (E[q + 1] - E[q]), n = N[q] + t * (N[q + 1] - N[q]), z = Z[q] + t * (Z[q + 1] - Z[q]);
    const i = Math.floor((e - g.origin[0]) / g.size[0]), j = Math.floor((n - g.origin[1]) / g.size[1]);
    out.push({ s, e, n, z, col: i >= 0 && j >= 0 && i < g.shape[0] && j < g.shape[1] ? [i, j] as [number, number] : null });
  }
  return out;
}
