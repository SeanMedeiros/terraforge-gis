import { Box, Download, FileDown, Loader2, Play, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { niceTicks, scale } from '../utils/gradeplots';
import { rampColour } from './GeoModel';
import { trackJob } from './ProcessingPanel';
import { downloadSvg } from './StructuralPanel';
import type { SavedModel } from './Variography';
import { Field, Modal, fmtNum } from './ui';
import { ChangeOfSupport } from './ChangeOfSupport';

export type BlockModelMeta = {
  origin: number[]; block_size: number[]; shape: number[]; field: string; unit: string | null;
  ranges: Record<string, [number, number]>;
  stats: { blocks_total: number; blocks_in_domain: number; blocks_estimated: number; blocks_not_estimated: number; estimate_mean: number | null;
    data_mean: number; data_n: number; data_variance: number; estimate_variance: number | null; block_variance: number; slope_mean: number | null;
    slope_below_0_8: number | null; efficiency_mean: number | null };
  cross_validation: { n: number; mean_error: number; rmse: number; mean_standardised_error: number; mean_squared_standardised_error: number;
    correlation: number | null; slope_true_on_estimate?: number } | null;
  warnings: string[]; variogram: { id: string; name: string; version: number }; method: string; discretisation: number[];
  search: { ranges: number[]; min_samples: number; max_samples: number; max_per_hole: number | null };
  source: { borehole_dataset_id: string; table: string; field: string; domain_value?: string | null };
  geomodel: { id: string; units: number[] } | null;
  fields?: { name: string; description: string }[];
  indicator?: { variant: 'multiple' | 'median'; thresholds: number[]; global_cdf: number[]; class_means: number[];
    curve: { cutoff: number; fraction: number | null; volume: number; mean_above: number | null }[]; weights: string };
  collocated?: { secondary: { kind: 'raster' | 'block_model'; id: string; name: string; field?: string; band?: number }; support: 'point' | 'block';
    rho: number; rho_source: 'pairs' | 'given'; rho_pairs: number; b: number; n_pairs: number; mean_y: number; var_y: number };
  cokriging?: { secondary_field: string; secondary_unit: string | null; means: number[]; secondary_max_samples: number };
  uc?: { cutoffs: number[]; smu_size: number[]; panel_size: number[]; smu_per_panel: number; r: number; r_panel: number; s: number; rho: number;
    panel_model: { id: string; name: string }; variance_captured: number;
    curve: { cutoff: number; tonnage: number; metal: number; grade: number | null; volume: number }[];
    global_dgm: { cutoff: number; tonnage: number; metal: number; grade: number | null }[] };
  smu_support?: { method: string; f: number; cutoffs: number[]; smu_size: number[]; panel_size: number[]; smu_per_panel: number;
    ik_model: { id: string; name: string }; variogram: { name: string; version: number };
    curve: { cutoff: number; tonnage: number; metal: number; grade: number | null; volume: number }[];
    point_curve: { cutoff: number; tonnage: number; metal: number; grade: number | null; volume: number }[] };
};
const bmMeta = (d: Dataset) => (d.metadata as { block_model?: BlockModelMeta }).block_model;
const VIRIDIS = ['#440154', '#46327e', '#365c8d', '#277f8e', '#1fa187', '#4ac16d', '#a0da39', '#fde725'];
import { viewFields } from '../utils/blockFields';

/** Kriging of a borehole dataset into a block model, with a saved variogram model. */
export function KrigeDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [vgs, setVgs] = useState<SavedModel[]>([]);
  const [vid, setVid] = useState('');
  const [name, setName] = useState('');
  const [bs, setBs] = useState(['25', '25', '10']);
  const [padding, setPadding] = useState('0');
  const [method, setMethod] = useState<'ok' | 'sk'>('ok');
  const [skMean, setSkMean] = useState('');
  const [ranges, setRanges] = useState<string[]>(['', '', '']);
  const [minS, setMinS] = useState('4');
  const [maxS, setMaxS] = useState('24');
  const [perHole, setPerHole] = useState('4');
  const [perOct, setPerOct] = useState('');
  const [minOct, setMinOct] = useState('0');
  const [declus, setDeclus] = useState(false);
  const [declusCell, setDeclusCell] = useState('');
  const [disc, setDisc] = useState(['3', '3', '2']);
  const [gmId, setGmId] = useState('');
  const [units, setUnits] = useState<number[]>([]);
  const [cv, setCv] = useState(true);
  const [secId, setSecId] = useState('');
  const [secField, setSecField] = useState('estimate');
  const [secBand, setSecBand] = useState('1');
  const [rho, setRho] = useState('');
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const geomodels = Object.values(st.datasets).filter((d) => d.kind === 'geomodel');
  const gm = gmId ? st.datasets[gmId] : undefined;
  const gmUnits = (gm?.metadata as any)?.geomodel?.unit_ids as Record<string, string> | undefined;
  const secondaries = Object.values(st.datasets).filter((d) => d.kind === 'raster' || (d.kind === 'block_model' && bmMeta(d) && !bmMeta(d)!.uc && !bmMeta(d)!.smu_support));
  const sec = secId ? st.datasets[secId] : undefined;
  const secFields = sec?.kind === 'block_model' ? (bmMeta(sec)?.fields ?? [{ name: 'estimate', description: '' }]).map((f) => f.name).filter((f) => f !== 'in_domain' && f !== 'model_unit') : [];
  const op = sec ? 'blockmodel.cck' : 'blockmodel.krige';
  useEffect(() => {
    if (!st.project) return;
    api.vgList(st.project.id).then((l) => {
      const mine = l.filter((v) => !v.dataset_id || v.dataset_id === payload.datasetId);
      setVgs(mine);
      if (mine[0]) setVid(mine[0].id);
    }).catch(() => {});
  }, []);
  const vg = vgs.find((v) => v.id === vid);
  useEffect(() => {
    if (!vg) return;
    const longest = [...vg.model.structures].sort((a, b) => Math.max(...b.ranges) - Math.max(...a.ranges))[0];
    setRanges(longest.ranges.map((r) => String(Number(r.toPrecision(4)))));
    setName(`${vg.source.field}${vg.source.domain_value ? ` ${vg.source.domain_value}` : ''} — OK block model`);
  }, [vid, vgs.length]);
  const params = () => ({
    name, variogram_id: vid, block_size: bs.map(Number), padding: Number(padding) || 0, method,
    sk_mean: method === 'sk' && skMean.trim() ? Number(skMean) : null,
    decluster: declus, decluster_cell: declus && declusCell.trim() ? Number(declusCell) : null,
    search: { ranges: ranges.every((r) => r.trim()) ? ranges.map(Number) : null, min_samples: Number(minS), max_samples: Number(maxS),
      max_per_hole: perHole.trim() ? Number(perHole) : null, max_per_octant: perOct.trim() ? Number(perOct) : null, min_octants: Number(minOct) || 0 },
    discretisation: disc.map(Number), units: gmId ? units : null, cross_validation: sec ? false : cv,
    ...(sec ? { rho: rho.trim() ? Number(rho) : null, ...(sec.kind === 'raster' ? { secondary_band: Number(secBand) || 1 } : { secondary_field: secField }) } : {}),
  });
  const inputs = () => ({ boreholes: payload.datasetId, ...(gmId ? { model: gmId } : {}),
    ...(sec ? { [sec.kind === 'raster' ? 'secondary_raster' : 'secondary_model']: sec.id } : {}) });
  useEffect(() => {
    if (!st.project || !vid) return;
    const t = setTimeout(() => api.validateJob(st.project!.id, op, inputs(), params()).then(setCheck).catch(() => setCheck(null)), 300);
    return () => clearTimeout(t);
  }, [vid, name, bs, padding, method, skMean, ranges, minS, maxS, perHole, perOct, minOct, declus, declusCell, disc, gmId, units, cv, secId, secField, secBand, rho]);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, op, inputs(), params())).id);
      st.toast('info', sec ? 'Collocated co-kriging started; the block model appears in the drillhole panel.' : 'Kriging started; the block model appears in the drillhole panel.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds) return null;
  const tri = (v: string[], set: (x: string[]) => void, labels: string[], id: string, w = 60, disabled = false) => (
    <>{labels.map((l, i) => <Field key={l} label={l}><input type="number" min={0} step="any" value={v[i]} style={{ width: w }} data-testid={`${id}-${i}`} disabled={disabled}
      onChange={(e) => set(v.map((x, j) => (j === i ? e.target.value : x)))} /></Field>)}</>);
  return (
    <Modal title={`Block model by kriging — ${ds.name}`} onClose={onClose} width={780} testId="bm-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !check?.valid} data-testid="bm-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} {sec ? 'Co-krige' : 'Krige'}</button></>}>
      {!vgs.length ? <p className="warn-text" data-testid="bm-no-variogram">Save a variogram model first (Variography…): the data, domain and model are taken from it.</p> : (<>
        <div className="row gap wrap">
          <Field label="Variogram model"><select value={vid} onChange={(e) => setVid(e.target.value)} data-testid="bm-variogram">
            {vgs.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version}</option>)}</select></Field>
          <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 260 }} data-testid="bm-name" /></Field>
        </div>
        {vg && <p className="small muted" data-testid="bm-source">Data: {vg.source.table}.{vg.source.field}{vg.source.domain_value ? `, domain ${vg.source.domain_value}` : ''}
          {vg.source.top_cut ? `, top-cut ${vg.source.top_cut}` : ''} · model: nugget {fmtNum(vg.model.nugget, 3)} + {vg.model.structures.map((s) => `${s.type.slice(0, 3)} ${fmtNum(s.sill, 3)} (${s.ranges.map((r) => fmtNum(r, 3)).join('/')})`).join(' + ')}</p>}
        {vg?.fit && (vg.fit as any).warnings?.length > 0 && <div className="warn-text small">The variogram fit had warnings: {(vg.fit as any).warnings.join('; ')}</div>}
        <h4>Blocks</h4>
        <div className="row gap wrap">
          {tri(bs, setBs, ['Size X (m)', 'Size Y (m)', 'Size Z (m)'], 'bm-bs', 60, sec?.kind === 'block_model')}
          <Field label="Padding around data (m)"><input type="number" min={0} value={padding} disabled={sec?.kind === 'block_model'} onChange={(e) => setPadding(e.target.value)} style={{ width: 70 }} /></Field>
          {tri(disc, setDisc, ['Discr. X', 'Discr. Y', 'Discr. Z'], 'bm-disc', 48)}
        </div>
        <div className="row gap wrap">
          <Field label="Restrict to model units"><select value={gmId} onChange={(e) => { setGmId(e.target.value); setUnits([]); }} data-testid="bm-geomodel">
            <option value="">no (all blocks in the extent)</option>{geomodels.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</select></Field>
          {gmUnits && Object.entries(gmUnits).map(([k, u]) => (
            <label key={k} className="small"><input type="checkbox" checked={units.includes(Number(k))} data-testid={`bm-unit-${u}`}
              onChange={(e) => setUnits(e.target.checked ? [...units, Number(k)] : units.filter((x) => x !== Number(k)))} /> {u}</label>))}
        </div>
        <h4>Secondary variable (collocated co-kriging)</h4>
        <div className="row gap wrap">
          <Field label="Secondary"><select value={secId} onChange={(e) => {
            const d = st.datasets[e.target.value];
            setSecId(e.target.value); setSecField('estimate');
            if (d?.kind === 'block_model') { setBs(bmMeta(d)!.block_size.map(String)); setPadding('0'); }
          }} data-testid="bm-secondary">
            <option value="">none (kriging of the grades alone)</option>
            {secondaries.map((d) => <option key={d.id} value={d.id}>{d.kind === 'raster' ? 'Raster' : 'Block model'}: {d.name}</option>)}</select></Field>
          {sec?.kind === 'block_model' && <Field label="Field"><select value={secField} onChange={(e) => setSecField(e.target.value)} data-testid="bm-sec-field">
            {secFields.map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>}
          {sec?.kind === 'raster' && <Field label="Band"><input type="number" min={1} value={secBand} onChange={(e) => setSecBand(e.target.value)} style={{ width: 50 }} /></Field>}
          {sec && <Field label="Correlation ρ"><input type="number" min={-0.97} max={0.97} step="any" value={rho} placeholder="from the samples" onChange={(e) => setRho(e.target.value)} style={{ width: 110 }} data-testid="bm-rho" /></Field>}
        </div>
        {sec && <p className="small muted">Only the secondary value at each block is used, with Markov model 1: the cross-covariance is the grade covariance times
          ρ·σ<sub>Y</sub>/σ<sub>Z</sub>. {sec.kind === 'raster' ? 'A raster is sampled at the block centres (and at the samples for ρ), so every block of a column gets the same value.' : 'The blocks take the grid of the secondary block model; samples get the value of the block they lie in.'}</p>}
        <h4>Kriging and search</h4>
        <div className="row gap wrap">
          <Field label="Method"><select value={method} onChange={(e) => setMethod(e.target.value as 'ok' | 'sk')} data-testid="bm-method"><option value="ok">Ordinary</option><option value="sk">Simple</option></select></Field>
          {method === 'sk' && <Field label="SK mean"><input type="number" step="any" value={skMean} placeholder={declus ? 'declustered mean' : 'data mean'} onChange={(e) => setSkMean(e.target.value)} style={{ width: 80 }} /></Field>}
          {tri(ranges, setRanges, ['Search major', 'Semi', 'Minor'], 'bm-range')}
          <Field label="Min"><input type="number" min={1} value={minS} onChange={(e) => setMinS(e.target.value)} style={{ width: 50 }} data-testid="bm-min" /></Field>
          <Field label="Max"><input type="number" min={1} value={maxS} onChange={(e) => setMaxS(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max per hole"><input type="number" min={1} value={perHole} placeholder="none" onChange={(e) => setPerHole(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max per octant"><input type="number" min={1} value={perOct} placeholder="none" onChange={(e) => setPerOct(e.target.value)} style={{ width: 64 }} data-testid="bm-per-octant" /></Field>
          <Field label="Min octants"><input type="number" min={0} max={8} value={minOct} onChange={(e) => setMinOct(e.target.value)} style={{ width: 50 }} data-testid="bm-min-octants" /></Field>
        </div>
        <p className="small muted">The search ellipsoid uses the variogram rotation. Blocks with fewer than “Min” samples in it are not estimated.
          Octants are the eight sectors of the ellipsoid along its own axes: “Max per octant” keeps samples from crowding on one side; with “Min octants” a block is estimated only when its samples surround it on at least that many sides.</p>
        <div className="row gap wrap">
          <label className="small"><input type="checkbox" checked={declus} onChange={(e) => setDeclus(e.target.checked)} data-testid="bm-declus" /> Decluster the data (cell declustering) — its mean is reported and used for simple kriging</label>
          {declus && <Field label="Cell (m)"><input type="number" min={0.1} value={declusCell} placeholder="search" onChange={(e) => setDeclusCell(e.target.value)} style={{ width: 70 }} /></Field>}
        </div>
        {vid && <ChangeOfSupport vid={vid} blockSize={bs.map(Number)} disc={disc.map(Number)} declus={declus} declusCell={declusCell.trim() ? Number(declusCell) : null} />}
        <label className="small"><input type="checkbox" checked={cv && !sec} disabled={!!sec} onChange={(e) => setCv(e.target.checked)} /> Leave-one-out cross-validation of the data</label>
        {check && (check.errors.length > 0 || check.warnings.length > 0) && (
          <div className="small" data-testid="bm-check">{check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}{check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}</div>)}
      </>)}
    </Modal>
  );
}

