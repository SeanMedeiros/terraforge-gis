import { Loader2, Play } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { trackJob } from './ProcessingPanel';
import { Field, Modal, fmtNum } from './ui';

type TableMeta = { fields: { name: string; type: string; unit?: string | null }[]; rows: number; derived?: DerivedInfo };
export type DerivedInfo = {
  operation: string; run_id: string; created_at: string; source_table: string; domain_table: string | null; domain_field: string | null;
  parameters: Record<string, unknown>; stale_holes: string[];
};
export type CompositeSummary = {
  summary: Record<string, {
    samples: number; below_detection: number; above_limit: number; invalid: number; capped: number; capped_accumulation: number;
    composites: number; composites_low_coverage: number; sample_accumulation: number; composite_accumulation: number;
    accumulation_not_in_composites: number; accumulation_balance_relative: number;
    sample_weighted_mean: number | null; composite_weighted_mean: number | null;
  }>;
  holes: number; composites: number; skipped_holes: string[]; discarded_residual_m: number; median_sample_length_m: number | null;
  warnings: string[];
};

const tablesOf = (ds: Dataset) => (ds.metadata.tables ?? {}) as Record<string, TableMeta>;

/** Composite sample intervals (assays) of a borehole dataset into a new derived interval table. */
export function CompositeDialog({ payload, onClose }: { payload: { datasetId: string; rerun?: string; preset?: { table: string; caps: Record<string, number> } }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const tables = ds ? tablesOf(ds) : {};
  const original = Object.entries(tables).filter(([, t]) => !t.derived).map(([k]) => k);
  const prev = payload.rerun ? tables[payload.rerun]?.derived?.parameters as Record<string, any> | undefined : undefined;
  const [table, setTable] = useState<string>(prev?.table ?? payload.preset?.table ?? original.find((t) => /assay|sample|geochem/i.test(t)) ?? original[0] ?? '');
  const numericFields = useMemo(() => (tables[table]?.fields ?? []).map((f) => f.name), [table, ds?.id]);
  const [fields, setFields] = useState<Record<string, { on: boolean; cap: string }>>({});
  const [out, setOut] = useState<string>(payload.rerun ?? 'comp_2m');
  const [method, setMethod] = useState<'length' | 'domain'>(prev?.method ?? 'length');
  const [length, setLength] = useState(String(prev?.length ?? 2));
  const [residual, setResidual] = useState<string>(prev?.residual ?? 'merge_short');
  const [minRes, setMinRes] = useState(String(prev?.min_residual_fraction ?? 0.5));
  const [domTable, setDomTable] = useState<string>(prev?.domain_table ?? '');
  const [domField, setDomField] = useState<string>(prev?.domain_field ?? '');
  const [domVals, setDomVals] = useState<{ value: string; count: number }[]>([]);
  const [domSel, setDomSel] = useState<Set<string> | null>(prev?.domain_values ? new Set(prev.domain_values as string[]) : null);
  const [weighting, setWeighting] = useState<string>(prev?.weighting ?? 'length');
  const [densField, setDensField] = useState<string>(prev?.density_field ?? '');
  const [densDefault, setDensDefault] = useState<string>(prev?.default_density != null ? String(prev.default_density) : '');
  const [minCov, setMinCov] = useState(String(prev?.min_coverage ?? 0.5));
  const [unsampled, setUnsampled] = useState<string>(prev?.unsampled ?? 'missing');
  const [bdl, setBdl] = useState<string>(prev?.bdl ?? 'half');
  const [negBdl, setNegBdl] = useState<boolean>(prev?.negative_is_bdl ?? true);
  const [check, setCheck] = useState<{ valid: boolean; errors: string[]; warnings: string[] } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const pf: Record<string, number | null> = Object.fromEntries(((prev?.fields ?? []) as { name: string; top_cut: number | null }[]).map((f) => [f.name, f.top_cut]));
    const preset = payload.preset && payload.preset.table === table ? payload.preset.caps : {};
    Object.assign(pf, preset);
    setFields(Object.fromEntries(numericFields.map((f) => {
      const unit = tables[table]?.fields.find((x) => x.name === f)?.unit;
      const on = prev ? f in pf : f in preset || !!unit || /_(ppm|ppb|pct|%|gt|g_t)$/i.test(f);
      return [f, { on, cap: pf[f] != null ? String(pf[f]) : '' }];
    })));
  }, [table, numericFields.join('|')]);
  useEffect(() => {
    if (!ds || !domTable || !domField) { setDomVals([]); return; }
    api.bhValues(ds.id, domTable, domField).then(setDomVals).catch(() => setDomVals([]));
  }, [domTable, domField]);

  const params = () => ({
    table, output_table: out,
    fields: Object.entries(fields).filter(([, v]) => v.on).map(([name, v]) => ({ name, top_cut: v.cap.trim() === '' ? null : Number(v.cap) })),
    method, length: Number(length), residual, min_residual_fraction: Number(minRes),
    domain_table: domTable || null, domain_field: domTable ? (domField || null) : null,
    domain_values: domTable && domSel ? [...domSel] : null,
    weighting, density_field: weighting === 'length_density' && densField ? densField : null,
    default_density: weighting === 'length_density' && densDefault.trim() !== '' ? Number(densDefault) : null,
    min_coverage: Number(minCov), unsampled, bdl, negative_is_bdl: negBdl,
    replace: !!payload.rerun || (out in tables && !!tables[out]?.derived),
  });
  useEffect(() => {
    if (!st.project || !ds) return;
    const t = setTimeout(() => {
      api.validateJob(st.project!.id, 'borehole.composite', { boreholes: ds.id }, params()).then(setCheck).catch(() => setCheck(null));
    }, 300);
    return () => clearTimeout(t);
  }, [table, fields, out, method, length, residual, minRes, domTable, domField, domSel, weighting, densField, densDefault, minCov, unsampled, bdl, negBdl]);

  const run = async () => {
    if (!st.project || !ds) return;
    setBusy(true);
    try {
      trackJob((await api.submitJob(st.project.id, 'borehole.composite', { boreholes: ds.id }, params())).id);
      st.toast('info', 'Compositing started; the table appears in the drillhole panel and as a map layer.');
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!ds) return null;
  const domFields = domTable ? (tables[domTable]?.fields ?? []).map((f) => f.name) : [];
  return (
    <Modal title={`Downhole compositing — ${ds.name}`} onClose={onClose} width={820} testId="comp-dialog"
      footer={<><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={run} disabled={busy || !check?.valid} data-testid="comp-run">{busy ? <Loader2 size={14} className="spin" /> : <Play size={14} />} Composite</button></>}>
      <p className="small">
        Composite values are length-weighted (or mass-weighted) means of the sampled parts of the samples inside each composite.
        The sample table is not changed; the composites become a new read-only table of this dataset and a map layer.
      </p>
      <div className="row gap wrap">
        <Field label="Sample table"><select value={table} onChange={(e) => setTable(e.target.value)} data-testid="comp-table" disabled={!!payload.rerun}>
          {original.map((t) => <option key={t} value={t}>{t} ({tables[t].rows} rows)</option>)}</select></Field>
        <Field label="Output table"><input value={out} onChange={(e) => setOut(e.target.value)} disabled={!!payload.rerun} style={{ width: 140 }} data-testid="comp-out" /></Field>
      </div>
      <h4>Fields</h4>
      <table className="grid-table small" data-testid="comp-fields">
        <thead><tr><th></th><th>Field</th><th>Unit</th><th>Top-cut (cap, optional)</th></tr></thead>
        <tbody>{numericFields.map((f) => (
          <tr key={f}>
            <td><input type="checkbox" checked={!!fields[f]?.on} onChange={(e) => setFields({ ...fields, [f]: { ...fields[f], on: e.target.checked } })} data-testid={`comp-f-${f}`} /></td>
            <td>{f}</td><td>{tables[table]?.fields.find((x) => x.name === f)?.unit ?? ''}</td>
            <td><input type="number" min={0} value={fields[f]?.cap ?? ''} onChange={(e) => setFields({ ...fields, [f]: { ...fields[f], cap: e.target.value } })} style={{ width: 90 }} disabled={!fields[f]?.on} data-testid={`comp-cap-${f}`} /></td>
          </tr>))}</tbody>
      </table>
      <h4>Intervals</h4>
      <div className="row gap wrap">
        <Field label="Method"><select value={method} onChange={(e) => setMethod(e.target.value as 'length' | 'domain')} data-testid="comp-method">
          <option value="length">Fixed length</option><option value="domain">One per domain interval</option></select></Field>
        {method === 'length' && <>
          <Field label="Length (m)"><input type="number" min={0.1} step={0.5} value={length} onChange={(e) => setLength(e.target.value)} style={{ width: 70 }} data-testid="comp-length" /></Field>
          <Field label="Residual"><select value={residual} onChange={(e) => setResidual(e.target.value)} data-testid="comp-residual">
            <option value="merge_short">Add short residual to previous</option><option value="discard_short">Discard short residual</option>
            <option value="keep">Keep all residuals</option><option value="best_fit">Equal lengths (best fit)</option></select></Field>
          {(residual === 'merge_short' || residual === 'discard_short') && <Field label="Short if < (× length)"><input type="number" min={0} max={1} step={0.05} value={minRes} onChange={(e) => setMinRes(e.target.value)} style={{ width: 60 }} /></Field>}
        </>}
      </div>
      <div className="row gap wrap">
        <Field label="Domains (boundaries never crossed)"><select value={domTable} onChange={(e) => { setDomTable(e.target.value); setDomField(''); setDomSel(null); }} data-testid="comp-domtable">
          <option value="">none</option>{original.map((t) => <option key={t} value={t}>{t}</option>)}</select></Field>
        {domTable && <Field label="Domain field"><select value={domField} onChange={(e) => { setDomField(e.target.value); setDomSel(null); }} data-testid="comp-domfield">
          <option value="">—</option>{domFields.map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>}
      </div>
      {domVals.length > 0 && (
        <div className="row gap wrap small" data-testid="comp-domvals">
          <span className="muted">Composite in:</span>
          {domVals.map((v) => (
            <label key={v.value}><input type="checkbox" checked={!domSel || domSel.has(v.value)} onChange={(e) => {
              const s = new Set(domSel ?? domVals.map((x) => x.value));
              if (e.target.checked) s.add(v.value); else s.delete(v.value);
              setDomSel(s.size === domVals.length ? null : s);
            }} /> {v.value} ({v.count})</label>))}
        </div>)}
      <h4>Weighting, gaps and detection limits</h4>
      <div className="row gap wrap">
        <Field label="Weighting"><select value={weighting} onChange={(e) => setWeighting(e.target.value)} data-testid="comp-weighting">
          <option value="length">Length</option><option value="length_density">Length × density (mass)</option></select></Field>
        {weighting === 'length_density' && <>
          <Field label="Density field"><select value={densField} onChange={(e) => setDensField(e.target.value)}><option value="">—</option>{numericFields.map((f) => <option key={f} value={f}>{f}</option>)}</select></Field>
          <Field label="Default density (t/m³)"><input type="number" min={0} step={0.01} value={densDefault} onChange={(e) => setDensDefault(e.target.value)} style={{ width: 70 }} /></Field>
        </>}
        <Field label="Minimum sampled fraction"><input type="number" min={0} max={1} step={0.05} value={minCov} onChange={(e) => setMinCov(e.target.value)} style={{ width: 60 }} data-testid="comp-mincov" /></Field>
        <Field label="Unsampled core"><select value={unsampled} onChange={(e) => setUnsampled(e.target.value)} data-testid="comp-unsampled">
          <option value="missing">Missing (no dilution)</option><option value="zero">Zero grade (dilution)</option></select></Field>
        <Field label="Below detection (<DL)"><select value={bdl} onChange={(e) => setBdl(e.target.value)} data-testid="comp-bdl">
          <option value="half">DL / 2</option><option value="dl">DL</option><option value="zero">0</option><option value="missing">Missing</option></select></Field>
        <label className="small"><input type="checkbox" checked={negBdl} onChange={(e) => setNegBdl(e.target.checked)} /> Negative values mean &lt;DL (−0.01 = &lt;0.01)</label>
      </div>
      {check && (check.errors.length > 0 || check.warnings.length > 0) && (
        <div className="small" data-testid="comp-check">
          {check.errors.map((e, i) => <div key={i} className="err-text">{e}</div>)}
          {check.warnings.map((w, i) => <div key={i} className="warn-text">{w}</div>)}
        </div>)}
    </Modal>
  );
}

/** Derived composite tables of a borehole dataset: parameters, accumulation balance, stale holes, rerun. */
export function CompositeTables({ ds }: { ds: Dataset }) {
  const st = useStore();
  const tables = tablesOf(ds);
  const comps = (ds.metadata.composites ?? {}) as Record<string, CompositeSummary>;
  const derived = Object.entries(tables).filter(([, t]) => t.derived);
  if (!derived.length) return null;
  return (
    <div data-testid="comp-tables">
      <h4>Composite tables</h4>
      {derived.map(([name, t]) => {
        const d = t.derived!;
        const p = d.parameters as Record<string, any>;
        const c = comps[name];
        return (
          <div key={name} className="card small" style={{ padding: 8, marginBottom: 6 }} data-testid={`comp-${name}`}>
            <div className="row gap"><strong>{name}</strong>
              <span className="muted">from {d.source_table}{d.domain_table ? ` · domains ${d.domain_table}.${d.domain_field}` : ''} · {p.method === 'length' ? `${p.length} m, ${String(p.residual).replace('_', ' ')}` : 'per domain'} · {p.weighting === 'length' ? 'length' : 'mass'}-weighted</span></div>
            {d.stale_holes.length > 0 && <div className="warn-text" data-testid={`comp-stale-${name}`}>Out of date for {d.stale_holes.join(', ')} (source edited after compositing) — run again.</div>}
            {c && <>
              <div>{c.composites} composites in {c.holes} holes{c.discarded_residual_m > 0 ? ` · ${fmtNum(c.discarded_residual_m, 2)} m residuals discarded` : ''}{c.skipped_holes.length ? ` · ${c.skipped_holes.length} hole(s) skipped` : ''}</div>
              <div style={{ overflowX: 'auto' }}>
              <table className="grid-table small">
                <thead><tr><th>Field</th><th title="Samples inside the composited runs">n</th><th title="Below detection">&lt;DL</th><th title="Samples set to the top-cut">Cap</th>
                  <th title="Weighted mean of the samples → of the composites">Mean samples → comp.</th>
                  <th title="Share of Σ grade × length of the samples not carried into composites (discarded residuals, low coverage)">Lost</th></tr></thead>
                <tbody>{Object.entries(c.summary).map(([f, s]) => (
                  <tr key={f} data-testid={`comp-sum-${name}-${f}`}><td>{f}</td><td className="num">{s.samples}</td><td className="num">{s.below_detection}</td><td className="num">{s.capped}</td>
                    <td className="num">{s.sample_weighted_mean == null ? '—' : fmtNum(s.sample_weighted_mean, 4)} → {s.composite_weighted_mean == null ? '—' : fmtNum(s.composite_weighted_mean, 4)}</td>
                    <td className="num">{(100 * Math.abs(s.accumulation_balance_relative) < 0.005 ? 0 : 100 * s.accumulation_balance_relative).toFixed(2)} %</td></tr>))}</tbody>
              </table>
              </div>
              {c.skipped_holes.map((s, i) => <div key={i} className="warn-text">{s}</div>)}
            </>}
            <button className="btn small" onClick={() => st.openDialog('bh-composite', { datasetId: ds.id, rerun: name })} data-testid={`comp-rerun-${name}`}>Run again…</button>
          </div>
        );
      })}
    </div>
  );
}
