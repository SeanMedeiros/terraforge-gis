import { Boxes, FileDown, Loader2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { DEFAULT_SHOW, ROLE_COLOR, buildFence, sectionEnds, disposeTree, intervalColors, unitColors, type Fence, type FenceShow } from '../utils/fence';
import { fmtNum } from './ui';

/** A text sprite (section names and A / A′ ends) of constant size on screen: `height` is a fraction of the view's
 *  height, so the far end of a section is as readable as the near one. */
function label(text: string, pos: THREE.Vector3, height: number, color = '#111'): THREE.Sprite {
  const c = document.createElement('canvas');
  const ctx = c.getContext('2d')!;
  const font = '600 44px Inter, system-ui, sans-serif';
  ctx.font = font;
  const w = Math.ceil(ctx.measureText(text).width) + 24;
  c.width = w; c.height = 64;
  ctx.font = font;
  ctx.fillStyle = 'rgba(255,255,255,0.85)';
  ctx.fillRect(0, 0, w, 64);
  ctx.fillStyle = color;
  ctx.textBaseline = 'middle';
  ctx.fillText(text, 12, 34);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: false, sizeAttenuation: false }));
  s.center.set(0.5, 0);
  s.scale.set(height * (w / 64), height, 1);
  s.position.copy(pos);
  s.renderOrder = 10;
  return s;
}

/** Fence diagram: the selected sections as vertical panels in 3-D, with their interpretation, topography, the
 *  drillholes at their true positions, the ties where sections cross, and a DEM surface. */