/** Block models made from a borehole dataset: key statistics, cross-validation, viewer, downloads. */
export function BlockModelList({ ds }: { ds: Dataset }) {
  const st = useStore();
  const models = Object.values(st.datasets).filter((d) => d.kind === 'block_model' && bmMeta(d)?.source.borehole_dataset_id === ds.id);
  if (!models.length) return null;
  return (
    <div data-testid="bm-list">
      <h4>Block models</h4>
      {models.map((m) => {
        const b = bmMeta(m)!;
        const s = b.stats, cv = b.cross_validation;
        return (
          <div key={m.id} className="card small" style={{ padding: 8, marginBottom: 6 }} data-testid={`bm-${m.name}`}>
            {b.smu_support ? <>
              <div><strong>{m.name}</strong> <span className="muted">· {b.smu_support.ik_model.name} corrected to SMU {b.smu_support.smu_size.join(' × ')} m (affine, f = {fmtNum(b.smu_support.f, 3)}; variogram {b.smu_support.variogram.name} v{b.smu_support.variogram.version})</span></div>
              <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} panels of {b.smu_support.panel_size.join(' × ')} m ({fmtNum(b.smu_support.smu_per_panel, 4)} SMUs each)</div>
              <table className="small" data-testid="bm-smu-curve" style={{ marginTop: 4 }}>
                <thead><tr><th>Cut-off ({b.unit ?? b.field})</th><th>SMU tonnage %</th><th>Grade above</th><th>Volume (m³)</th><th className="muted">Points %</th><th className="muted">grade</th></tr></thead>
                <tbody>{b.smu_support.curve.map((r, i) => <tr key={r.cutoff}><td>{fmtNum(r.cutoff, 4)}</td><td>{(100 * r.tonnage).toFixed(1)}</td><td>{r.grade == null ? '—' : fmtNum(r.grade, 4)}</td>
                  <td>{Math.round(r.volume).toLocaleString()}</td><td className="muted">{(100 * b.smu_support!.point_curve[i].tonnage).toFixed(1)}</td><td className="muted">{b.smu_support!.point_curve[i].grade == null ? '—' : fmtNum(b.smu_support!.point_curve[i].grade!, 4)}</td></tr>)}</tbody>
              </table>
              <div className="muted">Summed over the panels; “Points” is the indicator model itself (point support), for comparison.</div>
            </> : b.uc ? <>
              <div><strong>{m.name}</strong> <span className="muted">· uniform conditioning of {b.uc.panel_model.name} · SMU {b.uc.smu_size.join(' × ')} m in panels {b.uc.panel_size.join(' × ')} m ({fmtNum(b.uc.smu_per_panel, 4)} SMUs each)</span></div>
              <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} panels · support coefficients r = {fmtNum(b.uc.r, 3)} (SMU), s = {fmtNum(b.uc.s, 3)} (panel estimates), ρ = {fmtNum(b.uc.rho, 3)}</div>
              <table className="small" data-testid="bm-uc-curve" style={{ marginTop: 4 }}>
                <thead><tr><th>Cut-off ({b.unit ?? b.field})</th><th>SMU tonnage %</th><th>Grade above</th><th>Volume (m³)</th><th className="muted">Global DGM %</th><th className="muted">grade</th></tr></thead>
                <tbody>{b.uc.curve.map((r, i) => <tr key={r.cutoff}><td>{fmtNum(r.cutoff, 4)}</td><td>{(100 * r.tonnage).toFixed(1)}</td><td>{r.grade == null ? '—' : fmtNum(r.grade, 4)}</td>
                  <td>{Math.round(r.volume).toLocaleString()}</td><td className="muted">{(100 * b.uc!.global_dgm[i].tonnage).toFixed(1)}</td><td className="muted">{b.uc!.global_dgm[i].grade == null ? '—' : fmtNum(b.uc!.global_dgm[i].grade!, 4)}</td></tr>)}</tbody>
              </table>
              <div className="muted">Summed over the panels; “Global DGM” is the change of support of the whole domain without the panel estimates, for comparison.</div>
            </> : b.collocated ? <>
              <div><strong>{m.name}</strong> <span className="muted">· {b.method === 'sck' ? 'simple' : 'ordinary'} collocated co-kriging with {b.collocated.secondary.name}{b.collocated.secondary.field ? ` (${b.collocated.secondary.field})` : ''} · {b.variogram.name} v{b.variogram.version} · blocks {b.block_size.join(' × ')} m</span></div>
              <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} of {s.blocks_in_domain.toLocaleString()} blocks estimated · mean {fmtNum(s.estimate_mean ?? NaN, 4)} {b.unit ?? ''} (data {fmtNum(s.data_mean, 4)}, n = {s.data_n})
                · ρ = {fmtNum(b.collocated.rho, 3)} ({b.collocated.rho_source === 'given' ? `given; ${fmtNum(b.collocated.rho_pairs, 3)} from` : 'from'} {b.collocated.n_pairs} pairs) · mean secondary weight {fmtNum((s as any).secondary_weight_mean ?? NaN, 3)}</div>
            </> : b.cokriging ? <>
              <div><strong>{m.name}</strong> <span className="muted">· {b.method === 'sock' ? 'standardised' : 'ordinary'} co-kriging with {b.cokriging.secondary_field} · {b.variogram.name} v{b.variogram.version} · blocks {b.block_size.join(' × ')} m</span></div>
              <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} of {s.blocks_in_domain.toLocaleString()} blocks estimated · mean {fmtNum(s.estimate_mean ?? NaN, 4)} {b.unit ?? ''} (data {fmtNum(s.data_mean, 4)}, n = {s.data_n}; {b.cokriging.secondary_field} n = {(s as any).secondary_n})
                · variance reduced by {fmtNum(100 * ((s as any).variance_reduction_mean ?? NaN), 2)} % on average by the secondary</div>
            </> : b.indicator ? <>
              <div><strong>{m.name}</strong> <span className="muted">· {b.indicator.variant === 'median' ? 'median' : 'multiple'} indicator kriging ({b.method === 'ik_sk' ? 'simple' : 'ordinary'}) · {b.indicator.thresholds.length} thresholds · blocks {b.block_size.join(' × ')} m</span></div>
              <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} of {s.blocks_in_domain.toLocaleString()} blocks estimated · E-type mean {fmtNum(s.estimate_mean ?? NaN, 4)} {b.unit ?? ''} (data {fmtNum(s.data_mean, 4)}, n = {s.data_n})
                · order relations corrected in {((s as any).blocks_corrected ?? 0).toLocaleString()} blocks (mean {fmtNum((s as any).correction_mean ?? NaN, 2)})</div>
              <div className="muted" data-testid="bm-ik-curve">Above {b.indicator.curve.map((r) => `${fmtNum(r.cutoff, 4)}: ${r.fraction == null ? '—' : `${(100 * r.fraction).toFixed(0)} %`}`).join(' · ')}</div>
            </> : <>
            <div><strong>{m.name}</strong> <span className="muted">· {b.method.toUpperCase()} · variogram {b.variogram.name} v{b.variogram.version} · blocks {b.block_size.join(' × ')} m</span></div>
            <div data-testid="bm-stats">{s.blocks_estimated.toLocaleString()} of {s.blocks_in_domain.toLocaleString()} blocks estimated · mean {fmtNum(s.estimate_mean ?? NaN, 4)} {b.unit ?? ''} (data {fmtNum(s.data_mean, 4)}, n = {s.data_n})
              · mean slope {fmtNum(s.slope_mean ?? NaN, 2)} · KE {fmtNum(s.efficiency_mean ?? NaN, 2)}</div></>}
            {cv && <div data-testid="bm-cv">Cross-validation (n = {cv.n}): RMSE {fmtNum(cv.rmse, 4)}, mean error {fmtNum(cv.mean_error, 4)}, mean squared standardised error {fmtNum(cv.mean_squared_standardised_error, 2)} (≈ 1 when the model fits), ρ {fmtNum(cv.correlation ?? NaN, 2)}</div>}
            {b.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}
            <div className="row gap wrap" style={{ marginTop: 4 }}>
              <button className="btn small primary" onClick={() => st.openDialog('bm-view', { id: m.id })} data-testid="bm-open-view"><Box size={12} /> View</button>
              {!b.uc && !b.indicator && !b.cokriging && !b.smu_support && !b.collocated && <button className="btn small" onClick={() => st.openDialog('bm-uc', { id: m.id })} data-testid="bm-open-uc">Uniform conditioning…</button>}
              {b.indicator && !b.smu_support && <button className="btn small" onClick={() => st.openDialog('bm-iks', { id: m.id })} data-testid="bm-open-iks">SMU support…</button>}
              {(['blocks.csv', 'blocks.vti'] as const).map((n) => <a key={n} className="btn small" href={`/api/datasets/${m.id}/blockmodel/download/${n}`} download><Download size={11} /> {n.split('.')[1].toUpperCase()}</a>)}
            </div>
          </div>
        );
      })}
    </div>
  );
}

