import { Loader2, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { parseThresholds } from '../utils/blockFields';
import { gradeVariograms, smuCheck } from '../utils/uc';
import { trackJob } from './ProcessingPanel';
import { Field, Modal, fmtNum } from './ui';

type IkMeta = { block_size: number[]; field: string; unit: string | null; source: Record<string, unknown>;
  indicator: { thresholds: number[] }; stats: { blocks_estimated: number } };
type Vg = { id: string; name: string; version: number; dataset_id?: string | null; source: Record<string, unknown> };

/** Change of support of an indicator-kriging model: each panel's local distribution corrected to SMU support. */
export function IkSupportDialog({ payload, onClose }: { payload: { id: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.id];
  const b = (ds?.metadata as { block_model?: IkMeta } | undefined)?.block_model;
  const panel = b?.block_size ?? [1, 1, 1];
  const [vgs, setVgs] = useState<Vg[] | null>(null);
  const [vid, setVid] = useState('');
  const [name, setName] = useState(ds ? `${ds.name} — SMU support` : '');
  const [smu, setSmu] = useState(panel.map((p, i) => String(Number((p / [5, 5, 2][i]).toPrecision(3)))));
  const [disc, setDisc] = useState(['4', '4', '2']);
  const [cuts, setCuts] = useState((b?.indicator.thresholds ?? []).join(', '));
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!st.project || !b) return;
    api.vgList(st.project.id).then((l) => {
      const g = gradeVariograms(l as Vg[], b.source);
      setVgs(g);
      if (g[0]) setVid(g[0].id);
    }).catch(() => setVgs([]));
  }, []);
  const cutoffs = parseThresholds(cuts);
  const sc = smuCheck(smu.map(Number), panel);
  const params = () => ({ name, variogram_id: vid, smu_size: smu.map(Number), smu_discretisation: disc.map(Number), cutoffs: cutoffs ?? [] });
  const ready = !!b && !!vid && !!cutoffs && cutoffs.length > 0 && cutoffs.length <= 12 && !sc.errors.length && name.trim() !== '';
  useEffect(() => {
    if (!st.project || !ready) { setCheck(null); return; }
    const t = setTimeout(() => api.validateJob(st.project!.id, 'blockmodel.ik_support', { ik_model: payload.id }, params()).then(setCheck).catch(() => setCheck(null)), 300);
    return () => clearTimeout(t);
  }, [name, vid, smu.join(), disc.join(), cuts]);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'blockmodel.ik_support', { ik_model: payload.id }, params())).id);
      st.toast('info', 'Change of support started; the result appears with the block models of the drillhole dataset.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds || !b) return null;
  const tri = (v: string[], set: (x: string[]) => void, labels: string[], id: string, w = 60) => (
    <>{labels.map((l, i) => <Field key={l} label={l}><input type="number" min={0} step="any" value={v[i]} style={{ width: w }} data-testid={`${id}-${i}`}
      onChange={(e) => set(v.map((x, j) => (j === i ? e.target.value : x)))} /></Field>)}</>);
  return (
    <Modal title={`SMU support — ${ds.name}`} onClose={onClose} width={700} testId="iks-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !ready || !check?.valid} data-testid="iks-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Run</button></>}>
      <p className="small muted">Indicator kriging gives, for each panel ({panel.join(' × ')} m), the distribution of <em>point</em> grades within it.
        Selective mining units (SMUs) vary less: each panel's distribution is shrunk around its mean by the factor
        √f, f = (γ̄(V,V) − γ̄(v,v)) / γ̄(V,V), from a variogram of the grades (affine correction).</p>
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 340 }} data-testid="iks-name" /></Field>
      <Field label={`Variogram of the grades (${b.field})`}>
        {vgs && !vgs.length ? <span className="warn-text small" data-testid="iks-no-variogram">Save a variogram model of the grades (not of indicators) on the same data first.</span>
          : <select value={vid} onChange={(e) => setVid(e.target.value)} data-testid="iks-variogram">{(vgs ?? []).map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version}</option>)}</select>}
      </Field>
      <h4>Selective mining unit</h4>
      <div className="row gap wrap">
        {tri(smu, setSmu, ['SMU X (m)', 'SMU Y (m)', 'SMU Z (m)'], 'iks-smu')}
        {tri(disc, setDisc, ['Discr. X', 'Discr. Y', 'Discr. Z'], 'iks-disc', 48)}
      </div>
      <p className="small" data-testid="iks-smu-summary">{sc.errors.length ? <span className="err-text">{sc.errors.join('; ')}</span> : <>{fmtNum(sc.perPanel ?? NaN, 4)} SMUs per panel</>}</p>
      <Field label={`Cut-offs (${b.unit ?? b.field}; at most 12)`}><input value={cuts} onChange={(e) => setCuts(e.target.value)} style={{ width: 300 }} data-testid="iks-cutoffs" /></Field>
      {cutoffs == null && <div className="err-text small">Cut-offs must be numbers.</div>}
      <p className="small muted">The affine correction keeps each panel's mean and the shape of its distribution; for skewed grades and small SMUs it
        under-states the low-grade proportion. Ideal selection on true SMU grades (no information effect).</p>
      {check && (check.errors.length > 0 || check.warnings.length > 0) && (
        <div className="small" data-testid="iks-check">{check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}{check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}</div>)}
    </Modal>
  );
}