export function FenceViewer({ payload, onClose }: { payload: { ids: string[] }; onClose: () => void }) {
  const st = useStore();
  const host = useRef<HTMLDivElement>(null);
  const sections = st.sections.filter((s) => payload.ids.includes(s.id));
  const dems = Object.values(st.datasets).filter((d) => d.kind === 'raster' && !(d.metadata as { geophysics?: unknown }).geophysics && (d.metadata.count ?? 1) === 1);
  const [demId, setDemId] = useState<string>(() => sections.map((s) => s.settings.dem_id).find((x) => x && dems.some((d) => d.id === x)) ?? '');
  const [fence, setFence] = useState<Fence | null>(null);
  const [busy, setBusy] = useState(false);
  const [ve, setVe] = useState(2);
  const [show, setShow] = useState<FenceShow>(DEFAULT_SHOW);
  const [terrainOpacity, setTerrainOpacity] = useState(0.35);
  const three = useRef<{ renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls; group: THREE.Group; raf: number } | null>(null);

  useEffect(() => {
    if (!st.project || !payload.ids.length) return;
    setBusy(true);
    api.fence(st.project.id, payload.ids, { demId: demId || null })
      .then(setFence).catch((e: Error) => st.toast('error', e.message)).finally(() => setBusy(false));
  }, [st.project?.id, payload.ids.join(','), demId]);

  // renderer lifecycle
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    renderer.setClearColor(0xf4f6f8);
    el.appendChild(renderer.domElement);
    const sc = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(40, el.clientWidth / el.clientHeight, 1, 1e7);
    camera.up.set(0, 0, 1);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    sc.add(new THREE.AmbientLight(0xffffff, 0.7));
    const sun = new THREE.DirectionalLight(0xffffff, 0.8);
    sun.position.set(-1, -1.5, 2);
    sc.add(sun);
    const group = new THREE.Group();
    sc.add(group);
    const loop = () => { controls.update(); renderer.render(sc, camera); three.current!.raf = requestAnimationFrame(loop); };
    three.current = { renderer, scene: sc, camera, controls, group, raf: 0 };
    (window as unknown as { __tfFence?: THREE.Group }).__tfFence = group;
    loop();
    const onResize = () => {
      renderer.setSize(el.clientWidth, el.clientHeight); camera.aspect = el.clientWidth / el.clientHeight; camera.updateProjectionMatrix();
      group.traverse((o) => { const m = (o as THREE.Mesh).material as { resolution?: THREE.Vector2 } | undefined; m?.resolution?.set(el.clientWidth, el.clientHeight); });
    };
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      cancelAnimationFrame(three.current?.raf ?? 0);
      disposeTree(group);
      controls.dispose();
      renderer.dispose();
      el.removeChild(renderer.domElement);
      three.current = null;
    };
  }, []);

  const centre = useMemo(() => fence && { x: (fence.extent[0] + fence.extent[1]) / 2, y: (fence.extent[2] + fence.extent[3]) / 2, z: (fence.extent[4] + fence.extent[5]) / 2 }, [fence]);
  const span = fence ? Math.max(fence.extent[1] - fence.extent[0], fence.extent[3] - fence.extent[2], 1) : 1;

  // camera once per fence
  useEffect(() => {
    if (!fence || !three.current) return;
    const { camera, controls } = three.current;
    camera.position.set(-0.7 * span, -1.5 * span, 1.0 * span);
    controls.target.set(0, 0, 0);
    camera.far = 30 * span; camera.near = span / 5000; camera.updateProjectionMatrix();
  }, [fence?.provenance]);

  // (re)build geometry
  useEffect(() => {
    if (!fence || !centre || !three.current) return;
    const { group } = three.current;
    disposeTree(group);
    group.clear();
    const P = (x: number, y: number, z: number) => new THREE.Vector3(x - centre.x, y - centre.y, (z - centre.z) * ve);
    const resolution = new THREE.Vector2();
    three.current.renderer.getSize(resolution);
    group.add(buildFence(fence, P, { show, terrainOpacity, ve, holeRadius: span / 300, fat: { resolution, dashScale: span / 150 } }));
    const h = span / 32;
    for (const s of fence.sections) {
      const [, xa, ya] = s.panel[0];
      const [, xb, yb] = s.panel[s.panel.length - 1];
      const top = s.z_range[1];
      const [a, b] = sectionEnds(s.name);
      group.add(label(a, P(xa, ya, top).add(new THREE.Vector3(0, 0, 0.3 * h)), 0.026));
      group.add(label(b, P(xb, yb, top).add(new THREE.Vector3(0, 0, 0.3 * h)), 0.026));
    }
    // north arrow at the south-west corner, on the lowest level
    const [x0, , y0, , z0] = fence.extent;
    const base = P(x0, y0, z0);
    group.add(new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), base, span / 8, 0x212529, span / 40, span / 70));
    group.add(label('N', base.clone().add(new THREE.Vector3(0, span / 8 + 0.3 * h, 0)), 0.024));
  }, [fence, centre, ve, show, terrainOpacity]);

  const uc = useMemo(() => (fence ? unitColors(fence) : new Map<string, string>()), [fence]);
  const ic = useMemo(() => (fence ? intervalColors(fence) : new Map<string, string>()), [fence]);
  const roles = useMemo(() => [...new Set(fence?.sections.flatMap((s) => s.lines.map((l) => l.role)) ?? [])], [fence]);
  const savePng = () => {
    const r = three.current?.renderer;
    if (!r) return;
    const a = document.createElement('a');
    a.href = r.domElement.toDataURL('image/png');
    a.download = 'fence_diagram.png';
    a.click();
  };
  const tog = (k: keyof FenceShow, text: string) => (
    <label className="check small"><input type="checkbox" checked={show[k]} onChange={(e) => setShow({ ...show, [k]: e.target.checked })} data-testid={`fence-show-${k}`} /> {text}</label>
  );
  return (
    <div className="composer section-viewer" data-testid="fence-viewer">
      <div className="composer-head">
        <Boxes size={16} /><strong>Fence diagram</strong>
        <span className="muted small" style={{ marginLeft: 8 }}>{sections.map((s) => s.name).join(' · ')}</span>
        <span className="badge" style={{ marginLeft: 8 }}>interpreted</span>
        <span className="sb-spacer" />
        <button className="btn" onClick={savePng} data-testid="fence-png"><FileDown size={14} /> PNG</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close" data-testid="fence-close"><X size={16} /></button>
      </div>
      <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'center', borderBottom: '1px solid var(--border, #ddd)' }}>
        {tog('panels', 'Section planes')}{tog('interpretation', 'Interpretation')}{tog('topography', 'Topographic profiles')}
        {tog('holes', 'Drillholes')}{tog('ties', 'Ties')}{tog('terrain', 'DEM surface')}
        <select value={demId} onChange={(e) => setDemId(e.target.value)} data-testid="fence-dem" title="DEM drawn around the fence">
          <option value="">no DEM</option>
          {dems.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
        <label className="check small">DEM opacity <input type="range" min={0.15} max={1} step={0.05} value={terrainOpacity} onChange={(e) => setTerrainOpacity(+e.target.value)} /></label>
        <label className="check small">V.E. ×<input type="number" min={1} max={10} step={0.5} value={ve} onChange={(e) => setVe(Math.max(1, +e.target.value))} style={{ width: 52 }} data-testid="fence-ve" /></label>
      </div>
      <div style={{ position: 'relative', flex: 1, minHeight: 0 }}>
        <div ref={host} style={{ position: 'absolute', inset: 0 }} data-testid="fence-canvas" />
        {busy && <Loader2 className="spin" style={{ position: 'absolute', top: 20, left: 20 }} />}
        {fence && (
          <div className="box small" style={{ position: 'absolute', right: 12, top: 12, background: 'rgba(255,255,255,0.92)', maxWidth: 300, maxHeight: '80%', overflow: 'auto' }} data-testid="fence-legend">
            {[...uc].map(([k, c]) => <div key={`u${k}`}><span className="swatch" style={{ display: 'inline-block', width: 12, height: 12, background: c, marginRight: 6, verticalAlign: 'middle', opacity: 0.8 }} />{k} <span className="muted">(interpreted)</span></div>)}
            {roles.map((r) => <div key={`r${r}`}><span style={{ display: 'inline-block', width: 14, height: 3, background: ROLE_COLOR[r] ?? ROLE_COLOR.other, marginRight: 6, verticalAlign: 'middle' }} />{r}</div>)}
            {[...ic].map(([k, c]) => <div key={`i${k}`}><span style={{ display: 'inline-block', width: 6, height: 12, background: c, marginRight: 10, marginLeft: 3, verticalAlign: 'middle' }} />{k || '(no value)'} <span className="muted">(drillhole)</span></div>)}
            {!!fence.ties.length && <div><span style={{ display: 'inline-block', width: 2, height: 12, background: '#e8590c', marginRight: 10, marginLeft: 5, verticalAlign: 'middle' }} />tie between sections</div>}
            <div className="muted" style={{ marginTop: 4 }}>
              {fence.crs} · V.E. ×{ve}<br />
              {fmtNum(fence.extent[1] - fence.extent[0], 0)} × {fmtNum(fence.extent[3] - fence.extent[2], 0)} m, z {fmtNum(fence.extent[4], 0)} to {fmtNum(fence.extent[5], 0)} m
              {fence.terrain && <><br />DEM: {fence.terrain.dem_name} (every {fmtNum(fence.terrain.step, 0)} m)</>}
            </div>
            {fence.notes.map((n) => <div key={n} className="muted" style={{ marginTop: 4 }}>{n}</div>)}
            {!!fence.warnings.length && (
              <details style={{ marginTop: 4 }} data-testid="fence-warnings"><summary className="warn">{fence.warnings.length} warning(s)</summary>
                {fence.warnings.map((w, i) => <div key={i} className="small">{w}</div>)}
              </details>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