type Swath = { axis: string; bands: { from: number; to: number; blocks: number; block_mean: number | null; samples: number; sample_mean: number | null }[]; note: string };
type Cutoff = { rows: { cutoff: number; volume: number; mean_above: number | null; fraction: number }[]; block_volume: number; note: string; indicator?: boolean };

function SwathPlot({ s, unit, svgRef }: { s: Swath; unit: string; svgRef: React.Ref<SVGSVGElement> }) {
  const W = 420, H = 230, M = { l: 54, r: 12, t: 22, b: 34 };
  const xs = s.bands.map((b) => (b.from + b.to) / 2);
  const vals = s.bands.flatMap((b) => [b.block_mean, b.sample_mean]).filter((v): v is number => v != null);
  const ymax = Math.max(...vals, 1e-12) * 1.1;
  const sx = scale(s.bands[0].from, s.bands[s.bands.length - 1].to, M.l, W - M.r), sy = scale(0, ymax, H - M.b, M.t);
  const line = (k: 'block_mean' | 'sample_mean') => s.bands.map((b, i) => (b[k] == null ? null : `${sx(xs[i])},${sy(b[k]!)}`)).filter(Boolean).join(' ');
  return (
    <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid="bm-swath">
      <text x={M.l} y={14} fontWeight={600} fontSize={11}>Swath plot along {s.axis}</text>
      {niceTicks(0, ymax, 4).map((t) => <g key={t}><line x1={M.l} x2={W - M.r} y1={sy(t)} y2={sy(t)} stroke="#eef1f3" /><text x={M.l - 4} y={sy(t) + 3} textAnchor="end" fill="#6b7882">{fmtNum(t, 3)}</text></g>)}
      {niceTicks(s.bands[0].from, s.bands[s.bands.length - 1].to, 5).map((t) => <text key={t} x={sx(t)} y={H - M.b + 12} textAnchor="middle" fill="#6b7882">{fmtNum(t, 6)}</text>)}
      <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" fill="#6b7882">{s.axis} (m)</text>
      <polyline points={line('sample_mean')} fill="none" stroke="#b35c00" strokeWidth={1.5} strokeDasharray="4 3" />
      <polyline points={line('block_mean')} fill="none" stroke="#2f6f8f" strokeWidth={2} />
      {s.bands.map((b, i) => b.sample_mean != null && <circle key={i} cx={sx(xs[i])} cy={sy(b.sample_mean)} r={2 + Math.min(4, Math.sqrt(b.samples) / 3)} fill="#b35c00"><title>{`${b.samples} samples`}</title></circle>)}
      <g transform={`translate(${W - M.r - 150} ${M.t + 4})`}><line x1={0} x2={18} y1={0} y2={0} stroke="#2f6f8f" strokeWidth={2} /><text x={22} y={3}>blocks (estimate)</text>
        <line x1={0} x2={18} y1={13} y2={13} stroke="#b35c00" strokeDasharray="4 3" /><text x={22} y={16}>samples ({unit})</text></g>
    </svg>
  );
}

