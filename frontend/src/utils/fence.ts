/** Fence diagrams: geological sections placed in 3-D (three.js scene objects built from GET /api/projects/{id}/fence).
 *  Pure: no WebGL needed, so the geometry can be unit-tested. Coordinates go through `P(x, y, z)`, which applies the
 *  viewer's origin and vertical exaggeration. */
import * as THREE from 'three';
import { Line2 } from 'three/examples/jsm/lines/Line2.js';
import { LineGeometry } from 'three/examples/jsm/lines/LineGeometry.js';
import { LineMaterial } from 'three/examples/jsm/lines/LineMaterial.js';

export interface FenceLine { id: string; role: string; label: string | null; color: string | null; certainty: string | null; xyz: number[][] }
export interface FencePolygon {
  id: string; role: string; label: string | null; color: string | null; certainty: string | null; unit_code: string | null;
  /** index of the panel segment the piece lies on; rings in (chainage, elevation) and in (x, y, z), same order */
  segment: number; dz: number[][][]; xyz: number[][][];
}
export interface FenceSection {
  id: string; name: string; crs: string; length: number; chainage: number[]; panel: number[][]; z_range: [number, number];
  interval_field: string | null; lines: FenceLine[]; polygons: FencePolygon[]; topography: number[][][];
  interpretation_version: number;
}
export interface FenceHole { dataset_id: string; hole_id: string; section: string; xyz: number[][]; intervals: { from: number; to: number; value: unknown; xyz: number[][] }[] }
export interface Fence {
  crs: string; crs_name: string; sections: FenceSection[]; holes: FenceHole[];
  ties: { a: string; b: string; x: number; y: number; angle: number }[];
  terrain: { dem_id: string; dem_name: string; x0: number; y0: number; step: number; nx: number; ny: number; z: (number | null)[] } | null;
  extent: [number, number, number, number, number, number]; warnings: string[]; notes: string[];
  provenance: Record<string, unknown>;
}

export type Mapper = (x: number, y: number, z: number) => THREE.Vector3;

export const ROLE_COLOR: Record<string, string> = { contact: '#212529', fault: '#c92a2a', horizon: '#1971c2', unit: '#343a40', other: '#7048e8' };
const PALETTE = ['#4e79a7', '#f28e2b', '#e15759', '#76b7b2', '#59a14f', '#edc948', '#b07aa1', '#ff9da7', '#9c755f', '#bab0ac'];
const isHex = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v);

export interface FenceShow { panels: boolean; interpretation: boolean; topography: boolean; holes: boolean; ties: boolean; terrain: boolean }
export const DEFAULT_SHOW: FenceShow = { panels: true, interpretation: true, topography: true, holes: true, ties: true, terrain: true };

/** Unit colours: the polygon's own colour when it has one, else a palette colour per unit code (stable order). */
export function unitColors(f: Fence): Map<string, string> {
  const m = new Map<string, string>();
  let k = 0;
  for (const s of f.sections) for (const p of s.polygons) {
    const key = p.unit_code || p.label || 'unit';
    if (!m.has(key)) m.set(key, isHex(p.color) ? p.color : PALETTE[k++ % PALETTE.length]);
  }
  return m;
}

/** Interval colours by value (string), palette in sorted order. */
export function intervalColors(f: Fence): Map<string, string> {
  const vals = [...new Set(f.holes.flatMap((h) => h.intervals.map((i) => String(i.value ?? ''))))].sort();
  return new Map(vals.map((v, i) => [v, PALETTE[(i + 4) % PALETTE.length]]));
}

/** Indices (into the concatenated exterior + holes) of the triangles of a polygon piece, triangulated in its own
 *  (chainage, elevation) plane, where it is flat. */
export function triangulate(dz: number[][][]): number[] {
  const [outer, ...holes] = dz.map((r) => r.map(([d, z]) => new THREE.Vector2(d, z)));
  const faces = THREE.ShapeUtils.triangulateShape(outer, holes);
  return faces.flat();
}

/** Line width in pixels for the lines that carry meaning (interpretation, topography, ties): WebGL draws plain lines
 *  one pixel wide, too thin to read in 3-D. Set by the viewer; unit tests use plain lines. */
export interface FatLines { resolution: THREE.Vector2; dashScale: number }

