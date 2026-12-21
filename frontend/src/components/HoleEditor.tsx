import { Plus, Trash2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { BhEditResult, BhHistoryEntry, BhHoleDetail } from '../api/types';
import { refreshDatasets } from '../store/projectActions';
import { useStore } from '../store/store';
import { Field, Modal, Tabs, fmtNum } from './ui';

type Num = string; // inputs are kept as text and validated on save
interface CollarForm { x: Num; y: Num; z: Num; total_depth: Num; azimuth: Num; dip: Num }
interface SurveyRow { depth: Num; azimuth: Num; dip: Num }
interface IvRow { from: Num; to: Num; props: Record<string, string> }

const s = (v: unknown) => (v === null || v === undefined ? '' : String(v));
const num = (v: string) => (v.trim() === '' ? NaN : Number(v));

/** Correct a drillhole (or add a new one) in canonical units. Every save needs a reason and is kept in the history. */
export function HoleEditor({ payload, onClose }: { payload: { datasetId: string; holeId: string | null }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = (ds?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string; unit?: string | null }[] }>;
  const conv = (ds?.metadata.conventions ?? {}) as Record<string, string>;
  const creating = payload.holeId === null;
  const [h, setH] = useState<BhHoleDetail | null>(null);
  const [holeId, setHoleId] = useState('');
  const [tab, setTab] = useState<string>('collar');
  const [collar, setCollar] = useState<CollarForm>({ x: '', y: '', z: '', total_depth: '', azimuth: '', dip: '' });
  const [surveys, setSurveys] = useState<SurveyRow[]>([]);
  const [ivs, setIvs] = useState<Record<string, IvRow[]>>({});
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [reason, setReason] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [result, setResult] = useState<BhEditResult | null>(null);
  const [hist, setHist] = useState<BhHistoryEntry[]>([]);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    if (creating) {
      setIvs(Object.fromEntries(Object.keys(tables).map((t) => [t, []])));
      setDirty(new Set(['collar']));
      return;
    }
    const d = await api.hole(payload.datasetId, payload.holeId!);
    setH(d);
    const c = d.collar;
    setCollar({ x: s(c.x), y: s(c.y), z: s(c.z), total_depth: s(c.total_depth), azimuth: s(c.azimuth), dip: s(c.dip) });
    setSurveys(d.surveys.map((r) => ({ depth: s(r.depth), azimuth: s(r.azimuth), dip: s(r.dip) })));
    setIvs(Object.fromEntries(Object.keys(tables).map((t) => [t, (d.intervals[t] ?? []).map((r) => ({
      from: s(r.from), to: s(r.to), props: Object.fromEntries(Object.entries(r.properties).map(([k, v]) => [k, s(v)])),
    }))])));
    setDirty(new Set());
    setHist(await api.bhEdits(payload.datasetId, payload.holeId!));
  };
  useEffect(() => { load().catch((e) => setMsg((e as Error).message)); }, [payload.holeId]);

  const touch = (part: string) => setDirty(new Set([...dirty, part]));
  const fieldsOf = (t: string) => tables[t]?.fields ?? [];

  const build = () => {
    const errs: string[] = [];
    const out: Record<string, unknown> = {};
    if (dirty.has('collar')) {
      const c = { x: num(collar.x), y: num(collar.y), z: num(collar.z), total_depth: num(collar.total_depth),
        azimuth: collar.azimuth.trim() === '' ? null : num(collar.azimuth), dip: collar.dip.trim() === '' ? null : num(collar.dip) };
      for (const [k, v] of Object.entries(c)) if (v !== null && !Number.isFinite(v)) errs.push(`Collar ${k} must be a number`);
      out.collar = { ...c, properties: h?.collar.properties ?? {} };
    }
    if (dirty.has('surveys')) {
      out.surveys = surveys.map((r, i) => {
        const v = { depth: num(r.depth), azimuth: num(r.azimuth), dip: num(r.dip) };
        if (!Object.values(v).every(Number.isFinite)) errs.push(`Survey row ${i + 1}: depth, azimuth and dip are required`);
        return v;
      });
    }
    const iv: Record<string, unknown[]> = {};
    for (const t of Object.keys(tables)) {
      if (!dirty.has(`iv:${t}`)) continue;
      const types = Object.fromEntries(fieldsOf(t).map((f) => [f.name, f.type]));
      iv[t] = (ivs[t] ?? []).map((r, i) => {
        const f = num(r.from);
        const to = num(r.to);
        if (!Number.isFinite(f) || !Number.isFinite(to)) errs.push(`${t} row ${i + 1}: from and to are required`);
        else if (to <= f) errs.push(`${t} row ${i + 1}: 'to' must be greater than 'from'`);
        const props: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(r.props)) {
          if (v === '') { props[k] = null; continue; }
          const ty = types[k];
          if (ty === 'real' || ty === 'integer') {
            const n = Number(v);
            if (!Number.isFinite(n)) errs.push(`${t} row ${i + 1}: ${k} must be a number`);
            props[k] = n;
          } else props[k] = v;
        }
        return { from: f, to, properties: props };
      });
    }
    if (Object.keys(iv).length) out.intervals = iv;
    return { out, errs };
  };

  const save = async () => {
    const { out, errs } = build();
    if (reason.trim().length < 3) errs.push('State the reason for the change (kept in the history)');
    if (creating && !holeId.trim()) errs.push('Hole id is required');
    if (errs.length) { setMsg(errs.join(' · ')); return; }
    if (!Object.keys(out).length) { setMsg('Nothing changed'); return; }
    setBusy(true); setMsg(null);
    try {
      const r = creating
        ? await api.bhCreateHole(payload.datasetId, { hole_id: holeId.trim(), reason, ...out })
        : await api.bhEditHole(payload.datasetId, payload.holeId!, { reason, base_revision: h?.revision ?? 0, ...out });
      setResult(r);
      for (const id of r.updated_layers) st.bumpTiles(id);
      await refreshDatasets();
      st.toast('success', `${r.hole_id}: revision ${r.revision} saved`);
      setReason('');
      if (!creating) await load();
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };

  const remove = async () => {
    const why = prompt(`Delete drillhole ${payload.holeId}, its intervals and logs? State the reason (kept in the history):`);
    if (!why || why.trim().length < 3) return;
    try {
      const r = await api.bhDeleteHole(payload.datasetId, payload.holeId!, why, h?.revision ?? 0);
      for (const id of r.updated_layers) st.bumpTiles(id);
      await refreshDatasets();
      st.toast('success', `${payload.holeId} deleted (kept in the edit history)`);
      onClose();
    } catch (e) { setMsg((e as Error).message); }
  };

  const tabs = [{ id: 'collar', label: 'Collar' }, { id: 'surveys', label: `Survey (${surveys.length})` },
    ...Object.keys(tables).map((t) => ({ id: `iv:${t}`, label: `${t} (${ivs[t]?.length ?? 0})` })),
    ...(creating ? [] : [{ id: 'history', label: `History (${hist.length})` }])];
  const cIn = (k: keyof CollarForm, label: string, hint?: string) => (
    <Field label={label} hint={hint}><input value={collar[k]} onChange={(e) => { setCollar({ ...collar, [k]: e.target.value }); touch('collar'); }} data-testid={`he-collar-${k}`} /></Field>
  );

  return (
    <Modal title={creating ? 'New drillhole' : `Edit drillhole ${payload.holeId}${h ? ` (revision ${h.revision})` : ''}`} onClose={onClose} width={980} testId="hole-editor"
      footer={<>
        {!creating && <button className="btn" onClick={remove} data-testid="he-delete"><Trash2 size={13} /> Delete hole…</button>}
        <span className="spacer" />
        <button className="btn" onClick={onClose}>Close</button>
        <button className="btn primary" onClick={save} disabled={busy || !dirty.size} data-testid="he-save">Save changes</button>
      </>}>
      <p className="small notice">
        Canonical units: depths and coordinates in <strong>metres</strong> ({ds?.crs.code}); dip in degrees <strong>below horizontal, positive downward</strong>;
        azimuths referenced to <strong>{(conv.azimuth_reference ?? 'true_north').replace('_', ' ')}</strong>. The imported files are not modified:
        corrections are stored separately with their reason, and the hole is desurveyed and validated again.
      </p>
      {creating && <Field label="Hole id"><input value={holeId} onChange={(e) => setHoleId(e.target.value)} data-testid="he-hole-id" /></Field>}
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      {tab === 'collar' && (
        <div className="form-grid-2">
          {cIn('x', 'Easting (m)')}{cIn('y', 'Northing (m)')}{cIn('z', 'Elevation (m)')}{cIn('total_depth', 'Total depth (m)')}
          {cIn('azimuth', 'Azimuth (°)', 'Used when there are no survey stations')}{cIn('dip', 'Dip (°, positive down)', 'e.g. 60 for a hole inclined 60° below horizontal')}
        </div>
      )}
      {tab === 'surveys' && (
        <RowTable cols={['depth', 'azimuth', 'dip']} heads={['Depth (m)', 'Azimuth (°)', 'Dip (°, +down)']} rows={surveys as unknown as Record<string, string>[]}
          onChange={(rows) => { setSurveys(rows as unknown as SurveyRow[]); touch('surveys'); }} blank={{ depth: '', azimuth: '', dip: '' }} testId="he-surveys" />
      )}
      {tab.startsWith('iv:') && (() => {
        const t = tab.slice(3);
        const fields = fieldsOf(t).map((f) => f.name);
        const flat = (ivs[t] ?? []).map((r) => ({ from: r.from, to: r.to, ...r.props }));
        return (
          <RowTable cols={['from', 'to', ...fields]} heads={['From (m)', 'To (m)', ...fieldsOf(t).map((f) => `${f.name}${f.unit ? ` (${f.unit})` : ''}`)]} rows={flat}
            blank={Object.fromEntries(['from', 'to', ...fields].map((k) => [k, '']))} testId={`he-iv-${t}`}
            onChange={(rows) => {
              setIvs({ ...ivs, [t]: rows.map((r) => ({ from: r.from, to: r.to, props: Object.fromEntries(fields.map((k) => [k, r[k] ?? ''])) })) });
              touch(`iv:${t}`);
            }} />
        );
      })()}
      {tab === 'history' && (
        <div className="table-scroll" style={{ maxHeight: 320 }}>
          <table className="grid-table small" data-testid="he-history">
            <thead><tr><th>Rev.</th><th>When</th><th>Who</th><th>Action</th><th>Changed</th><th>Reason</th></tr></thead>
            <tbody>{hist.map((e) => (
              <tr key={e.id}><td>{e.revision}</td><td className="nowrap">{new Date(e.at).toLocaleString()}</td><td>{e.user}</td><td>{e.action}</td>
                <td>{Object.keys(e.after ?? e.before ?? {}).join(', ')}</td><td>{e.reason}</td></tr>
            ))}</tbody>
          </table>
          {!hist.length && <p className="muted small">No corrections since import.</p>}
          <button className="btn small" onClick={() => st.openDialog('bh-history', { datasetId: payload.datasetId, holeId: payload.holeId })} data-testid="he-revert-open">Revert to an earlier revision…</button>
        </div>
      )}
      {dirty.size > 0 && (
        <Field label="Reason for the change (required)" hint="E.g. “RL re-surveyed with DGPS”, “core box 40–45 m relogged”.">
          <input value={reason} onChange={(e) => setReason(e.target.value)} data-testid="he-reason" />
        </Field>
      )}
      {msg && <p className="error-text" data-testid="he-error">{msg}</p>}
      {result && (
        <div className="small" data-testid="he-result">
          Saved revision {result.revision}; dataset status <strong>{result.data_status}</strong>; {result.updated_layers.length} map layer(s) updated.
          {result.issues.filter((i) => i.level !== 'info').map((i, k) => <div key={k} className={i.level === 'error' ? 'err-text' : 'warn-text'}>{i.table}: {i.message}</div>)}
          {!result.issues.some((i) => i.level !== 'info') && <span className="ok-text"> No validation errors or warnings for this hole.</span>}
        </div>
      )}
    </Modal>
  );
}

