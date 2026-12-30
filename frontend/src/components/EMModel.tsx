import { Download, Layers, X as XIcon, Zap } from 'lucide-react';
import { type ReactElement, useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { logPos, rgb, robustRange, turbo } from '../utils/colormap';
import { ColorBar } from './ERT';
import { trackJob } from './ProcessingPanel';
import { downloadUrl, fmtNum } from './ui';

const FONT = 'Inter, system-ui, sans-serif';

/** 1-D inversion button and the list of 1-D models of a survey (inside the EM products panel). */
export function Em1DSection({ ds, system }: { ds: Dataset; system: 'fdem' | 'tdem' }) {
  const st = useStore();
  const [chi, setChi] = useState(0);
  const [invChi, setInvChi] = useState(false);
  const [rel, setRel] = useState(5);
  const [floor, setFloor] = useState('');
  const [mode, setMode] = useState<'independent' | 'lci'>('independent');
  const [lateral, setLateral] = useState(1);
  const n = ds.feature_count ?? 0;
  const em = (ds.metadata.geophysics as any)?.em ?? {};
  const floorUnits = system === 'fdem' ? 'ppm' : em.tdem_units ?? '';
  const [stride, setStride] = useState(Math.max(1, Math.ceil(n / 300)));
  const models = Object.values(st.datasets).filter((d) => d.kind === 'em_model' && (d.metadata.em_model as any)?.survey_id === ds.id);
  const run = async () => {
    if (!st.project) return;
    const params: Record<string, unknown> = { stride, mode, ...(mode === 'lci' ? { lateral } : {}), rel_error: rel / 100, ...(floor !== '' && +floor > 0 ? { floor: +floor } : {}), ...(system === 'fdem' ? (invChi ? { invert_susceptibility: true } : { susceptibility: chi }) : {}) };
    try {
      const v = await api.validateJob(st.project.id, 'em.invert_1d', { survey: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, 'em.invert_1d', { survey: ds.id }, params)).id);
      st.toast('info', '1-D inversion queued — progress in the processing panel');
    } catch (err) { st.toast('error', (err as Error).message); }
  };
  return (
    <div style={{ marginTop: 8 }} data-testid="em1d">
      <h4>1-D inversion (layered earth)</h4>
      <div className="row gap wrap">
        <label className="small">Every <input type="number" min={1} value={stride} onChange={(e) => setStride(Math.max(1, +e.target.value))} style={{ width: 56 }} data-testid="em1d-stride" /> sounding(s)
          <span className="muted"> → {Math.ceil(n / stride)}</span></label>
        {system === 'fdem' && <label className="small" title="Invert: one uniform susceptibility per sounding, with the conductivities (needs the in-phase). A susceptible layer at depth gives a smaller, apparent value.">Susceptibility
          <select value={invChi ? 'inv' : 'fixed'} onChange={(e) => setInvChi(e.target.value === 'inv')} data-testid="em1d-chi-mode"><option value="fixed">fixed (SI)</option><option value="inv">inverted (uniform)</option></select>
          {!invChi && <input type="number" min={0} max={1} step={0.001} value={chi} onChange={(e) => setChi(+e.target.value)} style={{ width: 70 }} data-testid="em1d-chi" />}</label>}
        <label className="small" title="Data errors: relative part + absolute floor. Set the floor to the noise level of the data (late gates / small responses).">Errors
          <input type="number" min={0.1} max={100} step={0.5} value={rel} onChange={(e) => setRel(Math.max(0.1, +e.target.value))} style={{ width: 52 }} data-testid="em1d-rel" /> % +
          <input type="number" min={0} value={floor} placeholder="auto" onChange={(e) => setFloor(e.target.value)} style={{ width: 70 }} data-testid="em1d-floor" /> {floorUnits}</label>
        <label className="small">Soundings <select value={mode} onChange={(e) => setMode(e.target.value as 'independent' | 'lci')} data-testid="em1d-mode">
          <option value="independent">independent</option><option value="lci">laterally constrained (LCI)</option></select></label>
        {mode === 'lci' && <label className="small" title="1: a change of ln σ between neighbouring soundings costs as much as between neighbouring layers. 0.3–3 usually give similar models; very large values loosen the vertical smoothing (the misfit target is fixed).">Lateral weight
          <input type="number" min={0.01} max={1000} step={0.1} value={lateral} onChange={(e) => setLateral(Math.max(0.01, +e.target.value))} style={{ width: 56 }} data-testid="em1d-lateral" /></label>}
        <button className="btn" onClick={run} data-testid="em1d-run"><Layers size={13} /> Invert</button>
      </div>
      <p className="small muted">A smooth layered model under each sounding (SimPEG 1-D), about 1 s per sounding (airborne TDEM geometry and waveforms: about 10 s; FDEM with susceptibility inverted: about 3 s); independently, or each line together with lateral smoothness (LCI: neighbouring soundings share structure; a gap longer than 3× the spacing starts a new segment). Floor "auto": FDEM 20 ppm, TDEM 1 % of the median last gate.</p>
      {!!models.length && (
        <table className="grid small" data-testid="em1d-models"><tbody>
          {models.map((m) => {
            const mm = m.metadata.em_model as Record<string, any>;
            return (
              <tr key={m.id}>
                <td>{m.name}<div className="muted">{mm.n_inverted}/{mm.n_soundings} soundings{mm.settings?.lci ? ` · LCI, ${mm.settings.lci.segments} segment(s)` : ''} · median χ² {fmtNum(mm.chi2?.median, 2)}{mm.susceptibility_SI ? ` · susceptibility inverted (max ${fmtNum(mm.susceptibility_SI.max, 3)} SI)` : ''} · {mm.layers?.n} layers to {fmtNum(mm.layers?.halfspace_top_m, 0)} m</div></td>
                <td style={{ textAlign: 'right' }}><button className="icon-btn" title="Open" onClick={() => st.openDialog('em1d-view', { modelId: m.id })} data-testid={`em1d-open-${m.name}`}><Zap size={14} /></button></td>
              </tr>
            );
          })}
        </tbody></table>
      )}
    </div>
  );
}

