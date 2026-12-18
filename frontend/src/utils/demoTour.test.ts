import { describe, expect, it } from 'vitest';
import type { Dataset, LayerNode, LayoutDoc, SectionDoc } from '../api/types';
import { buildTour, isDemoProject } from './demoTour';

const ds = (id: string, name: string) => ({ id, name, bounds_wgs84: [-44, -20, -43.9, -19.9] } as unknown as Dataset);
const lyr = (name: string) => ({ id: `l-${name}`, type: 'layer', name } as unknown as LayerNode);

describe('demo tour', () => {
  it('recognises demo projects by name', () => {
    expect(isDemoProject('DEMO — Synthetic geology (not real data)')).toBe(true);
    expect(isDemoProject('Serra Verde mapping')).toBe(false);
    expect(isDemoProject(null)).toBe(false);
  });

  it('marks steps whose data are missing as unavailable, with no action', () => {
    const steps = buildTour([], [], [], []);
    expect(steps.length).toBeGreaterThan(10);
    expect(steps.every((s) => !s.available && Object.keys(s.action).length === 0 && s.missing.length > 0)).toBe(true);
  });

  it('builds actions from the names given by the demo builder', () => {
    const datasets = [ds('u', 'Geological units (synthetic)'), ds('g', '3-D model — metamorphic pile (synthetic)'),
      ds('e', 'ERT/IP line across the fault (synthetic)'), ds('m', 'ERT/IP line — inverted model (synthetic)'),
      ds('a', 'Aeromagnetic survey (synthetic)')];
    const layers = [{ id: 'grp', type: 'group', name: 'Geology', children: ['Geological units', 'Faults', 'Planar structures'].map(lyr) } as unknown as LayerNode,
      lyr('TMI ordinary kriging'), lyr('TMI kriging standard deviation')];
    const sections = [{ id: 's1', name: 'A–A′' }, { id: 's2', name: 'B–B′' }] as unknown as SectionDoc[];
    const layouts = [{ id: 'y1', name: 'Geological map A3 (demo)' } as unknown as LayoutDoc];
    const steps = Object.fromEntries(buildTour(datasets, layers, sections, layouts).map((s) => [s.id, s]));
    expect(steps.map.available).toBe(true);
    expect(steps.map.action.show).toContain('Geological units');
    expect(steps.map.action.zoomTo).toBe('u');
    expect(steps.stereonet.action).toEqual({ active: 'Planar structures', panel: 'structural' });
    expect(steps.section.action.dialog).toEqual({ kind: 'section-view', payload: { id: 's1' } });
    expect(steps.fence.action.dialog).toEqual({ kind: 'fence-view', payload: { ids: ['s1', 's2'] } });
    expect(steps.model3d.action.dialog).toEqual({ kind: 'gm-view', payload: { id: 'g' } });
    expect(steps.ert.action.dialog).toEqual({ kind: 'ert-view', payload: { surveyId: 'e', modelId: 'm' } });
    expect(steps.kriging.available).toBe(true);
    expect(steps.kriging.action.show).toEqual(['TMI kriging standard deviation']);
    expect(steps.kriging.action.hide).toContain('TMI ordinary kriging');  // overlapping grids are turned off
    expect(steps.kriging.action.hide).not.toContain('TMI kriging standard deviation');
    expect(steps.kriging.action).toMatchObject({ survey: 'a', panel: 'geophysics', zoomTo: 'a' });
    expect(steps.layout.action.dialog).toEqual({ kind: 'layout', payload: { layoutId: 'y1' } });
    expect(steps.history.action.dialog).toEqual({ kind: 'layer-props', payload: { layerName: 'TMI ordinary kriging', tab: 'provenance' } });
    expect(steps.gravity.available).toBe(false);
    expect(steps.gravity.missing).toEqual(['Complete Bouguer anomaly', 'Gravity stations — reduced (synthetic)']);
  });
});
