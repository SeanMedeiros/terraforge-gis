import { beforeEach, describe, expect, it } from 'vitest';
import { linkedCamera } from './paneSync';
import { MAX_MAP_VIEWS, paneLayers, useStore } from '../store/store';
import type { LayerNode } from '../api/types';

const cam = { center: [-45, -12] as [number, number], zoom: 11, bearing: 20, pitch: 0 };
const vec = (id: string, visible: boolean): LayerNode => ({ id, type: 'layer', kind: 'vector', name: id, visible, opacity: 1, filter: null });

describe('additional map views', () => {
  beforeEach(() => {
    useStore.setState({
      layers: [vec('a', true), { id: 'g', type: 'group', name: 'G', visible: false, expanded: true, children: [vec('b', true) as never] }, vec('c', false)] as LayerNode[],
      mapViews: [], dirty: false,
    });
  });
  it('shares the whole camera when linked, the centre only when "same centre", nothing when independent', () => {
    expect(linkedCamera('linked', cam)).toEqual(cam);
    expect(linkedCamera('center', cam)).toEqual({ center: [-45, -12] });
    expect(linkedCamera('independent', cam)).toBeNull();
  });
  it('a new view starts with the layers visible in the main map (group visibility applied)', () => {
    useStore.getState().addMapView();
    const v = useStore.getState().mapViews[0];
    expect(v.layerIds).toEqual(['a']);
    expect(v.sync).toBe('linked');
    expect(v.name).toBe('Map 2');
    expect(useStore.getState().dirty).toBe(true);
  });
  it('draws only its own layers, in the main draw order, whatever the main visibility', () => {
    const l = paneLayers(useStore.getState().layers, { id: 'p', name: 'P', layerIds: ['c', 'b'], sync: 'linked' });
    expect(l.map((x) => [x.id, x.effectiveVisible])).toEqual([['a', false], ['b', true], ['c', true]]);
  });
  it(`is limited to ${MAX_MAP_VIEWS} views, saved in the project state and removable`, () => {
    for (let i = 0; i < 5; i++) useStore.getState().addMapView();
    expect(useStore.getState().mapViews).toHaveLength(MAX_MAP_VIEWS);
    expect(useStore.getState().mapViews.map((v) => v.name)).toEqual(['Map 2', 'Map 3', 'Map 4']);
    const id = useStore.getState().mapViews[1].id;
    useStore.getState().updateMapView(id, { sync: 'independent', layerIds: ['c'] });
    expect(useStore.getState().serialize().mapViews?.[1]).toMatchObject({ sync: 'independent', layerIds: ['c'] });
    useStore.getState().removeMapView(id);
    expect(useStore.getState().mapViews.map((v) => v.name)).toEqual(['Map 2', 'Map 4']);
    useStore.getState().addMapView();
    expect(useStore.getState().mapViews.map((v) => v.name)).toEqual(['Map 2', 'Map 4', 'Map 5']);
  });
});
