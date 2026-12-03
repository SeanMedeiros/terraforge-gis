import type { MapPane } from '../api/types';

export type Cam = { center: [number, number]; zoom: number; bearing: number; pitch: number };

/** What an additional map view shares with the main map for a given synchronisation mode (null: nothing). */
export function linkedCamera(sync: MapPane['sync'], main: Cam): Partial<Cam> | null {
  if (sync === 'linked') return main;
  if (sync === 'center') return { center: main.center };
  return null;
}
