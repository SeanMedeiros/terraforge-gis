import { Box, Download, FileDown, Loader2, Play, ScanLine, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { rgb, turbo } from '../utils/colormap';
import { trackJob } from './ProcessingPanel';
import { Field, downloadUrl, fmtNum } from './ui';

export const CLASS_COLOURS: Record<number, string> = {
  0: '#9e9e9e', 1: '#bdbdbd', 2: '#a0522d', 3: '#b5e48c', 4: '#76c893', 5: '#1e6f3c', 6: '#e03131', 7: '#ff00ff', 9: '#1c7ed6', 17: '#f08c00', 18: '#ff00ff',
};
const pcMeta = (d?: Dataset) => (d?.metadata as any)?.pointcloud as Record<string, any> | undefined;

export interface CloudPreview { n: number; ox: number; oy: number; x: Float32Array; y: Float32Array; z: Float32Array; cls: Uint8Array; intensity: Uint16Array; ret: Uint8Array }

/** Parse the binary preview (see /pointcloud/preview.bin). Copies typed arrays so that alignment never matters. */
export function parsePreview(buf: ArrayBuffer): CloudPreview {
  const dv = new DataView(buf);
  const n = dv.getUint32(0, true);
  const ox = dv.getFloat64(4, true), oy = dv.getFloat64(12, true);
  let o = 20;
  const f32 = () => { const a = new Float32Array(buf.slice(o, o + 4 * n)); o += 4 * n; return a; };
  const x = f32(), y = f32(), z = f32();
  const cls = new Uint8Array(buf.slice(o, o + n)); o += n;
  const intensity = new Uint16Array(buf.slice(o, o + 2 * n)); o += 2 * n;
  const ret = new Uint8Array(buf.slice(o, o + n));
  return { n, ox, oy, x, y, z, cls, intensity, ret };
}

/* ------------------------------------------------------------------ panel */

export function PointCloudPanel() {
  const st = useStore();
  const clouds = Object.values(st.datasets).filter((d) => d.kind === 'pointcloud');
  const [sid, setSid] = useState<string | undefined>(clouds[clouds.length - 1]?.id);
  const ds = clouds.find((d) => d.id === sid) ?? clouds[clouds.length - 1];
  const pc = pcMeta(ds);
  const [gp, setGp] = useState({ cell: 1, window: 33, slope: 0.15, dh0: 0.3, dhmax: 3, low: true, keep: false });
  const [rp, setRp] = useState({ product: 'dtm', res: 2, method: 'tin' });
  const submit = async (op: string, params: Record<string, unknown>, msg: string) => {
    if (!st.project || !ds) return;
    try {
      const v = await api.validateJob(st.project.id, op, { cloud: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, op, { cloud: ds.id }, params)).id);
      st.toast('info', msg);
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  return (
    <div className="panel side-panel" data-testid="pc-panel">
      <div className="panel-head"><span><ScanLine size={14} /> Point clouds</span><button className="icon-btn" onClick={() => st.togglePanel('pointclouds', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {!clouds.length && <p className="muted small">Import a LAS/LAZ file with Layer ▸ Add data. The CRS is read from the file or must be stated.</p>}
        {ds && pc && (
          <>
            <Field label="Cloud"><select value={ds.id} onChange={(e) => setSid(e.target.value)} data-testid="pc-dataset">{clouds.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
            <div className="box small" data-testid="pc-summary">
              <div><strong>{fmtNum(ds.feature_count ?? 0)}</strong> points · {pc.format} {pc.version} (format {pc.point_format}) · <span className="badge">{ds.data_status}</span></div>
              <div>Density ≈ {fmtNum(pc.density_per_m2, 2)} pts/m² over {fmtNum((pc.footprint_area_m2 ?? 0) / 1e4, 2)} ha · z {fmtNum(pc.z_range[0], 2)} – {fmtNum(pc.z_range[1], 2)} m</div>
              <div className="muted">{ds.crs?.name} {pc.system_identifier ? `· ${pc.system_identifier}` : ''}</div>
              <table className="grid small" data-testid="pc-classes"><thead><tr><th>Class</th><th>Name</th><th>Points</th></tr></thead>
                <tbody>{Object.entries(pc.classes as Record<string, number>).map(([k, v]) => (
                  <tr key={k}><td><span style={{ display: 'inline-block', width: 10, height: 10, background: CLASS_COLOURS[+k] ?? '#888', marginRight: 4 }} />{k}</td><td>{pc.class_names?.[k]}</td><td className="num">{fmtNum(v)}</td></tr>))}</tbody></table>
              {(pc.warnings as string[] | undefined)?.map((w, i) => <div key={i} className="warn-text">{w}</div>)}
              {(pc.processing as any[]).map((p, i) => <div key={i} className="muted">{p.operation}: {fmtNum(p.n_ground)} ground, {fmtNum(p.n_low_noise)} low noise · windows {p.steps.map((s: any) => s.window_m).join(', ')} m</div>)}
            </div>
            <div className="row gap wrap" style={{ marginTop: 6 }}>
              <button className="btn primary" onClick={() => st.openDialog('pc-view', { id: ds.id })} data-testid="pc-open-view"><Box size={13} /> 3-D view</button>
              <button className="btn" onClick={() => downloadUrl(`/api/datasets/${ds.id}/pointcloud/download`)} data-testid="pc-download"><Download size={13} /> {pc.format}</button>
            </div>
            <h4>Classify ground (PMF)</h4>
            <p className="small muted">Progressive morphological filter (Zhang et al. 2003) after low-noise removal. Writes a new LAZ (2 ground, 1 other, 7 low noise); the original is kept.</p>
            <div className="row gap wrap">
              <Field label="Cell (m)"><input type="number" value={gp.cell} onChange={(e) => setGp({ ...gp, cell: +e.target.value })} style={{ width: 56 }} /></Field>
              <Field label="Max window (m)" hint="> largest building"><input type="number" value={gp.window} onChange={(e) => setGp({ ...gp, window: +e.target.value })} style={{ width: 60 }} data-testid="pc-window" /></Field>
              <Field label="Slope"><input type="number" step={0.05} value={gp.slope} onChange={(e) => setGp({ ...gp, slope: +e.target.value })} style={{ width: 56 }} /></Field>
              <Field label="dh0 / dhmax (m)"><span className="row gap"><input type="number" step={0.1} value={gp.dh0} onChange={(e) => setGp({ ...gp, dh0: +e.target.value })} style={{ width: 48 }} /><input type="number" step={0.5} value={gp.dhmax} onChange={(e) => setGp({ ...gp, dhmax: +e.target.value })} style={{ width: 48 }} /></span></Field>
            </div>
            <label className="check small"><input type="checkbox" checked={gp.low} onChange={(e) => setGp({ ...gp, low: e.target.checked })} /> Flag isolated low points (class 7) first</label>
            <label className="check small"><input type="checkbox" checked={gp.keep} onChange={(e) => setGp({ ...gp, keep: e.target.checked })} /> Keep delivered classes (only reclassify 0/1)</label>
            <button className="btn" onClick={() => submit('pointcloud.classify_ground', { cell_m: gp.cell, max_window_m: gp.window, slope: gp.slope, dh0_m: gp.dh0, dh_max_m: gp.dhmax, remove_low_noise: gp.low, keep_existing_classes: gp.keep }, 'Ground classification queued')} data-testid="pc-classify"><Play size={13} /> Classify ground</button>
            <h4>Rasterise</h4>
            <div className="row gap wrap">
              <Field label="Product"><select value={rp.product} onChange={(e) => setRp({ ...rp, product: e.target.value })} data-testid="pc-product">
                <option value="dtm">DTM (ground)</option><option value="dsm">DSM (highest point)</option><option value="chm">Height above ground (DSM − DTM)</option><option value="density">Point density</option><option value="intensity">Mean intensity</option></select></Field>
              <Field label="Resolution (m)"><input type="number" value={rp.res} onChange={(e) => setRp({ ...rp, res: +e.target.value })} style={{ width: 60 }} data-testid="pc-res" /></Field>
              {(rp.product === 'dtm' || rp.product === 'chm') && <Field label="Interpolation"><select value={rp.method} onChange={(e) => setRp({ ...rp, method: e.target.value })}><option value="tin">TIN (linear)</option><option value="idw">IDW (8 neighbours)</option></select></Field>}
            </div>
            <button className="btn" onClick={() => submit('pointcloud.rasterize', { product: rp.product, resolution_m: rp.res, method: rp.method }, `${rp.product.toUpperCase()} queued`)} data-testid="pc-rasterize"><Play size={13} /> Create raster</button>
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ viewer */

type ColourBy = 'elevation' | 'class' | 'intensity' | 'return';

export function PointCloudViewer({ payload, onClose }: { payload: { id: string } | null; onClose: () => void }) {
  const st = useStore();
  const ds = payload ? st.datasets[payload.id] : undefined;
  const pc = pcMeta(ds);
  const host = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<CloudPreview | null>(null);
  const [colour, setColour] = useState<ColourBy>('elevation');
  const [size, setSize] = useState(2);
  const [ve, setVe] = useState(1);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [zr, setZr] = useState<[number, number] | null>(null);
  const three = useRef<{ renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls; pts: THREE.Points | null; raf: number } | null>(null);

  useEffect(() => {
    if (!ds) return;
    fetch(`/api/datasets/${ds.id}/pointcloud/preview.bin`).then((r) => { if (!r.ok) throw new Error(r.statusText); return r.arrayBuffer(); })
      .then((b) => { const p = parsePreview(b); setData(p); let lo = Infinity, hi = -Infinity; for (let i = 0; i < p.n; i++) { if (p.cls[i] === 7 || p.cls[i] === 18) continue; lo = Math.min(lo, p.z[i]); hi = Math.max(hi, p.z[i]); } setZr([lo, hi]); })
      .catch((e) => st.toast('error', e.message));
  }, [ds?.id]);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const renderer = new THREE.WebGLRenderer({ antialias: false, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    renderer.setClearColor(0x14181c);
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, el.clientWidth / el.clientHeight, 0.5, 1e6);
    camera.up.set(0, 0, 1);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    const loop = () => { controls.update(); renderer.render(scene, camera); three.current!.raf = requestAnimationFrame(loop); };
    three.current = { renderer, scene, camera, controls, pts: null, raf: 0 };
    loop();
    const onResize = () => { renderer.setSize(el.clientWidth, el.clientHeight); camera.aspect = el.clientWidth / el.clientHeight; camera.updateProjectionMatrix(); };
    window.addEventListener('resize', onResize);
    return () => { window.removeEventListener('resize', onResize); cancelAnimationFrame(three.current?.raf ?? 0); controls.dispose(); renderer.dispose(); el.removeChild(renderer.domElement); three.current = null; };
  }, []);

  const centre = useMemo(() => {
    if (!data) return null;
    let sx = 0, sy = 0, zmin = Infinity;
    for (let i = 0; i < data.n; i++) { sx += data.x[i]; sy += data.y[i]; if (data.cls[i] !== 7) zmin = Math.min(zmin, data.z[i]); }
    return { x: sx / data.n, y: sy / data.n, z: zmin };
  }, [data]);

  useEffect(() => {
    if (!data || !centre || !three.current) return;
    const { camera, controls } = three.current;
    let w = 0;
    for (let i = 0; i < data.n; i += 97) w = Math.max(w, Math.abs(data.x[i] - centre.x), Math.abs(data.y[i] - centre.y));
    camera.position.set(-w * 0.9, -w * 1.6, w * 1.1);
    controls.target.set(0, 0, 0);
    camera.far = w * 40; camera.updateProjectionMatrix();
  }, [data, centre]);

  useEffect(() => {
    if (!data || !centre || !three.current || !zr) return;
    const t = three.current;
    if (t.pts) { t.scene.remove(t.pts); t.pts.geometry.dispose(); (t.pts.material as THREE.Material).dispose(); }
    const pos: number[] = [], col: number[] = [];
    let imax = 1;
    if (colour === 'intensity') { const s = Array.from(data.intensity.subarray(0, Math.min(data.n, 200000))).sort((a, b) => a - b); imax = s[Math.floor(s.length * 0.98)] || 1; }
    const tmp = new THREE.Color();
    for (let i = 0; i < data.n; i++) {
      const c = data.cls[i];
      if (hidden.has(c)) continue;
      pos.push(data.x[i] - centre.x, data.y[i] - centre.y, (data.z[i] - centre.z) * ve);
      if (colour === 'class') tmp.set(CLASS_COLOURS[c] ?? '#888888');
      else if (colour === 'intensity') { const v = Math.min(1, data.intensity[i] / imax); tmp.setRGB(v, v, v); }
      else if (colour === 'return') tmp.set(data.ret[i] <= 1 ? '#4dabf7' : data.ret[i] === 2 ? '#ffd43b' : '#ff6b6b');
      else tmp.set(rgb(turbo(Math.max(0, Math.min(1, (data.z[i] - zr[0]) / (zr[1] - zr[0] || 1))))));
      col.push(tmp.r, tmp.g, tmp.b);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    t.pts = new THREE.Points(g, new THREE.PointsMaterial({ size, sizeAttenuation: false, vertexColors: true }));
    t.scene.add(t.pts);
  }, [data, centre, colour, size, ve, hidden, zr]);

  if (!ds || !pc) return null;
  const classes = Object.keys(pc.classes as Record<string, number>).map(Number);
  const savePng = () => { const r = three.current?.renderer; if (!r) return; const a = document.createElement('a'); a.href = r.domElement.toDataURL('image/png'); a.download = `${ds.name.replace(/[^\w-]+/g, '_')}_cloud.png`; a.click(); };
  return (
    <div className="composer section-viewer" data-testid="pc-viewer">
      <div className="composer-head">
        <ScanLine size={16} /><strong>{ds.name}</strong>
        {/synthetic/i.test(ds.name + (ds.source_filename ?? '')) && <span className="err-text small" style={{ marginLeft: 8, fontWeight: 700 }}>SYNTHETIC DATA</span>}
        <span className="muted small" style={{ marginLeft: 8 }}>{data ? `${fmtNum(data.n)} of ${fmtNum(ds.feature_count ?? 0)} points shown (uniform subset)` : ''}</span>
        <span className="sb-spacer" />
        <button className="btn" onClick={savePng} data-testid="pc-png"><FileDown size={14} /> PNG</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'center', borderBottom: '1px solid var(--border, #ddd)' }}>
        <label className="check">Colour by <select value={colour} onChange={(e) => setColour(e.target.value as ColourBy)} data-testid="pc-colour"><option value="elevation">Elevation</option><option value="class">Classification</option><option value="intensity">Intensity</option><option value="return">Return number</option></select></label>
        <label className="check">Point size <input type="range" min={1} max={6} value={size} onChange={(e) => setSize(+e.target.value)} /></label>
        <label className="check">V.E. ×<input type="number" min={1} max={10} step={0.5} value={ve} onChange={(e) => setVe(Math.max(1, +e.target.value))} style={{ width: 52 }} /></label>
        {zr && colour === 'elevation' && <span>z {fmtNum(zr[0], 1)} – {fmtNum(zr[1], 1)} m (noise excluded from the stretch)</span>}
        <span className="muted">Classes:</span>
        {classes.map((c) => <label key={c} className="check"><input type="checkbox" checked={!hidden.has(c)} onChange={(e) => { const h = new Set(hidden); if (e.target.checked) h.delete(c); else h.add(c); setHidden(h); }} data-testid={`pc-class-${c}`} /> <span style={{ display: 'inline-block', width: 9, height: 9, background: CLASS_COLOURS[c] ?? '#888' }} /> {c} {pc.class_names?.[String(c)]}</label>)}
      </div>
      <div style={{ position: 'relative', flex: 1, minHeight: 0 }}>
        <div ref={host} style={{ position: 'absolute', inset: 0 }} data-testid="pc-canvas" />
        {!data && <Loader2 className="spin" style={{ position: 'absolute', top: 20, left: 20, color: '#fff' }} />}
      </div>
    </div>
  );
}
