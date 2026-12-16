/** Kriging options of the Geophysics gridding panel → parameters of geophysics.grid (method ordinary_kriging). */

export type VType = 'spherical' | 'exponential' | 'gaussian';
export type KrigeForm = { type: 'auto' | VType; nugget: string; sill: string; range: string; rangeMinor: string; azimuth: string; neighbours: number; quadrant: boolean };
export const KRIGE_DEFAULTS: KrigeForm = { type: 'auto', nugget: '', sill: '', range: '', rangeMinor: '', azimuth: '0', neighbours: 24, quadrant: true };

/** Kriging parameters for geophysics.grid: a model entered by hand when type, sill and range are given; otherwise the
 *  backend fits one (of the chosen type, or the best of the three). */
export function krigeParams(k: KrigeForm): Record<string, unknown> {
  const p: Record<string, unknown> = { neighbours: k.neighbours, quadrant_search: k.quadrant };
  if (k.type === 'auto') return p;
  p.variogram_type = k.type;
  if (k.sill !== '' && k.range !== '') {
    Object.assign(p, { sill: Number(k.sill), range_major: Number(k.range), nugget: k.nugget === '' ? 0 : Number(k.nugget), azimuth: Number(k.azimuth) || 0 });
    if (k.rangeMinor !== '') p.range_minor = Number(k.rangeMinor);
  }
  return p;
}
