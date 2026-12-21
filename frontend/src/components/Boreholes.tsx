import { BlockModelList } from './BlockModel';
import { CompositeTables } from './Compositing';
import { Download, Drill, FileUp, Loader2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { BhHoleDetail, BhHoleSummary, BhIssue, Dataset, InspectItem, UploadResult } from '../api/types';
import { refreshDatasets, zoomToDataset } from '../store/projectActions';
import { PALETTE, useStore } from '../store/store';
import { dipHint, guessColumn, guessRole, tableNameFromFile, type TableRole } from '../utils/bhColumns';
import { CrsPicker } from './CrsPicker';
import { downloadSvg } from './StructuralPanel';
import { curveTracks, useHoleCurves } from './WellLogs';
import { Field, Modal, downloadUrl, fmtNum } from './ui';

interface TableCfg { role: TableRole; table: string; map: Record<string, string>; fullCoverage: boolean; units: Record<string, string> }

const ROLE_FIELDS: Record<Exclude<TableRole, 'ignore'>, { key: string; label: string; required: boolean }[]> = {
  collar: [
    { key: 'hole_id', label: 'Hole ID', required: true }, { key: 'x', label: 'Easting (X)', required: true }, { key: 'y', label: 'Northing (Y)', required: true },
    { key: 'z', label: 'Elevation (Z)', required: true }, { key: 'total_depth', label: 'Total depth', required: false },
    { key: 'azimuth', label: 'Collar azimuth', required: false }, { key: 'dip', label: 'Collar dip', required: false },
  ],
  survey: [{ key: 'hole_id', label: 'Hole ID', required: true }, { key: 'depth', label: 'Depth', required: true }, { key: 'azimuth', label: 'Azimuth', required: true }, { key: 'dip', label: 'Dip', required: true }],
  interval: [{ key: 'hole_id', label: 'Hole ID', required: true }, { key: 'depth_from', label: 'From', required: true }, { key: 'depth_to', label: 'To', required: true }],
};

function initCfg(it: InspectItem): TableCfg {
  const cols = it.columns ?? [];
  const role = guessRole(it.file, cols);
  const map: Record<string, string> = {};
  if (role !== 'ignore') for (const f of ROLE_FIELDS[role]) { const g = guessColumn(cols, f.key as never); if (g) map[f.key] = g; }
  if (role === 'survey') { const d = guessColumn(cols, 'depth'); if (d) map.depth = d; }
  const units: Record<string, string> = {};
  for (const c of it.numeric_columns ?? []) if (/ppm/i.test(c)) units[c] = 'ppm'; else if (/ppb/i.test(c)) units[c] = 'ppb'; else if (/pct|%/i.test(c)) units[c] = '%';
  const table = tableNameFromFile(it.file);
  return { role, table, map, fullCoverage: /lith|geol|strat|unit/.test(table), units };
}

async function quantileClasses(ds: Dataset, field: string, n = 5): Promise<{ min: number; max: number; color: string }[] | null> {
  const page = await api.features(ds.id, { limit: 5000 });
  const v = page.features.map((f) => f.properties[field]).filter((x): x is number => typeof x === 'number').sort((a, b) => a - b);
  if (v.length < n) return null;
  const q = (p: number) => v[Math.min(v.length - 1, Math.floor(p * (v.length - 1)))];
  const ramp = ['#ffffb2', '#fecc5c', '#fd8d3c', '#f03b20', '#bd0026'];
  const edges = Array.from({ length: n + 1 }, (_, i) => q(i / n));
  return edges.slice(0, -1).map((e, i) => ({ min: e, max: edges[i + 1], color: ramp[i] }));
}

/** Add derived borehole layers with sensible default geological styling. */
export async function addBoreholeLayers(bh: Dataset) {
  const st = useStore.getState();
  const der = bh.metadata.derived as { collars: string; traces?: string; intervals: Record<string, string> };
  const get = async (id: string) => { const d = await api.getDataset(id); st.upsertDataset(d); return d; };
  const order: Dataset[] = [];
  if (der.traces) order.push(await get(der.traces));
  for (const id of Object.values(der.intervals)) order.push(await get(id));
  order.push(await get(der.collars));
  for (const d of order) {
    const l = st.addDatasetLayer(d);
    const role = d.metadata.role as string;
    const base = l.vectorStyle!;
    if (role === 'collars') st.updateLayer(l.id, { vectorStyle: { ...base, fill: '#ffffff', stroke: '#1d2a33', strokeWidth: 1.6, pointRadius: 4.5 } });
    else if (role === 'traces') st.updateLayer(l.id, { vectorStyle: { ...base, stroke: '#1d2a33', fill: '#1d2a33', strokeWidth: 1.2 } });
    else if (role === 'intervals') {
      const fields = (d.metadata.fields ?? []).filter((f) => !['hole_id', 'depth_from', 'depth_to', 'mid_x', 'mid_y', 'mid_z', 'tf_fid'].includes(f.name));
      const cat = fields.find((f) => f.type === 'string' && !/sample|id/i.test(f.name));
      const numf = fields.find((f) => f.type === 'real' || f.type === 'integer');
      if (cat && (!numf || /lith|geol|unit/i.test(d.name))) {
        const vals = await api.uniqueValues(d.id, cat.name);
        st.updateLayer(l.id, { vectorStyle: { ...base, mode: 'categorized', field: cat.name, strokeWidth: 6,
          categories: vals.filter((v) => v.value !== null).map((v, i) => ({ value: v.value as string, color: PALETTE[i % PALETTE.length], label: String(v.value) })) } });
      } else if (numf) {
        const classes = await quantileClasses(d, numf.name);
        st.updateLayer(l.id, { vectorStyle: { ...base, mode: classes ? 'graduated' : 'single', field: numf.name, strokeWidth: 6, ...(classes ? { classes } : {}) } });
      }
    }
  }
}

export function BoreholeImportWizard({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [up, setUp] = useState<UploadResult | null>(null);
  const [cfg, setCfg] = useState<Record<string, TableCfg>>({});
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState('Drillholes');
  const [crs, setCrs] = useState(st.project?.crs ?? '');
  const [depthUnits, setDepthUnits] = useState('m');
  const [elevUnits, setElevUnits] = useState('m');
  const [dipConv, setDipConv] = useState('');
  const [result, setResult] = useState<Dataset | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const doUpload = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      const r = await api.upload(files);
      const tables = r.items.filter((i) => i.kind === 'table');
      if (!tables.length) { st.toast('error', 'No delimited text tables found'); return; }
      setUp({ ...r, items: tables });
      setCfg(Object.fromEntries(tables.map((t) => [t.path, initCfg(t)])));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  const surveyItem = up?.items.find((i) => cfg[i.path]?.role === 'survey');
  const dipPreview = useMemo(() => {
    const it = surveyItem ?? up?.items.find((i) => cfg[i.path]?.role === 'collar');
    const col = it ? cfg[it.path]?.map.dip : undefined;
    return it && col ? dipHint((it.preview ?? []).map((r) => Number(r[col]))) : '';
  }, [up, cfg]);

  const run = async () => {
    if (!up || !st.project) return;
    const entries = up.items.map((i) => [i, cfg[i.path]] as const);
    const col = entries.filter(([, c]) => c.role === 'collar');
    if (col.length !== 1) { st.toast('warning', 'Exactly one collar table is required'); return; }
    if (entries.filter(([, c]) => c.role === 'survey').length > 1) { st.toast('warning', 'At most one survey table'); return; }
    if (!dipConv) { st.toast('warning', 'Choose the dip convention used in your files'); return; }
    if (!crs) { st.toast('warning', 'Choose the CRS of the collar coordinates'); return; }
    for (const [it, c] of entries) {
      if (c.role === 'ignore') continue;
      const miss = ROLE_FIELDS[c.role].filter((f) => f.required && !c.map[f.key]).map((f) => f.label);
      if (miss.length) { st.toast('warning', `${it.file}: map ${miss.join(', ')}`); return; }
    }
    const [ci, cc] = col[0];
    const sv = entries.find(([, c]) => c.role === 'survey');
    const body = {
      name, crs, depth_units: depthUnits, elevation_units: elevUnits, dip_convention: dipConv,
      collar: { path: ci.path, ...cc.map },
      survey: sv ? { path: sv[0].path, ...sv[1].map } : null,
      intervals: entries.filter(([, c]) => c.role === 'interval').map(([it, c]) => ({ path: it.path, table: c.table, ...c.map, full_coverage: c.fullCoverage, units: c.units })),
    };
    setBusy(true);
    try {
      const ds = await api.importBoreholes(st.project.id, up.upload_id, body);
      st.upsertDataset(ds);
      await addBoreholeLayers(ds);
      const collars = st.datasets[(ds.metadata.derived as { collars: string }).collars] ?? (await api.getDataset((ds.metadata.derived as { collars: string }).collars));
      zoomToDataset(collars);
      setResult(ds);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  const v = result?.metadata.validation as { counts: Record<string, number>; errors: number; issues: BhIssue[] } | undefined;
  return (
    <Modal title="Import drillholes (collar / survey / interval tables)" onClose={onClose} width={900} testId="bh-import"
      footer={result ? <button className="btn primary" onClick={() => { onClose(); st.togglePanel('boreholes', true); }} data-testid="bh-done">Open drillhole panel</button>
        : up ? <button className="btn primary" disabled={busy} onClick={run} data-testid="bh-run">{busy && <Loader2 size={14} className="spin" />} Import & desurvey</button> : undefined}>
      {!up && (
        <div className="dropzone" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void doUpload(Array.from(e.dataTransfer.files)); }}>
          {busy ? <Loader2 className="spin" size={28} /> : <FileUp size={28} />}
          <p>Drop the collar, survey and interval CSV files, or <button className="link" onClick={() => fileRef.current?.click()}>browse</button></p>
          <input ref={fileRef} type="file" multiple hidden accept=".csv,.txt,.tsv" data-testid="bh-files" onChange={(e) => void doUpload(Array.from(e.target.files ?? []))} />
        </div>
      )}
      {up && !result && (
        <div>
          <div className="row gap top">
            <Field label="Dataset name"><input value={name} onChange={(e) => setName(e.target.value)} data-testid="bh-name" /></Field>
            <Field label="Depth units"><select value={depthUnits} onChange={(e) => setDepthUnits(e.target.value)}><option value="m">metres</option><option value="ft">feet</option></select></Field>
            <Field label="Elevation units"><select value={elevUnits} onChange={(e) => setElevUnits(e.target.value)}><option value="m">metres</option><option value="ft">feet</option></select></Field>
            <Field label="Dip convention in the files" hint={dipPreview || undefined}>
              <select value={dipConv} onChange={(e) => setDipConv(e.target.value)} data-testid="bh-dip">
                <option value="">— choose —</option>
                <option value="negative_down">negative = downward (e.g. −60)</option>
                <option value="positive_down">positive = downward (e.g. 60)</option>
                <option value="inclination_from_vertical">inclination from vertical (0 = down)</option>
              </select>
            </Field>
          </div>
          <Field label="CRS of collar coordinates (projected, metres)"><CrsPicker value={crs} onChange={setCrs} /></Field>
          {up.items.map((it) => {
            const c = cfg[it.path];
            const setC = (p: Partial<TableCfg>) => setCfg({ ...cfg, [it.path]: { ...c, ...p } });
            return (
              <div key={it.path} className="bh-table" data-testid={`bh-table-${it.file}`}>
                <div className="row gap">
                  <strong className="bh-file">{it.file}</strong>
                  <Field label="Role"><select value={c.role} onChange={(e) => {
                    const role = e.target.value as TableRole;
                    const map: Record<string, string> = {};
                    if (role !== 'ignore') for (const f of ROLE_FIELDS[role]) { const g = guessColumn(it.columns ?? [], f.key as never); if (g) map[f.key] = g; }
                    setC({ role, map });
                  }}><option value="collar">collar</option><option value="survey">survey</option><option value="interval">interval table</option><option value="ignore">ignore</option></select></Field>
                  {c.role === 'interval' && <Field label="Table name"><input value={c.table} onChange={(e) => setC({ table: e.target.value.replace(/[^A-Za-z0-9_]/g, '_') })} /></Field>}
                  {c.role === 'interval' && <label className="check small"><input type="checkbox" checked={c.fullCoverage} onChange={(e) => setC({ fullCoverage: e.target.checked })} /> must cover the whole hole (report gaps as warnings)</label>}
                </div>
                {c.role !== 'ignore' && (
                  <div className="row gap wrap">
                    {ROLE_FIELDS[c.role].map((f) => (
                      <Field key={f.key} label={`${f.label}${f.required ? ' *' : ''}`}>
                        <select value={c.map[f.key] ?? ''} onChange={(e) => setC({ map: { ...c.map, [f.key]: e.target.value } })}>
                          <option value="">—</option>{(it.columns ?? []).map((col) => <option key={col}>{col}</option>)}
                        </select>
                      </Field>
                    ))}
                  </div>
                )}
                {c.role === 'interval' && !!(it.numeric_columns ?? []).length && (
                  <div className="row gap wrap small">
                    {(it.numeric_columns ?? []).filter((n) => n !== c.map.depth_from && n !== c.map.depth_to).map((n) => (
                      <label key={n} className="check">{n} unit <input style={{ width: 60 }} value={c.units[n] ?? ''} onChange={(e) => setC({ units: { ...c.units, [n]: e.target.value } })} /></label>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {result && v && (
        <div data-testid="bh-summary">
          <div className="ok-box">Imported <strong>{String(result.metadata.holes)}</strong> holes, desurveyed by minimum curvature. Derived map layers were added.</div>
          <div className={v.errors ? 'err-box small' : 'ok-box small'}>{v.errors} validation error(s) · {Object.entries(v.counts).map(([k, n]) => `${k} ${n}`).join(' · ')}</div>
          <IssueTable issues={v.issues.slice(0, 50)} />
        </div>
      )}
    </Modal>
  );
}

function IssueTable({ issues, onHole }: { issues: BhIssue[]; onHole?: (h: string) => void }) {
  if (!issues.length) return <p className="muted small">No issues.</p>;
  return (
    <table className="grid small"><thead><tr><th>Level</th><th>Rule</th><th>Table</th><th>Hole</th><th>Message</th></tr></thead>
      <tbody>{issues.map((i, k) => (
        <tr key={k} className={i.level === 'error' ? 'err-row' : ''} onClick={() => i.hole_id && onHole?.(i.hole_id)} style={{ cursor: onHole && i.hole_id ? 'pointer' : undefined }}>
          <td className={i.level === 'error' ? 'err-text' : i.level === 'warning' ? 'warn-text' : 'muted'}>{i.level}</td><td>{i.rule}</td><td>{i.table ?? ''}</td><td>{i.hole_id ?? ''}</td><td>{i.message}</td>
        </tr>
      ))}</tbody></table>
  );
}

export function BoreholesPanel() {
  const st = useStore();
  const sets = Object.values(st.datasets).filter((d) => d.kind === 'boreholes');
  const [sid, setSid] = useState<string | undefined>(sets[0]?.id);
  const [holes, setHoles] = useState<BhHoleSummary[]>([]);
  const [tab, setTab] = useState<'holes' | 'qc'>('holes');
  const ds = sets.find((d) => d.id === sid) ?? sets[0];
  useEffect(() => { if (ds) api.holes(ds.id).then(setHoles).catch((e) => st.toast('error', e.message)); }, [ds?.id, ds?.metadata.edits]);
  const v = ds?.metadata.validation as { issues: BhIssue[]; counts: Record<string, number>; errors: number } | undefined;
  const open = (h: string) => ds && st.openDialog('bh-log', { datasetId: ds.id, holeId: h });
  const conv = ds?.metadata.conventions as Record<string, string> | undefined;
  return (
    <div className="panel side-panel" data-testid="bh-panel">
      <div className="panel-head"><span><Drill size={14} /> Drillholes</span><button className="icon-btn" onClick={() => st.togglePanel('boreholes', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {!sets.length && <><p className="muted small">No drillhole datasets.</p><button className="btn" onClick={() => st.openDialog('bh-import')}>Import drillholes…</button></>}
        {ds && (
          <>
            <div className="row gap">
              <Field label="Dataset"><select value={ds.id} onChange={(e) => setSid(e.target.value)}>{sets.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
              <button className="btn small" onClick={() => downloadUrl(api.bhExportUrl(ds.id))} title="Canonical tables (m, dip positive down) and desurveyed traces"><Download size={13} /> ZIP</button>
            </div>
            {ds.data_status === 'corrected' && <div className="small warn-text" data-testid="bh-corrected">Corrected after import: {(ds.metadata.edits as { count: number } | undefined)?.count ?? 0} edit(s); originals unchanged.</div>}
            {conv && <div className="small muted">{ds.crs.code} · stored in {conv.stored_units}; source dip convention: {conv.dip_convention_source}; azimuth ref.: {conv.azimuth_reference}; {conv.desurvey?.replace('_', ' ')}</div>}
            <div className="tabs"><button className={`tab ${tab === 'holes' ? 'active' : ''}`} onClick={() => setTab('holes')}>Holes ({holes.length})</button>
              <button className={`tab ${tab === 'qc' ? 'active' : ''}`} onClick={() => setTab('qc')} data-testid="bh-qc-tab">Validation ({v?.errors ?? 0} errors)</button></div>
            {tab === 'holes' && (
              <table className="grid small" data-testid="bh-holes"><thead><tr><th>Hole</th><th>TD (m)</th><th>RL</th><th>Issues</th></tr></thead>
                <tbody>{holes.map((h) => (
                  <tr key={h.hole_id} onClick={() => open(h.hole_id)} style={{ cursor: 'pointer' }} data-testid={`bh-hole-${h.hole_id}`}>
                    <td>{h.hole_id}</td><td className="num">{fmtNum(h.total_depth, 1)}</td><td className="num">{fmtNum(h.z, 1)}</td>
                    <td>{h.issues.error ? <span className="err-text">{h.issues.error} err </span> : null}{h.issues.warning ? <span className="warn-text">{h.issues.warning} warn</span> : null}{!h.issues.error && !h.issues.warning ? <span className="ok-text">ok</span> : null}</td>
                  </tr>
                ))}</tbody></table>
            )}
            {tab === 'qc' && v && <IssueTable issues={v.issues.filter((i) => i.level !== 'info')} onHole={open} />}
            <div className="row gap wrap">
              <button className="btn small" onClick={() => st.openDialog('las-import', { datasetId: ds.id })} data-testid="bh-las-import">Import downhole logs (LAS / DLIS)…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-edit', { datasetId: ds.id, holeId: null })} data-testid="bh-add-hole">Add hole…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-bulk', { datasetId: ds.id })} data-testid="bh-bulk">Bulk edit…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-history', { datasetId: ds.id })} data-testid="bh-history">Edit history…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-composite', { datasetId: ds.id })} data-testid="bh-composite">Composite…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-stats', { datasetId: ds.id })} data-testid="bh-stats">Statistics…</button>
              <button className="btn small" onClick={() => st.openDialog('bh-vario', { datasetId: ds.id })} data-testid="bh-vario">Variography…</button>
              <button className="btn small" onClick={() => st.openDialog('bm-krige', { datasetId: ds.id })} data-testid="bh-krige">Block model…</button>
              <button className="btn small" onClick={() => st.openDialog('bm-ik', { datasetId: ds.id })} data-testid="bh-ik">Indicator kriging…</button>
              <button className="btn small" onClick={() => st.openDialog('coreg', { datasetId: ds.id })} data-testid="bh-coreg">Coregionalisation…</button>
              <button className="btn small" onClick={() => st.openDialog('bm-cok', { datasetId: ds.id })} data-testid="bh-cok">Co-kriging…</button>
            </div>
            <CompositeTables ds={ds} />
            <BlockModelList ds={ds} />
            {Object.entries((ds.metadata.logs ?? {}) as Record<string, { curves: string[]; files: { hole_id: string }[] }>).map(([name, ls]) => (
              <div key={name} className="row gap small" data-testid={`bh-logset-${name}`}>
                <span><strong>{name}</strong>: {ls.curves.join(', ')} · {ls.files.length} hole(s)</span>
                <button className="btn small" onClick={async () => {
                  if (!confirm(`Delete log set "${name}" (curves and stored LAS originals)?`)) return;
                  try { await api.bhLogsDelete(ds.id, name); await refreshDatasets(); } catch (e) { st.toast('error', (e as Error).message); }
                }}>Delete</button>
              </div>
            ))}
            <button className="btn small" onClick={() => {
              const der = ds.metadata.derived as { collars: string };
              const c = st.datasets[der.collars];
              if (c) zoomToDataset(c);
            }}>Zoom to collars</button>
          </>
        )}
      </div>
    </div>
  );
}

const TRACK_W = 120;

export function LogViewer({ payload, onClose }: { payload: { datasetId: string; holeId: string }; onClose: () => void }) {
  const st = useStore();
  const [h, setH] = useState<BhHoleDetail | null>(null);
  const [fieldSel, setFieldSel] = useState<Record<string, string>>({});
  const [logScale, setLogScale] = useState<Record<string, boolean>>({});
  const svgRef = useRef<SVGSVGElement>(null);
  const curves = useHoleCurves(payload.datasetId, payload.holeId, true);
  const [curveLog, setCurveLog] = useState<Record<number, boolean>>({});
  useEffect(() => {
    api.hole(payload.datasetId, payload.holeId).then((d) => {
      setH(d);
      const sel: Record<string, string> = {};
      for (const [t, info] of Object.entries(d.tables)) {
        const cat = info.fields.find((f) => f.type === 'string' && !/sample|id/i.test(f.name));
        // composite tables start with bookkeeping fields (length, coverage, sample count): show the first grade instead
        const num = info.fields.find((f) => (f.type === 'real' || f.type === 'integer')
          && !((info as { derived?: unknown }).derived && (f.name === 'length' || f.name === 'n_samples' || f.name.endsWith('_cov'))));
        sel[t] = (/lith|geol|unit/i.test(t) ? cat ?? num : num ?? cat)?.name ?? '';
      }
      setFieldSel(sel);
      setLogScale(Object.fromEntries(Object.entries(d.tables).map(([t, info]) => {
        const src = (info as { derived?: { source_table?: string } }).derived?.source_table ?? t;
        return [t, /assay|geochem/i.test(src)];
      })));
    }).catch((e) => st.toast('error', e.message));
  }, [payload.holeId]);
  if (!h) return <Modal title={`Drillhole ${payload.holeId}`} onClose={onClose}><p className="muted">Loading…</p></Modal>;
  const td = h.collar.total_depth;
  const pxm = Math.max(1.5, Math.min(6, 640 / td));
  const top = 58;
  const H = top + td * pxm + 20;
  const tables = Object.keys(h.tables);
  const cw = curves.length * 124;
  const W = 70 + (tables.length + 1) * (TRACK_W + 14) + cw;
  const y = (md: number) => top + md * pxm;
  const tick = td > 300 ? 50 : td > 120 ? 20 : 10;
  const tracks = tables.map((t, ti) => {
    const x0 = 70 + ti * (TRACK_W + 14);
    const f = fieldSel[t];
    const info = h.tables[t].fields.find((x) => x.name === f);
    const rows = h.intervals[t] ?? [];
    const numeric = info && (info.type === 'real' || info.type === 'integer');
    const els: React.ReactElement[] = [];
    if (numeric) {
      const vals = rows.map((r) => Number(r.properties[f])).filter((v) => Number.isFinite(v));
      const ls = logScale[t] && vals.every((v) => v > 0);
      const mx = Math.max(...vals, 1e-9);
      const mn = ls ? Math.min(...vals) : 0;
      const sx = (v: number) => (ls ? (Math.log10(v) - Math.log10(mn)) / Math.max(1e-9, Math.log10(mx) - Math.log10(mn)) : v / mx) * (TRACK_W - 4);
      rows.forEach((r, k) => {
        const v = Number(r.properties[f]);
        if (!Number.isFinite(v)) return;
        els.push(<rect key={k} x={x0} y={y(r.from)} width={Math.max(0.5, sx(v))} height={Math.max(0.6, (r.to - r.from) * pxm)} fill="#d9480f"><title>{`${r.from}–${r.to} m: ${f} = ${v} ${info?.unit ?? ''}`}</title></rect>);
      });
      els.push(<text key="ax" x={x0} y={top - 4} fontSize={8} fill="#555">{ls ? `${fmtNum(mn)}–${fmtNum(mx)} (log)` : `0–${fmtNum(mx)}`} {info?.unit ?? ''}</text>);
    } else {
      const vals = [...new Set(rows.map((r) => String(r.properties[f] ?? '')))];
      rows.forEach((r, k) => {
        const val = String(r.properties[f] ?? '');
        const hgt = (r.to - r.from) * pxm;
        els.push(<g key={k}><rect x={x0} y={y(r.from)} width={TRACK_W} height={Math.max(0.6, hgt)} fill={PALETTE[vals.indexOf(val) % PALETTE.length]} fillOpacity={0.75} stroke="#fff" strokeWidth={0.4}><title>{`${r.from}–${r.to} m: ${val}`}</title></rect>
          {hgt > 11 && <text x={x0 + 4} y={y(r.from) + Math.min(hgt / 2 + 3, 12)} fontSize={9}>{val}</text>}</g>);
      });
    }
    // overlaps and gaps from validation, drawn on the track
    for (const iss of h.issues.filter((i) => i.table === t && (i.rule === 'overlap' || i.rule === 'gap') && i.from !== undefined && i.to !== undefined)) {
      els.push(<rect key={`i${iss.from}-${iss.rule}`} x={x0 - 3} y={y(iss.from!)} width={3} height={Math.max(1, (iss.to! - iss.from!) * pxm)} fill={iss.rule === 'overlap' ? '#c92a2a' : '#e8a400'}><title>{iss.message}</title></rect>);
    }
    return (
      <g key={t}>
        <text x={x0} y={32} fontSize={11} fontWeight={700}>{t}</text>
        <text x={x0} y={44} fontSize={9} fill="#555">{f}</text>
        <rect x={x0} y={top} width={TRACK_W} height={td * pxm} fill="none" stroke="#bbb" strokeWidth={0.6} />
        {els}
      </g>
    );
  });
  const ct = curveTracks(curves, 70 + tables.length * (TRACK_W + 14), top, td, y, curveLog);
  const sx0 = 70 + tables.length * (TRACK_W + 14) + ct.width;
  return (
    <Modal title={`Drillhole ${h.hole_id}`} onClose={onClose} width={Math.min(1200, W + 60)} testId="bh-log">
      <div className="row gap wrap small">
        <span>Collar E {fmtNum(h.collar.x, 2)} · N {fmtNum(h.collar.y, 2)} · RL {fmtNum(h.collar.z, 2)} · TD {fmtNum(td, 1)} m</span>
        {tables.map((t) => (
          <label key={t} className="check">{t}: <select value={fieldSel[t]} onChange={(e) => setFieldSel({ ...fieldSel, [t]: e.target.value })}>{h.tables[t].fields.map((f) => <option key={f.name}>{f.name}</option>)}</select>
            <input type="checkbox" checked={!!logScale[t]} onChange={(e) => setLogScale({ ...logScale, [t]: e.target.checked })} /> log</label>
        ))}
        {curves.map((c) => (
          <label key={c.id} className="check">{c.mnemonic}: <input type="checkbox" checked={curveLog[c.id] ?? (c.min !== null && c.min > 0 && (c.max ?? 0) / c.min > 100)}
            onChange={(e) => setCurveLog({ ...curveLog, [c.id]: e.target.checked })} /> log</label>
        ))}
        <button className="btn small" onClick={() => downloadSvg(svgRef.current, `log_${h.hole_id}.svg`)}><Download size={13} /> SVG</button>
        <button className="btn small" onClick={() => st.openDialog('bh-edit', { datasetId: payload.datasetId, holeId: h.hole_id })} data-testid="bh-edit-open">Edit hole…</button>
        {!!h.revision && <span className="muted">corrected (revision {h.revision})</span>}
      </div>
      <div className="log-scroll">
        <svg ref={svgRef} width={W} height={H} fontFamily="Inter, Arial, sans-serif" data-testid="bh-log-svg">
          <rect width={W} height={H} fill="#fff" />
          <text x={6} y={15} fontSize={12} fontWeight={700}>{`${h.hole_id} · TD ${fmtNum(td, 1)} m · RL ${fmtNum(h.collar.z, 1)} m`}</text>
          <text x={6} y={44} fontSize={9} fill="#555">MD (m)</text>
          {Array.from({ length: Math.floor(td / tick) + 1 }, (_, i) => i * tick).map((m) => (
            <g key={m}><line x1={52} x2={62} y1={y(m)} y2={y(m)} stroke="#333" strokeWidth={0.7} /><text x={48} y={y(m) + 3} fontSize={9} textAnchor="end">{m}</text></g>
          ))}
          <line x1={62} x2={62} y1={top} y2={y(td)} stroke="#333" />
          {tracks}
          {ct.els}
          <text x={sx0} y={32} fontSize={11} fontWeight={700}>survey</text>
          <text x={sx0} y={44} fontSize={9} fill="#555">azimuth / dip (+down)</text>
          {h.surveys.map((s, k) => <text key={k} x={sx0} y={y(s.depth) + 3} fontSize={8.5}>{`${fmtNum(s.azimuth, 1)}° / ${fmtNum(s.dip, 1)}°`}</text>)}
        </svg>
      </div>
      {!!h.issues.length && <IssueTable issues={h.issues} />}
      {h.trace?.warnings?.length ? <div className="small muted">Desurvey: {h.trace.warnings.join(' ')}</div> : null}
    </Modal>
  );
}
