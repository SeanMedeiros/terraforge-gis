import { Download, Loader2, Play } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Dataset, GmUncertaintyMeta } from '../api/types';
import { useStore } from '../store/store';
import { trackJob } from './ProcessingPanel';
import { Field, Modal, downloadUrl, fmtNum } from './ui';

/** Starting values only; every σ is shown and editable before the run. */
const DEFAULT_SIGMA_Z: Record<string, number> = { drillholes: 2, sections: 10 };
const DEFAULT_SIGMA_Z_OTHER = 20;

export function UncertaintyDialog({ payload, onClose }: { payload: { modelId: string }; onClose: () => void }) {
  const st = useStore();
  const model = st.datasets[payload.modelId];
  const [src, setSrc] = useState<{ points: Record<string, number>; orientations: Record<string, number> } | null>(null);
  const [pts, setPts] = useState<Record<string, { z: string; xy: string }>>({});
  const [ori, setOri] = useState<Record<string, string>>({});
  const [n, setN] = useState('30');
  const [seed, setSeed] = useState('');
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.gmSources(payload.modelId).then((s) => {
      setSrc(s);
      setPts(Object.fromEntries(Object.keys(s.points).map((k) => [k, { z: String(DEFAULT_SIGMA_Z[k] ?? DEFAULT_SIGMA_Z_OTHER), xy: '0' }])));
      setOri(Object.fromEntries(Object.keys(s.orientations).map((k) => [k, '5'])));
    }).catch((e) => st.toast('error', (e as Error).message));
  }, [payload.modelId]);
  const params = () => ({
    name: '', n_realizations: Number(n), seed: seed.trim() === '' ? null : Number(seed),
    points: Object.entries(pts).map(([source, v]) => ({ source, sigma_z: Number(v.z) || 0, sigma_xy: Number(v.xy) || 0 })),
    orientations: Object.entries(ori).map(([source, v]) => ({ source, sigma_deg: Number(v) || 0 })),
  });
  useEffect(() => {
    if (!st.project || !src) return;
    const t = setTimeout(() => {
      api.validateJob(st.project!.id, 'geomodel.uncertainty', { model: payload.modelId }, params()).then(setCheck).catch(() => setCheck(null));
    }, 300);
    return () => clearTimeout(t);
  }, [pts, ori, n, seed, src]);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'geomodel.uncertainty', { model: payload.modelId }, params())).id);
      st.toast('info', 'Uncertainty job started; results appear in the 3-D models panel.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title={`Model uncertainty — ${model?.name ?? ''}`} onClose={onClose} width={760} testId="gm-unc-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !check?.valid} data-testid="gm-unc-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Run</button></>}>
      <p className="small">
        The model is recomputed with its constraints perturbed by independent Gaussian errors with the standard deviations below.
        For each cell the result gives the probability of every unit and the information entropy (0 = all realisations agree).
        Topography, extent, stratigraphic pile and fault relations stay fixed.
      </p>
      {!src ? <Loader2 className="spin" /> : (
        <>
          <h4>Interface points</h4>
          <table className="grid-table small" data-testid="gm-unc-points">
            <thead><tr><th>Source</th><th>Points</th><th>σ vertical (m)</th><th>σ horizontal (m)</th></tr></thead>
            <tbody>{Object.entries(src.points).map(([k, c]) => (
              <tr key={k}><td>{k}</td><td>{c}</td>
                <td><input type="number" min={0} value={pts[k]?.z ?? ''} onChange={(e) => setPts({ ...pts, [k]: { ...pts[k], z: e.target.value } })} style={{ width: 80 }} data-testid={`gm-unc-z-${k}`} /></td>
                <td><input type="number" min={0} value={pts[k]?.xy ?? ''} onChange={(e) => setPts({ ...pts, [k]: { ...pts[k], xy: e.target.value } })} style={{ width: 80 }} /></td></tr>
            ))}</tbody>
          </table>
          <h4>Orientations</h4>
          <table className="grid-table small">
            <thead><tr><th>Source</th><th>Measurements</th><th>σ (°, ≈ dip standard deviation)</th></tr></thead>
            <tbody>{Object.entries(src.orientations).map(([k, c]) => (
              <tr key={k}><td>{k}</td><td>{c}</td>
                <td><input type="number" min={0} max={45} value={ori[k] ?? ''} onChange={(e) => setOri({ ...ori, [k]: e.target.value })} style={{ width: 80 }} /></td></tr>
            ))}</tbody>
          </table>
          <div className="row gap">
            <Field label="Realisations" hint="Probability error ≤ 0.5/√n (n = 30: ±0.09)"><input type="number" min={5} max={200} value={n} onChange={(e) => setN(e.target.value)} data-testid="gm-unc-n" /></Field>
            <Field label="Random seed" hint="Empty: a new seed, recorded with the result"><input value={seed} onChange={(e) => setSeed(e.target.value)} /></Field>
          </div>
          {check?.errors.map((e) => <p key={e} className="error-text small">{e}</p>)}
          {check?.warnings.map((w) => <p key={w} className="muted small" data-testid="gm-unc-estimate">{w}</p>)}
        </>
      )}
    </Modal>
  );
}

