import { Loader2, Play, Plus, Save, Trash2, Wand2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { niceTicks, scale } from '../utils/gradeplots';
import { trackJob } from './ProcessingPanel';
import type { SavedModel } from './Variography';
import { Field, Modal, fmtNum } from './ui';
import { componentCorrelation } from '../utils/coreg';

type Lag = { lag: number; h: number | null; pairs: number; gamma: number | null };
type ExpDir = { azimuth: number; dip: number; angle_tol: number; label: string; lags: Lag[] };
type Summary = { n: number; mean: number; variance: number; unit: string | null };
export type CoExperimental = {
  variograms: Record<'0,0' | '1,1' | '0,1', ExpDir[]>; variables: [string, string]; lag: number; n_lags: number;
  data: { primary: Summary; secondary: Summary; isotopic: number; correlation: number | null; covariance: number };
};
export type LMCModel = { kind: 'lmc'; variables: string[]; nugget: number[][]; structures: { type: string; ranges: number[]; sill: number[][] }[]; azimuth: number; dip: number; rake: number };
type CoFit = { model: LMCModel; stats: { iterations: number; lags_used: number; weighted_rmse: Record<string, number>; warnings: string[] };
  correlation: { component: string; rho: (number | null)[][] }[]; curves: Record<string, { h: number[]; gamma: number[] }[]> };
type DirRow = { label: string; azimuth: string; dip: string; angle_tol: string };
type StructRow = { type: string; ranges: [string, string, string] };

const W = 280, H = 190, M = { l: 56, r: 8, t: 18, b: 30 };
const MUTED = '#6b7882', MODEL = '#b35c00';
const KEYS: ('0,0' | '1,1' | '0,1')[] = ['0,0', '1,1', '0,1'];

function CoPlot({ title, d, curve, ref_, refLabel, colour, testId }: { title: string; d: ExpDir; curve?: { h: number[]; gamma: number[] }; ref_: number; refLabel: string; colour: string; testId: string }) {
  const pts = d.lags.filter((l) => l.gamma != null && l.h != null) as { h: number; gamma: number; pairs: number }[];
  const hmax = Math.max(d.lags[d.lags.length - 1]?.lag ?? 1, ...pts.map((p) => p.h)) * 1.03;
  const ys = [ref_, 0, ...pts.map((p) => p.gamma), ...(curve?.gamma ?? [])];
  const lo = Math.min(...ys), hi = Math.max(...ys);
  const pad = (hi - lo || Math.abs(hi) || 1) * 0.12;
  const ymin = lo < 0 ? lo - pad : 0, ymax = hi + pad;
  const sx = scale(0, hmax, M.l, W - M.r), sy = scale(ymin, ymax, H - M.b, M.t);
  const maxPairs = Math.max(1, ...pts.map((p) => p.pairs));
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid={testId}>
      <text x={M.l} y={12} fontWeight={600} fontSize={11}>{title}</text>
      <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="none" stroke="#d9dee2" />
      {niceTicks(ymin, ymax, 4).map((t) => <g key={t}><line x1={M.l} x2={W - M.r} y1={sy(t)} y2={sy(t)} stroke="#eef1f3" /><text x={M.l - 4} y={sy(t) + 3} textAnchor="end" fill={MUTED}>{t !== 0 && Math.abs(t) < 0.01 ? t.toExponential(1) : fmtNum(t, 3)}</text></g>)}
      {niceTicks(0, hmax, 5).map((t) => <text key={t} x={sx(t)} y={H - M.b + 12} textAnchor="middle" fill={MUTED}>{fmtNum(t, 3)}</text>)}
      <text x={(M.l + W - M.r) / 2} y={H - 3} textAnchor="middle" fill={MUTED}>h (m)</text>
      {ymin < 0 && <line x1={M.l} x2={W - M.r} y1={sy(0)} y2={sy(0)} stroke="#9aa5ad" />}
      <line x1={M.l} x2={W - M.r} y1={sy(ref_)} y2={sy(ref_)} stroke={MUTED} strokeDasharray="5 4"><title>{refLabel}</title></line>
      {curve && <polyline points={curve.h.map((h, i) => `${sx(h)},${sy(curve.gamma[i])}`).join(' ')} fill="none" stroke={MODEL} strokeWidth={1.6} />}
      {pts.length === 0 && <text x={(M.l + W - M.r) / 2} y={(M.t + H - M.b) / 2} textAnchor="middle" fill={MUTED}>No pairs</text>}
      {pts.map((p, i) => <circle key={i} cx={sx(p.h)} cy={sy(p.gamma)} r={2 + 3 * Math.sqrt(p.pairs / maxPairs)} fill={colour} fillOpacity={0.85}>
        <title>{`h = ${fmtNum(p.h, 3)} m · γ = ${fmtNum(p.gamma, 4)} · ${p.pairs} pairs`}</title></circle>)}
    </svg>
  );
}

