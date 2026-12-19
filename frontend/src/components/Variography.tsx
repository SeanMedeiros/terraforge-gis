import { Download, Loader2, Plus, Save, Trash2, Wand2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { niceTicks, scale } from '../utils/gradeplots';
import { axes, gammaAlong, planeAxes, rangeEllipse, totalSill, vectorToDirection, type StructureType, type VModel } from '../utils/variography';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, fmtNum } from './ui';

type Lag = { lag: number; h: number | null; pairs: number; gamma: number | null };
type ExpDir = { azimuth: number; dip: number; angle_tol: number; bandwidth: number | null; label: string; lags: Lag[] };
export type ExperimentalResult = {
  directions: ExpDir[]; lag: number; lag_default: boolean; n_lags: number; lag_tol: number; pairs: string;
  data: { n: number; mean: number; variance: number; holes: number; unit: string | null }; counts: Record<string, unknown>; software_version: string;
};
export type MapResult = { cell: number; n_cells: number; gamma: (number | null)[][]; pairs: number[][]; plane: string; plane_tol: number; data: { variance: number } };
export type FitResult = { model: VModel & { sill: number }; warnings?: string[]; ranges_fitted?: string[]; weighted_rmse?: number; relative_rmse?: number; points?: number; success?: boolean; message?: string; settings: Record<string, unknown> };
export type SavedModel = {
  id: string; name: string; version: number; versions?: number; dataset_id: string | null; source: Record<string, any>; model: VModel & { sill: number; axes: Record<string, { azimuth: number; dip: number }> };
  experimental: { directions?: ExpDir[]; lag?: number; n_lags?: number; lag_tol?: number; pairs?: string }; fit: Record<string, unknown> | null; notes: string; created_by: string | null; created_at: string;
};
type DirRow = { label: string; azimuth: number; dip: number; angle_tol: number; bandwidth: string };

const W = 300, H = 210, M = { l: 58, r: 10, t: 20, b: 32 };
const fmtAxis = (v: number) => (v !== 0 && Math.abs(v) < 0.01 ? v.toExponential(1) : fmtNum(v, 3));
const MODEL = '#b35c00', MUTED = '#6b7882';
const COLORS = ['#2f6f8f', '#7a4fa3', '#3c8d5a', '#b35c00', '#a33a3a', '#5a6b7a'];

function modelAxisDirections(m: VModel, tol = 22.5): DirRow[] {
  const R = axes(m.azimuth, m.dip, m.rake);
  return ['major', 'semi', 'minor'].map((label, i) => {
    const d = vectorToDirection(R[i]);
    return { label, azimuth: Number(d.azimuth.toFixed(1)), dip: Number(d.dip.toFixed(1)), angle_tol: tol, bandwidth: '' };
  });
}

