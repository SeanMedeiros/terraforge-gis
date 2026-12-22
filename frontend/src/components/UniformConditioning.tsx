import { Loader2, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { parseThresholds } from '../utils/blockFields';
import { defaultCutoffs, smuCheck } from '../utils/uc';
import { trackJob } from './ProcessingPanel';
import { Field, Modal, fmtNum } from './ui';

type PanelMeta = { block_size: number[]; field: string; unit: string | null; method: string;
  stats: { estimate_mean: number | null; blocks_estimated: number; slope_mean: number | null } };

/** Uniform conditioning of a kriged panel model: recoverable SMU proportions, metal and grades per panel. */
export function UniformConditioningDialog({ payload, onClose }: { payload: { id: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.id];
  const b = (ds?.metadata as { block_model?: PanelMeta } | undefined)?.block_model;
  const panel = b?.block_size ?? [1, 1, 1];
  const [name, setName] = useState(ds ? `${ds.name} — uniform conditioning` : '');
  const [smu, setSmu] = useState(panel.map((p, i) => String(Number((p / [5, 5, 2][i]).toPrecision(3)))));
  const [disc, setDisc] = useState(['4', '4', '2']);
  const [cuts, setCuts] = useState(defaultCutoffs(b?.stats.estimate_mean).join(', '));
  const [declus, setDeclus] = useState(true);
  const [declusCell, setDeclusCell] = useState('');
  const [variance, setVariance] = useState<'data' | 'sill'>('data');
  const [pvar, setPvar] = useState<'experimental' | 'kriging'>('experimental');
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const cutoffs = parseThresholds(cuts);
  const sc = smuCheck(smu.map(Number), panel);
  const params = () => ({
    name, smu_size: smu.map(Number), smu_discretisation: disc.map(Number), cutoffs: cutoffs ?? [],
    decluster: declus, decluster_cell: declus && declusCell.trim() ? Number(declusCell) : null, variance, panel_variance: pvar,
  });
  const ready = !!b && !!cutoffs && cutoffs.length > 0 && cutoffs.length <= 12 && !sc.errors.length && name.trim() !== '';
  useEffect(() => {
    if (!st.project || !ready) { setCheck(null); return; }
    const t = setTimeout(() => api.validateJob(st.project!.id, 'blockmodel.uc', { panels: payload.id }, params()).then(setCheck).catch(() => setCheck(null)), 300);
    return () => clearTimeout(t);
  }, [name, smu.join(), disc.join(), cuts, declus, declusCell, variance, pvar]);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'blockmodel.uc', { panels: payload.id }, params())).id);
      st.toast('info', 'Uniform conditioning started; the result appears with the block models of the drillhole dataset.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds || !b) return null;
  const tri = (v: string[], set: (x: string[]) => void, labels: string[], id: string, w = 60) => (
    <>{labels.map((l, i) => <Field key={l} label={l}><input type="number" min={0} step="any" value={v[i]} style={{ width: w }} data-testid={`${id}-${i}`}
      onChange={(e) => set(v.map((x, j) => (j === i ? e.target.value : x)))} /></Field>)}</>);
  return (
    <Modal title={`Uniform conditioning — ${ds.name}`} onClose={onClose} width={720} testId="uc-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !ready || !check?.valid} data-testid="uc-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Run</button></>}>
      <p className="small muted">The blocks of this model ({panel.join(' × ')} m, {b.stats.blocks_estimated.toLocaleString()} estimated) are the
        panels. For each panel, uniform conditioning gives the expected proportion of selective mining units (SMUs) above each cut-off, their
        metal and their mean grade, conditional on the panel's kriged {b.field} — without saying where in the panel those SMUs are.</p>
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 340 }} data-testid="uc-name" /></Field>
      <h4>Selective mining unit</h4>
      <div className="row gap wrap">
        {tri(smu, setSmu, ['SMU X (m)', 'SMU Y (m)', 'SMU Z (m)'], 'uc-smu')}
        {tri(disc, setDisc, ['Discr. X', 'Discr. Y', 'Discr. Z'], 'uc-disc', 48)}
      </div>
      <p className="small" data-testid="uc-smu-summary">{sc.errors.length ? <span className="err-text">{sc.errors.join('; ')}</span>
        : <>{fmtNum(sc.perPanel ?? NaN, 4)} SMUs per panel{!sc.whole && <span className="warn-text"> · the panel is not a whole number of SMUs along every axis</span>}</>}</p>
      <h4>Cut-offs</h4>
      <Field label={`Cut-offs (${b.unit ?? b.field}; at most 12)`}><input value={cuts} onChange={(e) => setCuts(e.target.value)} placeholder="e.g. 0.5, 1, 2" style={{ width: 300 }} data-testid="uc-cutoffs" /></Field>
      {cutoffs == null && <div className="err-text small">Cut-offs must be numbers.</div>}
      {cutoffs && cutoffs.length > 12 && <div className="err-text small">At most 12 cut-offs.</div>}
      <h4>Discrete Gaussian model</h4>
      <div className="row gap wrap">
        <label className="small"><input type="checkbox" checked={declus} onChange={(e) => setDeclus(e.target.checked)} data-testid="uc-declus" /> Decluster the data for the anamorphosis</label>
        {declus && <Field label="Cell (m)"><input type="number" min={0.1} value={declusCell} placeholder="search" onChange={(e) => setDeclusCell(e.target.value)} style={{ width: 70 }} /></Field>}
        <Field label="Point variance"><select value={variance} onChange={(e) => setVariance(e.target.value as 'data' | 'sill')} data-testid="uc-variance">
          <option value="data">Data variance</option><option value="sill">Variogram sill</option></select></Field>
        <Field label="Variance of the panel estimates"><select value={pvar} onChange={(e) => setPvar(e.target.value as 'experimental' | 'kriging')} data-testid="uc-pvar">
          <option value="experimental">Experimental (of the estimates)</option><option value="kriging">From the kriging variances</option></select></Field>
      </div>
      <p className="small muted">The data, the variogram and the panel estimates are those of this block model. The result assumes ideal selection
        on the true SMU grades (no information effect) and conditionally unbiased panel estimates (slope of regression near 1{b.stats.slope_mean != null ? `; here ${fmtNum(b.stats.slope_mean, 2)} on average` : ''}).</p>
      {check && (check.errors.length > 0 || check.warnings.length > 0) && (
        <div className="small" data-testid="uc-check">{check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}{check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}</div>)}
    </Modal>
  );
}