function CutoffPlot({ c, unit, svgRef }: { c: Cutoff; unit: string; svgRef: React.Ref<SVGSVGElement> }) {
  const W = 420, H = 230, M = { l: 54, r: 54, t: 22, b: 34 };
  const rows = c.rows.filter((r) => r.mean_above != null);
  if (!rows.length) return null;
  const x0 = rows[0].cutoff, x1 = rows[rows.length - 1].cutoff;
  const vmax = rows[0].volume, gmax = Math.max(...rows.map((r) => r.mean_above!)) * 1.05;
  const sx = scale(x0, x1, M.l, W - M.r), sv = scale(0, vmax, H - M.b, M.t), sg = scale(0, gmax, H - M.b, M.t);
  return (
    <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} fontFamily="Inter, Arial, sans-serif" fontSize={10} style={{ background: '#fff', border: '1px solid #e8ecef' }} data-testid="bm-cutoff">
      <text x={M.l} y={14} fontWeight={600} fontSize={11}>{c.indicator ? 'Volume and mean grade above threshold (indicator kriging)' : 'Volume and mean grade above cut-off (estimates)'}</text>
      {niceTicks(0, vmax / 1e6, 4).map((t) => <text key={t} x={M.l - 4} y={sv(t * 1e6) + 3} textAnchor="end" fill="#2f6f8f">{fmtNum(t, 3)}</text>)}
      {niceTicks(0, gmax, 4).map((t) => <text key={t} x={W - M.r + 4} y={sg(t) + 3} fill="#b35c00">{fmtNum(t, 3)}</text>)}
      {niceTicks(x0, x1, 5).map((t) => <text key={t} x={sx(t)} y={H - M.b + 12} textAnchor="middle" fill="#6b7882">{fmtNum(t, 3)}</text>)}
      <text x={(M.l + W - M.r) / 2} y={H - 4} textAnchor="middle" fill="#6b7882">cut-off ({unit})</text>
      <text transform={`translate(11 ${(M.t + H - M.b) / 2}) rotate(-90)`} textAnchor="middle" fill="#2f6f8f">volume (Mm³)</text>
      <text transform={`translate(${W - 8} ${(M.t + H - M.b) / 2}) rotate(90)`} textAnchor="middle" fill="#b35c00">mean above ({unit})</text>
      <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="none" stroke="#d9dee2" />
      <polyline points={rows.map((r) => `${sx(r.cutoff)},${sv(r.volume)}`).join(' ')} fill="none" stroke="#2f6f8f" strokeWidth={2} />
      <polyline points={rows.map((r) => `${sx(r.cutoff)},${sg(r.mean_above!)}`).join(' ')} fill="none" stroke="#b35c00" strokeWidth={2} />
    </svg>
  );
}