function fatLine(points: THREE.Vector3[], color: string, width: number, fat: FatLines, dashed = false): Line2 {
  const g = new LineGeometry();
  g.setPositions(points.flatMap((p) => [p.x, p.y, p.z]));
  const m = new LineMaterial({ color: new THREE.Color(color).getHex(), linewidth: width, resolution: fat.resolution, dashed,
    dashSize: 2 * fat.dashScale, gapSize: 1.2 * fat.dashScale, worldUnits: false });
  const l = new Line2(g, m);
  if (dashed) l.computeLineDistances();
  return l;
}

function line(points: THREE.Vector3[], color: string, opts: { dashed?: boolean; opacity?: number; width?: number; fat?: FatLines } = {}): THREE.Object3D {
  if (opts.fat && opts.width) return fatLine(points, color, opts.width, opts.fat, opts.dashed);
  const g = new THREE.BufferGeometry().setFromPoints(points);
  const mat = opts.dashed
    ? new THREE.LineDashedMaterial({ color, dashSize: 1, gapSize: 0.6, transparent: opts.opacity != null, opacity: opts.opacity ?? 1 })
    : new THREE.LineBasicMaterial({ color, transparent: opts.opacity != null, opacity: opts.opacity ?? 1 });
  const l = new THREE.Line(g, mat);
  if (opts.dashed) l.computeLineDistances();
  return l;
}

/** A tube along a polyline (straight pieces, no smoothing overshoot). */
function tube(points: THREE.Vector3[], radius: number, color: string): THREE.Mesh | null {
  if (points.length < 2) return null;
  const path = new THREE.CurvePath<THREE.Vector3>();
  for (let i = 1; i < points.length; i++) if (!points[i].equals(points[i - 1])) path.add(new THREE.LineCurve3(points[i - 1], points[i]));
  if (!path.curves.length) return null;
  const g = new THREE.TubeGeometry(path as unknown as THREE.Curve<THREE.Vector3>, Math.max(2, path.curves.length * 2), radius, 6, false);
  return new THREE.Mesh(g, new THREE.MeshLambertMaterial({ color }));
}

export interface BuildOptions { show: FenceShow; terrainOpacity: number; ve: number; holeRadius: number; fat?: FatLines }