/** Summary of an uncertainty result, shown under its model in the panel. */
export function UncertaintySummary({ ds, onView }: { ds: Dataset; onView: () => void }) {
  const u = (ds.metadata as { uncertainty: GmUncertaintyMeta }).uncertainty;
  const s = u.stats;
  const km3 = (v: number) => fmtNum(v / 1e9, 3);
  return (
    <div className="box small" data-testid={`gm-unc-${ds.name}`}>
      <div><strong>{ds.name}</strong> <span className="badge">uncertainty</span></div>
      <div className="muted">
        {s.realizations} realisations (seed {u.seed}) · σ points: {u.parameters.points.map((p) => `${p.source} ${fmtNum(p.sigma_z, 2)} m`).join(', ')} ·
        σ orientations: {u.parameters.orientations.map((o) => `${o.source} ${fmtNum(o.sigma_deg, 1)}°`).join(', ')}
      </div>
      <table className="kv"><tbody>
        <tr><th>Mean entropy</th><td data-testid="gm-unc-mean-entropy">{fmtNum(s.mean_entropy_bits, 3)} of max {fmtNum(s.max_entropy_bits, 2)} bits</td></tr>
        <tr><th>Cells not certain (any disagreement)</th><td>{fmtNum(100 * s.fraction_uncertain, 1)} %</td></tr>
        <tr><th>Cells with most probable unit &lt; 90 %</th><td>{fmtNum(100 * s.fraction_below_90pct, 1)} %</td></tr>
        <tr><th>Reference = most probable</th><td>{fmtNum(100 * s.reference_agreement, 1)} % of cells</td></tr>
      </tbody></table>
      <table className="grid-table small">
        <thead><tr><th>Unit</th><th>Model km³</th><th>Mean ± SD</th><th>5–95 %</th></tr></thead>
        <tbody>{Object.entries(s.volumes_m3).map(([unit, v]) => (
          <tr key={unit}><td>{unit}</td><td>{km3(v.reference)}</td><td>{km3(v.mean)} ± {km3(v.sd)}</td><td>{km3(v.p05)}–{km3(v.p95)}</td></tr>
        ))}</tbody>
      </table>
      {!!u.warnings.length && <details><summary className="warn-text">{u.warnings.length} warning(s)</summary>{u.warnings.map((w, i) => <div key={i}>{w}</div>)}</details>}
      <div className="row gap wrap" style={{ marginTop: 4 }}>
        <button className="btn small primary" onClick={onView} data-testid="gm-unc-view">3-D view (entropy)</button>
        <button className="btn small" onClick={() => downloadUrl(api.gmUncDownloadUrl(ds.id, 'uncertainty.vti'))}><Download size={11} /> VTI</button>
      </div>
    </div>
  );
}