function DirPlot({ d, model, sillVar, unit, colour, svgRef }: { d: ExpDir; model: VModel; sillVar: number; unit: string; colour: string; svgRef?: React.Ref<SVGSVGElement> }) {
  const pts = d.lags.filter((l) => l.gamma != null && l.h != null) as { h: number; gamma: number; pairs: number }[];
  const hmax = Math.max(d.lags[d.lags.length - 1].lag, ...pts.map((p) => p.h)) * 1.03;
  const curve = Array.from({ length: 81 }, (_, i) => (hmax * i) / 80).map((h) => [h, gammaAlong(model, d.azimuth, d.dip, h)] as const);
  const ymax = Math.max(sillVar, totalSill(model), ...pts.map((p) => p.gamma), 1e-12) * 1.12;
  const sx = scale(0, hmax, M.l, W - M.r), sy = scale(0, ymax, H - M.b, M.t);
  const maxPairs = Math.max(1, ...pts.map((p) => p.pairs));
  return (
    <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid={`vg-plot-${d.label || `${d.azimuth}/${d.dip}`}`}>
      <text x={M.l} y={13} fontWeight={600} fontSize={11}>{d.label ? `${d.label} — ` : ''}{fmtNum(d.azimuth, 1)}° / {fmtNum(d.dip, 1)}° ±{d.angle_tol}°{d.bandwidth ? `, bw ${d.bandwidth} m` : ''}</text>
      <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="none" stroke="#d9dee2" />
      {niceTicks(0, ymax, 4).map((t) => <g key={t}><line x1={M.l} x2={W - M.r} y1={sy(t)} y2={sy(t)} stroke="#eef1f3" /><text x={M.l - 4} y={sy(t) + 3} textAnchor="end" fill={MUTED}>{fmtAxis(t)}</text></g>)}
      {niceTicks(0, hmax, 5).map((t) => <text key={t} x={sx(t)} y={H - M.b + 12} textAnchor="middle" fill={MUTED}>{fmtNum(t, 3)}</text>)}
      <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" fill={MUTED}>h (m)</text>
      <text transform={`translate(10 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" fill={MUTED}>γ ({unit}²)</text>
      <line x1={M.l} x2={W - M.r} y1={sy(sillVar)} y2={sy(sillVar)} stroke={MUTED} strokeDasharray="5 4"><title>Variance of the data</title></line>
      <polyline points={curve.map(([h, g]) => `${sx(h)},${sy(g)}`).join(' ')} fill="none" stroke={MODEL} strokeWidth={1.6} />
      {pts.length === 0 && <text x={(M.l + W - M.r) / 2} y={(M.t + H - M.b) / 2} textAnchor="middle" fill={MUTED} data-testid="vg-no-pairs">No pairs in this direction and lag range</text>}
      {pts.map((p, i) => <circle key={i} cx={sx(p.h)} cy={sy(p.gamma)} r={2 + 3 * Math.sqrt(p.pairs / maxPairs)} fill={colour} fillOpacity={0.85}>
        <title>{`h = ${fmtNum(p.h, 3)} m · γ = ${fmtNum(p.gamma, 4)} · ${p.pairs} pairs`}</title></circle>)}
    </svg>
  );
}

function MapPlot({ m, model, svgRef }: { m: MapResult; model: VModel; svgRef?: React.Ref<SVGSVGElement> }) {
  const S = 300, pad = 34;
  const n = 2 * m.n_cells + 1;
  const cs = (S - 2 * pad) / n;
  const vals = m.gamma.flat().filter((v): v is number => v != null);
  const vmax = Math.max(...vals, 1e-12);
  const reach = (m.n_cells + 0.5) * m.cell;
  const toPx = (u: number, v: number) => [S / 2 + (u / reach) * (S / 2 - pad), S / 2 - (v / reach) * (S / 2 - pad)];
  const [pu, pv] = planeAxes(m.plane, model);
  const colour = (g: number) => {
    const t = Math.min(1, g / vmax);
    const r = Math.round(247 - t * (247 - 43)), gg = Math.round(251 - t * (251 - 89)), b = Math.round(255 - t * (255 - 140));
    return `rgb(${r},${gg},${b})`;
  };
  const names: Record<string, [string, string]> = { horizontal: ['E', 'N'], vertical_ns: ['N', 'up'], vertical_ew: ['E', 'up'], major_semi: ['semi', 'major'], major_minor: ['major', 'minor'], semi_minor: ['semi', 'minor'] };
  return (
    <svg ref={svgRef} width={S} height={S + 18} viewBox={`0 0 ${S} ${S + 18}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid="vg-map">
      {m.gamma.map((row, iv) => row.map((g, iu) => g == null ? null : (
        <rect key={`${iv}-${iu}`} x={pad + iu * cs} y={pad + (n - 1 - iv) * cs} width={cs + 0.3} height={cs + 0.3} fill={colour(g)}>
          <title>{`${fmtNum((iu - m.n_cells) * m.cell, 3)}, ${fmtNum((iv - m.n_cells) * m.cell, 3)} m · γ = ${fmtNum(g, 4)} · ${m.pairs[iv][iu]} pairs`}</title></rect>)))}
      <rect x={pad} y={pad} width={S - 2 * pad} height={S - 2 * pad} fill="none" stroke="#d9dee2" />
      {model.structures.map((_, k) => (
        <polyline key={k} points={rangeEllipse(model, k, pu, pv).filter(([a, b]) => Math.abs(a) < reach * 1.5 && Math.abs(b) < reach * 1.5).map(([a, b]) => toPx(a, b).join(',')).join(' ')}
          fill="none" stroke={MODEL} strokeWidth={1.4} strokeDasharray={k ? '5 3' : undefined}><title>{`Range of structure ${k + 1}`}</title></polyline>))}
      <text x={S - pad} y={S / 2 - 4} textAnchor="end" fill={MUTED}>{names[m.plane]?.[0]} →</text>
      <text x={S / 2 + 4} y={pad - 6} fill={MUTED}>↑ {names[m.plane]?.[1]}</text>
      <text x={pad} y={S - pad + 14} fill={MUTED}>±{fmtNum(reach, 3)} m · cell {fmtNum(m.cell, 3)} m</text>
      <text x={pad} y={S + 12} fill={MUTED}>0</text>
      {[0, 0.25, 0.5, 0.75, 1].map((t, i) => <rect key={i} x={pad + 12 + i * 22} y={S + 4} width={22} height={9} fill={colour(t * vmax)} />)}
      <text x={pad + 12 + 5 * 22 + 4} y={S + 12} fill={MUTED}>{fmtNum(vmax, 3)}</text>
    </svg>
  );
}

const STRUCT_DEFAULT = { type: 'spherical' as StructureType, sill: 1, ranges: [50, 50, 20] as [number, number, number] };

export function VariographyDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = (ds?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string; unit?: string | null }[]; derived?: unknown }>;
  const names = Object.keys(tables);
  const [table, setTable] = useState(names.find((t) => tables[t].derived) ?? names.find((t) => /assay|sample/i.test(t)) ?? names[0] ?? '');
  const fields = (tables[table]?.fields ?? []).filter((f) => !['length', 'n_samples', 'domain'].includes(f.name) && !f.name.endsWith('_cov'));
  const [field, setField] = useState('');
  const [domTable, setDomTable] = useState('');
  const [domField, setDomField] = useState('');
  const [domVals, setDomVals] = useState<{ value: string; count: number }[]>([]);
  const [domValue, setDomValue] = useState('');
  const [topCut, setTopCut] = useState('');
  const [indicator, setIndicator] = useState('');
  const [pairs, setPairs] = useState('all');
  const [model, setModel] = useState<VModel>({ nugget: 0, structures: [{ ...STRUCT_DEFAULT, ranges: [...STRUCT_DEFAULT.ranges] as [number, number, number] }], azimuth: 0, dip: 0, rake: 0 });
  const [dirs, setDirs] = useState<DirRow[]>(() => modelAxisDirections({ nugget: 0, structures: [], azimuth: 0, dip: 0, rake: 0 }));
  const [lag, setLag] = useState('');
  const [nLags, setNLags] = useState('12');
  const [exp, setExp] = useState<ExperimentalResult | null>(null);
  const [plane, setPlane] = useState('horizontal');
  const [cell, setCell] = useState('');
  const [mapRes, setMapRes] = useState<MapResult | null>(null);
  const [fitOpts, setFitOpts] = useState({ fix_nugget: false, fix_sills: false, fix_ranges: false, weighting: 'pairs', min_pairs: 10 });
  const [fitInfo, setFitInfo] = useState<FitResult | null>(null);
  const [saved, setSaved] = useState<SavedModel[]>([]);
  const [name, setName] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const plotRefs = useRef<(SVGSVGElement | null)[]>([]);
  const mapRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    const f = fields.find((x) => x.unit) ?? fields.find((x) => x.type === 'real') ?? fields[0];
    setField(f?.name ?? '');
    if (tables[table]?.derived && tables[table].fields.some((x) => x.name === 'domain')) { setDomTable(table); setDomField('domain'); }
    setExp(null); setMapRes(null);
  }, [table]);
  useEffect(() => {
    if (!ds || !domTable || !domField) { setDomVals([]); setDomValue(''); return; }
    api.bhValues(ds.id, domTable, domField).then((v) => { setDomVals(v); setDomValue((cur) => (v.some((x) => x.value === cur) ? cur : v[0]?.value ?? '')); }).catch(() => setDomVals([]));
  }, [domTable, domField]);
  const refreshSaved = () => { if (st.project) api.vgList(st.project.id).then(setSaved).catch(() => {}); };
  useEffect(refreshSaved, []);
  useEffect(() => { if (field) setName((cur) => (!cur || /^\S+( \S+)?( ≤ [\d.eE+-]+ indicator)?$/.test(cur) ? `${field}${domValue ? ` ${domValue}` : ''}${indicator.trim() ? ` ≤ ${indicator.trim()} indicator` : ''}` : cur)); }, [field, domValue, indicator]);

  const spec = () => ({ table, field, domain_table: domTable || null, domain_field: domTable ? domField || null : null,
    domain_value: domTable && domValue ? domValue : null, top_cut: topCut.trim() ? Number(topCut) : null,
    indicator_threshold: indicator.trim() ? Number(indicator) : null });
  const run = async <T,>(what: string, f: () => Promise<T>) => {
    setBusy(what); setErr(null);
    try { return await f(); } catch (e) { setErr((e as Error).message); return undefined; } finally { setBusy(null); }
  };
  const compute = () => run('exp', async () => {
    if (!ds) return;
    const r = await api.vgExperimental(ds.id, { ...spec(), pairs, n_lags: Number(nLags), lag: lag.trim() ? Number(lag) : undefined,
      directions: dirs.map((d) => ({ azimuth: d.azimuth, dip: d.dip, angle_tol: d.angle_tol, bandwidth: d.bandwidth.trim() ? Number(d.bandwidth) : null, label: d.label })) });
    setExp(r);
    if (!lag.trim()) setLag(String(r.lag));
    // first time: scale the default model to the data variance
    if (model.structures.length === 1 && model.structures[0].sill === 1 && model.nugget === 0) {
      setModel({ ...model, structures: [{ ...model.structures[0], sill: Number(r.data.variance.toPrecision(3)) }] });
    }
  });
  const computeMap = () => run('map', async () => {
    if (!ds) return;
    const r = await api.vgMap(ds.id, { ...spec(), pairs, plane, azimuth: model.azimuth, dip: model.dip, rake: model.rake, cell: cell.trim() ? Number(cell) : undefined, n_cells: 10 });
    setMapRes(r);
    if (!cell.trim()) setCell(String(r.cell));
  });
  const fit = () => run('fit', async () => {
    if (!st.project || !exp) return;
    const r = await api.vgFit(st.project.id, { experimental: exp.directions, model, ...fitOpts, data_variance: exp.data.variance });
    setModel({ nugget: r.model.nugget, structures: r.model.structures.map((s) => ({ ...s, ranges: [...s.ranges] as [number, number, number] })), azimuth: r.model.azimuth, dip: r.model.dip, rake: r.model.rake });
    setFitInfo(r);
  });
  const save = () => run('save', async () => {
    if (!st.project || !ds || !exp) return;
    const r = await api.vgSave(st.project.id, { name: name.trim(), dataset_id: ds.id, source: { ...spec(), bdl: 'half', negative_is_bdl: true }, model,
      experimental: { directions: exp.directions, lag: exp.lag, n_lags: exp.n_lags, lag_tol: exp.lag_tol, pairs: exp.pairs, data: exp.data },
      fit: fitInfo ? { settings: fitInfo.settings, weighted_rmse: fitInfo.weighted_rmse, relative_rmse: fitInfo.relative_rmse, points: fitInfo.points,
        warnings: fitInfo.warnings ?? [], ranges_fitted: fitInfo.ranges_fitted ?? [] } : null, notes });
    st.toast('success', `Saved ${r.name} (version ${r.version})`);
    refreshSaved();
  });
  const load = (s: SavedModel) => {
    setTable(s.source.table);
    setTimeout(() => {
      setField(s.source.field);
      setDomTable(s.source.domain_table ?? ''); setDomField(s.source.domain_field ?? ''); setDomValue(s.source.domain_value ?? '');
      setTopCut(s.source.top_cut != null ? String(s.source.top_cut) : '');
      setIndicator(s.source.indicator_threshold != null ? String(s.source.indicator_threshold) : '');
    }, 0);
    setModel({ nugget: s.model.nugget, structures: s.model.structures.map((x) => ({ ...x, ranges: [...x.ranges] as [number, number, number] })), azimuth: s.model.azimuth, dip: s.model.dip, rake: s.model.rake });
    if (s.experimental.directions) {
      setDirs(s.experimental.directions.map((d) => ({ label: d.label, azimuth: d.azimuth, dip: d.dip, angle_tol: d.angle_tol, bandwidth: d.bandwidth == null ? '' : String(d.bandwidth) })));
      setExp({ directions: s.experimental.directions, lag: s.experimental.lag ?? 0, lag_default: false, n_lags: s.experimental.n_lags ?? 0, lag_tol: s.experimental.lag_tol ?? 0.5,
        pairs: s.experimental.pairs ?? 'all', data: (s.experimental as any).data ?? { n: 0, mean: 0, variance: 0, holes: 0, unit: null }, counts: {}, software_version: '' });
      if (s.experimental.lag) setLag(String(s.experimental.lag));
    }
    setName(s.name); setNotes(s.notes); setFitInfo(null);
  };

  const setStruct = (k: number, patch: Partial<VModel['structures'][number]>) => setModel({ ...model, structures: model.structures.map((s, i) => (i === k ? { ...s, ...patch } : s)) });
  const axesTxt = useMemo(() => {
    const R = axes(model.azimuth, model.dip, model.rake);
    return ['major', 'semi', 'minor'].map((n, i) => { const d = vectorToDirection(R[i]); return `${n} ${d.azimuth.toFixed(1)}°/${d.dip.toFixed(1)}°`; }).join(' · ');
  }, [model.azimuth, model.dip, model.rake]);
  if (!ds) return null;
  const unit = indicator.trim() ? '' : exp?.data.unit ?? tables[table]?.fields.find((f) => f.name === field)?.unit ?? '';  // indicators have no unit
  const domFields = domTable ? (tables[domTable]?.fields ?? []).map((f) => f.name) : [];
  const num = (v: string, f: (n: number) => void) => { const n = Number(v); if (Number.isFinite(n)) f(n); };

  return (
    <Modal title={`Variography — ${ds.name}`} onClose={onClose} width={1260} testId="vg-dialog" footer={<button className="btn" onClick={onClose}>Close</button>}>
      <div className="row gap" style={{ alignItems: 'flex-start' }}>
        <div style={{ width: 330, flex: 'none' }}>
          <h4>Data</h4>
          <div className="row gap wrap">
            <Field label="Table"><select value={table} onChange={(e) => { setTable(e.target.value); setDomTable(''); setDomField(''); }} data-testid="vg-table">
              {names.map((t) => <option key={t} value={t}>{t}{tables[t].derived ? ' (composites)' : ''}</option>)}</select></Field>
            <Field label="Field"><select value={field} onChange={(e) => setField(e.target.value)} data-testid="vg-field">{fields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}</select></Field>
            <Field label="Domains"><select value={domTable} onChange={(e) => { setDomTable(e.target.value); setDomField(''); }} data-testid="vg-domtable"><option value="">none</option>{names.map((t) => <option key={t} value={t}>{t}</option>)}</select></Field>
            {domTable && <Field label="Domain field"><select value={domField} onChange={(e) => setDomField(e.target.value)} data-testid="vg-domfield"><option value="">—</option>{domFields.map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>}
            {domVals.length > 0 && <Field label="Domain"><select value={domValue} onChange={(e) => setDomValue(e.target.value)} data-testid="vg-domvalue">{domVals.map((v) => <option key={v.value} value={v.value}>{v.value} ({v.count})</option>)}</select></Field>}
            <Field label="Top-cut"><input type="number" min={0} value={topCut} onChange={(e) => setTopCut(e.target.value)} style={{ width: 70 }} /></Field>
            <Field label="Indicator ≤"><input type="number" step="any" value={indicator} placeholder="grades" onChange={(e) => { setIndicator(e.target.value); setExp(null); setMapRes(null); }} style={{ width: 78 }} data-testid="vg-indicator" /></Field>
            <Field label="Pairs"><select value={pairs} onChange={(e) => setPairs(e.target.value)} data-testid="vg-pairs"><option value="all">All</option><option value="between_holes">Between holes</option><option value="within_holes">Within holes</option></select></Field>
          </div>
          {indicator.trim() && <p className="small muted" data-testid="vg-indicator-note">Indicator variogram: each value becomes 1 where it is ≤ {indicator.trim()}, else 0{(exp?.data as any)?.indicator ? ` (proportion below ${fmtNum((exp!.data as any).indicator.proportion_below, 3)}; the sill is about p(1 − p) = ${fmtNum(exp!.data.variance, 3)})` : ''}. Save one per threshold for indicator kriging.</p>}
          <h4>Model</h4>
          <div className="row gap wrap">
            <Field label="Azimuth (°)"><input type="number" value={model.azimuth} onChange={(e) => num(e.target.value, (n) => setModel({ ...model, azimuth: n }))} style={{ width: 62 }} data-testid="vg-az" /></Field>
            <Field label="Dip (°)"><input type="number" value={model.dip} onChange={(e) => num(e.target.value, (n) => setModel({ ...model, dip: n }))} style={{ width: 55 }} data-testid="vg-dip" /></Field>
            <Field label="Rake (°)"><input type="number" value={model.rake} onChange={(e) => num(e.target.value, (n) => setModel({ ...model, rake: n }))} style={{ width: 55 }} /></Field>
            <Field label="Nugget"><input type="number" min={0} step="any" value={model.nugget} onChange={(e) => num(e.target.value, (n) => setModel({ ...model, nugget: n }))} style={{ width: 84 }} data-testid="vg-nugget" /></Field>
          </div>
          <div className="small muted" data-testid="vg-axes">{axesTxt}</div>
          <table className="grid-table small" data-testid="vg-structs">
            <thead><tr><th>Type</th><th>Sill</th><th>Major</th><th>Semi</th><th>Minor</th><th></th></tr></thead>
            <tbody>{model.structures.map((s, k) => (
              <tr key={k}>
                <td><select value={s.type} onChange={(e) => setStruct(k, { type: e.target.value as StructureType })}><option value="spherical">Sph</option><option value="exponential">Exp</option><option value="gaussian">Gau</option></select></td>
                <td><input type="number" min={0} step="any" value={Number(s.sill.toPrecision(4))} onChange={(e) => num(e.target.value, (n) => setStruct(k, { sill: n }))} style={{ width: 76 }} data-testid={`vg-sill-${k}`} /></td>
                {[0, 1, 2].map((a) => <td key={a}><input type="number" min={0} step="any" value={Number(s.ranges[a].toPrecision(4))} style={{ width: 52 }} data-testid={`vg-range-${k}-${a}`}
                  onChange={(e) => num(e.target.value, (n) => { const r = [...s.ranges] as [number, number, number]; r[a] = n; setStruct(k, { ranges: r }); })} /></td>)}
                <td>{model.structures.length > 1 && <button className="icon-btn" title="Remove" onClick={() => setModel({ ...model, structures: model.structures.filter((_, i) => i !== k) })}><Trash2 size={12} /></button>}</td>
              </tr>))}</tbody>
          </table>
          {model.structures.length < 3 && <button className="btn small" onClick={() => setModel({ ...model, structures: [...model.structures, { ...STRUCT_DEFAULT, sill: 0.1, ranges: [150, 150, 50] }] })}><Plus size={12} /> Structure</button>}
          <div className="small">Total sill {fmtNum(totalSill(model), 4)}{exp ? ` · data variance ${fmtNum(exp.data.variance, 4)}` : ''}</div>
          <h4>Fit</h4>
          <div className="row gap wrap small">
            <label><input type="checkbox" checked={fitOpts.fix_nugget} onChange={(e) => setFitOpts({ ...fitOpts, fix_nugget: e.target.checked })} data-testid="vg-fix-nugget" /> fix nugget</label>
            <label><input type="checkbox" checked={fitOpts.fix_sills} onChange={(e) => setFitOpts({ ...fitOpts, fix_sills: e.target.checked })} /> fix sills</label>
            <label><input type="checkbox" checked={fitOpts.fix_ranges} onChange={(e) => setFitOpts({ ...fitOpts, fix_ranges: e.target.checked })} /> fix ranges</label>
            <select value={fitOpts.weighting} onChange={(e) => setFitOpts({ ...fitOpts, weighting: e.target.value })}><option value="pairs">weights: pairs</option><option value="cressie">weights: Cressie</option></select>
            <label>min pairs <input type="number" min={1} value={fitOpts.min_pairs} onChange={(e) => num(e.target.value, (n) => setFitOpts({ ...fitOpts, min_pairs: n }))} style={{ width: 50 }} /></label>
          </div>
          <button className="btn small primary" onClick={fit} disabled={!exp || !!busy} data-testid="vg-fit">{busy === 'fit' ? <Loader2 size={12} className="spin" /> : <Wand2 size={12} />} Fit sills and ranges</button>
          {fitInfo?.relative_rmse != null && <div className="small" data-testid="vg-fit-info">Fitted on {fitInfo.points} points · weighted RMSE {fmtNum(fitInfo.weighted_rmse!, 4)} ({(fitInfo.relative_rmse * 100).toFixed(1)} % of max γ). Ranges fitted: {fitInfo.ranges_fitted?.join(', ') || 'none'}. Rotation and structure types are not fitted.
            {(fitInfo.warnings ?? []).map((w, i) => <div key={i} className="warn-text" data-testid="vg-fit-warning">{w}</div>)}</div>}
          <h4>Save</h4>
          <div className="row gap wrap">
            <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 150 }} data-testid="vg-name" /></Field>
            <Field label="Notes"><input value={notes} onChange={(e) => setNotes(e.target.value)} style={{ width: 150 }} /></Field>
          </div>
          <button className="btn small" onClick={save} disabled={!exp || !name.trim() || !!busy} data-testid="vg-save"><Save size={12} /> Save version</button>
          {saved.length > 0 && (
            <table className="grid-table small" data-testid="vg-saved">
              <thead><tr><th>Model</th><th>Version</th><th>Sill</th><th></th></tr></thead>
              <tbody>{saved.map((s) => <tr key={s.id}><td title={s.notes}>{s.name}</td><td className="num">v{s.version}{s.versions && s.versions > 1 ? ` of ${s.versions}` : ''}</td><td className="num">{fmtNum(s.model.sill, 3)}</td>
                <td><button className="btn small" onClick={() => load(s)} data-testid={`vg-load-${s.name}`}>Load</button></td></tr>)}</tbody>
            </table>)}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <h4>Directions</h4>
          <table className="grid-table small" data-testid="vg-dirs">
            <thead><tr><th>Label</th><th>Azimuth</th><th>Dip</th><th>Tolerance (°)</th><th>Bandwidth (m)</th><th></th></tr></thead>
            <tbody>{dirs.map((d, i) => (
              <tr key={i}>
                <td><input value={d.label} onChange={(e) => setDirs(dirs.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} style={{ width: 90 }} /></td>
                {(['azimuth', 'dip', 'angle_tol'] as const).map((k) => <td key={k}><input type="number" value={d[k]} style={{ width: 62 }} data-testid={`vg-dir-${i}-${k}`}
                  onChange={(e) => num(e.target.value, (n) => setDirs(dirs.map((x, j) => (j === i ? { ...x, [k]: n } : x))))} /></td>)}
                <td><input type="number" value={d.bandwidth} placeholder="none" onChange={(e) => setDirs(dirs.map((x, j) => (j === i ? { ...x, bandwidth: e.target.value } : x)))} style={{ width: 62 }} /></td>
                <td>{dirs.length > 1 && <button className="icon-btn" onClick={() => setDirs(dirs.filter((_, j) => j !== i))}><Trash2 size={12} /></button>}</td>
              </tr>))}</tbody>
          </table>
          <div className="row gap wrap">
            <button className="btn small" onClick={() => setDirs(modelAxisDirections(model, dirs[0]?.angle_tol ?? 22.5))} data-testid="vg-use-axes">Model axes</button>
            <button className="btn small" onClick={() => setDirs([...dirs, { label: 'omni', azimuth: 0, dip: 0, angle_tol: 90, bandwidth: '' }])}><Plus size={12} /> Direction</button>
            <Field label="Lag (m)"><input type="number" min={0} step="any" value={lag} placeholder="auto" onChange={(e) => setLag(e.target.value)} style={{ width: 60 }} data-testid="vg-lag" /></Field>
            <Field label="Lags"><input type="number" min={2} max={100} value={nLags} onChange={(e) => setNLags(e.target.value)} style={{ width: 50 }} /></Field>
            <button className="btn small primary" onClick={compute} disabled={!field || !!busy || (!!domTable && !domValue)} data-testid="vg-compute">{busy === 'exp' ? <Loader2 size={12} className="spin" /> : null} Compute variograms</button>
          </div>
          {err && <div className="err-text small" data-testid="vg-error">{err}</div>}
          {exp && (
            <>
              <div className="small muted" data-testid="vg-data">{exp.data.n} values in {exp.data.holes} holes · mean {fmtNum(exp.data.mean, 4)} · variance {fmtNum(exp.data.variance, 4)} · lag {fmtNum(exp.lag, 3)} m ± {exp.lag_tol * 100}% · pairs: {exp.pairs.replace('_', ' ')}</div>
              <div className="row gap wrap" style={{ marginTop: 6 }}>
                {exp.directions.map((d, i) => <div key={i}><DirPlot d={d} model={model} sillVar={exp.data.variance} unit={unit ?? ''} colour={COLORS[i % COLORS.length]} svgRef={(el) => { plotRefs.current[i] = el; }} />
                  <br /><button className="btn small" onClick={() => downloadSvg(plotRefs.current[i], `variogram_${field}_${d.label || i}.svg`)}><Download size={11} /> SVG</button></div>)}
              </div>
            </>)}
          <h4>Variogram map</h4>
          <div className="row gap wrap">
            <Field label="Plane"><select value={plane} onChange={(e) => setPlane(e.target.value)} data-testid="vg-plane">
              <option value="horizontal">Horizontal (E–N)</option><option value="vertical_ns">Vertical N–S</option><option value="vertical_ew">Vertical E–W</option>
              <option value="major_semi">Model major–semi</option><option value="major_minor">Model major–minor</option><option value="semi_minor">Model semi–minor</option></select></Field>
            <Field label="Cell (m)"><input type="number" min={0} step="any" value={cell} placeholder="auto" onChange={(e) => setCell(e.target.value)} style={{ width: 60 }} /></Field>
            <button className="btn small" onClick={computeMap} disabled={!field || !!busy || (!!domTable && !domValue)} data-testid="vg-map-compute">{busy === 'map' ? <Loader2 size={12} className="spin" /> : null} Compute map</button>
            {mapRes && <button className="btn small" onClick={() => downloadSvg(mapRef.current, `variogram_map_${field}_${mapRes.plane}.svg`)}><Download size={11} /> SVG</button>}
          </div>
          {mapRes && <div className="row gap" style={{ alignItems: 'flex-start' }}><MapPlot m={mapRes} model={model} svgRef={mapRef} />
            <p className="small muted" style={{ maxWidth: 260 }}>Each cell is the mean half squared difference of the pairs whose separation falls in it (and in its mirror cell),
              within ±{fmtNum(mapRes.plane_tol, 3)} m of the plane. The orange ellipses are the model ranges in this plane (solid: first structure).
              Elongation of low γ shows the direction of greatest continuity.</p></div>}
        </div>
      </div>
    </Modal>
  );
}
