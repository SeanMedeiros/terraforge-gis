import { Download, Loader2 } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { logTicks, niceTicks, probabilityTicks, scale } from '../utils/gradeplots';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, fmtNum } from './ui';

type Describe = {
  n: number; weight: number; mean: number; variance: number; sd: number; cv: number | null; min: number; max: number;
  p05: number; p25: number; p50: number; p75: number; p90: number; p95: number; p99: number; log_mean?: number; log_sd?: number;
};
type DecileClass = { from_pct: number; to_pct: number; n: number; min: number | null; max: number | null; mean: number | null; metal_share: number };
type Group = {
  describe: Describe; holes: number;
  histogram: { edges: number[]; weights: number[]; counts: number[]; log: boolean; excluded_nonpositive: number };
  probability: { grade: number[]; p: number[]; z: number[]; lognormal_fit?: { sigma_ln: number; mu_ln: number } };
  deciles: { available: boolean; reason?: string; deciles?: DecileClass[]; percentiles?: DecileClass[];
    flags?: Record<string, boolean>; capping_indicated?: boolean; note?: string | null };
  top_cut: { proposed: number | null; reason?: string; rule?: string; top_percentile_share?: number; samples_capped?: number;
    metal_removed_share?: number; capped_mean?: number; capped_cv?: number | null; quantile_of_cap?: number };
  caps: { quantile: number; cap: number; samples_capped: number; metal_removed_share: number; mean: number; cv: number | null }[];
  variogram: { lags: { lag: number; h: number | null; pairs: number; gamma: number | null }[]; lag: number; nugget_estimate: number | null;
    sill_variance: number; nugget_fraction?: number };
  declustering: Declustering | null;
};
export type Declustering = {
  cell_size: number; criterion: 'min' | 'max'; chosen: 'searched' | 'given'; mean: number; naive_mean: number; change: number | null;
  curve: { cell_size: number; mean: number }[]; weight_min: number; weight_max: number; excluded_not_located: number; anisotropy: [number, number];
};
export type GradeStatsResult = {
  table: string; field: string; unit: string | null; derived_table: boolean; parameters: Record<string, unknown>;
  counts: Record<string, number>; groups: Record<string, Group>; software_version: string; method: string;
};

const W = 325, H = 240, M = { l: 52, r: 12, t: 22, b: 40 };
const ACCENT = '#2f6f8f', WARN = '#b35c00', MUTED = '#6b7882';

