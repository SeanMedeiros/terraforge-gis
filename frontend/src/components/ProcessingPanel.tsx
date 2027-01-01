import { Cpu, History, Loader2, Play, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { JsonSchemaProp, OperationDef, Run } from '../api/types';
import { addDatasetsAsLayers } from '../store/projectActions';
import { flattenLayers, useStore } from '../store/store';
import { CrsPicker } from './CrsPicker';
import { RunCard } from './LayerProperties';
import { Field } from './ui';

/** Runs submitted from this browser session: their outputs are added to the map when they finish. */
const mine = new Set<string>();
/** Follow a job submitted outside the toolbox: its outputs are added to the map when it succeeds. */
export const trackJob = (id: string) => { mine.add(id); };

function propType(p: JsonSchemaProp): { type: string; nullable: boolean; enumv?: string[] } {
  if (p.anyOf) {
    const nn = p.anyOf.find((x) => x.type !== 'null');
    return { type: nn?.type ?? 'string', nullable: p.anyOf.some((x) => x.type === 'null'), enumv: nn?.enum };
  }
  return { type: p.type ?? 'string', nullable: false, enumv: p.enum };
}

/** "a, b ,c" -> ["a", "b", "c"] (empty items dropped). */
export function splitList(v: string): string[] {
  return v.split(',').map((x) => x.trim()).filter(Boolean);
}

export function ProcessingPanel() {
  const st = useStore();
  const [ops, setOps] = useState<OperationDef[]>([]);
  const [opId, setOpId] = useState<string | null>(null);
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [val, setVal] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.operations().then(setOps).catch((e) => st.toast('error', e.message)); }, []);
  const preset = useRef<Record<string, string> | null>(null);
  useEffect(() => { if (st.processingOp) { preset.current = st.processingInputs; setOpId(st.processingOp); st.openOperation(null); } }, [st.processingOp]);
  const op = ops.find((o) => o.id === opId);
  const datasets = Object.values(st.datasets);

  useEffect(() => {
    if (!op) return;
    const p: Record<string, unknown> = {};
    for (const [k, s] of Object.entries(op.parameters_schema.properties)) if (s.default !== undefined) p[k] = s.default;
    if (op.parameters_schema.properties.target_crs && st.project) p.target_crs = st.project.crs;
    setParams(p);
    const act = flattenLayers(st.layers).find((l) => l.id === st.activeLayerId);
    const inp: Record<string, string> = {};
    for (const i of op.inputs) {
      if (i.optional) continue;
      const cand = act?.datasetId && st.datasets[act.datasetId]?.kind === i.kind ? act.datasetId : datasets.find((d) => d.kind === i.kind)?.id;
      if (cand) inp[i.name] = cand;
    }
    if (preset.current) { for (const [k, v] of Object.entries(preset.current)) if (op.inputs.some((i) => i.name === k)) inp[k] = v; preset.current = null; }
    setInputs(inp);
  }, [opId, op !== undefined]);  // also once the operation list has loaded (panel opened on a preselected operation)

  useEffect(() => {
    if (!op || !st.project) return;
    const t = setTimeout(() => {
      api.validateJob(st.project!.id, op.id, inputs, params).then(setVal).catch((e) => setVal({ valid: false, errors: [e.message], warnings: [] }));
    }, 250);
    return () => clearTimeout(t);
  }, [op, inputs, params]);

  const run = async () => {
    if (!op || !st.project) return;
    setBusy(true);
    try {
      const r = await api.submitJob(st.project.id, op.id, inputs, params);
      mine.add(r.id);
      st.toast('info', `${op.title} queued`);
      st.togglePanel('history', true);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  const groups = useMemo(() => {
    const g: Record<string, OperationDef[]> = {};
    for (const o of ops) (g[o.category] ??= []).push(o);
    return g;
  }, [ops]);

  return (
    <div className="panel side-panel" data-testid="processing-panel">
      <div className="panel-head"><span><Cpu size={14} /> Processing toolbox</span><button className="icon-btn" onClick={() => st.togglePanel('processing', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {!op && Object.entries(groups).map(([cat, list]) => (
          <div key={cat} className="op-group">
            <div className="muted small">{cat}</div>
            {list.map((o) => <button key={o.id} className="op-item" onClick={() => setOpId(o.id)} data-testid={`op-${o.id}`}><strong>{o.title}</strong><span className="muted small">{o.description}</span></button>)}
          </div>
        ))}
        {op && (
          <div className="op-form">
            <button className="link small" onClick={() => setOpId(null)}>← all operations</button>
            <h3>{op.title} <span className="muted small">v{op.version}</span></h3>
            <p className="small">{op.description}</p>
            {op.inputs.map((i) => (
              <Field key={i.name} label={`Input: ${i.description}`}>
                <select value={inputs[i.name] ?? ''} onChange={(e) => { const n = { ...inputs }; if (e.target.value) n[i.name] = e.target.value; else delete n[i.name]; setInputs(n); }} data-testid={`input-${i.name}`}>
                  <option value="">{i.optional ? '— not used —' : '—'}</option>
                  {datasets.filter((d) => d.kind === i.kind).map((d) => <option key={d.id} value={d.id}>{d.name} ({d.crs.code ?? d.crs.name})</option>)}
                </select>
              </Field>
            ))}
            {Object.entries(op.parameters_schema.properties).map(([k, s]) => {
              const t = propType(s);
              const label = `${s.title ?? k}${s.description ? ` — ${s.description}` : ''}`;
              if (k === 'target_crs') return <Field key={k} label={label}><CrsPicker value={(params[k] as string) ?? null} onChange={(c) => setParams({ ...params, [k]: c })} /></Field>;
              if (t.enumv) return (
                <Field key={k} label={label}><select value={String(params[k] ?? '')} onChange={(e) => setParams({ ...params, [k]: e.target.value })} data-testid={`param-${k}`}>{t.enumv.map((v) => <option key={v}>{v}</option>)}</select></Field>
              );
              if (t.type === 'boolean') return (
                <label key={k} className="check small"><input type="checkbox" checked={Boolean(params[k] ?? (s as { default?: boolean }).default)} onChange={(e) => setParams({ ...params, [k]: e.target.checked })} data-testid={`param-${k}`} /> {label}</label>
              );
              if (t.type === 'number' || t.type === 'integer') return (
                <Field key={k} label={label}><input type="number" step={t.type === 'integer' ? 1 : 'any'} value={params[k] === null || params[k] === undefined ? '' : String(params[k])}
                  onChange={(e) => setParams({ ...params, [k]: e.target.value === '' ? (t.nullable ? null : undefined) : Number(e.target.value) })} data-testid={`param-${k}`} /></Field>
              );
              if (t.type === 'array') return (
                <Field key={k} label={`${label} (comma-separated)`}><input value={Array.isArray(params[k]) ? (params[k] as string[]).join(', ') : ''}
                  onChange={(e) => { const items = splitList(e.target.value); setParams({ ...params, [k]: items.length ? items : (t.nullable ? null : []) }); }} data-testid={`param-${k}`} /></Field>
              );
              return <Field key={k} label={label}><input value={(params[k] as string) ?? ''} onChange={(e) => setParams({ ...params, [k]: e.target.value || (t.nullable ? null : '') })} data-testid={`param-${k}`} /></Field>;
            })}
            {val && !val.valid && val.errors.map((e, i) => <div key={i} className="err-box small">{e}</div>)}
            {val?.warnings.map((w, i) => <div key={i} className="warn-box small">{w}</div>)}
            <button className="btn primary" disabled={!val?.valid || busy} onClick={run} data-testid="run-op">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Run</button>
            <details><summary className="small">Method, references & limitations</summary>
              <ul className="small">{op.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
              <ul className="small muted">{op.references.map((r) => <li key={r}>{r}</li>)}</ul>
            </details>
          </div>
        )}
      </div>
    </div>
  );
}

/** Polls the job list while jobs are active and adds outputs of this session's jobs to the map. */
export function useJobPoller() {
  const project = useStore((s) => s.project);
  const [runs, setRuns] = useState<Run[]>([]);
  useEffect(() => {
    if (!project) return;
    let stop = false;
    const seen = new Set<string>();
    const tick = async () => {
      try {
        const r = await api.jobs(project.id);
        if (stop) return;
        setRuns(r);
        for (const run of r) {
          if (!mine.has(run.id) || seen.has(run.id)) continue;
          if (run.status === 'succeeded') {
            seen.add(run.id);
            const out = await Promise.all(run.output_dataset_ids.map((id) => api.getDataset(id)));
            // an operation may update existing datasets in place (e.g. a derived table and its layer): refresh, don't duplicate
            const shown = new Set(flattenLayers(useStore.getState().layers).map((l) => l.datasetId));
            for (const d of out) if (shown.has(d.id)) useStore.getState().bumpTiles(d.id);
            addDatasetsAsLayers(out.filter((d) => !shown.has(d.id)), false);
            for (const d of out) useStore.getState().upsertDataset(d);
            for (const id of run.input_dataset_ids ?? []) api.getDataset(id).then((d) => useStore.getState().upsertDataset(d)).catch(() => {});
            useStore.getState().toast('success', `${run.operation} finished: ${out.map((d) => d.name).join(', ')}`);
          } else if (run.status === 'failed' || run.status === 'interrupted') {
            seen.add(run.id);
            useStore.getState().toast('error', `${run.operation} ${run.status}: ${(run.error ?? '').split('\n')[0]}`);
          }
        }
      } catch { /* retry */ }
      if (!stop) setTimeout(tick, 1500);
    };
    void tick();
    return () => { stop = true; };
  }, [project?.id]);
  return runs;
}

export function HistoryPanel({ runs }: { runs: Run[] }) {
  const st = useStore();
  const names = Object.fromEntries(Object.values(st.datasets).map((d) => [d.id, d.name]));
  return (
    <div className="panel side-panel" data-testid="history-panel">
      <div className="panel-head"><span><History size={14} /> Processing history</span><button className="icon-btn" onClick={() => st.togglePanel('history', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {runs.length === 0 && <p className="muted small">No operations recorded yet.</p>}
        {runs.map((r) => (
          <div key={r.id}>
            {(r.status === 'running' || r.status === 'queued') && <div className="progress"><i style={{ width: `${Math.round(r.progress * 100)}%` }} /></div>}
            <RunCard r={r} names={names} />
          </div>
        ))}
      </div>
    </div>
  );
}