function RowTable({ cols, heads, rows, onChange, blank, testId }: {
  cols: string[]; heads: string[]; rows: Record<string, string>[]; onChange: (r: Record<string, string>[]) => void; blank: Record<string, string>; testId: string;
}) {
  const set = (i: number, k: string, v: string) => onChange(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (
    <div className="table-scroll" style={{ maxHeight: 340 }}>
      <table className="grid-table small" data-testid={testId}>
        <thead><tr>{heads.map((h) => <th key={h}>{h}</th>)}<th /></tr></thead>
        <tbody>{rows.map((r, i) => (
          <tr key={i}>
            {cols.map((k) => <td key={k}><input value={r[k] ?? ''} onChange={(e) => set(i, k, e.target.value)} style={{ width: k === 'from' || k === 'to' || k === 'depth' ? 70 : 100 }} data-testid={`${testId}-${i}-${k}`} /></td>)}
            <td className="nowrap">
              <button className="icon-btn" title="Insert a row below" onClick={() => onChange([...rows.slice(0, i + 1), { ...blank, ...(cols.includes('from') ? { from: r.to ?? '' } : {}) }, ...rows.slice(i + 1)])}><Plus size={13} /></button>
              <button className="icon-btn" title="Delete row" onClick={() => onChange(rows.filter((_, j) => j !== i))} data-testid={`${testId}-${i}-del`}><Trash2 size={13} /></button>
            </td>
          </tr>
        ))}</tbody>
      </table>
      <button className="btn small" onClick={() => onChange([...rows, { ...blank }])} data-testid={`${testId}-add`}><Plus size={13} /> Add row</button>
      <span className="small muted"> {rows.length} row(s){rows.length && cols.includes('from') ? ` · ${fmtNum(Number(rows[0].from), 2)}–${fmtNum(Number(rows[rows.length - 1].to), 2)} m` : ''}</span>
    </div>
  );
}