function Frame({ title, xlab, ylab, children, svgRef, testId }: { title: string; xlab: string; ylab: string; children: React.ReactNode; svgRef?: React.Ref<SVGSVGElement>; testId?: string }) {
  return (
    <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} data-testid={testId} style={{ background: '#fff', border: '1px solid #e8ecef' }}>
      <text x={M.l} y={14} fontWeight={600} fontSize={11}>{title}</text>
      <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="none" stroke="#d9dee2" />
      {children}
      <text x={(M.l + W - M.r) / 2} y={H - 6} textAnchor="middle" fill={MUTED}>{xlab}</text>
      <text transform={`translate(12 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" fill={MUTED}>{ylab}</text>
    </svg>
  );
}

function XTicks({ ticks, sx, fmt = (v: number) => fmtNum(v, 3) }: { ticks: number[]; sx: (v: number) => number; fmt?: (v: number) => string }) {
  return <>{ticks.map((t) => <g key={t}><line x1={sx(t)} x2={sx(t)} y1={H - M.b} y2={H - M.b + 4} stroke={MUTED} />
    <text x={sx(t)} y={H - M.b + 14} textAnchor="middle" fill={MUTED}>{fmt(t)}</text></g>)}</>;
}
function YTicks({ ticks, sy, fmt = (v: number) => fmtNum(v, 3) }: { ticks: number[]; sy: (v: number) => number; fmt?: (v: number) => string }) {
  return <>{ticks.map((t) => <g key={t}><line x1={M.l - 4} x2={M.l} y1={sy(t)} y2={sy(t)} stroke={MUTED} />
    <line x1={M.l} x2={W - M.r} y1={sy(t)} y2={sy(t)} stroke="#eef1f3" />
    <text x={M.l - 6} y={sy(t) + 3} textAnchor="end" fill={MUTED}>{fmt(t)}</text></g>)}</>;
}

export function Histogram({ g, unit, cap, svgRef }: { g: Group; unit: string; cap: number | null; svgRef?: React.Ref<SVGSVGElement> }) {
  const h = g.histogram;
  if (!h.edges.length) return <p className="muted small">No positive values for a log histogram.</p>;
  const lg = h.log;
  const tx = (v: number) => (lg ? Math.log10(v) : v);
  const sx = scale(tx(h.edges[0]), tx(h.edges[h.edges.length - 1]), M.l, W - M.r);
  const ymax = Math.max(...h.weights) * 100 * 1.08;
  const sy = scale(0, ymax, H - M.b, M.t);
  const xt = lg ? logTicks(h.edges[0], h.edges[h.edges.length - 1]) : niceTicks(h.edges[0], h.edges[h.edges.length - 1], 5);
  return (
    <Frame title={`Histogram${lg ? ' (log scale)' : ''}`} xlab={unit} ylab="% of length" svgRef={svgRef} testId="gs-hist">
      <YTicks ticks={niceTicks(0, ymax, 4)} sy={sy} />
      {h.weights.map((w, i) => (
        <rect key={i} x={sx(tx(h.edges[i])) + 0.5} y={sy(w * 100)} width={Math.max(0.5, sx(tx(h.edges[i + 1])) - sx(tx(h.edges[i])) - 1)}
          height={H - M.b - sy(w * 100)} fill={ACCENT}><title>{`${fmtNum(h.edges[i], 4)}–${fmtNum(h.edges[i + 1], 4)}: ${fmtNum(w * 100, 2)} % (${h.counts[i]})`}</title></rect>
      ))}
      <XTicks ticks={xt.map(tx)} sx={sx} fmt={(v) => fmtNum(lg ? 10 ** v : v, 3)} />
      {cap != null && cap > h.edges[0] && cap < h.edges[h.edges.length - 1] && <line x1={sx(tx(cap))} x2={sx(tx(cap))} y1={M.t} y2={H - M.b} stroke={WARN} strokeDasharray="4 3" />}
    </Frame>
  );
}

/** Declustered mean against cell size (cell declustering), with the chosen size marked. */
export function DeclusPlot({ d, unit, svgRef }: { d: Declustering; unit: string; svgRef?: React.Ref<SVGSVGElement> }) {
  const c = d.curve;
  if (c.length < 2) return null;
  const xs = c.map((p) => p.cell_size), ys = [...c.map((p) => p.mean), d.naive_mean];
  const sx = scale(Math.min(...xs), Math.max(...xs), M.l, W - M.r);
  const lo = Math.min(...ys), hi = Math.max(...ys), pad = (hi - lo || Math.abs(hi) || 1) * 0.08;
  const sy = scale(lo - pad, hi + pad, H - M.b, M.t);
  return (
    <Frame title="Declustered mean vs cell size" xlab="cell size (m)" ylab={`mean ${unit}`} svgRef={svgRef} testId="gs-declus-plot">
      <YTicks ticks={niceTicks(lo - pad, hi + pad, 4)} sy={sy} fmt={(v) => fmtNum(v, 4)} />
      <line x1={M.l} x2={W - M.r} y1={sy(d.naive_mean)} y2={sy(d.naive_mean)} stroke={MUTED} strokeDasharray="4 3" />
      <text x={W - M.r - 4} y={sy(d.naive_mean) - 4} textAnchor="end" fill={MUTED}>naive mean</text>
      <polyline fill="none" stroke={ACCENT} strokeWidth={1.5} points={c.map((p) => `${sx(p.cell_size)},${sy(p.mean)}`).join(' ')} />
      {c.map((p) => <circle key={p.cell_size} cx={sx(p.cell_size)} cy={sy(p.mean)} r={2} fill={ACCENT} />)}
      <line x1={sx(d.cell_size)} x2={sx(d.cell_size)} y1={M.t} y2={H - M.b} stroke={WARN} strokeDasharray="4 3" />
      <XTicks ticks={niceTicks(Math.min(...xs), Math.max(...xs), 5)} sx={sx} fmt={(v) => fmtNum(v, 3)} />
    </Frame>
  );
}

export function ProbabilityPlot({ g, unit, cap, svgRef }: { g: Group; unit: string; cap: number | null; svgRef?: React.Ref<SVGSVGElement> }) {
  const pts = g.probability.grade.map((v, i) => [v, g.probability.z[i]] as const).filter(([v]) => v > 0);
  if (pts.length < 3) return <p className="muted small">Too few positive values.</p>;
  const gmin = pts[0][0], gmax = pts[pts.length - 1][0];
  const sx = scale(Math.log10(gmin), Math.log10(gmax), M.l, W - M.r);
  const zmin = Math.min(...pts.map((p) => p[1])), zmax = Math.max(...pts.map((p) => p[1]));
  const sy = scale(zmin, zmax, H - M.b, M.t);
  const fit = g.probability.lognormal_fit;
  return (
    <Frame title="Log-probability plot" xlab={`${unit} (log scale)`} ylab="cumulative probability (%)" svgRef={svgRef} testId="gs-prob">
      {probabilityTicks(zmin, zmax).map((t) => <g key={t.p}><line x1={M.l} x2={W - M.r} y1={sy(t.z)} y2={sy(t.z)} stroke="#eef1f3" />
        <text x={M.l - 6} y={sy(t.z) + 3} textAnchor="end" fill={MUTED}>{t.label}</text></g>)}
      <XTicks ticks={logTicks(gmin, gmax).map(Math.log10)} sx={sx} fmt={(v) => fmtNum(10 ** v, 3)} />
      {fit && <line x1={sx((fit.mu_ln + fit.sigma_ln * zmin) / Math.LN10)} y1={sy(zmin)} x2={sx((fit.mu_ln + fit.sigma_ln * zmax) / Math.LN10)} y2={sy(zmax)}
        stroke={MUTED} strokeDasharray="5 4"><title>{`Lognormal fit: σ(ln) = ${fit.sigma_ln.toFixed(3)}`}</title></line>}
      {pts.map(([v, z], i) => <circle key={i} cx={sx(Math.log10(v))} cy={sy(z)} r={1.8} fill={ACCENT} />)}
      {cap != null && cap > gmin && cap < gmax && <line x1={sx(Math.log10(cap))} x2={sx(Math.log10(cap))} y1={M.t} y2={H - M.b} stroke={WARN} strokeDasharray="4 3" />}
    </Frame>
  );
}

export function VariogramPlot({ g, unit, svgRef }: { g: Group; unit: string; svgRef?: React.Ref<SVGSVGElement> }) {
  const v = g.variogram;
  const pts = v.lags.filter((l) => l.gamma != null && l.h != null) as { h: number; gamma: number; pairs: number }[];
  if (!pts.length) return <p className="muted small">No pairs within the lags.</p>;
  const hmax = Math.max(...pts.map((p) => p.h)) * 1.05;
  const ymax = Math.max(v.sill_variance, ...pts.map((p) => p.gamma)) * 1.12;
  const sx = scale(0, hmax, M.l, W - M.r), sy = scale(0, ymax, H - M.b, M.t);
  return (
    <Frame title={`Downhole variogram (lag ${fmtNum(v.lag, 3)} m)`} xlab="distance along hole (m)" ylab={`γ (${unit}²)`} svgRef={svgRef} testId="gs-vario">
      <YTicks ticks={niceTicks(0, ymax, 4)} sy={sy} />
      <XTicks ticks={niceTicks(0, hmax, 5)} sx={sx} />
      <line x1={M.l} x2={W - M.r} y1={sy(v.sill_variance)} y2={sy(v.sill_variance)} stroke={MUTED} strokeDasharray="5 4" />
      <text x={W - M.r - 4} y={sy(v.sill_variance) - 4} textAnchor="end" fill={MUTED}>variance</text>
      {pts.map((p, i) => <circle key={i} cx={sx(p.h)} cy={sy(p.gamma)} r={3} fill={ACCENT}><title>{`h = ${fmtNum(p.h, 3)} m, γ = ${fmtNum(p.gamma, 4)}, ${p.pairs} pairs`}</title></circle>)}
      {v.nugget_estimate != null && <><circle cx={sx(0)} cy={sy(v.nugget_estimate)} r={3.5} fill="none" stroke={WARN} strokeWidth={1.5} />
        <line x1={sx(0)} y1={sy(v.nugget_estimate)} x2={sx(pts[0].h)} y2={sy(pts[0].gamma)} stroke={WARN} strokeDasharray="3 3" /></>}
    </Frame>
  );
}

const pct = (v: number | undefined | null, d = 1) => (v == null ? '—' : `${(v * 100).toFixed(d)} %`);

export function GradeStatsDialog({ payload, onClose }: { payload: { datasetId: string; preset?: { table?: string; decluster?: boolean; declusterCell?: number } }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = (ds?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string; unit?: string | null }[]; derived?: unknown }>;
  const names = Object.keys(tables);
  const [table, setTable] = useState(payload.preset?.table && names.includes(payload.preset.table) ? payload.preset.table
    : names.find((t) => /assay|geochem|sample/i.test(t)) ?? names[0] ?? '');
  const fields = (tables[table]?.fields ?? []).filter((f) => !['length', 'n_samples'].includes(f.name) && !f.name.endsWith('_cov'));
  const [field, setField] = useState('');
  const [domTable, setDomTable] = useState('');
  const [domField, setDomField] = useState('');
  const [weighting, setWeighting] = useState('length');
  const [bdl, setBdl] = useState('half');
  const [lag, setLag] = useState('');
  const [logHist, setLogHist] = useState(true);
  const [declus, setDeclus] = useState(!!payload.preset?.decluster);
  const [declusCell, setDeclusCell] = useState(payload.preset?.declusterCell ? String(payload.preset.declusterCell) : '');
  const [declusCrit, setDeclusCrit] = useState<'min' | 'max'>('min');
  const [declusAy, setDeclusAy] = useState('1');
  const [declusAz, setDeclusAz] = useState('1');
  const [res, setRes] = useState<GradeStatsResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [group, setGroup] = useState('All');
  const reqSeq = useRef(0);
  const refs = { hist: useRef<SVGSVGElement>(null), prob: useRef<SVGSVGElement>(null), vario: useRef<SVGSVGElement>(null), declus: useRef<SVGSVGElement>(null) };
  useEffect(() => {
    const f = fields.find((x) => x.unit) ?? fields.find((x) => x.type === 'real') ?? fields[0];
    setField(f?.name ?? '');
    if (tables[table]?.derived && tables[table].fields.some((x) => x.name === 'domain')) { setDomTable(table); setDomField('domain'); }
  }, [table]);
  useEffect(() => {
    if (!ds || !field) return;
    setBusy(true);
    setErr(null);
    const ticket = ++reqSeq.current; // responses may arrive out of order: only the latest request may update the view
    const t = setTimeout(() => {
      if (domTable && !domField) { setBusy(false); return; } // wait for the domain field
      api.bhStats(ds.id, { table, field, domain_table: domTable || undefined, domain_field: domTable ? domField : undefined,
        weighting, bdl, lag: lag.trim() ? Number(lag) : undefined, log_histogram: logHist,
        ...(declus ? { decluster: true, decluster_cell: declusCell.trim() ? Number(declusCell) : undefined, decluster_criterion: declusCrit,
          decluster_ay: Number(declusAy) || 1, decluster_az: Number(declusAz) || 1 } : {}) })
        .then((r) => { if (ticket !== reqSeq.current) return; setRes(r); if (!r.groups[group]) setGroup('All'); })
        .catch((e) => { if (ticket !== reqSeq.current) return; setRes(null); setErr((e as Error).message); })
        .finally(() => { if (ticket === reqSeq.current) setBusy(false); });
    }, 250);
    return () => clearTimeout(t);
  }, [table, field, domTable, domField, weighting, bdl, lag, logHist, declus, declusCell, declusCrit, declusAy, declusAz]);
  if (!ds) return null;
  const g = res?.groups[group];
  const unit = res?.unit ?? '';
  const cap = g?.top_cut.proposed ?? null;
  const domFields = domTable ? (tables[domTable]?.fields ?? []).map((f) => f.name) : [];
  const exportJson = () => {
    const blob = new Blob([JSON.stringify({ dataset_id: ds.id, dataset: ds.name, ...res }, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `${table}_${field}_statistics.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  return (
    <Modal title={`Grade statistics — ${ds.name}`} onClose={onClose} width={1120} testId="gs-dialog"
      footer={<><button className="btn" onClick={exportJson} disabled={!res} data-testid="gs-json"><Download size={13} /> JSON</button><button className="btn" onClick={onClose}>Close</button></>}>
      <div className="row gap wrap">
        <Field label="Table"><select value={table} onChange={(e) => { setTable(e.target.value); setDomTable(''); setDomField(''); }} data-testid="gs-table">
          {names.map((t) => <option key={t} value={t}>{t}{tables[t].derived ? ' (composites)' : ''}</option>)}</select></Field>
        <Field label="Field"><select value={field} onChange={(e) => setField(e.target.value)} data-testid="gs-field">
          {fields.map((f) => <option key={f.name} value={f.name}>{f.name}{f.unit ? ` (${f.unit})` : ''}</option>)}</select></Field>
        <Field label="Domains"><select value={domTable} onChange={(e) => { setDomTable(e.target.value); setDomField(''); }} data-testid="gs-domtable">
          <option value="">none</option>{names.map((t) => <option key={t} value={t}>{t}</option>)}</select></Field>
        {domTable && <Field label="Domain field"><select value={domField} onChange={(e) => setDomField(e.target.value)} data-testid="gs-domfield">
          <option value="">—</option>{domFields.map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>}
        <Field label="Weighting"><select value={weighting} onChange={(e) => setWeighting(e.target.value)}><option value="length">Length</option><option value="count">None (count)</option></select></Field>
        <Field label="&lt;DL as"><select value={bdl} onChange={(e) => setBdl(e.target.value)}><option value="half">DL / 2</option><option value="dl">DL</option><option value="zero">0</option><option value="missing">Missing</option></select></Field>
        <Field label="Variogram lag (m)"><input type="number" min={0.1} step={0.5} value={lag} placeholder={res ? String(res.parameters.lag) : 'median'} onChange={(e) => setLag(e.target.value)} style={{ width: 70 }} data-testid="gs-lag" /></Field>
        <label className="small"><input type="checkbox" checked={logHist} onChange={(e) => setLogHist(e.target.checked)} /> log histogram</label>
        <label className="small" title="Cell declustering (Deutsch 1989): weights clustered samples down so infill drilling does not bias the statistics">
          <input type="checkbox" checked={declus} onChange={(e) => setDeclus(e.target.checked)} data-testid="gs-declus" /> decluster</label>
        {declus && <>
          <Field label="Cell size (m)"><input type="number" min={0.1} value={declusCell} placeholder="search" onChange={(e) => setDeclusCell(e.target.value)} style={{ width: 70 }} data-testid="gs-declus-cell" /></Field>
          {!declusCell.trim() && <Field label="Keep the"><select value={declusCrit} onChange={(e) => setDeclusCrit(e.target.value as 'min' | 'max')}>
            <option value="min">minimum mean (infill on high grades)</option><option value="max">maximum mean (infill on low grades)</option></select></Field>}
          <Field label="Cell Y/X, Z/X"><span className="row gap"><input type="number" min={0.01} step={0.1} value={declusAy} onChange={(e) => setDeclusAy(e.target.value)} style={{ width: 50 }} />
            <input type="number" min={0.01} step={0.1} value={declusAz} onChange={(e) => setDeclusAz(e.target.value)} style={{ width: 50 }} /></span></Field>
        </>}
        {busy && <Loader2 size={14} className="spin" />}
      </div>
      {err && <div className="err-text small">{err}</div>}
      {res && (
        <>
          <div className="small muted" data-testid="gs-counts">
            {res.counts.intervals} intervals · {res.counts.missing} missing · {res.counts.below_detection} below detection ({bdl === 'missing' ? 'excluded' : bdl === 'half' ? 'as DL/2' : bdl === 'dl' ? 'as DL' : 'as 0'})
            {res.counts.invalid ? ` · ${res.counts.invalid} not numeric` : ''}{res.counts.above_limit ? ` · ${res.counts.above_limit} above upper limit (lower bounds)` : ''}
            {domTable ? ` · ${res.counts.no_domain} without domain (in "All" only)` : ''}{res.counts.straddling_domain_boundary ? ` · ${res.counts.straddling_domain_boundary} straddle a boundary (assigned by majority)` : ''}
            {' · '}{weighting === 'length' ? 'length-weighted' : 'unweighted'}{declus ? ' × declustering weights (moments, quantiles, histogram, probability plot)' : ''}
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table className="grid-table small" data-testid="gs-summary">
              <thead><tr><th>Domain</th><th>n</th><th>Holes</th><th>Length (m)</th><th>Mean</th>{declus && <th>Naive mean</th>}<th>SD</th><th>CV</th><th>Min</th><th>P50</th><th>P90</th><th>P99</th><th>Max</th><th>Top-cut proposal</th></tr></thead>
              <tbody>{Object.entries(res.groups).map(([k, x]) => (
                <tr key={k} onClick={() => setGroup(k)} style={{ cursor: 'pointer', background: k === group ? 'var(--accent-2)' : undefined }} data-testid={`gs-row-${k}`}>
                  <td>{k}</td><td className="num">{x.describe.n}</td><td className="num">{x.holes}</td><td className="num">{weighting === 'length' ? fmtNum(x.describe.weight, 1) : '—'}</td>
                  <td className="num">{fmtNum(x.describe.mean, 4)}</td>{declus && <td className="num">{x.declustering ? fmtNum(x.declustering.naive_mean, 4) : '—'}</td>}<td className="num">{fmtNum(x.describe.sd, 4)}</td><td className="num">{x.describe.cv == null ? '—' : x.describe.cv.toFixed(2)}</td>
                  <td className="num">{fmtNum(x.describe.min, 4)}</td><td className="num">{fmtNum(x.describe.p50, 4)}</td><td className="num">{fmtNum(x.describe.p90, 4)}</td>
                  <td className="num">{fmtNum(x.describe.p99, 4)}</td><td className="num">{fmtNum(x.describe.max, 4)}</td>
                  <td className="num">{x.top_cut.proposed == null ? '—' : fmtNum(x.top_cut.proposed, 4)}</td></tr>))}</tbody>
            </table>
          </div>
          {g && (
            <>
              <h4 data-testid="gs-group">{group}: {field}{unit ? ` (${unit})` : ''}</h4>
              <div className="row gap wrap" style={{ alignItems: 'flex-start' }}>
                <div><Histogram g={g} unit={unit} cap={cap} svgRef={refs.hist} /><br /><button className="btn small" onClick={() => downloadSvg(refs.hist.current, `${field}_${group}_histogram.svg`)}>SVG</button></div>
                <div><ProbabilityPlot g={g} unit={unit} cap={cap} svgRef={refs.prob} /><br /><button className="btn small" onClick={() => downloadSvg(refs.prob.current, `${field}_${group}_logprob.svg`)}>SVG</button></div>
                <div><VariogramPlot g={g} unit={unit} svgRef={refs.vario} /><br /><button className="btn small" onClick={() => downloadSvg(refs.vario.current, `${field}_${group}_variogram.svg`)}>SVG</button>
                  <div className="small" data-testid="gs-nugget">Nugget estimate: {g.variogram.nugget_estimate == null ? '—' : `${fmtNum(g.variogram.nugget_estimate, 4)} (${pct(g.variogram.nugget_fraction, 0)} of variance)`}
                    <span className="muted"> · first two lags extrapolated to 0; along-hole distances</span></div></div>
              </div>
              {g.declustering && (
                <div className="row gap wrap" style={{ alignItems: 'flex-start' }} data-testid="gs-declus-summary">
                  <div className="small" style={{ maxWidth: 420 }}>
                    <h4>Declustering</h4>
                    Cell {fmtNum(g.declustering.cell_size, 4)} m{g.declustering.anisotropy[0] !== 1 || g.declustering.anisotropy[1] !== 1 ? ` (Y × ${g.declustering.anisotropy[0]}, Z × ${g.declustering.anisotropy[1]})` : ''}
                    {g.declustering.chosen === 'searched' ? ` — the size with the ${g.declustering.criterion === 'min' ? 'lowest' : 'highest'} declustered mean` : ' — given'}.
                    {' '}Mean {fmtNum(g.declustering.naive_mean, 4)} → <strong>{fmtNum(g.declustering.mean, 4)}</strong>{g.declustering.change != null ? ` (${g.declustering.change >= 0 ? '+' : ''}${(g.declustering.change * 100).toFixed(1)} %)` : ''}.
                    {' '}Weights {fmtNum(g.declustering.weight_min, 3)}–{fmtNum(g.declustering.weight_max, 3)} (mean 1).
                    {g.declustering.excluded_not_located ? ` ${g.declustering.excluded_not_located} sample(s) without a desurveyed position are left out.` : ''}
                    <p className="muted">The searched size is a guide: a cell near the spacing of the regular drilling is the usual choice. Deciles, the top-cut and the downhole variogram are not declustered.</p>
                  </div>
                  {g.declustering.curve.length > 1 && <div><DeclusPlot d={g.declustering} unit={unit} svgRef={refs.declus} /><br /><button className="btn small" onClick={() => downloadSvg(refs.declus.current, `${field}_${group}_declustering.svg`)}>SVG</button></div>}
                </div>
              )}
              <div className="row gap wrap" style={{ alignItems: 'flex-start' }}>
                <div data-testid="gs-deciles">
                  <h4>Decile analysis (Parrish 1997)</h4>
                  {!g.deciles.available ? <p className="muted small">{g.deciles.reason}</p> : (
                    <>
                      <table className="grid-table small">
                        <thead><tr><th>Class</th><th>n</th><th>Min</th><th>Max</th><th>Mean</th><th>Metal</th></tr></thead>
                        <tbody>{[...g.deciles.deciles!, ...g.deciles.percentiles!].map((c, i) => (
                          <tr key={i} style={i === 9 ? { fontWeight: 600 } : i >= 10 ? { color: 'var(--ink-2)' } : undefined}>
                            <td>{i >= 10 ? '  ' : ''}{c.from_pct.toFixed(0)}–{c.to_pct.toFixed(0)} %</td><td className="num">{c.n}</td>
                            <td className="num">{c.min == null ? '—' : fmtNum(c.min, 4)}</td><td className="num">{c.max == null ? '—' : fmtNum(c.max, 4)}</td>
                            <td className="num">{c.mean == null ? '—' : fmtNum(c.mean, 4)}</td><td className="num">{pct(c.metal_share)}</td></tr>))}</tbody>
                      </table>
                      {g.deciles.note && <div className="small muted">{g.deciles.note}</div>}
                    </>)}
                </div>
                <div style={{ maxWidth: 520 }} data-testid="gs-topcut">
                  <h4>Top-cut</h4>
                  {g.deciles.available && g.deciles.flags && (
                    <ul className="small">
                      <li className={g.deciles.flags.top_decile_over_40pct ? 'warn-text' : 'ok-text'}>Top decile holds {pct(g.deciles.deciles![9].metal_share)} of the metal (indicator: &gt; 40 %)</li>
                      <li className={g.deciles.flags.top_decile_over_2x_ninth ? 'warn-text' : 'ok-text'}>Top decile / ninth decile = {(g.deciles.deciles![9].metal_share / Math.max(1e-12, g.deciles.deciles![8].metal_share)).toFixed(2)} (indicator: &gt; 2)</li>
                      <li className={g.deciles.flags.top_percentile_over_10pct ? 'warn-text' : 'ok-text'}>Top percentile holds {pct(g.deciles.percentiles![9].metal_share)} of the metal (indicator: &gt; 10 %)</li>
                    </ul>)}
                  {g.top_cut.proposed != null ? (
                    <p className="small" data-testid="gs-proposal">
                      Proposal: <strong>{fmtNum(g.top_cut.proposed, 4)} {unit}</strong> (quantile {pct(g.top_cut.quantile_of_cap)}) — {g.top_cut.rule}.
                      Caps {g.top_cut.samples_capped} sample(s), removes {pct(g.top_cut.metal_removed_share)} of the metal; mean {fmtNum(g.top_cut.capped_mean, 4)}, CV {g.top_cut.capped_cv?.toFixed(2)}.
                      This is a rule-based starting point: check it against the log-probability plot and the geology before using it.
                    </p>) : <p className="small muted" data-testid="gs-proposal">{g.top_cut.reason}</p>}
                  {g.caps.length > 0 && (
                    <table className="grid-table small">
                      <thead><tr><th>Cap at quantile</th><th>Cap</th><th>Samples capped</th><th>Metal removed</th><th>Mean</th><th>CV</th></tr></thead>
                      <tbody>{g.caps.map((c) => <tr key={c.quantile}><td>{(c.quantile * 100).toFixed(1)} %</td><td className="num">{fmtNum(c.cap, 4)}</td><td className="num">{c.samples_capped}</td>
                        <td className="num">{pct(c.metal_removed_share, 2)}</td><td className="num">{fmtNum(c.mean, 4)}</td><td className="num">{c.cv?.toFixed(2) ?? '—'}</td></tr>)}</tbody>
                    </table>)}
                  {g.top_cut.proposed != null && !res.derived_table && (
                    <button className="btn small" data-testid="gs-use-cap" onClick={() => {
                      onClose();
                      st.openDialog('bh-composite', { datasetId: ds.id, preset: { table, caps: { [field]: Number(g.top_cut.proposed!.toPrecision(4)) } } });
                    }}>Composite with this top-cut…</button>)}
                </div>
              </div>
            </>
          )}
        </>
      )}
    </Modal>
  );
}