type EmModel = { line: string; lines: string[]; distance: number[]; station: string[]; tops: number[]; sigma: (number | null)[][]; chi2: (number | null)[]; susceptibility?: (number | null)[] | null; meta: Record<string, any> };

export function Em1DViewer({ payload, onClose }: { payload: { modelId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.modelId];
  const [line, setLine] = useState<string | undefined>();
  const [mod, setMod] = useState<EmModel | null>(null);
  const [maxDepth, setMaxDepth] = useState<number | null>(null);
  useEffect(() => {
    api.emModel(payload.modelId, line).then((m) => { setMod(m as EmModel); if (maxDepth === null) setMaxDepth(Math.round((m as EmModel).tops[(m as EmModel).tops.length - 1])); })
      .catch((e) => st.toast('error', (e as Error).message));
  }, [payload.modelId, line]);
  const range = useMemo(() => {
    if (!mod) return [1, 10];
    const v = mod.sigma.flat().filter((x): x is number => x !== null && x > 0).map((s) => 1 / s);
    return robustRange(v, true);
  }, [mod]);
  if (!mod) return <div className="composer section-viewer" data-testid="em1d-viewer"><div className="composer-head"><strong>Loading…</strong></div></div>;
  const [lo, hi] = range;
  const dmax = maxDepth ?? mod.tops[mod.tops.length - 1];
  const W = 1180, ML = 70, MR = 110, MT = 54, CH = 70;
  const span = Math.max(1, mod.distance[mod.distance.length - 1] - mod.distance[0]);
  const PW = W - ML - MR, PH = Math.min(420, Math.max(220, PW * 0.35));
  const X = (d: number) => ML + ((d - mod.distance[0]) / span) * PW;
  const sus = mod.susceptibility ?? null;
  const SH = sus ? 64 : 0;  // susceptibility strip
  const S0 = MT + CH + 20;
  const Y = (z: number) => S0 + (SH ? SH + 20 : 0) + (Math.min(z, dmax) / dmax) * PH;
  const half = (i: number) => {
    const d = mod.distance;
    const l = i > 0 ? (d[i] - d[i - 1]) / 2 : (d.length > 1 ? (d[1] - d[0]) / 2 : span / 2);
    const r = i < d.length - 1 ? (d[i + 1] - d[i]) / 2 : l;
    return [d[i] - l, d[i] + r];
  };
  const cells: ReactElement[] = [];
  mod.sigma.forEach((row, i) => {
    const [a, b] = half(i);
    row.forEach((s, k) => {
      if (s === null || mod.tops[k] >= dmax) return;
      const z1 = k + 1 < mod.tops.length ? mod.tops[k + 1] : dmax;
      cells.push(<rect key={`${i}-${k}`} x={X(a)} y={Y(mod.tops[k])} width={Math.max(0.5, X(b) - X(a)) + 0.3} height={Y(z1) - Y(mod.tops[k]) + 0.3}
        fill={rgb(turbo(logPos(1 / s, lo, hi)))}><title>{`${mod.station[i]} · ${fmtNum(mod.tops[k], 1)} m · ${fmtNum(1 / s, 1)} Ω·m`}</title></rect>);
    });
  });
  const cmax = Math.max(2, ...mod.chi2.filter((v): v is number => v !== null));
  const smax = sus ? Math.max(0.005, ...sus.filter((v): v is number => v !== null)) * 1.1 : 1;
  const YS = (v: number) => S0 + SH - (v / smax) * SH;
  const sys = String(mod.meta.system ?? '').toUpperCase();
  return (
    <div className="composer section-viewer" data-testid="em1d-viewer">
      <div className="composer-head">
        <Zap size={16} /><strong>EM 1-D models</strong>
        {mod.lines.length > 1 && <select value={mod.line} onChange={(e) => setLine(e.target.value)} style={{ marginLeft: 12 }} data-testid="em1d-line">{mod.lines.map((l) => <option key={l}>{l}</option>)}</select>}
        <span className="sb-spacer" />
        <label className="small">Depth shown (m) <input type="number" min={1} value={dmax} onChange={(e) => setMaxDepth(Math.max(1, +e.target.value))} style={{ width: 70 }} data-testid="em1d-depth" /></label>
        <button className="btn" onClick={() => downloadUrl(api.emModelCsvUrl(payload.modelId))} data-testid="em1d-csv"><Download size={14} /> CSV</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><XIcon size={16} /></button>
      </div>
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        <svg viewBox={`0 0 ${W} ${MT + CH + 20 + (SH ? SH + 20 : 0) + PH + 72}`} width="100%" data-testid="em1d-svg" fontFamily={FONT}>
          <text x={ML} y={22} fontSize={15} fontWeight={600}>{ds?.name}</text>
          <text x={ML} y={40} fontSize={11} fill="#555">{`${sys} 1-D models, line ${mod.line} · resistivity (Ω·m), log scale · ${mod.meta.layers?.n} layers, smooth · ${mod.meta.settings?.lci ? 'line inverted with lateral constraints (LCI)' : 'soundings inverted independently'}`}</text>
          <rect x={ML} y={MT} width={PW} height={CH} fill="none" stroke="#ccc" />
          <line x1={ML} x2={ML + PW} y1={MT + CH - (1 / cmax) * CH} y2={MT + CH - (1 / cmax) * CH} stroke="#2f9e44" strokeDasharray="4 3" />
          {mod.chi2.map((c, i) => c === null ? null : <circle key={i} cx={X(mod.distance[i])} cy={MT + CH - (Math.min(c, cmax) / cmax) * CH} r={2.5} fill={c > 2 ? '#c92a2a' : '#1c7ed6'} />)}
          <text x={ML - 6} y={MT + 10} fontSize={10} fill="#555" textAnchor="end">χ²</text>
          <text x={ML + PW + 4} y={MT + CH - (1 / cmax) * CH + 3} fontSize={9} fill="#2f9e44">1</text>
          {sus && <g data-testid="em1d-chi-strip">
            <rect x={ML} y={S0} width={PW} height={SH} fill="none" stroke="#ccc" />
            <polyline fill="none" stroke="#7048e8" strokeWidth={1.4} points={sus.map((v, i) => v === null ? '' : `${X(mod.distance[i])},${YS(v)}`).filter(Boolean).join(' ')} />
            {sus.map((v, i) => v === null ? null : <circle key={i} cx={X(mod.distance[i])} cy={YS(v)} r={2.2} fill="#7048e8"><title>{`${mod.station[i]} · χ ${fmtNum(v, 4)} SI`}</title></circle>)}
            <text x={ML - 6} y={S0 + 10} fontSize={10} fill="#555" textAnchor="end">χ (SI)</text>
            <text x={ML + PW + 4} y={S0 + 8} fontSize={9} fill="#555">{fmtNum(smax, 3)}</text>
            <text x={ML + PW + 4} y={S0 + SH} fontSize={9} fill="#555">0</text>
            <text x={ML + 4} y={S0 + 11} fontSize={9} fill="#7048e8">uniform (apparent) susceptibility per sounding</text>
          </g>}
          <defs><clipPath id="em1d-clip"><rect x={ML} y={Y(0)} width={PW} height={PH} /></clipPath></defs>
          <g clipPath="url(#em1d-clip)">{cells}</g>
          <rect x={ML} y={Y(0)} width={PW} height={PH} fill="none" stroke="#333" />
          {mod.distance.map((d, i) => <line key={i} x1={X(d)} x2={X(d)} y1={Y(0) - 4} y2={Y(0)} stroke="#111" />)}
          <text x={ML} y={Y(dmax) + 18} fontSize={10} fill="#555">{`${fmtNum(mod.distance[0], 0)} m`}</text>
          <text x={ML + PW} y={Y(dmax) + 18} fontSize={10} fill="#555" textAnchor="end">{`${fmtNum(mod.distance[mod.distance.length - 1], 0)} m along the line`}</text>
          <text x={ML - 6} y={Y(0) + 4} fontSize={10} fill="#555" textAnchor="end">0 m</text>
          <text x={ML - 6} y={Y(dmax)} fontSize={10} fill="#555" textAnchor="end">{`${fmtNum(dmax, 0)} m`}</text>
          <ColorBar x={W - MR + 18} y={Y(0)} h={Math.min(PH, 240)} lo={lo} hi={hi} label="ρ (Ω·m)" log />
          {mod.meta.settings?.transmitter && <text x={ML} y={Y(dmax) + 52} fontSize={9.5} fill="#555" data-testid="em1d-system">{`System: ${mod.meta.settings.transmitter} · ${mod.meta.settings.configuration?.replace('_', ' ') ?? ''}${mod.meta.settings.rx_offset_m ? ` · Rx offset ${mod.meta.settings.rx_offset_m.join(', ')} m` : ''} · ${mod.meta.settings.component ?? 'z'} component · waveform ${mod.meta.settings.waveform ?? ''}${mod.meta.settings.heights ? ` · heights ${mod.meta.settings.heights}` : ''}`}</text>}
          <text x={ML} y={Y(dmax) + 38} fontSize={9.5} fill="#555">{`Depth below the ground · ${mod.meta.settings?.engine}${mod.meta.settings?.lci ? ` · laterally constrained (weight ${mod.meta.settings.lci.lateral}, ${mod.meta.settings.lci.segments} segment(s); χ² is reached for the whole line, not per sounding)` : ''} · errors ${fmtNum((mod.meta.errors?.relative ?? 0) * 100, 1)} % + ${fmtNum(mod.meta.errors?.floor, 3)} ${mod.meta.errors?.floor_units ?? ''} · ticks: soundings`}</text>
        </svg>
        {!!mod.meta.warnings?.length && <div className="card small" style={{ color: '#c92a2a' }}>{mod.meta.warnings.join(' ')}</div>}
      </div>
    </div>
  );
}
