import { Eye, Loader2, RotateCcw, Save } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { BhHistoryEntry } from '../api/types';
import { refreshDatasets } from '../store/projectActions';
import { useStore } from '../store/store';
import { buildBulkBody, type BulkForm, COLLAR_FIELDS } from '../utils/bulkEdit';
import { Field, Modal } from './ui';

type Preview = {
  holes_checked: number; holes_changed: number; rows_matched: number; rows_changed: number; rows_deleted: number;
  rows_skipped_not_numeric: number; base_revisions: Record<string, number>;
  holes: { hole_id: string; revision: number; rows_changed: number; examples: { before: Record<string, unknown>; after: Record<string, unknown> | null }[] }[];
};

const fmt = (r: Record<string, unknown> | null, field: string | null) => {
  if (r == null) return 'deleted';
  const props = (r.properties ?? {}) as Record<string, unknown>;
  const v = field ? (field in r && field !== 'properties' ? r[field] : props[field]) : undefined;
  const at = 'from' in r ? `${r.from}–${r.to} m: ` : '';
  return `${at}${field ? `${field} = ${v === undefined ? '(none)' : JSON.stringify(v)}` : ''}`;
};

/** One rule applied to many holes at once: preview, then apply (refused if a hole changed since the preview). */
export function BulkEditDialog({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = (ds?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string; unit?: string | null }[]; derived?: unknown }>;
  const editable = Object.keys(tables).filter((t) => !tables[t].derived);
  const [f, setF] = useState<BulkForm>({ target: 'intervals', table: editable[0] ?? '', holes: '', whereField: '', whereOp: 'eq', whereValue: '',
    kind: 'replace', field: '', value: '', old: '', factor: '', unit: '' });
  const [reason, setReason] = useState('');
  const [prev, setPrev] = useState<Preview | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const fields = useMemo(() => (f.target === 'collars' ? [...COLLAR_FIELDS] : ['from', 'to', ...(tables[f.table]?.fields ?? []).map((x) => x.name)]), [f.target, f.table]);
  const set = (p: Partial<BulkForm>) => { setF({ ...f, ...p }); setPrev(null); setDone(null); };
  useEffect(() => { if (!fields.includes(f.field)) set({ field: f.target === 'collars' ? 'z' : fields[2] ?? fields[0] ?? '' }); }, [fields.join()]);
  if (!ds) return null;
  const built = buildBulkBody(f);
  const unitOf = (name: string) => tables[f.table]?.fields.find((x) => x.name === name)?.unit;
  const doPreview = async () => {
    if (typeof built === 'string') { setErr(built); return; }
    setBusy('preview'); setErr(null); setDone(null);
    try { setPrev(await api.bhBulkPreview(ds.id, built)); } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const doApply = async () => {
    if (!prev || typeof built === 'string') return;
    setBusy('apply'); setErr(null);
    try {
      const r = await api.bhBulkApply(ds.id, { ...built, reason, base_revisions: prev.base_revisions });
      setDone(`${r.rows_changed} rows changed${r.rows_deleted ? ` (${r.rows_deleted} deleted)` : ''} in ${r.holes.length} holes; ${r.updated_layers.length} map layer(s) updated.`);
      setPrev(null);
      await refreshDatasets();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  };
  const needs: string[] = ({ set: ['value'], replace: ['old', 'value'], scale: ['factor', 'unit'], offset: ['value'], clear: [], delete: [] } as Record<string, string[]>)[f.kind];
  return (
    <Modal title={`Bulk edit — ${ds.name}`} onClose={onClose} width={820} testId="bulk-dialog"
      footer={<><button className="btn" onClick={onClose}>Close</button>
        <button className="btn" onClick={doPreview} disabled={busy != null} data-testid="bulk-preview"><Eye size={14} /> Preview</button>
        <button className="btn primary" onClick={doApply} disabled={busy != null || !prev || !prev.holes_changed || reason.trim().length < 3} data-testid="bulk-apply">
          {busy === 'apply' ? <Loader2 size={14} className="spin" /> : <Save size={14} />} Apply to {prev?.holes_changed ?? 0} holes</button></>}>
      <p className="small muted">Values are in the dataset's units (metres; dip positive down). Each changed hole gets a new revision with the reason, and can be reverted from its history.</p>
      <div className="row gap wrap">
        <Field label="Change"><select value={f.target} onChange={(e) => set({ target: e.target.value as 'intervals' | 'collars', kind: e.target.value === 'collars' ? 'offset' : 'replace' })} data-testid="bulk-target">
          <option value="intervals">Intervals of a table</option><option value="collars">Collars</option></select></Field>
        {f.target === 'intervals' && <Field label="Table"><select value={f.table} onChange={(e) => set({ table: e.target.value })} data-testid="bulk-table">
          {editable.map((t) => <option key={t}>{t}</option>)}</select></Field>}
        <Field label="Holes" hint="Empty = all holes"><input value={f.holes} onChange={(e) => set({ holes: e.target.value })} placeholder="all holes; or DH-01, DH-02" style={{ width: 220 }} data-testid="bulk-holes" /></Field>
      </div>
      <div className="row gap wrap">
        <Field label="Only where"><select value={f.whereField} onChange={(e) => set({ whereField: e.target.value })} data-testid="bulk-where-field">
          <option value="">(every row)</option>{fields.map((x) => <option key={x}>{x}</option>)}</select></Field>
        {f.whereField && <>
          <Field label="is"><select value={f.whereOp} onChange={(e) => set({ whereOp: e.target.value as BulkForm['whereOp'] })} data-testid="bulk-where-op">
            {[['eq', '='], ['ne', '≠'], ['lt', '<'], ['le', '≤'], ['gt', '>'], ['ge', '≥'], ['in', 'one of'], ['empty', 'empty'], ['not_empty', 'not empty']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></Field>
          {!['empty', 'not_empty'].includes(f.whereOp) && <Field label="Value"><input value={f.whereValue} onChange={(e) => set({ whereValue: e.target.value })} placeholder={f.whereOp === 'in' ? 'a, b, c' : ''} style={{ width: 140 }} data-testid="bulk-where-value" /></Field>}
        </>}
      </div>
      <div className="row gap wrap">
        <Field label="Action"><select value={f.kind} onChange={(e) => set({ kind: e.target.value as BulkForm['kind'] })} data-testid="bulk-kind">
          <option value="replace">Replace a value</option><option value="set">Set to</option><option value="scale">Multiply by</option>
          <option value="offset">Add</option>{f.target === 'intervals' && <option value="clear">Clear the field</option>}
          {f.target === 'intervals' && <option value="delete">Delete the rows</option>}</select></Field>
        {f.kind !== 'delete' && <Field label="Field"><select value={f.field} onChange={(e) => set({ field: e.target.value })} data-testid="bulk-field">
          {fields.map((x) => <option key={x}>{x}</option>)}</select></Field>}
        {needs.includes('old') && <Field label="Old value"><input value={f.old} onChange={(e) => set({ old: e.target.value })} style={{ width: 120 }} data-testid="bulk-old" /></Field>}
        {needs.includes('value') && <Field label={f.kind === 'offset' ? 'Add' : 'New value'}><input value={f.value} onChange={(e) => set({ value: e.target.value })} style={{ width: 120 }} data-testid="bulk-value" /></Field>}
        {needs.includes('factor') && <Field label="Factor"><input value={f.factor} onChange={(e) => set({ factor: e.target.value })} style={{ width: 90 }} data-testid="bulk-factor" /></Field>}
        {needs.includes('unit') && f.target === 'intervals' && <Field label={`New unit (now ${unitOf(f.field) || 'none'})`}><input value={f.unit} onChange={(e) => set({ unit: e.target.value })} placeholder="unchanged" style={{ width: 90 }} data-testid="bulk-unit" /></Field>}
      </div>
      <p className="small muted">Numbers typed as values are stored as numbers; anything else as text. “Multiply by” and “Add” skip values that are not numbers and count them.</p>
      {err && <div className="err-text small" data-testid="bulk-err">{err}</div>}
      {prev && <div className="small" data-testid="bulk-result">
        <strong>{prev.rows_changed}</strong> of {prev.rows_matched} matching rows would change{prev.rows_deleted ? ` (${prev.rows_deleted} deleted)` : ''} in <strong>{prev.holes_changed}</strong> of {prev.holes_checked} holes
        {prev.rows_skipped_not_numeric ? `; ${prev.rows_skipped_not_numeric} values are not numbers and are left as they are` : ''}.
        {prev.holes.length > 0 && <div className="table-scroll" style={{ maxHeight: 200 }}><table className="grid-table small" data-testid="bulk-holes-table">
          <thead><tr><th>Hole</th><th>Rows</th><th>Example: before</th><th>after</th></tr></thead>
          <tbody>{prev.holes.map((h) => <tr key={h.hole_id}><td>{h.hole_id}</td><td>{h.rows_changed}</td>
            <td>{fmt(h.examples[0]?.before ?? null, f.kind === 'delete' ? null : f.field)}</td><td>{fmt(h.examples[0]?.after ?? null, f.kind === 'delete' ? null : f.field)}</td></tr>)}</tbody></table></div>}
      </div>}
      {prev && prev.holes_changed > 0 && <Field label="Reason for the change (required)"><input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. lithology codes harmonised with the logging dictionary" style={{ width: 460 }} data-testid="bulk-reason" /></Field>}
      {done && <div className="ok-text small" data-testid="bulk-done">{done}</div>}
    </Modal>
  );
}

/** Every edit of a borehole dataset, deleted holes included; any hole can be brought back to an earlier revision. */
export function BhHistoryDialog({ payload, onClose }: { payload: { datasetId: string; holeId?: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [hist, setHist] = useState<BhHistoryEntry[]>([]);
  const [hole, setHole] = useState(payload.holeId ?? '');
  const [pick, setPick] = useState<{ hole: string; revision: number } | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => api.bhEdits(payload.datasetId).then(setHist).catch((e) => setMsg((e as Error).message));
  useEffect(() => { load(); }, []);
  if (!ds) return null;
  const rows = hist.filter((e) => !hole || e.hole_id === hole);
  const current = (h: string) => Math.max(0, ...hist.filter((e) => e.hole_id === h).map((e) => e.revision));
  const revert = async () => {
    if (!pick) return;
    setBusy(true); setMsg(null);
    try {
      const r = await api.bhRevert(ds.id, pick.hole, { revision: pick.revision, reason, base_revision: current(pick.hole) });
      setMsg(`${pick.hole}: back to revision ${pick.revision} (saved as revision ${r.revision}, ${r.action})${r.logs_not_restored ? `; ${r.logs_not_restored} log curve(s) deleted with the hole cannot be restored` : ''}.`);
      setPick(null); setReason('');
      await load(); await refreshDatasets();
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  const holes = [...new Set(hist.map((e) => e.hole_id))].sort();
  return (
    <Modal title={`Edit history — ${ds.name}`} onClose={onClose} width={900} testId="bh-history-dialog" footer={<button className="btn" onClick={onClose}>Close</button>}>
      <div className="row gap wrap">
        <Field label="Hole"><select value={hole} onChange={(e) => setHole(e.target.value)} data-testid="bhh-hole"><option value="">All</option>{holes.map((h) => <option key={h}>{h}</option>)}</select></Field>
        <span className="small muted">“Undo from here” brings the hole back to its state before that edit (revision − 1; 0 = as imported). It is saved as a new edit: nothing in the history is removed.</span>
      </div>
      <div className="table-scroll" style={{ maxHeight: 360 }}>
        <table className="grid-table small" data-testid="bhh-table">
          <thead><tr><th>Hole</th><th>Rev.</th><th>When</th><th>Who</th><th>Action</th><th>Changed</th><th>Reason</th><th></th></tr></thead>
          <tbody>{rows.map((e) => (
            <tr key={e.id}><td>{e.hole_id}</td><td>{e.revision}</td><td className="nowrap">{new Date(e.at).toLocaleString()}</td><td>{e.user}</td><td>{e.action}</td>
              <td>{Object.keys(e.after ?? e.before ?? {}).filter((k) => k !== 'logs_deleted').join(', ')}</td><td>{e.reason}</td>
              <td><button className="btn small" onClick={() => { setPick({ hole: e.hole_id, revision: e.revision - 1 }); setMsg(null); }} data-testid={`bhh-undo-${e.hole_id}-${e.revision}`}><RotateCcw size={12} /> Undo from here</button></td></tr>))}</tbody>
        </table>
        {!rows.length && <p className="muted small">No edits since import.</p>}
      </div>
      {pick && <div className="row gap wrap" data-testid="bhh-confirm">
        <span className="small">Bring <strong>{pick.hole}</strong> back to revision <strong>{pick.revision}</strong>{pick.revision === 0 ? ' (as imported, or no hole if it was created here)' : ''}:</span>
        <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="reason (required)" style={{ width: 300 }} data-testid="bhh-reason" />
        <button className="btn primary" onClick={revert} disabled={busy || reason.trim().length < 3} data-testid="bhh-revert">{busy ? <Loader2 size={14} className="spin" /> : <RotateCcw size={14} />} Revert</button>
        <button className="btn" onClick={() => setPick(null)}>Cancel</button>
      </div>}
      {msg && <p className="small" data-testid="bhh-msg">{msg}</p>}
    </Modal>
  );
}