/** Direct and cross variograms of two drillhole variables, Goulard–Voltz fit of a linear model of coregionalisation. */
export function CoregDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = (ds?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string; unit?: string | null }[]; derived?: unknown }>;
  const names = Object.keys(tables);
  const [table, setTable] = useState(names.find((t) => tables[t].derived) ?? names.find((t) => /assay|sample/i.test(t)) ?? names[0] ?? '');
  const fields = (tables[table]?.fields ?? []).filter((f) => !['length', 'n_samples', 'domain'].includes(f.name) && !f.name.endsWith('_cov') && f.type !== 'text');
  const [f1, setF1] = useState('');
  const [f2, setF2] = useState('');
  const hasDomain = !!tables[table]?.fields.some((x) => x.name === 'domain');
  const [domVals, setDomVals] = useState<string[]>([]);
  const [domValue, setDomValue] = useState('');
  const [tc1, setTc1] = useState('');
  const [tc2, setTc2] = useState('');
  const [dirs, setDirs] = useState<DirRow[]>([{ label: 'omnidirectional', azimuth: '0', dip: '0', angle_tol: '90' }]);
  const [lag, setLag] = useState('');
  const [nLags, setNLags] = useState('12');
  const [exp, setExp] = useState<CoExperimental | null>(null);
  const [vgs, setVgs] = useState<SavedModel[]>([]);
  const [structs, setStructs] = useState<StructRow[]>([{ type: 'spherical', ranges: ['100', '100', '20'] }]);
  const [rot, setRot] = useState(['0', '0', '0']);
  const [nugget, setNugget] = useState(true);
  const [fit, setFit] = useState<CoFit | null>(null);
  const [name, setName] = useState('');
  const [notes, setNotes] = useState('');
  const [savedV, setSavedV] = useState<number | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setF1(fields[0]?.name ?? ''); setF2(fields[1]?.name ?? '');
    setExp(null); setFit(null);
  }, [table]);
  useEffect(() => {
    if (!ds || !hasDomain) { setDomVals([]); setDomValue(''); return; }
    api.bhValues(ds.id, table, 'domain').then((v) => setDomVals(v.map((x) => x.value))).catch(() => setDomVals([]));
  }, [table]);
  useEffect(() => { if (st.project) api.vgList(st.project.id).then((l) => setVgs(l.filter((v) => !v.dataset_id || v.dataset_id === payload.datasetId))).catch(() => {}); }, []);
  useEffect(() => { if (f1 && f2) setName(`${f1}–${f2}${domValue ? ` ${domValue}` : ''} coregionalisation`); setExp(null); setFit(null); setSavedV(null); }, [f1, f2, domValue, tc1, tc2]);
  if (!ds) return null;
  const src = () => ({ table, field: f1, secondary_field: f2, domain_table: domValue ? table : null, domain_field: domValue ? 'domain' : null,
    domain_value: domValue || null, top_cut: tc1.trim() ? Number(tc1) : null, secondary_top_cut: tc2.trim() ? Number(tc2) : null });
  const compute = async () => {
    setBusy('exp'); setErr(null); setFit(null);
    try {
      const r = await api.coregExperimental(ds.id, { ...src(), lag: lag.trim() ? Number(lag) : null, n_lags: Number(nLags),
        directions: dirs.map((d) => ({ label: d.label, azimuth: Number(d.azimuth), dip: Number(d.dip), angle_tol: Number(d.angle_tol) })) });
      setExp(r);
      if (!lag.trim()) setLag(String(r.lag));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const runFit = async () => {
    if (!exp || !st.project) return;
    setBusy('fit'); setErr(null);
    try {
      setFit(await api.coregFit(st.project.id, { variables: exp.variables, experimental: exp.variograms, nugget,
        structures: structs.map((s) => ({ type: s.type, ranges: s.ranges.map(Number) })), azimuth: Number(rot[0]), dip: Number(rot[1]), rake: Number(rot[2]) }));
      setSavedV(null);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const save = async () => {
    if (!exp || !fit || !st.project) return;
    setBusy('save'); setErr(null);
    try {
      const r = await api.coregSave(st.project.id, { name, dataset_id: ds.id, source: src(), model: fit.model, experimental: exp,
        fit: { stats: fit.stats, correlation: fit.correlation }, notes });
      setSavedV(r.version);
      st.toast('info', `Saved ${r.name} v${r.version}`);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const fromVariogram = (id: string) => {
    const v = vgs.find((x) => x.id === id);
    if (!v) return;
    setStructs(v.model.structures.map((s) => ({ type: s.type, ranges: s.ranges.map((r) => String(Math.round(r * 100) / 100)) as [string, string, string] })));
    setRot([String(v.model.azimuth), String(v.model.dip), String(v.model.rake)]);
    setFit(null);
  };
  const u1 = exp?.data.primary.unit ?? '', u2 = exp?.data.secondary.unit ?? '';
  const refs = exp ? { '0,0': exp.data.primary.variance, '1,1': exp.data.secondary.variance, '0,1': exp.data.covariance } : null;
  const titles = { '0,0': `${f1} (direct)`, '1,1': `${f2} (direct)`, '0,1': `${f1} × ${f2} (cross)` };
  return (
    <Modal title={`Coregionalisation — ${ds.name}`} onClose={onClose} width={960} testId="coreg-dialog"
      footer={<><button className="btn" onClick={onClose}>Close</button></>}>
      <div className="row gap wrap">
        <Field label="Table"><select value={table} onChange={(e) => setTable(e.target.value)} data-testid="coreg-table">{names.map((t) => <option key={t}>{t}</option>)}</select></Field>
        <Field label="Primary (estimated)"><select value={f1} onChange={(e) => setF1(e.target.value)} data-testid="coreg-f1">{fields.map((f) => <option key={f.name}>{f.name}</option>)}</select></Field>
        <Field label="Secondary"><select value={f2} onChange={(e) => setF2(e.target.value)} data-testid="coreg-f2">{fields.filter((f) => f.name !== f1).map((f) => <option key={f.name}>{f.name}</option>)}</select></Field>
        {hasDomain && <Field label="Domain"><select value={domValue} onChange={(e) => setDomValue(e.target.value)} data-testid="coreg-domain"><option value="">All</option>{domVals.map((v) => <option key={v}>{v}</option>)}</select></Field>}
        <Field label={`Top-cut ${f1}`}><input type="number" min={0} value={tc1} onChange={(e) => setTc1(e.target.value)} style={{ width: 70 }} /></Field>
        <Field label={`Top-cut ${f2}`}><input type="number" min={0} value={tc2} onChange={(e) => setTc2(e.target.value)} style={{ width: 70 }} /></Field>
      </div>
      <h4>Directions and lags</h4>
      {dirs.map((d, i) => (
        <div key={i} className="row gap wrap">
          <Field label="Label"><input value={d.label} onChange={(e) => setDirs(dirs.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} style={{ width: 120 }} /></Field>
          {(['azimuth', 'dip', 'angle_tol'] as const).map((k) => <Field key={k} label={k === 'angle_tol' ? 'Tolerance (°)' : k === 'dip' ? 'Dip (°)' : 'Azimuth (°)'}>
            <input type="number" value={d[k]} onChange={(e) => setDirs(dirs.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} style={{ width: 64 }} data-testid={`coreg-dir-${i}-${k}`} /></Field>)}
          {dirs.length > 1 && <button className="btn small" onClick={() => setDirs(dirs.filter((_, j) => j !== i))} title="Remove"><Trash2 size={13} /></button>}
        </div>))}
      <div className="row gap wrap">
        {dirs.length < 3 && <button className="btn small" onClick={() => setDirs([...dirs, { label: 'down-hole', azimuth: '0', dip: '90', angle_tol: '22.5' }])}><Plus size={13} /> Direction</button>}
        <Field label="Lag (m)"><input type="number" min={0} value={lag} placeholder="auto" onChange={(e) => setLag(e.target.value)} style={{ width: 64 }} data-testid="coreg-lag" /></Field>
        <Field label="Lags"><input type="number" min={2} value={nLags} onChange={(e) => setNLags(e.target.value)} style={{ width: 50 }} /></Field>
        <button className="btn primary" onClick={compute} disabled={!f1 || !f2 || busy != null} data-testid="coreg-compute">{busy === 'exp' ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Compute</button>
      </div>
      {err && <div className="err-text small" data-testid="coreg-err">{err}</div>}
      {exp && <>
        <p className="small muted" data-testid="coreg-data">{f1}: n = {exp.data.primary.n}, mean {fmtNum(exp.data.primary.mean, 4)} {u1} · {f2}: n = {exp.data.secondary.n}, mean {fmtNum(exp.data.secondary.mean, 4)} {u2} ·
          {' '}{exp.data.isotopic} intervals with both · correlation {exp.data.correlation == null ? '—' : fmtNum(exp.data.correlation, 2)}. Dashed lines: the variances and, for the cross variogram, the covariance.</p>
        {exp.variograms['0,0'].map((_, di) => (
          <div key={di} className="row gap wrap">
            {KEYS.map((k) => <CoPlot key={k} title={`${titles[k]} — ${exp.variograms[k][di].label || `${exp.variograms[k][di].azimuth}/${exp.variograms[k][di].dip}`}`} d={exp.variograms[k][di]}
              curve={fit?.curves[k]?.[di]} ref_={refs![k]} refLabel={k === '0,1' ? 'Covariance of the data' : 'Variance of the data'}
              colour={k === '0,1' ? '#7a4fa3' : k === '0,0' ? '#2f6f8f' : '#3c8d5a'} testId={`coreg-plot-${k}-${di}`} />)}
          </div>))}
        <h4>Model (structures shared by both variables; the sills are fitted)</h4>
        <div className="row gap wrap">
          <Field label="Copy structures from"><select value="" onChange={(e) => fromVariogram(e.target.value)} data-testid="coreg-from-vg"><option value="">—</option>
            {vgs.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version}</option>)}</select></Field>
          <label className="small"><input type="checkbox" checked={nugget} onChange={(e) => setNugget(e.target.checked)} /> Nugget</label>
          {(['Azimuth', 'Dip', 'Rake'] as const).map((l, i) => <Field key={l} label={`${l} (°)`}><input type="number" value={rot[i]} onChange={(e) => setRot(rot.map((x, j) => (j === i ? e.target.value : x)))} style={{ width: 56 }} /></Field>)}
        </div>
        {structs.map((s, i) => (
          <div key={i} className="row gap wrap">
            <Field label={`Structure ${i + 1}`}><select value={s.type} onChange={(e) => setStructs(structs.map((x, j) => (j === i ? { ...x, type: e.target.value } : x)))}>
              {['spherical', 'exponential', 'gaussian'].map((t) => <option key={t}>{t}</option>)}</select></Field>
            {['Major', 'Semi', 'Minor'].map((l, k) => <Field key={l} label={`${l} range (m)`}><input type="number" min={0} value={s.ranges[k]} style={{ width: 64 }} data-testid={`coreg-s${i}-r${k}`}
              onChange={(e) => setStructs(structs.map((x, j) => (j === i ? { ...x, ranges: x.ranges.map((r, q) => (q === k ? e.target.value : r)) as [string, string, string] } : x)))} /></Field>)}
            {structs.length > 1 && <button className="btn small" onClick={() => setStructs(structs.filter((_, j) => j !== i))} title="Remove"><Trash2 size={13} /></button>}
          </div>))}
        <div className="row gap wrap">
          {structs.length < 3 && <button className="btn small" onClick={() => setStructs([...structs, { type: 'spherical', ranges: ['200', '200', '50'] }])}><Plus size={13} /> Structure</button>}
          <button className="btn primary" onClick={runFit} disabled={busy != null} data-testid="coreg-fit">{busy === 'fit' ? <Loader2 size={14} className="spin" /> : <Wand2 size={14} />} Fit sills</button>
        </div>
        {fit && <div className="small" data-testid="coreg-fit-info">
          <table className="kv"><thead><tr><th>Component</th><th>{f1}</th><th>{f2}</th><th>cross</th><th>correlation</th></tr></thead><tbody>
            {[{ name: 'nugget', B: fit.model.nugget }, ...fit.model.structures.map((s, i) => ({ name: `${s.type} ${i + 1}`, B: s.sill }))].map((c) => (
              <tr key={c.name}><td>{c.name}</td><td>{fmtNum(c.B[0][0], 4)}</td><td>{fmtNum(c.B[1][1], 4)}</td><td>{fmtNum(c.B[0][1], 4)}</td>
                <td>{(() => { const r = componentCorrelation(fit.model, c.B); return r == null ? <span className="muted" title="Under 1 % of a variable's sill: no meaningful correlation">negligible</span> : fmtNum(r, 2); })()}</td></tr>))}
          </tbody></table>
          <div className="muted">Goulard–Voltz: {fit.stats.iterations} sweeps over {fit.stats.lags_used} lags; weighted RMSE {Object.entries(fit.stats.weighted_rmse).map(([k, v]) => `${k} ${fmtNum(v, 3)}`).join(', ')}. Every sill matrix is positive semi-definite, so the model is valid.</div>
          {fit.stats.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}
        </div>}
        {fit && <div className="row gap wrap">
          <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 300 }} data-testid="coreg-name" /></Field>
          <Field label="Notes"><input value={notes} onChange={(e) => setNotes(e.target.value)} style={{ width: 260 }} /></Field>
          <button className="btn" onClick={save} disabled={busy != null || !name.trim()} data-testid="coreg-save"><Save size={14} /> Save</button>
          {savedV != null && <span className="small" data-testid="coreg-saved">Saved as v{savedV}</span>}
        </div>}
      </>}
    </Modal>
  );
}

/** Block model by ordinary co-kriging with a saved coregionalisation. */
export function CoKrigeDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [lmcs, setLmcs] = useState<SavedModel[]>([]);
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [bs, setBs] = useState(['25', '25', '10']);
  const [padding, setPadding] = useState('0');
  const [disc, setDisc] = useState(['3', '3', '2']);
  const [method, setMethod] = useState<'ock' | 'sock'>('ock');
  const [minS, setMinS] = useState('4');
  const [maxS, setMaxS] = useState('24');
  const [perHole, setPerHole] = useState('4');
  const [maxSec, setMaxSec] = useState('16');
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!st.project) return;
    api.coregList(st.project.id).then((l) => {
      const mine = l.filter((v) => !v.dataset_id || v.dataset_id === payload.datasetId);
      setLmcs(mine);
      if (mine[0]) { setId(mine[0].id); setName(`${mine[0].source.field} co-kriged with ${mine[0].source.secondary_field}`); }
    }).catch(() => {});
  }, []);
  const params = () => ({ name, coregionalisation_id: id, block_size: bs.map(Number), padding: Number(padding) || 0, discretisation: disc.map(Number), method,
    secondary_max_samples: Number(maxSec), search: { min_samples: Number(minS), max_samples: Number(maxS), max_per_hole: perHole.trim() ? Number(perHole) : null } });
  useEffect(() => {
    if (!st.project || !id) { setCheck(null); return; }
    const t = setTimeout(() => api.validateJob(st.project!.id, 'blockmodel.cokrige', { boreholes: payload.datasetId }, params()).then(setCheck).catch(() => setCheck(null)), 300);
    return () => clearTimeout(t);
  }, [id, name, bs.join(), padding, disc.join(), method, minS, maxS, perHole, maxSec]);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'blockmodel.cokrige', { boreholes: payload.datasetId }, params())).id);
      st.toast('info', 'Co-kriging started; the block model appears in the drillhole panel.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds) return null;
  const sel = lmcs.find((v) => v.id === id);
  const lm = sel?.model as unknown as LMCModel | undefined;
  const tri = (v: string[], set: (x: string[]) => void, labels: string[], tid: string, w = 60) => (
    <>{labels.map((l, i) => <Field key={l} label={l}><input type="number" min={0} step="any" value={v[i]} style={{ width: w }} data-testid={`${tid}-${i}`}
      onChange={(e) => set(v.map((x, j) => (j === i ? e.target.value : x)))} /></Field>)}</>);
  return (
    <Modal title={`Block model by co-kriging — ${ds.name}`} onClose={onClose} width={720} testId="cok-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !id || !check?.valid} data-testid="cok-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Co-krige</button></>}>
      {!lmcs.length ? <p className="warn-text" data-testid="cok-none">Fit and save a coregionalisation first (Coregionalisation…).</p> : <>
        <Field label="Coregionalisation"><select value={id} onChange={(e) => setId(e.target.value)} data-testid="cok-lmc">
          {lmcs.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version} — {v.source.field} with {v.source.secondary_field}</option>)}</select></Field>
        {lm && <p className="small muted" data-testid="cok-summary">Estimates {lm.variables[0]} from its samples and those of {lm.variables[1]}; correlation of the components (nugget, structures): {[lm.nugget, ...lm.structures.map((s) => s.sill)].map((B) => { const r = componentCorrelation(lm, B); return r == null ? 'negligible' : fmtNum(r, 2); }).join(', ')}{(sel?.experimental as any)?.data?.correlation != null ? `; correlation of the data ${fmtNum((sel!.experimental as any).data.correlation, 2)} at ${(sel!.experimental as any).data.isotopic} intervals with both` : ''}. A component's correlation applies only to the part of each variance it holds.</p>}
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 320 }} data-testid="cok-name" /></Field>
        <h4>Blocks</h4>
        <div className="row gap wrap">
          {tri(bs, setBs, ['Size X (m)', 'Size Y (m)', 'Size Z (m)'], 'cok-bs')}
          <Field label="Padding (m)"><input type="number" min={0} value={padding} onChange={(e) => setPadding(e.target.value)} style={{ width: 64 }} /></Field>
          {tri(disc, setDisc, ['Discr. X', 'Discr. Y', 'Discr. Z'], 'cok-disc', 48)}
        </div>
        <h4>Co-kriging and search</h4>
        <div className="row gap wrap">
          <Field label="Method"><select value={method} onChange={(e) => setMethod(e.target.value as 'ock' | 'sock')} data-testid="cok-method">
            <option value="ock">Ordinary (secondary weights sum to 0)</option><option value="sock">Standardised (secondary shifted to the primary mean)</option></select></Field>
          <Field label="Min primary"><input type="number" min={1} value={minS} onChange={(e) => setMinS(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max primary"><input type="number" min={1} value={maxS} onChange={(e) => setMaxS(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max per hole"><input type="number" min={1} value={perHole} placeholder="none" onChange={(e) => setPerHole(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max secondary"><input type="number" min={0} value={maxSec} onChange={(e) => setMaxSec(e.target.value)} style={{ width: 50 }} data-testid="cok-max-sec" /></Field>
        </div>
        <p className="small muted">Each block gets the co-kriged estimate, its variance and the ordinary-kriging variance with the same primary samples; their ratio shows what the secondary adds. Co-kriging helps most where the secondary is sampled more densely than the primary; with both measured on the same intervals the gain is usually small.</p>
        {check && (check.errors.length > 0 || check.warnings.length > 0) && (
          <div className="small" data-testid="cok-check">{check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}{check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}</div>)}
      </>}
    </Modal>
  );
}
