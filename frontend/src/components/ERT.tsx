import { Download, Eye, FileDown, FileUp, Layers, Loader2, Play, X, Zap } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactElement } from 'react';
import { api } from '../api/client';
import type { Dataset, ErtModel, ErtPseudo, InspectItem } from '../api/types';
import { addDatasetsAsLayers } from '../store/projectActions';
import { useStore } from '../store/store';
import { diverging, logPos, logTicks, rgb, robustRange, turbo } from '../utils/colormap';
import { ticks } from '../utils/sectionGeom';
import { trackJob } from './ProcessingPanel';
import { Ert3DSection } from './ERT3D';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, downloadUrl, fmtNum } from './ui';

/* ------------------------------------------------------------------ import */

export function ErtImportDialog({ payload, onClose }: { payload: { uploadId?: string; item?: InspectItem } | null; onClose: () => void }) {
  const st = useStore();
  const [up, setUp] = useState<{ uploadId: string; item: InspectItem } | null>(payload?.uploadId && payload.item ? { uploadId: payload.uploadId, item: payload.item } : null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const rasters = Object.values(st.datasets).filter((d) => d.kind === 'raster' && !d.metadata.geophysics && !/hillshade|slope|aspect/i.test(d.name));
  const [f, setF] = useState({
    name: payload?.item?.file?.replace(/\.[^.]+$/, '') ?? '', crs: st.project?.crs ?? '', e0: '', n0: '', mode: 'azimuth' as 'azimuth' | 'end', az: '', e1: '', n1: '',
    elevation: (payload?.item?.has_topography ? 'file' : 'dem') as 'file' | 'dem' | 'flat', dem: rasters[0]?.id ?? '', ipUnits: 'mV/V',
  });
  const pickFile = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      const r = await api.upload(files);
      const it = r.items.find((x) => x.kind === 'ert');
      if (!it) { st.toast('error', r.errors.map((e) => `${e.file}: ${e.error}`).join('\n') || 'No resistivity data file (.ohm/.dat) found'); return; }
      setUp({ uploadId: r.upload_id, item: it });
      setF((p) => ({ ...p, name: p.name || it.file.replace(/\.[^.]+$/, ''), elevation: it.has_topography ? 'file' : p.elevation }));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const submit = async () => {
    if (!st.project || !up) return;
    const num = (v: string) => Number(v);
    if (![f.e0, f.n0].every((v) => v !== '' && Number.isFinite(num(v)))) { st.toast('warning', 'Give the easting/northing of the first electrode position (x = 0)'); return; }
    const body: Record<string, unknown> = { name: f.name || up.item.file, path: up.item.path, format: 'unified', crs: f.crs, line_start: [num(f.e0), num(f.n0)],
      elevation: f.elevation, ip_units: f.ipUnits };
    if (f.mode === 'azimuth') body.azimuth = num(f.az); else body.line_end = [num(f.e1), num(f.n1)];
    if (f.elevation === 'dem') body.dem_id = f.dem;
    setBusy(true);
    try {
      const ds = await api.importErt(st.project.id, up.uploadId, body);
      st.upsertDataset(ds);
      const em = (ds.metadata.ert ?? {}) as Record<string, any>;
      const el = em.electrodes_layer as string | undefined;
      if (el) addDatasetsAsLayers([await api.getDataset(el)]);
      for (const n of (em.import_notes as string[] | undefined) ?? []) st.toast('info', n);
      st.toast('success', `${ds.name}: ${em.n_electrodes} electrodes, ${em.n_data} quadripoles`);
      st.togglePanel('ert', true);
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title="Import resistivity / IP line" onClose={onClose} width={640} testId="ert-import"
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" onClick={submit} disabled={busy || !up} data-testid="ert-import-btn">{busy ? <Loader2 size={14} className="spin" /> : null} Import</button></>}>
      {!up ? (
        <div className="dropzone">
          {busy ? <Loader2 className="spin" size={26} /> : <FileUp size={26} />}
          <p>Choose a data file in the unified format (pyGIMLi/BERT <code>.ohm</code> / <code>.dat</code>): electrode block (x z) and data block (a b m n r [ip err]).</p>
          <button className="btn" onClick={() => fileRef.current?.click()}>Browse…</button>
          <input ref={fileRef} type="file" hidden onChange={(e) => void pickFile(Array.from(e.target.files ?? []))} data-testid="ert-file" />
        </div>
      ) : (
        <>
          <div className="box small">{up.item.file}: <strong>{up.item.n_electrodes}</strong> electrodes, <strong>{up.item.n_data}</strong> quadripoles, along-line x {fmtNum(up.item.x_range?.[0], 1)}–{fmtNum(up.item.x_range?.[1], 1)} m{up.item.has_topography ? ', elevations in the file' : ', no elevations in the file'}.</div>
          <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} data-testid="ert-name" /></Field>
          <p className="small muted">Georeferencing: the file gives distances along the line. State where x = 0 is and the line direction; nothing is guessed.</p>
          <div className="row gap">
            <Field label="CRS (projected)"><input value={f.crs} onChange={(e) => setF({ ...f, crs: e.target.value })} data-testid="ert-crs" /></Field>
            <Field label="Easting of x = 0"><input type="number" value={f.e0} onChange={(e) => setF({ ...f, e0: e.target.value })} data-testid="ert-e0" /></Field>
            <Field label="Northing of x = 0"><input type="number" value={f.n0} onChange={(e) => setF({ ...f, n0: e.target.value })} data-testid="ert-n0" /></Field>
          </div>
          <div className="row gap">
            <Field label="Direction of +x"><select value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value as 'azimuth' | 'end' })}><option value="azimuth">Grid azimuth</option><option value="end">Second point on the line</option></select></Field>
            {f.mode === 'azimuth' ? <Field label="Azimuth (°, grid)"><input type="number" value={f.az} onChange={(e) => setF({ ...f, az: e.target.value })} data-testid="ert-az" /></Field> : (
              <><Field label="Easting"><input type="number" value={f.e1} onChange={(e) => setF({ ...f, e1: e.target.value })} /></Field>
                <Field label="Northing"><input type="number" value={f.n1} onChange={(e) => setF({ ...f, n1: e.target.value })} /></Field></>
            )}
          </div>
          <div className="row gap">
            <Field label="Electrode elevations"><select value={f.elevation} onChange={(e) => setF({ ...f, elevation: e.target.value as typeof f.elevation })} data-testid="ert-elev">
              <option value="file" disabled={!up.item.has_topography}>From the file</option><option value="dem">Sample a DEM</option><option value="flat">Flat (no topography)</option></select></Field>
            {f.elevation === 'dem' && <Field label="DEM"><select value={f.dem} onChange={(e) => setF({ ...f, dem: e.target.value })}>{rasters.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>}
            <Field label="IP units"><select value={f.ipUnits} onChange={(e) => setF({ ...f, ipUnits: e.target.value })}><option>mV/V</option><option value="percent">%</option><option value="ms">ms (integral)</option></select></Field>
          </div>
        </>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ panel */

export function ErtPanel() {
  const st = useStore();
  const surveys = Object.values(st.datasets).filter((d) => d.kind === 'ert');
  const models = Object.values(st.datasets).filter((d) => d.kind === 'ert_model');
  const [sid, setSid] = useState<string | undefined>(surveys[0]?.id);
  const ds = surveys.find((d) => d.id === sid) ?? surveys[0];
  const e = ds?.metadata.ert as Record<string, any> | undefined;
  const [busy, setBusy] = useState(false);
  const [qp, setQp] = useState({ max_recip_pct: 5, rhoa_min: 0.1, rhoa_max: 1e6 });
  const [ip, setIp] = useState({ rel: 3, iters: 15, cell: '', depth: '', exclude: true, invertIp: true, reg: 'smooth', doi: false, doiFactor: 10 });
  useEffect(() => { setIp((p) => ({ ...p, exclude: !!e?.qc })); }, [ds?.id, !!e?.qc]);
  const others = surveys.filter((d) => d.id !== ds?.id);
  const [tl, setTl] = useState({ monitor: '', method: 'difference', repeat: 1 });
  const monitor = others.find((d) => d.id === tl.monitor) ?? others[0];
  const runTl = async () => {
    if (!ds || !monitor || !st.project) return;
    const params: Record<string, unknown> = { method: tl.method, rel_error: ip.rel / 100, change_rel_error: tl.repeat / 100, max_iter: ip.iters, exclude_flagged: ip.exclude };
    if (ip.cell) params.cell_size = Number(ip.cell);
    if (ip.depth) params.depth = Number(ip.depth);
    const inputs = { baseline: ds.id, monitor: monitor.id };
    setBusy(true);
    try {
      const v = await api.validateJob(st.project.id, 'resistivity.timelapse', inputs, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      const r = await api.submitJob(st.project.id, 'resistivity.timelapse', inputs, params);
      trackJob(r.id);
      st.toast('info', 'Time-lapse inversion queued — progress in the processing panel');
    } catch (err) { st.toast('error', (err as Error).message); } finally { setBusy(false); }
  };

  const runQc = async () => {
    if (!ds) return;
    setBusy(true);
    try {
      const r = await api.ertQc(ds.id, qp);
      st.upsertDataset(await api.getDataset(ds.id));
      st.toast(r.n_flagged ? 'warning' : 'success', `QC: ${r.n_flagged} of ${r.n_data} flagged`);
    } catch (err) { st.toast('error', (err as Error).message); } finally { setBusy(false); }
  };
  const runInv = async () => {
    if (!ds || !st.project) return;
    const params: Record<string, unknown> = { rel_error: ip.rel / 100, max_iter: ip.iters, exclude_flagged: ip.exclude, invert_ip: ip.invertIp,
      regularisation: ip.reg, doi: ip.doi, doi_factor: ip.doiFactor };
    if (ip.cell) params.cell_size = Number(ip.cell);
    if (ip.depth) params.depth = Number(ip.depth);
    setBusy(true);
    try {
      const v = await api.validateJob(st.project.id, 'resistivity.invert', { survey: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      const r = await api.submitJob(st.project.id, 'resistivity.invert', { survey: ds.id }, params);
      trackJob(r.id);
      st.toast('info', 'Inversion queued — progress in the processing panel');
    } catch (err) { st.toast('error', (err as Error).message); } finally { setBusy(false); }
  };
  const qc = e?.qc as Record<string, any> | undefined;
  return (
    <div className="panel side-panel" data-testid="ert-panel">
      <div className="panel-head"><span><Zap size={14} /> Resistivity / IP</span><button className="icon-btn" onClick={() => st.togglePanel('ert', false)}><X size={14} /></button></div>
      <div className="panel-body">
        <button className="btn" onClick={() => st.openDialog('ert-import', null)} data-testid="ert-open-import"><FileUp size={13} /> Import line…</button>
        {!ds && <p className="muted small">No resistivity/IP survey in this project.</p>}
        {ds && e && (
          <>
            <Field label="Survey"><select value={ds.id} onChange={(x) => setSid(x.target.value)} data-testid="ert-dataset">{surveys.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
            <div className="box small" data-testid="ert-meta">
              <div>{e.n_electrodes} electrodes × {fmtNum(e.spacing_m, 2)} m ({fmtNum(e.length_m, 0)} m) · {e.n_data} quadripoles · <span className="badge">{ds.data_status}</span></div>
              <div className="muted">{Object.entries(e.arrays ?? {}).map(([k, v]) => `${k}: ${v}`).join(' · ')}{e.has_ip ? ' · IP' : ''}</div>
              <div className="muted">x = 0 at {fmtNum(e.line?.start?.[0], 1)} E / {fmtNum(e.line?.start?.[1], 1)} N, azimuth {fmtNum(e.line?.azimuth_grid_deg, 2)}° · elevations: {e.line?.elevation} · {ds.crs?.name}</div>
              <button className="btn small" onClick={() => st.openDialog('ert-view', { surveyId: ds.id })} data-testid="ert-pseudo-btn"><Eye size={13} /> Pseudosection</button>
            </div>
            <h4>Quality control</h4>
            <div className="row gap wrap">
              <Field label="Max reciprocal error (%)"><input type="number" value={qp.max_recip_pct} onChange={(x) => setQp({ ...qp, max_recip_pct: +x.target.value })} style={{ width: 70 }} /></Field>
              <Field label="ρa min"><input type="number" value={qp.rhoa_min} onChange={(x) => setQp({ ...qp, rhoa_min: +x.target.value })} style={{ width: 70 }} /></Field>
              <Field label="ρa max"><input type="number" value={qp.rhoa_max} onChange={(x) => setQp({ ...qp, rhoa_max: +x.target.value })} style={{ width: 90 }} /></Field>
            </div>
            <button className="btn" onClick={runQc} disabled={busy} data-testid="ert-run-qc"><Play size={13} /> Run QC</button>
            {qc && (
              <table className="kv small" data-testid="ert-qc"><tbody>
                <tr><th>Flagged</th><td><strong>{qc.n_flagged}</strong> of {qc.n_data}</td></tr>
                {Object.entries(qc.counts ?? {}).map(([k, v]) => <tr key={k}><th>{k.replace(/_/g, ' ')}</th><td>{String(v)}</td></tr>)}
                <tr><th>Reciprocal pairs</th><td>{qc.n_with_reciprocal}{qc.reciprocal_error_median_pct != null ? ` · median ${fmtNum(qc.reciprocal_error_median_pct, 2)} %, p95 ${fmtNum(qc.reciprocal_error_p95_pct, 2)} %` : ''}</td></tr>
              </tbody></table>
            )}
            <h4>Inversion (SimPEG, 2.5-D)</h4>
            <div className="row gap wrap">
              <Field label="Data error (%)"><input type="number" value={ip.rel} onChange={(x) => setIp({ ...ip, rel: +x.target.value })} style={{ width: 60 }} data-testid="ert-rel" /></Field>
              <Field label="Iterations"><input type="number" value={ip.iters} onChange={(x) => setIp({ ...ip, iters: +x.target.value })} style={{ width: 60 }} /></Field>
              <Field label="Cell (m)"><input type="number" placeholder={fmtNum((e.spacing_m ?? 2) / 2, 2)} value={ip.cell} onChange={(x) => setIp({ ...ip, cell: x.target.value })} style={{ width: 60 }} /></Field>
              <Field label="Depth (m)"><input type="number" placeholder="auto" value={ip.depth} onChange={(x) => setIp({ ...ip, depth: x.target.value })} style={{ width: 60 }} /></Field>
            </div>
            <label className="check small"><input type="checkbox" checked={ip.exclude} onChange={(x) => setIp({ ...ip, exclude: x.target.checked })} /> Exclude QC-flagged data</label>
            <div className="row gap wrap">
              <Field label="Model"><select value={ip.reg} onChange={(x) => setIp({ ...ip, reg: x.target.value })} data-testid="ert-reg">
                <option value="smooth">Smooth (L2)</option><option value="blocky">Blocky (L1 on gradients, IRLS)</option></select></Field>
              <label className="check small"><input type="checkbox" checked={ip.doi} onChange={(x) => setIp({ ...ip, doi: x.target.checked })} data-testid="ert-doi" /> Depth of investigation (2 more inversions)</label>
              {ip.doi && <Field label="Reference factor"><input type="number" min={2} max={100} value={ip.doiFactor} onChange={(x) => setIp({ ...ip, doiFactor: +x.target.value })} style={{ width: 60 }} data-testid="ert-doi-factor" /></Field>}
            </div>
            {e.has_ip && <label className="check small"><input type="checkbox" checked={ip.invertIp} onChange={(x) => setIp({ ...ip, invertIp: x.target.checked })} /> Invert IP (chargeability)</label>}
            <button className="btn primary" onClick={runInv} disabled={busy} data-testid="ert-invert"><Layers size={13} /> Invert</button>
            {!!others.length && (
              <>
                <h4>Time-lapse (this survey as the baseline)</h4>
                <div className="row gap wrap">
                  <Field label="Monitor survey"><select value={monitor?.id ?? ''} onChange={(x) => setTl({ ...tl, monitor: x.target.value })} data-testid="ert-tl-monitor">
                    {others.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
                  <Field label="Method"><select value={tl.method} onChange={(x) => setTl({ ...tl, method: x.target.value })} data-testid="ert-tl-method">
                    <option value="difference">Difference (monitor tied to the baseline model)</option><option value="independent">Two independent inversions</option></select></Field>
                  {tl.method === 'difference' && <Field label="Repeat error (%)"><input type="number" min={0.1} step={0.1} value={tl.repeat} onChange={(x) => setTl({ ...tl, repeat: +x.target.value })} style={{ width: 60 }} data-testid="ert-tl-repeat" /></Field>}
                </div>
                <p className="small muted">Uses the data error, iterations, mesh and QC settings above, and only the quadripoles usable in both surveys. The repeat error is the repeatability of a measurement between the two surveys (smaller than the data error); too small a value turns noise into change.</p>
                <button className="btn" onClick={runTl} disabled={busy || !monitor} data-testid="ert-tl-run"><Layers size={13} /> Time-lapse</button>
              </>
            )}
          </>
        )}
        {!!models.length && (
          <>
            <h4>Inverted models</h4>
            <table className="grid small" data-testid="ert-models"><tbody>
              {models.map((m) => {
                const mm = m.metadata.ert_model as Record<string, any>;
                return (
                  <tr key={m.id}>
                    <td>{m.name}<div className="muted">{mm?.settings?.regularisation?.type === 'blocky' ? 'blocky · ' : ''}χ² {fmtNum(mm?.settings?.final_chi2, 2)} · {mm?.settings?.iterations} it. · {mm?.n_data_used} data{mm?.ip ? ' · IP' : ''}{mm?.doi?.depth_median != null ? ` · DOI ≈ ${fmtNum(mm.doi.depth_median, 0)} m` : ''}{mm?.timelapse ? ` · time-lapse (${mm.timelapse.method}) vs ${mm.timelapse.baseline_name}` : ''}</div></td>
                    <td style={{ textAlign: 'right' }}><button className="icon-btn" title="Open" onClick={() => st.openDialog('ert-view', { surveyId: mm?.survey_id, modelId: m.id })} data-testid={`ert-open-model-${m.name}`}><Eye size={14} /></button></td>
                  </tr>
                );
              })}
            </tbody></table>
          </>
        )}
        <Ert3DSection surveys={surveys} />
        <p className="small muted">Inversion is non-unique and smooth: read models together with the coverage mask and the misfit. See the scientific documentation for limitations.</p>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ viewer */

const VW = 1300;
const ML = 70;
const MR = 110;
const FONT = 'Helvetica, Arial, sans-serif';

type Tab = 'pseudo' | 'model' | 'ip' | 'misfit' | 'doi' | 'change';

export function ColorBar({ x, y, h, lo, hi, label, log, cmap = turbo }: { x: number; y: number; h: number; lo: number; hi: number; label: string; log: boolean; cmap?: (t: number) => [number, number, number] }) {
  const n = 64;
  const tks = log ? logTicks(lo, hi) : ticks(lo, hi, 5);
  const pos = (v: number) => (log ? logPos(v, lo, hi) : (v - lo) / (hi - lo));
  return (
    <g>
      {[...Array(n).keys()].map((i) => <rect key={i} x={x} y={y + h - ((i + 1) / n) * h} width={14} height={h / n + 0.5} fill={rgb(cmap(i / (n - 1)))} />)}
      <rect x={x} y={y} width={14} height={h} fill="none" stroke="#333" strokeWidth={0.6} />
      {tks.map((t) => { const p = pos(t); return Number.isFinite(p) ? <g key={t}><line x1={x + 14} x2={x + 18} y1={y + h - p * h} y2={y + h - p * h} stroke="#333" /><text x={x + 21} y={y + h - p * h + 4} fontSize={10} fontFamily={FONT}>{fmtNum(t, t < 1 ? 3 : t < 10 ? 1 : 0)}</text></g> : null; })}
      <text transform={`translate(${x + 62},${y + h / 2}) rotate(90)`} textAnchor="middle" fontSize={11} fontFamily={FONT}>{label}</text>
    </g>
  );
}

export function ErtViewer({ payload, onClose }: { payload: { surveyId: string; modelId?: string }; onClose: () => void }) {
  const st = useStore();
  const [ps, setPs] = useState<ErtPseudo | null>(null);
  const [mod, setMod] = useState<ErtModel | null>(null);
  const [tab, setTab] = useState<Tab>(payload.modelId ? 'model' : 'pseudo');
  const [mask, setMask] = useState(-2.5);
  const [useMask, setUseMask] = useState(true);
  const [useDoi, setUseDoi] = useState(true);
  const svgRef = useRef<SVGSVGElement>(null);
  const survey = st.datasets[payload.surveyId];
  const model: Dataset | undefined = payload.modelId ? st.datasets[payload.modelId] : undefined;
  useEffect(() => {
    if (payload.surveyId) api.ertPseudo(payload.surveyId).then(setPs).catch((e) => st.toast('error', e.message));
    if (payload.modelId) api.ertModel(payload.modelId).then((m) => { setMod(m); if (m.change) setTab('change'); }).catch((e) => st.toast('error', e.message));
  }, [payload.surveyId, payload.modelId]);

  const view = useMemo(() => {
    if (!ps) return null;
    const ex = ps.electrodes.x;
    const ez = ps.electrodes.z;
    const x0 = Math.min(...ex);
    const x1 = Math.max(...ex);
    const zTop = Math.max(...ez);
    const maxDepth = mod ? Math.max(...ez) - mod.z_nodes[0] : Math.max(...ps.depth.filter((v): v is number => v !== null)) * 1.15;
    const zBot = mod ? mod.z_nodes[0] : Math.min(...ez) - maxDepth;
    const plotW = VW - ML - MR;
    const s = plotW / (x1 - x0 + 1e-9);
    const H = Math.max(120, (zTop + 4 - zBot) * s);
    const X = (x: number) => ML + (x - x0) * s;
    const Y = (z: number) => 60 + (zTop + 4 - z) * s;
    return { ex, ez, x0, x1, zTop, zBot, s, H, X, Y, plotW };
  }, [ps, mod]);

  const sectionSvg = () => {
    if (!ps || !view) return null;
    const { X, Y, ex, ez, H, s } = view;
    const surf = (z: number, x: number) => (Number.isFinite(z) ? z : 0) + 0 * x;
    const ezAt = (x: number) => { let i = 0; while (i < ex.length - 2 && ex[i + 1] < x) i++; const t = (x - ex[i]) / ((ex[i + 1] - ex[i]) || 1); return ez[i] + Math.max(0, Math.min(1, t)) * (ez[i + 1] - ez[i]); };
    let body: ReactElement[] = [];
    let bar: ReactElement | null = null;
    let title = '';
    if (tab === 'pseudo' || tab === 'misfit') {
      const vals = tab === 'pseudo' ? ps.rhoa : null;
      const obs = tab === 'misfit' && mod ? mod.observed_rhoa : null;
      const pred = tab === 'misfit' && mod ? mod.predicted_rhoa : null;
      if (tab === 'pseudo' && vals) {
        const v = vals.map((x) => x ?? NaN);
        const [lo, hi] = robustRange(v, true);
        title = 'Observed apparent resistivity pseudosection (Edwards median depth)';
        body = ps.x.map((x, i) => {
          if (x === null || ps.depth[i] === null) return null as unknown as ReactElement;
          const fl = ps.flags[i];
          const p = logPos(v[i], lo, hi);
          const cx = X(x);
          const cy = Y(ezAt(x) - (ps.depth[i] as number));
          return <g key={i}><rect x={cx - 3.2} y={cy - 3.2} width={6.4} height={6.4} fill={Number.isFinite(p) ? rgb(turbo(p)) : '#fff'} stroke={fl ? '#e03131' : 'none'} strokeWidth={fl ? 1.6 : 0} /><title>{`ρa ${fmtNum(v[i], 2)} Ω·m · ${ps.type[i]}${fl ? ` · QC: ${fl}` : ''}${ps.reciprocal_error_pct[i] != null ? ` · reciprocal ${fmtNum(ps.reciprocal_error_pct[i], 2)} %` : ''}`}</title></g>;
        }).filter(Boolean);
        bar = <ColorBar x={VW - MR + 18} y={60} h={Math.min(H, 260)} lo={lo} hi={hi} label="ρa (Ω·m)" log />;
      } else if (obs && pred && mod) {
        const misfit = obs.map((o, i) => (pred[i] - o) / o * 100);
        const lim = Math.max(5, robustRange(misfit.map(Math.abs), false)[1]);
        title = `Data misfit (predicted − observed) / observed, % — χ² = ${fmtNum(mod.meta.settings.final_chi2, 2)}`;
        body = mod.pseudo_x.map((x, i) => {
          const cx = X(x);
          const cy = Y(ezAt(x) - mod.median_depth[i]);
          const p = (misfit[i] + lim) / (2 * lim);
          return <g key={i}><rect x={cx - 3.2} y={cy - 3.2} width={6.4} height={6.4} fill={rgb(turbo(p))} /><title>{`obs ${fmtNum(obs[i], 2)} · pred ${fmtNum(pred[i], 2)} Ω·m · ${fmtNum(misfit[i], 2)} %`}</title></g>;
        });
        bar = <ColorBar x={VW - MR + 18} y={60} h={Math.min(H, 260)} lo={-lim} hi={lim} label="misfit (%)" log={false} />;
      }
    } else if (mod) {
      const cut = mod.meta.doi?.cutoff ?? 0.1;
      if (tab === 'change' && mod.change) {
        const t = mod.meta.timelapse;
        const vals = mod.change.flat().filter((v): v is number => v !== null && Number.isFinite(v)).map(Math.abs).sort((p, q) => p - q);
        const lim = Math.max(5, vals.length ? vals[Math.floor(0.98 * (vals.length - 1))] : 5);
        title = `Resistivity change 100·(ρ monitor/ρ baseline − 1) % · ${t?.method === 'difference' ? 'difference inversion' : 'independent inversions'}${t ? ` · ${t.monitor_name} vs ${t.baseline_name}` : ''}`;
        const xn = mod.x_nodes, zn = mod.z_nodes;
        body = [];
        mod.change.forEach((row, j) => row.forEach((v, i) => {
          if (v === null) return;
          const c = mod.coverage[j]?.[i];
          const faded = useMask && c !== null && c !== undefined && c < mask;
          body.push(<rect key={`${i}-${j}`} x={X(xn[i])} y={Y(zn[j + 1])} width={(xn[i + 1] - xn[i]) * s + 0.4} height={(zn[j + 1] - zn[j]) * s + 0.4}
            fill={rgb(diverging((v + lim) / (2 * lim)))} fillOpacity={faded ? 0.25 : 1}><title>{`${fmtNum(v, 1)} %`}</title></rect>);
        }));
        bar = <ColorBar x={VW - MR + 18} y={60} h={Math.min(H, 260)} lo={-lim} hi={lim} label="change (%)" log={false} cmap={diverging} />;
      }
      if (tab === 'doi' && mod.doi_index) {
        title = `Depth-of-investigation index R (Oldenburg & Li 1999; references ×1/${fmtNum(mod.meta.doi?.factor, 0)} and ×${fmtNum(mod.meta.doi?.factor, 0)})`;
        const xn = mod.x_nodes, zn = mod.z_nodes;
        body = [];
        mod.doi_index.forEach((row, j) => row.forEach((v, i) => {
          if (v === null) return;
          const p = Math.min(1, Math.max(0, Math.abs(v)));
          body.push(<rect key={`${i}-${j}`} x={X(xn[i])} y={Y(zn[j + 1])} width={(xn[i + 1] - xn[i]) * s + 0.4} height={(zn[j + 1] - zn[j]) * s + 0.4} fill={rgb(turbo(p))} />);
        }));
        bar = <ColorBar x={VW - MR + 18} y={60} h={Math.min(H, 260)} lo={0} hi={1} label="|R|" log={false} />;
      }
      const grid = tab === 'model' ? mod.rho : tab === 'ip' ? mod.eta : null;
      if (grid) {
        const isIp = tab === 'ip';
        const flat = grid.flat().map((v) => (v === null ? NaN : isIp ? v * 1000 : v));
        const [lo, hi] = isIp ? robustRange(flat.map((v) => Math.max(v, 0)), false) : robustRange(flat, true);
        title = isIp ? 'Inverted intrinsic chargeability (mV/V)' : 'Inverted resistivity (Ω·m)';
        const xn = mod.x_nodes;
        const zn = mod.z_nodes;
        body = [];
        grid.forEach((row, j) => row.forEach((v, i) => {
          if (v === null) return;
          const val = isIp ? v * 1000 : v;
          const p = isIp ? (val - lo) / (hi - lo || 1) : logPos(val, lo, hi);
          const c = mod.coverage[j]?.[i];
          const r = mod.doi_index?.[j]?.[i];
          const faded = (useMask && !isIp && c !== null && c < mask) || (useDoi && r != null && Math.abs(r) >= cut);
          body.push(<rect key={`${i}-${j}`} x={X(xn[i])} y={Y(zn[j + 1])} width={(xn[i + 1] - xn[i]) * s + 0.4} height={(zn[j + 1] - zn[j]) * s + 0.4}
            fill={rgb(turbo(p))} fillOpacity={faded ? 0.25 : 1} />);
        }));
        bar = <ColorBar x={VW - MR + 18} y={60} h={Math.min(H, 260)} lo={lo} hi={hi} label={isIp ? 'η (mV/V)' : 'ρ (Ω·m)'} log={!isIp} />;
      }
    }
    const zt = ticks(view.zBot, view.zTop + 4, 6);
    const xt = ticks(view.x0, view.x1, 10);
    const top = 60;
    const totalH = top + H + 70;
    return (
      <svg ref={svgRef} viewBox={`0 0 ${VW} ${totalH}`} width="100%" style={{ background: '#fff', maxWidth: VW }} xmlns="http://www.w3.org/2000/svg" data-testid={`ert-svg-${tab}`}>
        <rect x={0} y={0} width={VW} height={totalH} fill="#fff" />
        <text x={ML} y={22} fontSize={15} fontWeight={700} fontFamily={FONT}>{`${survey?.name ?? ''}${model ? ` — ${model.name}` : ''}`}</text>
        <text x={ML} y={40} fontSize={11} fontFamily={FONT} fill="#333">{`${title} · V.E. ×1 · ${survey?.crs?.name ?? ''} · azimuth ${fmtNum((survey?.metadata.ert as any)?.line?.azimuth_grid_deg, 1)}°`}</text>
        {/SYNTHETIC|synthetic/.test(`${survey?.name} ${survey?.source_filename}`) && <text x={VW - MR} y={22} textAnchor="end" fontSize={12} fontWeight={700} fill="#c92a2a" fontFamily={FONT}>SYNTHETIC DATA</text>}
        <g>{body}</g>
        {mod && mod.doi_depth && tab !== 'pseudo' && tab !== 'misfit' && (() => {
          const xc = mod.x_nodes.slice(0, -1).map((x, i) => (x + mod.x_nodes[i + 1]) / 2);
          const pts = xc.map((x, i) => [x, mod.doi_depth![i]] as const).filter(([x, d]) => d !== null && x >= ex[0] && x <= ex[ex.length - 1]);
          const zs = (x: number) => { let k = 0; while (k < ex.length - 2 && ex[k + 1] < x) k++; const t = (x - ex[k]) / ((ex[k + 1] - ex[k]) || 1); return ez[k] + t * (ez[k + 1] - ez[k]); };
          return pts.length > 1 ? <path d={pts.map(([x, d], i) => `${i ? 'L' : 'M'}${X(x).toFixed(1)},${Y(zs(x) - (d as number)).toFixed(1)}`).join('')} fill="none" stroke="#111" strokeWidth={1.3} strokeDasharray="6 4" data-testid="ert-doi-line" /> : null;
        })()}
        <path d={ex.map((x, i) => `${i ? 'L' : 'M'}${X(x).toFixed(1)},${Y(surf(ez[i], x)).toFixed(1)}`).join('')} fill="none" stroke="#5c3d1e" strokeWidth={1.4} />
        {ex.map((x, i) => <path key={i} d={`M${X(x)},${Y(ez[i]) - 2}l-3,-6h6z`} fill="#212529" />)}
        {xt.map((x) => <g key={`x${x}`}><line x1={X(x)} x2={X(x)} y1={top + H} y2={top + H + 5} stroke="#333" /><text x={X(x)} y={top + H + 18} textAnchor="middle" fontSize={10.5} fontFamily={FONT}>{fmtNum(x, 0)}</text></g>)}
        <text x={ML + view.plotW / 2} y={top + H + 36} textAnchor="middle" fontSize={11} fontFamily={FONT}>Distance along line (m)</text>
        {zt.map((z) => <g key={`z${z}`}><line x1={ML - 5} x2={ML} y1={Y(z)} y2={Y(z)} stroke="#333" /><text x={ML - 8} y={Y(z) + 4} textAnchor="end" fontSize={10.5} fontFamily={FONT}>{fmtNum(z, 0)}</text></g>)}
        <text transform={`translate(${ML - 48},${top + H / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fontFamily={FONT}>{tab === 'pseudo' || tab === 'misfit' ? 'Elevation − median depth (m)' : 'Elevation (m)'}</text>
        {bar}
        {mod && tab !== 'pseudo' && <text x={ML} y={totalH - 10} fontSize={9.5} fill="#555" fontFamily={FONT}>{`${mod.meta.settings.engine} · ${mod.meta.settings.iterations} iterations · χ² ${fmtNum(mod.meta.settings.final_chi2, 2)} · error ${fmtNum(mod.meta.settings.errors.relative * 100, 1)} % · ${mod.meta.n_data_used} data${mod.meta.settings.regularisation?.type === 'blocky' ? ' · blocky (IRLS)' : ''}${tab === 'model' && useMask ? ` · faded: log10 coverage < ${mask}` : ''}${(tab === 'model' || tab === 'ip') && useDoi && mod.doi_index ? ` · faded: DOI |R| ≥ ${mod.meta.doi?.cutoff ?? 0.1}` : ''}${mod.meta.doi?.depth_median != null ? ` · DOI median ${fmtNum(mod.meta.doi.depth_median, 1)} m` : ''}`}</text>}
      </svg>
    );
  };

  return (
    <div className="composer section-viewer" data-testid="ert-viewer">
      <div className="composer-head">
        <Zap size={16} /><strong>Resistivity / IP</strong>
        <div className="tabs" style={{ marginLeft: 12 }}>
          <button className={`tab ${tab === 'pseudo' ? 'active' : ''}`} onClick={() => setTab('pseudo')} data-testid="ert-tab-pseudo">Pseudosection</button>
          <button className={`tab ${tab === 'model' ? 'active' : ''}`} onClick={() => setTab('model')} disabled={!mod} data-testid="ert-tab-model">Resistivity model</button>
          <button className={`tab ${tab === 'ip' ? 'active' : ''}`} onClick={() => setTab('ip')} disabled={!mod?.eta} data-testid="ert-tab-ip">Chargeability model</button>
          <button className={`tab ${tab === 'misfit' ? 'active' : ''}`} onClick={() => setTab('misfit')} disabled={!mod} data-testid="ert-tab-misfit">Misfit</button>
          {mod?.change && <button className={`tab ${tab === 'change' ? 'active' : ''}`} onClick={() => setTab('change')} data-testid="ert-tab-change">Change (%)</button>}
          {mod?.doi_index && <button className={`tab ${tab === 'doi' ? 'active' : ''}`} onClick={() => setTab('doi')} data-testid="ert-tab-doi">DOI index</button>}
        </div>
        <span className="sb-spacer" />
        {(tab === 'model' || tab === 'change') && <label className="check small"><input type="checkbox" checked={useMask} onChange={(e) => setUseMask(e.target.checked)} /> Fade low coverage &lt; <input type="number" step={0.5} value={mask} onChange={(e) => setMask(+e.target.value)} style={{ width: 52 }} /></label>}
        {(tab === 'model' || tab === 'ip') && mod?.doi_index && <label className="check small"><input type="checkbox" checked={useDoi} onChange={(e) => setUseDoi(e.target.checked)} data-testid="ert-fade-doi" /> Fade below the DOI (|R| ≥ {fmtNum(mod.meta.doi?.cutoff ?? 0.1, 2)}; dashed line)</label>}
        <button className="btn" onClick={() => downloadSvg(svgRef.current, `${(survey?.name ?? 'ert').replace(/[^\w-]+/g, '_')}_${tab}.svg`)} data-testid="ert-export-svg"><FileDown size={14} /> SVG</button>
        {model && <button className="btn" onClick={() => downloadUrl(api.ertModelCsvUrl(model.id))} data-testid="ert-export-csv"><Download size={14} /> Model CSV</button>}
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        {!ps || !view ? <Loader2 className="spin" /> : sectionSvg()}
        {mod && (
          <div className="row gap small" style={{ marginTop: 8, alignItems: 'flex-start' }}>
            <div className="box"><strong>Convergence</strong><div>χ² by iteration: {mod.meta.chi2_history.map((c) => fmtNum(c, 2)).join(' → ')}</div>
              {mod.meta.ip && <div>IP χ²: {(mod.meta.ip.chi2_history as number[]).map((c) => fmtNum(c, 2)).join(' → ')}</div>}
              {mod.meta.settings.homogeneous_modelling_error && <div>Mesh modelling error (homogeneous): median {fmtNum(mod.meta.settings.homogeneous_modelling_error.median_pct, 2)} %, max {fmtNum(mod.meta.settings.homogeneous_modelling_error.max_pct, 2)} %</div>}
            </div>
            <div className="box"><strong>Settings</strong><div>{mod.meta.settings.simulation}; {mod.meta.settings.model}; mesh {mod.meta.settings.mesh?.dx} × {mod.meta.settings.mesh?.dz} m, {mod.meta.settings.mesh?.n_active} active cells; reference ρ {fmtNum(mod.meta.settings.regularisation?.reference_rho, 1)} Ω·m</div></div>
            {!!mod.meta.warnings.length && <div className="box warn-text">{mod.meta.warnings.map((w, i) => <div key={i}>{w}</div>)}</div>}
          </div>
        )}
      </div>
    </div>
  );
}
