import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { DEFAULT_SHOW, buildFence, intervalColors, sectionEnds, triangulate, unitColors, type Fence } from './fence';

// A SYNTHETIC fence: one dogleg section (east 2000 m, then north 2000 m) with a unit polygon cut at the bend.
const fence: Fence = {
  crs: 'EPSG:31983', crs_name: 'SIRGAS 2000 / UTM zone 23S',
  sections: [{
    id: 's1', name: 'Dogleg', crs: 'x', length: 4000, chainage: [0, 2000, 4000], z_range: [200, 600],
    panel: [[0, 1000, 0], [2000, 3000, 0], [4000, 3000, 2000]], interval_field: 'LITH', interpretation_version: 1,
    lines: [{ id: 'f1', role: 'fault', label: 'F1', color: null, certainty: 'inferred', xyz: [[2000, 0, 450], [3000, 0, 400], [3000, 1000, 350]] }],
    polygons: [
      { id: 'u1', role: 'unit', label: null, color: null, certainty: null, unit_code: 'GRN', segment: 0,
        dz: [[[1500, 300], [2000, 300], [2000, 400], [1500, 400]]], xyz: [[[2500, 0, 300], [3000, 0, 300], [3000, 0, 400], [2500, 0, 400]]] },
      { id: 'u1', role: 'unit', label: null, color: null, certainty: null, unit_code: 'GRN', segment: 1,
        dz: [[[2000, 300], [2500, 300], [2500, 400], [2000, 400]]], xyz: [[[3000, 0, 300], [3000, 500, 300], [3000, 500, 400], [3000, 0, 400]]] },
      { id: 'u2', role: 'unit', label: null, color: '#123456', certainty: null, unit_code: 'SCH', segment: 0,
        dz: [[[100, 250], [900, 250], [900, 550], [100, 550]], [[400, 350], [600, 350], [600, 450], [400, 450]]],
        xyz: [[[1100, 0, 250], [1900, 0, 250], [1900, 0, 550], [1100, 0, 550]], [[1400, 0, 350], [1600, 0, 350], [1600, 0, 450], [1400, 0, 450]]] },
    ],
    topography: [[[1000, 0, 500], [3000, 0, 520]], [[3000, 0, 520], [3000, 2000, 540]]],
  }],
  holes: [{ dataset_id: 'd', hole_id: 'H1', section: 'Dogleg', xyz: [[2000, 0, 500], [2000, 0, 400]],
    intervals: [{ from: 0, to: 40, value: 'SAP', xyz: [[2000, 0, 500], [2000, 0, 460]] }, { from: 40, to: 100, value: 'GRN', xyz: [[2000, 0, 460], [2000, 0, 400]] }] }],
  ties: [{ a: 'Dogleg', b: 'B', x: 2000, y: 0, angle: 90 }],
  terrain: { dem_id: 'dem', dem_name: 'DEM', x0: 0, y0: 0, step: 100, nx: 3, ny: 2, z: [500, 510, null, 505, 515, 525] },
  extent: [0, 4000, 0, 2000, 200, 600], warnings: [], notes: [], provenance: {},
};

const ve = 2;
const P = (x: number, y: number, z: number) => new THREE.Vector3(x - 2000, y - 1000, (z - 400) * ve);
const opts = { show: DEFAULT_SHOW, terrainOpacity: 0.6, ve, holeRadius: 5 };

const area2 = (a: number[], b: number[], c: number[]) => Math.abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2;

describe('fence diagram scene', () => {
  it('triangulates each polygon piece in its own plane, holes included', () => {
    const p = fence.sections[0].polygons[2];
    const idx = triangulate(p.dz);
    const v = p.dz.flat();
    let area = 0;
    for (let i = 0; i < idx.length; i += 3) area += area2(v[idx[i]], v[idx[i + 1]], v[idx[i + 2]]);
    expect(area).toBeCloseTo(800 * 300 - 200 * 100, 6);  // outer minus the hole
  });

  it('places panels, units and lines through the mapper (origin and vertical exaggeration)', () => {
    const g = buildFence(fence, P, opts);
    expect(g.children.map((c) => c.name)).toEqual(['panels', 'interpretation', 'topography', 'holes', 'ties', 'terrain']);
    const panel = g.getObjectByName('panel:Dogleg') as THREE.Mesh;
    expect(panel.geometry.getAttribute('position').count).toBe(12);  // two flat segments, two triangles each
    const piece = g.getObjectByName('unit:Dogleg:u1:1') as THREE.Mesh;
    const pos = piece.geometry.getAttribute('position');
    // the second piece lies on the north-south leg (x = 3000 → 1000 after the origin), z scaled by V.E.
    for (let i = 0; i < pos.count; i++) expect(pos.getX(i)).toBeCloseTo(1000, 6);
    expect(Math.max(...Array.from({ length: pos.count }, (_, i) => pos.getZ(i)))).toBeCloseTo((400 - 400) * ve, 6);
    expect(Math.min(...Array.from({ length: pos.count }, (_, i) => pos.getZ(i)))).toBeCloseTo((300 - 400) * ve, 6);
    const fault = g.getObjectByName('line:Dogleg:f1') as THREE.Line;
    expect(fault.material).toBeInstanceOf(THREE.LineDashedMaterial);  // inferred → dashed
    expect(fault.geometry.getAttribute('position').count).toBe(3);
  });

  it('colours units by code and intervals by value, and builds hole tubes', () => {
    expect(unitColors(fence).get('SCH')).toBe('#123456');
    expect(unitColors(fence).get('GRN')).toMatch(/^#/);
    expect([...intervalColors(fence).keys()]).toEqual(['GRN', 'SAP']);
    const g = buildFence(fence, P, opts);
    expect(g.getObjectByName('interval:H1:0')).toBeInstanceOf(THREE.Mesh);
    expect(g.getObjectByName('interval:H1:40')).toBeInstanceOf(THREE.Mesh);
  });

  it('skips terrain cells with NoData and honours the toggles', () => {
    const g = buildFence(fence, P, opts);
    const t = g.getObjectByName('terrain-surface') as THREE.Mesh;
    expect(t.geometry.getIndex()!.count).toBe(6);  // of the 2 cells only the one without NoData
    const none = buildFence(fence, P, { ...opts, show: { ...DEFAULT_SHOW, terrain: false, holes: false, ties: false } });
    expect(none.children.map((c) => c.name)).toEqual(['panels', 'interpretation', 'topography']);
  });

  it('labels section ends from the section name', () => {
    expect(sectionEnds('B–B′')).toEqual(['B', 'B′']);
    expect(sectionEnds('X1 - X1′')).toEqual(['X1', 'X1′']);
    expect(sectionEnds('Main line')).toEqual(['Main line (A)', 'Main line (A′)']);
  });
});