/** Scene objects of a fence, grouped by kind (each group named so it can be toggled or inspected in tests). */
export function buildFence(f: Fence, P: Mapper, o: BuildOptions): THREE.Group {
  const root = new THREE.Group();
  root.name = 'fence';
  const uc = unitColors(f);
  const ic = intervalColors(f);
  const add = (name: string) => { const g = new THREE.Group(); g.name = name; root.add(g); return g; };

  if (o.show.panels) {
    const g = add('panels');
    for (const s of f.sections) {
      const [z0, z1] = s.z_range;
      const pos: number[] = [];
      for (let i = 1; i < s.panel.length; i++) {
        const [, xa, ya] = s.panel[i - 1];
        const [, xb, yb] = s.panel[i];
        const a0 = P(xa, ya, z0), a1 = P(xa, ya, z1), b0 = P(xb, yb, z0), b1 = P(xb, yb, z1);
        pos.push(...a0.toArray(), ...b0.toArray(), ...b1.toArray(), ...a0.toArray(), ...b1.toArray(), ...a1.toArray());
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: 0xdfe4ea, transparent: true, opacity: 0.45, side: THREE.DoubleSide, depthWrite: false }));
      mesh.name = `panel:${s.name}`;
      mesh.renderOrder = -1;
      g.add(mesh);
      const top = s.panel.map(([, x, y]) => P(x, y, z1));
      const bottom = s.panel.map(([, x, y]) => P(x, y, z0));
      g.add(line(top, '#868e96'), line(bottom, '#868e96'));
      // verticals at the ends and at every bend
      const bendDs = new Set(s.chainage.map((d) => d.toFixed(3)));
      for (const [d, x, y] of s.panel) if (bendDs.has(d.toFixed(3))) g.add(line([P(x, y, z0), P(x, y, z1)], '#868e96'));
    }
  }
  if (o.show.interpretation) {
    const g = add('interpretation');
    for (const s of f.sections) {
      for (const p of s.polygons) {
        const idx = triangulate(p.dz);
        const flat = p.xyz.flat();
        const pos: number[] = [];
        for (const v of flat) pos.push(...P(v[0], v[1], v[2]).toArray());
        const geo = new THREE.BufferGeometry();
        geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
        geo.setIndex(idx);
        const color = uc.get(p.unit_code || p.label || 'unit') ?? '#e9c46a';
        const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.8, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 }));
        mesh.name = `unit:${s.name}:${p.id}:${p.segment}`;
        g.add(mesh);
        for (const ring of p.xyz) g.add(line([...ring, ring[0]].map((v) => P(v[0], v[1], v[2])), '#495057', { opacity: 0.8 }));
      }
      for (const l of s.lines) {
        const obj = line(l.xyz.map((v) => P(v[0], v[1], v[2])), ROLE_COLOR[l.role] ?? ROLE_COLOR.other,
          { dashed: !!l.certainty && l.certainty !== 'certain', width: l.role === 'fault' ? 3.5 : 2.5, fat: o.fat });
        obj.name = `line:${s.name}:${l.id}`;
        g.add(obj);
      }
    }
  }
  if (o.show.topography) {
    const g = add('topography');
    for (const s of f.sections) for (const run of s.topography) g.add(line(run.map((v) => P(v[0], v[1], v[2])), '#6b4f2a', { width: 2, fat: o.fat }));
  }
  if (o.show.holes) {
    const g = add('holes');
    for (const h of f.holes) {
      g.add(line(h.xyz.map((v) => P(v[0], v[1], v[2])), '#1d2a33', { width: 1.5, fat: o.fat }));
      for (const iv of h.intervals) {
        const t = tube(iv.xyz.map((v) => P(v[0], v[1], v[2])), o.holeRadius, ic.get(String(iv.value ?? '')) ?? '#adb5bd');
        if (t) { t.name = `interval:${h.hole_id}:${iv.from}`; g.add(t); }
      }
    }
  }
  if (o.show.ties && f.ties.length) {
    const g = add('ties');
    const [, , , , zmin, zmax] = f.extent;
    for (const t of f.ties) g.add(line([P(t.x, t.y, zmin), P(t.x, t.y, zmax)], '#e8590c', { width: 2.5, fat: o.fat }));
  }
  if (o.show.terrain && f.terrain) {
    const t = f.terrain;
    const pos: number[] = [];
    const col: number[] = [];
    const zs = t.z.filter((v): v is number => v != null);
    const zlo = Math.min(...zs), zhi = Math.max(...zs);
    const c = new THREE.Color();
    for (let j = 0; j < t.ny; j++) for (let i = 0; i < t.nx; i++) {
      const z = t.z[j * t.nx + i];
      pos.push(...P(t.x0 + i * t.step, t.y0 + j * t.step, z ?? zlo).toArray());
      const u = zhi > zlo && z != null ? (z - zlo) / (zhi - zlo) : 0;
      c.setHSL(0.3 - 0.25 * u, 0.25, 0.55 + 0.25 * u);
      col.push(c.r, c.g, c.b);
    }
    const idx: number[] = [];
    for (let j = 0; j + 1 < t.ny; j++) for (let i = 0; i + 1 < t.nx; i++) {
      const a = j * t.nx + i, b = a + 1, cc = a + t.nx, d = cc + 1;
      if ([a, b, cc, d].some((k) => t.z[k] == null)) continue;
      idx.push(a, b, d, a, d, cc);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    geo.setIndex(idx);
    geo.computeVertexNormals();
    const mesh = new THREE.Mesh(geo, new THREE.MeshLambertMaterial({ vertexColors: true, transparent: o.terrainOpacity < 1, opacity: o.terrainOpacity, side: THREE.DoubleSide, depthWrite: o.terrainOpacity >= 1 }));
    mesh.name = 'terrain-surface';
    add('terrain').add(mesh);
  }
  return root;
}

/** Dispose every geometry and material under `obj`. */
export function disposeTree(obj: THREE.Object3D) {
  obj.traverse((o) => {
    const m = o as THREE.Mesh;
    m.geometry?.dispose?.();
    const mat = m.material as THREE.Material | THREE.Material[] | undefined;
    if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose?.();
  });
}

/** Labels of the two ends of a section: "B" and "B′" for a section named "B–B′", else the name with A / A′. */
export function sectionEnds(name: string): [string, string] {
  const m = name.match(/^\s*(.+?)\s*[–—-]\s*(.+?)\s*$/);
  return m ? [m[1], m[2]] : [`${name} (A)`, `${name} (A′)`];
}
