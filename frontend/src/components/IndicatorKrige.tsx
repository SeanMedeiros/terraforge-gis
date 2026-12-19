import { Loader2, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { useStore } from '../store/store';
import { trackJob } from './ProcessingPanel';
import type { SavedModel } from './Variography';
import { Field, Modal, fmtNum } from './ui';
import { parseThresholds } from '../utils/blockFields';

const sameData = (a: SavedModel, b: SavedModel) =>
  ['table', 'field', 'domain_table', 'domain_field', 'domain_value', 'top_cut'].every((k) => (a.source[k] ?? null) === (b.source[k] ?? null));

/** Block model by multiple-indicator or median-indicator kriging. */
export function IndicatorKrigeDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [vgs, setVgs] = useState<SavedModel[]>([]);
  const [variant, setVariant] = useState<'multiple' | 'median'>('multiple');
  const [picked, setPicked] = useState<string[]>([]);
  const [medianId, setMedianId] = useState('');
  const [thr, setThr] = useState('');
  const [name, setName] = useState('');
  const [bs, setBs] = useState(['25', '25', '10']);
  const [padding, setPadding] = useState('0');
  const [disc, setDisc] = useState(['3', '3', '2']);
  const [method, setMethod] = useState<'ok' | 'sk'>('ok');
  const [minS, setMinS] = useState('4');
  const [maxS, setMaxS] = useState('24');
  const [perHole, setPerHole] = useState('4');
  const [declus, setDeclus] = useState(false);
  const [declusCell, setDeclusCell] = useState('');
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!st.project) return;
    api.vgList(st.project.id).then((l) => {
      const mine = l.filter((v) => !v.dataset_id || v.dataset_id === payload.datasetId);
      setVgs(mine);
      const ind = mine.filter((v) => v.source.indicator_threshold != null);
      const first = ind[0];
      if (first) {
        const group = ind.filter((v) => sameData(v, first));
        setPicked(group.map((v) => v.id));
        setMedianId(first.id);
        setThr(group.map((v) => v.source.indicator_threshold).sort((a, b) => a - b).join(', '));
        setName(`${first.source.field}${first.source.domain_value ? ` ${first.source.domain_value}` : ''} — indicator kriging`);
      } else {
        setVariant('median');
        if (mine[0]) { setMedianId(mine[0].id); setName(`${mine[0].source.field} — median indicator kriging`); }
      }
    }).catch(() => {});
  }, []);
  const indVgs = vgs.filter((v) => v.source.indicator_threshold != null);
  const chosen = variant === 'multiple' ? indVgs.filter((v) => picked.includes(v.id)) : vgs.filter((v) => v.id === medianId);
  const mikThr = chosen.map((v) => v.source.indicator_threshold as number).sort((a, b) => a - b);
  const thresholds = variant === 'multiple' ? mikThr : parseThresholds(thr);
  const params = () => ({
    name, variogram_ids: chosen.map((v) => v.id), thresholds: variant === 'multiple' ? null : thresholds,
    block_size: bs.map(Number), padding: Number(padding) || 0, discretisation: disc.map(Number), method,
    decluster: declus, decluster_cell: declus && declusCell.trim() ? Number(declusCell) : null,
    search: { min_samples: Number(minS), max_samples: Number(maxS), max_per_hole: perHole.trim() ? Number(perHole) : null },
  });
  const deps = [variant, picked.join(), medianId, thr, name, bs.join(), padding, disc.join(), method, minS, maxS, perHole, declus, declusCell];
  useEffect(() => {
    if (!st.project || !chosen.length || !thresholds) { setCheck(null); return; }
    const t = setTimeout(() => api.validateJob(st.project!.id, 'blockmodel.ik', { boreholes: payload.datasetId }, params()).then(setCheck).catch(() => setCheck(null)), 300);
    return () => clearTimeout(t);
  }, deps);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'blockmodel.ik', { boreholes: payload.datasetId }, params())).id);
      st.toast('info', 'Indicator kriging started; the block model appears in the drillhole panel.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds) return null;
  const tri = (v: string[], set: (x: string[]) => void, labels: string[], id: string, w = 60) => (
    <>{labels.map((l, i) => <Field key={l} label={l}><input type="number" min={0} step="any" value={v[i]} style={{ width: w }} data-testid={`${id}-${i}`}
      onChange={(e) => set(v.map((x, j) => (j === i ? e.target.value : x)))} /></Field>)}</>);
  const mixed = variant === 'multiple' && chosen.some((v) => !sameData(v, chosen[0]));
  const ready = chosen.length > 0 && !!thresholds && thresholds.length > 0 && !mixed;
  return (
    <Modal title={`Block model by indicator kriging — ${ds.name}`} onClose={onClose} width={760} testId="ik-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !ready || !check?.valid} data-testid="ik-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Krige</button></>}>
      {!vgs.length ? <p className="warn-text" data-testid="ik-no-variogram">Save variogram models first (Variography…, with “Indicator ≤” set to each threshold).</p> : (<>
        <div className="row gap wrap">
          <label className="small"><input type="radio" checked={variant === 'multiple'} onChange={() => setVariant('multiple')} data-testid="ik-mik" /> Multiple indicator — one indicator variogram per threshold</label>
          <label className="small"><input type="radio" checked={variant === 'median'} onChange={() => setVariant('median')} data-testid="ik-median" /> Median indicator — one variogram for all thresholds</label>
        </div>
        {variant === 'multiple' ? (indVgs.length ? (
          <div data-testid="ik-variograms">
            {indVgs.map((v) => <label key={v.id} className="small" style={{ display: 'block' }}><input type="checkbox" checked={picked.includes(v.id)}
              onChange={(e) => setPicked(e.target.checked ? [...picked, v.id] : picked.filter((x) => x !== v.id))} /> {v.name} v{v.version} — {v.source.field} ≤ {fmtNum(v.source.indicator_threshold, 4)}
              {' '}<span className="muted">(nugget {fmtNum(v.model.nugget, 3)}, sill {fmtNum(v.model.sill, 3)}, range {Math.round(Math.max(...v.model.structures.flatMap((s) => s.ranges)))} m)</span></label>)}
            {mixed && <div className="err-text small">The chosen variograms describe different data (table, field, domain or top-cut).</div>}
          </div>) : <p className="warn-text small">No indicator variograms yet: in Variography… set “Indicator ≤” to a threshold, fit and save; repeat for each threshold.</p>
        ) : (
          <div className="row gap wrap">
            <Field label="Variogram"><select value={medianId} onChange={(e) => setMedianId(e.target.value)} data-testid="ik-variogram">
              {vgs.map((v) => <option key={v.id} value={v.id}>{v.name} v{v.version}{v.source.indicator_threshold != null ? ` (≤ ${fmtNum(v.source.indicator_threshold, 4)})` : ' (grades)'}</option>)}</select></Field>
            <Field label="Thresholds"><input value={thr} onChange={(e) => setThr(e.target.value)} placeholder="e.g. 0.1, 0.3, 0.5, 1" style={{ width: 260 }} data-testid="ik-thresholds" /></Field>
          </div>)}
        <p className="small muted" data-testid="ik-summary">{thresholds == null ? 'Thresholds must be numbers.' : thresholds.length
          ? `${thresholds.length} thresholds: ${thresholds.map((t) => fmtNum(t, 4)).join(', ')}${chosen[0]?.source.field ? ` (${chosen[0].source.field})` : ''}.` : 'Choose the thresholds.'}
          {' '}Each block gets the proportion of its volume above every threshold and the E-type estimate (mean of its local distribution).</p>
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} style={{ width: 320 }} data-testid="ik-name" /></Field>
        <h4>Blocks</h4>
        <div className="row gap wrap">
          {tri(bs, setBs, ['Size X (m)', 'Size Y (m)', 'Size Z (m)'], 'ik-bs')}
          <Field label="Padding around data (m)"><input type="number" min={0} value={padding} onChange={(e) => setPadding(e.target.value)} style={{ width: 70 }} /></Field>
          {tri(disc, setDisc, ['Discr. X', 'Discr. Y', 'Discr. Z'], 'ik-disc', 48)}
        </div>
        <h4>Kriging and search</h4>
        <div className="row gap wrap">
          <Field label="Method"><select value={method} onChange={(e) => setMethod(e.target.value as 'ok' | 'sk')} data-testid="ik-method"><option value="ok">Ordinary</option><option value="sk">Simple (global proportions)</option></select></Field>
          <Field label="Min samples"><input type="number" min={1} value={minS} onChange={(e) => setMinS(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max"><input type="number" min={1} value={maxS} onChange={(e) => setMaxS(e.target.value)} style={{ width: 50 }} /></Field>
          <Field label="Max per hole"><input type="number" min={1} value={perHole} placeholder="none" onChange={(e) => setPerHole(e.target.value)} style={{ width: 50 }} /></Field>
        </div>
        <div className="row gap wrap">
          <label className="small"><input type="checkbox" checked={declus} onChange={(e) => setDeclus(e.target.checked)} data-testid="ik-declus" /> Decluster the data for the global proportions and class means</label>
          {declus && <Field label="Cell (m)"><input type="number" min={0.1} value={declusCell} placeholder="search" onChange={(e) => setDeclusCell(e.target.value)} style={{ width: 70 }} /></Field>}
        </div>
        <p className="small muted">The search ellipsoid takes the ranges and rotation of the longest variogram structure. Kriged proportions that are out of order are corrected (GSLIB averaging) and the size of the correction is kept per block. The proportions are those of sample-size volumes within each block, not of mining blocks.</p>
        {check && (check.errors.length > 0 || check.warnings.length > 0) && (
          <div className="small" data-testid="ik-check">{check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}{check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}</div>)}
      </>)}
    </Modal>
  );
}
