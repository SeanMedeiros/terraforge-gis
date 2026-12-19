import { Loader2, Play } from 'lucide-react';
import { useRef, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { niceTicks, scale } from '../utils/gradeplots';
import { downloadSvg } from './StructuralPanel';
import { Field, fmtNum } from './ui';

type Row = { cutoff: number; tonnage: number; metal: number; grade: number | null };
export type SupportResult = {
  point_mean: number; point_variance: number; variance_used: number; data_variance: number; sill: number; gamma_bar_vv: number;
  block_variance: number; variance_reduction: number; r: number; hermite_terms: number; variance_captured: number; affine_factor: number;
  point: Row[]; block_dgm: Row[]; block_affine: Row[]; warnings: string[]; n: number; holes: number; unit: string | null;
  declustering: { cell_size: number; mean: number; naive_mean: number; chosen: string } | null;
  block_size: number[]; variance_source: 'data' | 'sill'; method: string;
};

const SERIES = [
  { key: 'point', label: 'Samples (point)', color: '#6b7882', dash: '4 3' },
  { key: 'block_dgm', label: 'Blocks — discrete Gaussian', color: '#2f6f8f', dash: '' },
  { key: 'block_affine', label: 'Blocks — affine', color: '#b35c00', dash: '2 2' },
] as const;

const W = 330, H = 220, M = { l: 50, r: 10, t: 20, b: 36 };

function Curve({ res, value, title, ylab, svgRef, testId }: { res: SupportResult; value: (r: Row) => number | null; title: string; ylab: string;
  svgRef: React.Ref<SVGSVGElement>; testId: string }) {
  const xs = res.point.map((r) => r.cutoff);
  const all = SERIES.flatMap((s) => res[s.key].map(value)).filter((v): v is number => v != null && Number.isFinite(v));
  if (xs.length < 2 || !all.length) return null;
  const sx = scale(Math.min(...xs), Math.max(...xs), M.l, W - M.r);
  const lo = Math.min(0, ...all), hi = Math.max(...all) * 1.05 || 1;
  const sy = scale(lo, hi, H - M.b, M.t);
  return (
    <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid={testId}>
      <text x={M.l} y={13} fontWeight={600} fontSize={11}>{title}</text>
      {niceTicks(lo, hi, 4).map((t) => <g key={t}><line x1={M.l} x2={W - M.r} y1={sy(t)} y2={sy(t)} stroke="#eef1f3" /><text x={M.l - 5} y={sy(t) + 3} textAnchor="end" fill="#6b7882">{fmtNum(t, 3)}</text></g>)}
      {niceTicks(Math.min(...xs), Math.max(...xs), 5).map((t) => <text key={t} x={sx(t)} y={H - M.b + 13} textAnchor="middle" fill="#6b7882">{fmtNum(t, 3)}</text>)}
      <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="none" stroke="#d9dee2" />
      {SERIES.map((s) => {
        const pts = res[s.key].map((r) => [r.cutoff, value(r)] as const).filter(([, v]) => v != null && Number.isFinite(v));
        return <polyline key={s.key} fill="none" stroke={s.color} strokeWidth={1.6} strokeDasharray={s.dash} points={pts.map(([x, v]) => `${sx(x)},${sy(v!)}`).join(' ')} />;
      })}
      <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" fill="#6b7882">cut-off {res.unit ?? ''}</text>
      <text transform={`translate(11 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" fill="#6b7882">{ylab}</text>
    </svg>
  );
}

/** Global change of support for the chosen variogram and block size: grade–tonnage curves of samples and of blocks
 *  (discrete Gaussian model and affine correction). */
export function ChangeOfSupport({ vid, blockSize, disc, declus, declusCell }: { vid: string; blockSize: number[]; disc: number[]; declus: boolean; declusCell: number | null }) {
  const st = useStore();
  const [cutoffs, setCutoffs] = useState('');
  const [variance, setVariance] = useState<'data' | 'sill'>('data');
  const [res, setRes] = useState<SupportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const refT = useRef<SVGSVGElement>(null), refG = useRef<SVGSVGElement>(null);
  const run = async () => {
    setBusy(true);
    try {
      const cs = cutoffs.split(/[\s,;]+/).filter(Boolean).map(Number).filter(Number.isFinite);
      setRes(await api.changeOfSupport(vid, { block_size: blockSize, discretisation: disc, cutoffs: cs.length ? cs : null, variance,
        decluster: { enabled: declus, cell_size: declusCell } }));
    } catch (e) { setRes(null); st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const pctf = (v: number) => `${(v * 100).toFixed(1)} %`;
  return (
    <div data-testid="cos">
      <h4>Grade–tonnage at this block size (change of support)</h4>
      <div className="row gap wrap">
        <Field label="Cut-offs"><input value={cutoffs} placeholder="automatic (data quantiles)" onChange={(e) => setCutoffs(e.target.value)} style={{ width: 220 }} data-testid="cos-cutoffs" /></Field>
        <Field label="Point variance"><select value={variance} onChange={(e) => setVariance(e.target.value as 'data' | 'sill')}>
          <option value="data">data variance{declus ? ' (declustered)' : ''}</option><option value="sill">variogram sill</option></select></Field>
        <button className="btn" onClick={() => void run()} disabled={busy || blockSize.some((b) => !(b > 0))} data-testid="cos-run">{busy ? <Loader2 size={13} className="spin" /> : <Play size={13} />} Compute</button>
      </div>
      <p className="small muted">Global resources of the domain for selection on true block grades: Krige's relation Var(blocks) = Var(samples) − γ̄(v,v) with γ̄ from the variogram, then the block distribution by the discrete Gaussian model (Hermite expansion) and, for comparison, the affine correction. No local estimate and no information effect.</p>
      {res && (
        <div data-testid="cos-result">
          <div className="small">
            {res.n} samples in {res.holes} holes{res.declustering ? `, declustered (cell ${fmtNum(res.declustering.cell_size, 4)} m: mean ${fmtNum(res.declustering.naive_mean, 4)} → ${fmtNum(res.declustering.mean, 4)})` : ''}.
            {' '}Point variance {fmtNum(res.variance_used, 4)} ({res.variance_source === 'sill' ? 'variogram sill' : 'data'}), γ̄(v,v) {fmtNum(res.gamma_bar_vv, 4)},
            {' '}block variance <strong>{fmtNum(res.block_variance, 4)}</strong> ({pctf(res.variance_reduction)} of the point variance);
            {' '}support coefficient r = <strong data-testid="cos-r">{res.r.toFixed(3)}</strong>; Hermite expansion ({res.hermite_terms} terms) captures {pctf(res.variance_captured)} of the variance.
          </div>
          {res.warnings.map((w, i) => <div key={i} className="warn-text small">{w}</div>)}
          <div className="row gap wrap" style={{ alignItems: 'flex-start', marginTop: 6 }}>
            <div><Curve res={res} value={(r) => r.tonnage * 100} title="Tonnage above cut-off" ylab="% of tonnage" svgRef={refT} testId="cos-tonnage" /><br />
              <button className="btn small" onClick={() => downloadSvg(refT.current, 'grade_tonnage_tonnage.svg')}>SVG</button></div>
            <div><Curve res={res} value={(r) => r.grade} title="Mean grade above cut-off" ylab={res.unit ?? 'grade'} svgRef={refG} testId="cos-grade" /><br />
              <button className="btn small" onClick={() => downloadSvg(refG.current, 'grade_tonnage_grade.svg')}>SVG</button></div>
            <div className="small">{SERIES.map((s) => <div key={s.key}><svg width={26} height={8}><line x1={0} x2={26} y1={4} y2={4} stroke={s.color} strokeWidth={2} strokeDasharray={s.dash} /></svg> {s.label}</div>)}</div>
          </div>
          <table className="grid-table small" data-testid="cos-table">
            <thead><tr><th rowSpan={2}>Cut-off</th><th colSpan={2}>Samples</th><th colSpan={3}>Blocks — discrete Gaussian</th><th colSpan={2}>Blocks — affine</th></tr>
              <tr><th>Tonnage</th><th>Grade</th><th>Tonnage</th><th>Grade</th><th>Metal</th><th>Tonnage</th><th>Grade</th></tr></thead>
            <tbody>{res.point.map((p, i) => {
              const d = res.block_dgm[i], a = res.block_affine[i];
              return <tr key={p.cutoff}><td className="num">{fmtNum(p.cutoff, 4)}</td><td className="num">{pctf(p.tonnage)}</td><td className="num">{p.grade == null ? '—' : fmtNum(p.grade, 4)}</td>
                <td className="num">{pctf(d.tonnage)}</td><td className="num">{d.grade == null ? '—' : fmtNum(d.grade, 4)}</td><td className="num">{pctf(d.metal / res.point_mean)}</td>
                <td className="num">{pctf(a.tonnage)}</td><td className="num">{a.grade == null ? '—' : fmtNum(a.grade, 4)}</td></tr>;
            })}</tbody>
          </table>
          <p className="small muted">Tonnage = share of the domain's tonnage (constant density); metal = share of the domain's metal.</p>
        </div>
      )}
    </div>
  );
}
