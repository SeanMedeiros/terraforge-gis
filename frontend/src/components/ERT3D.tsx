import { Download, Layers, X, Zap } from 'lucide-react';
import { type ReactElement, useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { logPos, rgb, robustRange, turbo } from '../utils/colormap';
import { linePoints, planSlice, topLayer, type Ert3DGrid } from '../utils/ert3d';
import { ColorBar } from './ERT';
import { trackJob } from './ProcessingPanel';
import { downloadUrl, fmtNum } from './ui';

const FONT = 'Inter, system-ui, sans-serif';

/** Section of the resistivity panel: 3-D inversion of several lines, and the list of 3-D models. */
export function Ert3DSection({ surveys }: { surveys: Dataset[] }) {
  const st = useStore();
  const [sel, setSel] = useState<string[]>([]);
  const [cell, setCell] = useState('');
  const [iters, setIters] = useState(10);
  const [busy, setBusy] = useState(false);
  const models = Object.values(st.datasets).filter((d) => d.kind === 'ert_model3d');
  useEffect(() => { setSel((s) => s.filter((id) => surveys.some((d) => d.id === id))); }, [surveys.length]);
  const run = async () => {
    if (!st.project) return;
    const inputs: Record<string, string> = {};
    sel.forEach((id, i) => { inputs[`line${i + 1}`] = id; });
    const params: Record<string, unknown> = { max_iter: iters, exclude_flagged: sel.every((id) => !!(st.datasets[id]?.metadata.ert as any)?.qc) };
    if (cell) params.cell_size = Number(cell);
    setBusy(true);
    try {
      const v = await api.validateJob(st.project.id, 'resistivity.invert3d', inputs, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      const r = await api.submitJob(st.project.id, 'resistivity.invert3d', inputs, params);
      trackJob(r.id);
      st.toast('info', '3-D inversion queued — it can take several minutes; progress in the processing panel');
    } catch (err) { st.toast('error', (err as Error).message); } finally { setBusy(false); }
  };
  if (surveys.length < 2 && !models.length) return null;
  return (
    <>
      {surveys.length >= 2 && (
        <>
          <h4>3-D inversion of several lines</h4>
          <div className="small" data-testid="ert3d-lines">
            {surveys.map((d) => (
              <label key={d.id} className="check small" style={{ display: 'block' }}>
                <input type="checkbox" checked={sel.includes(d.id)} disabled={!sel.includes(d.id) && sel.length >= 8}
                  onChange={(e) => setSel(e.target.checked ? [...sel, d.id] : sel.filter((x) => x !== d.id))} data-testid={`ert3d-line-${d.name}`} /> {d.name}
              </label>
            ))}
          </div>
          <div className="row gap wrap">
            <label className="small">Cell size (m) <input type="number" min={0.5} step={0.5} value={cell} placeholder="spacing" onChange={(e) => setCell(e.target.value)} style={{ width: 70 }} /></label>
            <label className="small">Iterations <input type="number" min={1} max={30} value={iters} onChange={(e) => setIters(+e.target.value)} style={{ width: 50 }} /></label>
          </div>
          <p className="small muted">2–8 lines in the same CRS; smooth regularisation, topography from the electrode elevations. Between parallel lines the
            model depends largely on the regularisation: read it with the coverage.</p>
          <button className="btn" onClick={run} disabled={busy || sel.length < 2} data-testid="ert3d-run"><Layers size={13} /> 3-D inversion ({sel.length} lines)</button>
        </>
      )}
      {!!models.length && (
        <>
          <h4>3-D models</h4>
          <table className="grid small" data-testid="ert3d-models"><tbody>
            {models.map((m) => {
              const mm = m.metadata.ert_model3d as Record<string, any>;
              return (
                <tr key={m.id}>
                  <td>{m.name}<div className="muted">{mm?.lines?.length} lines · χ² {fmtNum(mm?.settings?.final_chi2, 2)} · {mm?.settings?.iterations} it. · {mm?.n_data_used} data · cells {mm?.cell_size?.map((v: number) => fmtNum(v, 2)).join(' × ')} m</div></td>
                  <td style={{ textAlign: 'right' }}><button className="icon-btn" title="Open" onClick={() => st.openDialog('ert3d-view', { modelId: m.id })} data-testid={`ert3d-open-${m.name}`}><Zap size={14} /></button></td>
                </tr>
              );
            })}
          </tbody></table>
        </>
      )}
    </>
  );
}

type Model3D = Ert3DGrid & { line: number[]; meta: Record<string, any> };

export function Ert3DViewer({ payload, onClose }: { payload: { modelId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.modelId];
  const [mod, setMod] = useState<Model3D | null>(null);
  const [tab, setTab] = useState<'plan' | 'section'>('plan');
  const [k, setK] = useState(0);
  const [li, setLi] = useState(0);
  const [mask, setMask] = useState(-2.5);
  const [useMask, setUseMask] = useState(true);
  useEffect(() => {
    api.ert3dModel(payload.modelId).then((m) => {
      const g = m as Model3D;
      setMod(g);
      // start ~8 m below the median electrode elevation (the shallowest layers mix ground and air at the cell scale)
      const zs = [...g.electrodes.z].sort((p, q) => p - q), zmed = zs[Math.floor(zs.length / 2)];
      setK(Math.min(topLayer(g), Math.max(0, Math.floor((zmed - 8 - g.origin[2]) / g.size[2]))));
    })
      .catch((e) => st.toast('error', (e as Error).message));
  }, [payload.modelId]);
  const range = useMemo(() => (mod ? robustRange(mod.rho.filter((v): v is number => v !== null), true) : [1, 10]), [mod]);
  if (!mod) return <div className="composer section-viewer" data-testid="ert3d-viewer"><div className="composer-head"><strong>Loading…</strong></div></div>;
  const [nx, ny, nz] = mod.shape;
  const [lo, hi] = range;
  const colour = (v: number) => rgb(turbo(logPos(v, lo, hi)));
  const lines: { name: string; idx: number[] }[] = (mod.meta.lines ?? []).map((l: any) => ({ name: l.name, idx: Array.from({ length: l.electrodes[1] - l.electrodes[0] }, (_, q) => l.electrodes[0] + q) }));
  const zTop = mod.origin[2] + (k + 1) * mod.size[2], zBot = mod.origin[2] + k * mod.size[2];
  const zMed = [...mod.electrodes.z].sort((p, q) => p - q)[Math.floor(mod.electrodes.z.length / 2)];
  const VW = 1180, ML = 70, MR = 110, MT = 54;
  let svg: ReactElement;
  if (tab === 'plan') {
    const W = VW - ML - MR, sx = W / (nx * mod.size[0]);
    const H = ny * mod.size[1] * sx;
    const X = (e: number) => ML + (e - mod.origin[0]) * sx, Y = (n: number) => MT + H - (n - mod.origin[1]) * sx;
    const sl = planSlice(mod, k), cv = planSlice(mod, k, 'coverage');
    svg = (
      <svg viewBox={`0 0 ${VW} ${H + MT + 60}`} width="100%" data-testid="ert3d-svg-plan" fontFamily={FONT}>
        <text x={ML} y={22} fontSize={15} fontWeight={600}>{ds?.name}</text>
        <text x={ML} y={40} fontSize={11} fill="#555">{`Plan slice, elevation ${fmtNum(zBot, 1)}–${fmtNum(zTop, 1)} m (≈ ${fmtNum(zMed - (zBot + zTop) / 2, 1)} m below the median electrode elevation) · ${mod.meta.crs_name ?? ''} · ρ (Ω·m), log scale`}</text>
        {sl.map((row, j) => row.map((v, i) => v === null ? null : (
          <rect key={`${i}-${j}`} x={X(mod.origin[0] + i * mod.size[0])} y={Y(mod.origin[1] + (j + 1) * mod.size[1])} width={mod.size[0] * sx + 0.4} height={mod.size[1] * sx + 0.4}
            fill={colour(v)} fillOpacity={useMask && (cv[j][i] ?? -99) < mask ? 0.25 : 1}><title>{`${fmtNum(v, 1)} Ω·m`}</title></rect>)))}
        {lines.map((l) => l.idx.map((q) => <circle key={q} cx={X(mod.electrodes.e[q])} cy={Y(mod.electrodes.n[q])} r={2.2} fill="#111" />))}
        <rect x={ML} y={MT} width={W} height={H} fill="none" stroke="#333" />
        <text x={ML} y={MT + H + 18} fontSize={10} fill="#555">{`E ${fmtNum(mod.origin[0], 0)}`}</text>
        <text x={ML + W} y={MT + H + 18} fontSize={10} fill="#555" textAnchor="end">{`E ${fmtNum(mod.origin[0] + nx * mod.size[0], 0)}`}</text>
        <text x={ML - 6} y={MT + H} fontSize={10} fill="#555" textAnchor="end">{`N ${fmtNum(mod.origin[1], 0)}`}</text>
        <text x={ML - 6} y={MT + 10} fontSize={10} fill="#555" textAnchor="end">{`N ${fmtNum(mod.origin[1] + ny * mod.size[1], 0)}`}</text>
        <ColorBar x={VW - MR + 18} y={MT} h={Math.min(H, 240)} lo={lo} hi={hi} label="ρ (Ω·m)" log />
        {(mod.meta.lines ?? []).length > 0 && <text x={ML} y={MT + H + 40} fontSize={9.5} fill="#555">{`Dots: electrodes · SimPEG 3-D · χ² ${fmtNum(mod.meta.settings?.final_chi2, 2)} · ${mod.meta.n_data_used} data${useMask ? ` · faded: log10 coverage < ${mask}` : ''}`}</text>}
      </svg>
    );
  } else {
    const l = lines[Math.min(li, lines.length - 1)];
    const pts = linePoints(mod, l.idx, mod.size[0] / 2);
    const len = pts[pts.length - 1].s;
    const zmin = mod.origin[2], zmax = Math.max(...l.idx.map((q) => mod.electrodes.z[q])) + mod.size[2];
    const W = VW - ML - MR, s = W / len;
    const H = (zmax - zmin) * s;
    const X = (d: number) => ML + d * s, Y = (z: number) => MT + (zmax - z) * s;
    const cells: ReactElement[] = [];
    pts.forEach((p, pi) => {
      if (!p.col) return;
      const [i, j] = p.col;
      for (let kk = 0; kk < nz; kk++) {
        const c = i + nx * (j + ny * kk);
        const v = mod.rho[c];
        if (v === null) continue;
        const z0 = mod.origin[2] + kk * mod.size[2];
        cells.push(<rect key={`${pi}-${kk}`} x={X(p.s - mod.size[0] / 4)} y={Y(z0 + mod.size[2])} width={(mod.size[0] / 2) * s + 0.4} height={mod.size[2] * s + 0.4}
          fill={colour(v)} fillOpacity={useMask && (mod.coverage[c] ?? -99) < mask ? 0.25 : 1} />);
      }
    });
    svg = (
      <svg viewBox={`0 0 ${VW} ${H + MT + 60}`} width="100%" data-testid="ert3d-svg-section" fontFamily={FONT}>
        <text x={ML} y={22} fontSize={15} fontWeight={600}>{ds?.name}</text>
        <text x={ML} y={40} fontSize={11} fill="#555">{`Vertical section through the 3-D model along ${l.name} · V.E. ×1 · ρ (Ω·m), log scale`}</text>
        {cells}
        <path d={l.idx.map((q, n) => { const d = n === 0 ? 0 : pts.reduce((a, p) => (Math.hypot(p.e - mod.electrodes.e[q], p.n - mod.electrodes.n[q]) < Math.hypot(a.e - mod.electrodes.e[q], a.n - mod.electrodes.n[q]) ? p : a), pts[0]).s; return `${n ? 'L' : 'M'}${X(d).toFixed(1)},${Y(mod.electrodes.z[q]).toFixed(1)}`; }).join('')} fill="none" stroke="#6b4a2b" strokeWidth={1.2} />
        <rect x={ML} y={MT} width={W} height={H} fill="none" stroke="#333" />
        <text x={ML} y={MT + H + 18} fontSize={10} fill="#555">0 m</text>
        <text x={ML + W} y={MT + H + 18} fontSize={10} fill="#555" textAnchor="end">{`${fmtNum(len, 0)} m along the line`}</text>
        <text x={ML - 6} y={MT + 10} fontSize={10} fill="#555" textAnchor="end">{`${fmtNum(zmax, 0)} m`}</text>
        <text x={ML - 6} y={MT + H} fontSize={10} fill="#555" textAnchor="end">{`${fmtNum(zmin, 0)} m`}</text>
        <ColorBar x={VW - MR + 18} y={MT} h={Math.min(Math.max(H, 120), 240)} lo={lo} hi={hi} label="ρ (Ω·m)" log />
      </svg>
    );
  }
  return (
    <div className="composer section-viewer" data-testid="ert3d-viewer">
      <div className="composer-head">
        <Zap size={16} /><strong>Resistivity 3-D model</strong>
        <div className="tabs" style={{ marginLeft: 12 }}>
          <button className={`tab ${tab === 'plan' ? 'active' : ''}`} onClick={() => setTab('plan')} data-testid="ert3d-tab-plan">Plan slice</button>
          <button className={`tab ${tab === 'section' ? 'active' : ''}`} onClick={() => setTab('section')} data-testid="ert3d-tab-section">Section along a line</button>
        </div>
        <span className="sb-spacer" />
        {tab === 'plan' && <label className="small">Elevation <input type="range" min={0} max={nz - 1} value={k} onChange={(e) => setK(+e.target.value)} data-testid="ert3d-layer" /> {fmtNum(zBot, 1)} m</label>}
        {tab === 'section' && <select value={li} onChange={(e) => setLi(+e.target.value)} data-testid="ert3d-line">{lines.map((l, i) => <option key={i} value={i}>{l.name}</option>)}</select>}
        <label className="check small"><input type="checkbox" checked={useMask} onChange={(e) => setUseMask(e.target.checked)} /> Fade low coverage &lt; <input type="number" step={0.5} value={mask} onChange={(e) => setMask(+e.target.value)} style={{ width: 52 }} /></label>
        <button className="btn" onClick={() => downloadUrl(api.ert3dVtiUrl(payload.modelId))} data-testid="ert3d-export-vti"><Download size={14} /> VTK (.vti)</button>
        <button className="btn" onClick={() => downloadUrl(api.ert3dCsvUrl(payload.modelId))}><Download size={14} /> CSV</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        {svg}
        <div className="row gap wrap small">
          <div className="card"><strong>Convergence</strong><div>χ² by iteration: {(mod.meta.chi2_history ?? []).map((v: number) => fmtNum(v, 2)).join(' → ')}</div></div>
          <div className="card"><strong>Settings</strong><div>{mod.meta.settings?.engine}; {mod.meta.settings?.solver}; cells {mod.meta.cell_size?.map((v: number) => fmtNum(v, 2)).join(' × ')} m; {mod.meta.settings?.mesh?.n_active?.toLocaleString()} active cells; reference ρ {fmtNum(mod.meta.settings?.regularisation?.reference_rho, 1)} Ω·m</div></div>
          <div className="card"><strong>Lines</strong><div>{(mod.meta.lines ?? []).map((l: any) => `${l.name}: ${l.n_used}/${l.n_total}`).join(' · ')}</div></div>
          {!!mod.meta.warnings?.length && <div className="card" style={{ color: '#c92a2a' }}>{mod.meta.warnings.join(' ')}</div>}
        </div>
      </div>
    </div>
  );
}