/** 3-D block viewer (blocks above a cut-off, clipped), swath plots and the cut-off curve. */
export function BlockModelViewer({ payload, onClose }: { payload: { id: string } | null; onClose: () => void }) {
  const st = useStore();
  const ds = payload ? st.datasets[payload.id] : undefined;
  const b = ds ? bmMeta(ds) : undefined;
  const host = useRef<HTMLDivElement>(null);
  const [field, setField] = useState('estimate');
  const [vals, setVals] = useState<Float32Array | null>(null);
  const [samples, setSamples] = useState<{ x: number[]; y: number[]; z: number[]; value: number[] } | null>(null);
  const [cut, setCut] = useState<number | null>(null);
  const [ve, setVe] = useState(1);
  const [showSamples, setShowSamples] = useState(true);
  const [clip, setClip] = useState<[number, number][]>(() => (b ? b.shape.map((n) => [0, n - 1] as [number, number]) : []));
  const [axis, setAxis] = useState<'x' | 'y' | 'z'>('x');
  const [swath, setSwath] = useState<Swath | null>(null);
  const [cutoff, setCutoff] = useState<Cutoff | null>(null);
  const [count, setCount] = useState(0);
  const swRef = useRef<SVGSVGElement>(null), coRef = useRef<SVGSVGElement>(null);
  const three = useRef<{ renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls; group: THREE.Group; raf: number } | null>(null);
  const range = b?.ranges[field] ?? [0, 1];
  useEffect(() => {
    if (!ds) return;
    fetch(`/api/datasets/${ds.id}/blockmodel/field.bin?field=${field}`).then((r) => r.arrayBuffer()).then((buf) => setVals(new Float32Array(buf))).catch((e) => st.toast('error', e.message));
    setCut(null);
  }, [ds?.id, field]);
  useEffect(() => {
    if (!ds) return;
    api.bmSamples(ds.id).then(setSamples).catch(() => {});
    api.bmCutoff<Cutoff>(ds.id, 30).then(setCutoff).catch(() => {});
  }, [ds?.id]);
  useEffect(() => { if (ds) api.bmSwath<Swath>(ds.id, axis, 15).then(setSwath).catch(() => {}); }, [ds?.id, axis]);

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
    loop();
    const onResize = () => {
      const w = Math.max(1, el.clientWidth), h = Math.max(1, el.clientHeight);
      renderer.setSize(w, h); camera.aspect = w / h; camera.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(onResize);  // the panel gets its size after layout, not on window resize only
    ro.observe(el);
    return () => { ro.disconnect(); cancelAnimationFrame(three.current?.raf ?? 0); controls.dispose(); renderer.dispose(); el.removeChild(renderer.domElement); three.current = null; };
  }, []);

  const centre = useMemo(() => b && b.origin.map((o, i) => o + (b.shape[i] * b.block_size[i]) / 2), [b]);
  useEffect(() => {
    if (!b || !three.current) return;
    const { camera, controls } = three.current;
    const w = b.shape[0] * b.block_size[0], h = b.shape[1] * b.block_size[1];
    camera.position.set(-0.6 * w, -1.2 * h, 0.9 * Math.max(w, h));
    controls.target.set(0, 0, 0);
    camera.far = 20 * Math.max(w, h); camera.near = Math.max(w, h) / 5000; camera.updateProjectionMatrix();
  }, [b?.shape.join()]);

  useEffect(() => {
    if (!b || !centre || !vals || !three.current) return;
    const { group } = three.current;
    group.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose?.(); const mat = m.material as THREE.Material | undefined; (mat as any)?.dispose?.(); });
    group.clear();
    const [nx, ny, nz] = b.shape;
    const [dx, dy, dz] = b.block_size;
    const thr = cut ?? -Infinity;
    const idx: number[] = [];
    for (let k = clip[2][0]; k <= clip[2][1]; k++) for (let j = clip[1][0]; j <= clip[1][1]; j++) for (let i = clip[0][0]; i <= clip[0][1]; i++) {
      const v = vals[i + nx * (j + ny * k)];
      if (Number.isFinite(v) && v >= thr) idx.push(i + nx * (j + ny * k));
    }
    const shown = idx.slice(0, 300000);
    setCount(idx.length);
    const geo = new THREE.BoxGeometry(dx * 0.98, dy * 0.98, dz * ve * 0.98);
    const mesh = new THREE.InstancedMesh(geo, new THREE.MeshLambertMaterial(), shown.length);
    const m4 = new THREE.Matrix4();
    shown.forEach((p, n) => {
      const i = p % nx, j = Math.floor(p / nx) % ny, k = Math.floor(p / (nx * ny));
      m4.makeTranslation(b.origin[0] + (i + 0.5) * dx - centre[0], b.origin[1] + (j + 0.5) * dy - centre[1], (b.origin[2] + (k + 0.5) * dz - centre[2]) * ve);
      mesh.setMatrixAt(n, m4);
      mesh.setColorAt(n, rampColour((vals[p] - range[0]) / (range[1] - range[0] || 1), VIRIDIS));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    group.add(mesh);
    if (showSamples && samples) {
      const pos: number[] = [], col: number[] = [];
      const r0 = b.ranges.estimate ?? [0, 1];
      samples.x.forEach((x, n) => { pos.push(x - centre[0], samples.y[n] - centre[1], (samples.z[n] - centre[2]) * ve);
        const c = rampColour((samples.value[n] - r0[0]) / (r0[1] - r0[0] || 1), VIRIDIS); col.push(c.r, c.g, c.b); });
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
      group.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 4, sizeAttenuation: false, vertexColors: true })));
    }
    const bb = new THREE.Box3(new THREE.Vector3(b.origin[0] - centre[0], b.origin[1] - centre[1], (b.origin[2] - centre[2]) * ve),
      new THREE.Vector3(b.origin[0] + nx * dx - centre[0], b.origin[1] + ny * dy - centre[1], (b.origin[2] + nz * dz - centre[2]) * ve));
    group.add(new THREE.Box3Helper(bb, new THREE.Color(0x868e96)));
    group.add(new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), new THREE.Vector3(bb.min.x, bb.max.y, bb.max.z), ny * dy * 0.12, 0x1d2a33));
  }, [b, vals, cut, clip, ve, showSamples, samples, centre]);

  if (!ds || !b) return null;
  const savePng = () => { const r = three.current?.renderer; if (!r) return; const a = document.createElement('a'); a.href = r.domElement.toDataURL('image/png'); a.download = `${ds.name.replace(/[^\w-]+/g, '_')}_blocks.png`; a.click(); };
  const unit = b.unit ?? '';
  const fieldUnit = field === 'estimate' ? unit : field === 'kriging_variance' || field === 'local_variance' ? `${unit}²` : '';
  return (
    <div className="composer section-viewer" data-testid="bm-viewer">
      <div className="composer-head">
        <Box size={16} /><strong>{ds.name}</strong><span className="badge" style={{ marginLeft: 8 }}>estimate (interpreted)</span>
        {/synthetic/i.test(ds.name + (st.datasets[b.source.borehole_dataset_id]?.name ?? '')) && <span className="err-text small" style={{ marginLeft: 8, fontWeight: 700 }}>SYNTHETIC DATA</span>}
        <span className="sb-spacer" />
        <button className="btn" onClick={savePng}><FileDown size={14} /> PNG</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'center', borderBottom: '1px solid var(--border, #ddd)' }}>
        <label>Colour by <select value={field} onChange={(e) => setField(e.target.value)} data-testid="bm-field">
          {viewFields(b).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
        <label>Show ≥ <input type="range" min={range[0]} max={range[1]} step={(range[1] - range[0]) / 100 || 1} value={cut ?? range[0]} onChange={(e) => setCut(+e.target.value <= range[0] + (range[1] - range[0]) / 200 ? null : +e.target.value)} data-testid="bm-cut" />
          <span data-testid="bm-cut-value">{cut == null ? 'all' : `${fmtNum(cut, 4)} ${fieldUnit}`}</span></label>
        {(['x', 'y', 'z'] as const).map((a, i) => (
          <label key={a}>{a} <input type="range" min={0} max={b.shape[i] - 1} value={clip[i][0]} onChange={(e) => setClip(clip.map((c, j) => (j === i ? [Math.min(+e.target.value, c[1]), c[1]] : c)))} style={{ width: 70 }} data-testid={`bm-clip-${a}-min`} />
            <input type="range" min={0} max={b.shape[i] - 1} value={clip[i][1]} onChange={(e) => setClip(clip.map((c, j) => (j === i ? [c[0], Math.max(+e.target.value, c[0])] : c)))} style={{ width: 70 }} /></label>))}
        <label>V.E. ×<input type="number" min={1} max={10} step={0.5} value={ve} onChange={(e) => setVe(Math.max(1, +e.target.value))} style={{ width: 50 }} /></label>
        <label><input type="checkbox" checked={showSamples} onChange={(e) => setShowSamples(e.target.checked)} /> samples</label>
        <span className="muted" data-testid="bm-count">{count.toLocaleString()} blocks shown{count > 300000 ? ' (first 300 000 drawn)' : ''}</span>
      </div>
      <div style={{ display: 'flex', flex: 1, minHeight: 0, alignItems: 'stretch' }}>
        <div style={{ position: 'relative', flex: 1, minWidth: 0, minHeight: 300 }}>
          <div ref={host} style={{ position: 'absolute', inset: 0 }} data-testid="bm-canvas" />
          {!vals && <Loader2 className="spin" style={{ position: 'absolute', top: 20, left: 20 }} />}
          <div className="box small" style={{ position: 'absolute', right: 12, top: 12, background: 'rgba(255,255,255,0.92)' }} data-testid="bm-legend">
            <div>{viewFields(b).find(([k]) => k === field)?.[1] ?? field}{fieldUnit ? ` (${fieldUnit})` : ''}</div>
            <div style={{ height: 10, width: 150, background: `linear-gradient(90deg, ${VIRIDIS.join(',')})`, border: '1px solid #ccc' }} />
            <div className="row" style={{ justifyContent: 'space-between', width: 150 }}><span>{fmtNum(range[0], 3)}</span><span>{fmtNum(range[1], 3)}</span></div>
            {field === 'estimate' && <div className="muted">2nd–98th percentile of the estimates</div>}
            <div className="muted" style={{ marginTop: 4 }}>{ds.crs?.epsg ? `EPSG:${ds.crs.epsg}` : ds.crs?.name} · blocks {b.block_size.join(' × ')} m · V.E. ×{ve}</div>
          </div>
        </div>
        <div style={{ width: 440, overflowY: 'auto', padding: 8, borderLeft: '1px solid var(--border, #ddd)' }}>
          <div className="row gap small"><label>Swath axis <select value={axis} onChange={(e) => setAxis(e.target.value as 'x' | 'y' | 'z')} data-testid="bm-swath-axis"><option value="x">x (E)</option><option value="y">y (N)</option><option value="z">z (elevation)</option></select></label>
            <button className="btn small" onClick={() => downloadSvg(swRef.current, `${ds.name}_swath_${axis}.svg`)}>SVG</button></div>
          {swath && <SwathPlot s={swath} unit={unit} svgRef={swRef} />}
          <p className="small muted">{swath?.note} Block means are smoother than sample means; large systematic departures suggest a bias.</p>
          <button className="btn small" onClick={() => downloadSvg(coRef.current, `${ds.name}_cutoff.svg`)}>SVG</button>
          {cutoff && <CutoffPlot c={cutoff} unit={unit} svgRef={coRef} />}
          <p className="small muted">{cutoff?.note} Tonnage needs a density, which is not part of the model.</p>
        </div>
      </div>
    </div>
  );
}
