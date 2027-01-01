import { AudioWaveform, Crosshair, Download, Eraser, FileDown, FileUp, Loader2, MousePointer2, Play, Plus, Trash2, Waypoints, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, type Horizon } from '../api/client';
import type { Dataset, InspectItem } from '../api/types';
import { addDatasetsAsLayers } from '../store/projectActions';
import { useStore } from '../store/store';
import { coverage, runs, toTraceTime } from '../utils/horizons';
import { ticks } from '../utils/sectionGeom';
import { trackJob } from './ProcessingPanel';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, downloadUrl, fmtNum } from './ui';

type SeisMeta = {
  n_traces: number; n_samples: number; dt_ms: number; domain: 'time' | 'depth'; record_length: number; format_code: number;
  coordinate_scalars: number[]; coordinates: 'cdp' | 'source' | 'manual'; length_m: number; trace_spacing_median_m: number | null;
  cdp_range: [number, number]; textual_header: string; import_notes: string[]; processing: Record<string, unknown>[]; line_layer?: string;
};
const smeta = (d?: Dataset) => d?.metadata.seismic as SeisMeta | undefined;
const FONT = 'Inter, Arial, sans-serif';

/* ------------------------------------------------------------------ import */

export function SeismicImportDialog({ payload, onClose }: { payload: { uploadId?: string; item?: InspectItem } | null; onClose: () => void }) {
  const st = useStore();
  const [up, setUp] = useState<{ uploadId: string; item: InspectItem } | null>(payload?.uploadId && payload.item ? { uploadId: payload.uploadId, item: payload.item } : null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const defCoords = (it?: InspectItem) => (it?.has_cdp_xy ? 'cdp' : it?.has_source_xy ? 'source' : 'manual') as 'cdp' | 'source' | 'manual';
  const [f, setF] = useState({ name: payload?.item?.file?.replace(/\.[^.]+$/, '') ?? '', crs: st.project?.crs ?? '', coordinates: defCoords(payload?.item),
    e0: '', n0: '', az: '', spacing: '', domain: 'time' as 'time' | 'depth' });
  const pickFile = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      const r = await api.upload(files);
      const it = r.items.find((x) => x.kind === 'seismic');
      if (!it) { st.toast('error', r.errors.map((e) => `${e.file}: ${e.error}`).join('\n') || 'No SEG-Y file (.sgy/.segy) found'); return; }
      setUp({ uploadId: r.upload_id, item: it });
      setF((p) => ({ ...p, name: p.name || it.file.replace(/\.[^.]+$/, ''), coordinates: defCoords(it) }));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const submit = async () => {
    if (!st.project || !up) return;
    const body: Record<string, unknown> = { name: f.name || up.item.file, path: up.item.path, crs: f.crs, coordinates: f.coordinates, domain: f.domain };
    if (f.coordinates === 'manual') {
      const vals = [f.e0, f.n0, f.az, f.spacing].map(Number);
      if ([f.e0, f.n0, f.az, f.spacing].some((v) => v === '') || vals.some((v) => !Number.isFinite(v))) { st.toast('warning', 'Manual georeferencing needs the first-trace position, azimuth and trace spacing'); return; }
      body.line_start = [vals[0], vals[1]]; body.azimuth = vals[2]; body.trace_spacing = vals[3];
    }
    setBusy(true);
    try {
      const ds = await api.importSeismic(st.project.id, up.uploadId, body);
      st.upsertDataset(ds);
      const m = smeta(ds)!;
      if (m.line_layer) addDatasetsAsLayers([await api.getDataset(m.line_layer)]);
      for (const n of m.import_notes ?? []) st.toast('info', n);
      st.toast('success', `${ds.name}: ${m.n_traces} traces × ${m.n_samples} samples, ${fmtNum(m.length_m, 0)} m`);
      st.togglePanel('seismic', true);
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const it = up?.item;
  return (
    <Modal title="Import 2-D post-stack seismic (SEG-Y)" onClose={onClose} width={640} testId="seis-import"
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" onClick={submit} disabled={busy || !up} data-testid="seis-import-btn">{busy ? <Loader2 size={14} className="spin" /> : null} Import</button></>}>
      {!up ? (
        <div className="box">
          <p className="small">Select a SEG-Y file (rev 0/1/2, one post-stack 2-D line). The original file is preserved unchanged.</p>
          <input ref={fileRef} type="file" accept=".sgy,.segy" onChange={(e) => pickFile(Array.from(e.target.files ?? []))} data-testid="seis-file" />
          {busy && <Loader2 className="spin" size={14} />}
        </div>
      ) : (
        <>
          <div className="box small" data-testid="seis-inspect">
            <strong>{it!.file}</strong> — {it!.n_traces} traces × {it!.n_samples} samples, Δt {fmtNum(it!.dt_ms, 3)}
            <div>Trace-header coordinates: CDP X/Y {it!.has_cdp_xy ? 'present' : 'absent'} · source X/Y {it!.has_source_xy ? 'present' : 'absent'}</div>
            {it!.textual_header && <details><summary>Textual header</summary><pre className="mono small" style={{ maxHeight: 180, overflow: 'auto' }}>{it!.textual_header}</pre></details>}
          </div>
          <Field label="Name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} data-testid="seis-name" /></Field>
          <div className="row gap">
            <Field label="CRS of the coordinates" hint="The CRS is never guessed: give the one the survey was delivered in."><input value={f.crs} onChange={(e) => setF({ ...f, crs: e.target.value })} data-testid="seis-crs" placeholder="EPSG:31983" /></Field>
            <Field label="Vertical domain"><select value={f.domain} onChange={(e) => setF({ ...f, domain: e.target.value as 'time' | 'depth' })} data-testid="seis-domain"><option value="time">Two-way time (ms)</option><option value="depth">Depth (sample interval in m)</option></select></Field>
          </div>
          <Field label="Trace positions">
            <select value={f.coordinates} onChange={(e) => setF({ ...f, coordinates: e.target.value as typeof f.coordinates })} data-testid="seis-coords">
              <option value="cdp" disabled={!it!.has_cdp_xy}>CDP X/Y (bytes 181/185) with coordinate scalar</option>
              <option value="source" disabled={!it!.has_source_xy}>Source X/Y (bytes 73/77) with coordinate scalar</option>
              <option value="manual">Manual: straight line from a start point</option>
            </select>
          </Field>
          {f.coordinates === 'manual' && (
            <div className="row gap">
              <Field label="First trace E"><input type="number" value={f.e0} onChange={(e) => setF({ ...f, e0: e.target.value })} data-testid="seis-e0" /></Field>
              <Field label="First trace N"><input type="number" value={f.n0} onChange={(e) => setF({ ...f, n0: e.target.value })} data-testid="seis-n0" /></Field>
              <Field label="Azimuth (° grid)"><input type="number" value={f.az} onChange={(e) => setF({ ...f, az: e.target.value })} data-testid="seis-az" /></Field>
              <Field label="Trace spacing (m)"><input type="number" value={f.spacing} onChange={(e) => setF({ ...f, spacing: e.target.value })} data-testid="seis-spacing" /></Field>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

/* ------------------------------------------------------------------ panel */

export function SeismicPanel() {
  const st = useStore();
  const lines = Object.values(st.datasets).filter((d) => d.kind === 'seismic');
  const [sid, setSid] = useState<string | undefined>(lines[0]?.id);
  const ds = lines.find((d) => d.id === sid) ?? lines[0];
  const m = smeta(ds);
  const [fp, setFp] = useState({ low: '8', high: '60', agc: '', name: '' });
  const [busy, setBusy] = useState(false);
  const runFilter = async () => {
    if (!ds || !st.project) return;
    const params: Record<string, unknown> = {};
    if (fp.low) params.low = Number(fp.low);
    if (fp.high) params.high = Number(fp.high);
    if (fp.agc) params.agc_ms = Number(fp.agc);
    if (fp.name) params.output_name = fp.name;
    setBusy(true);
    try {
      const v = await api.validateJob(st.project.id, 'seismic.filter', { line: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, 'seismic.filter', { line: ds.id }, params)).id);
      st.toast('info', 'Filtering queued — a new SEG-Y line is written; the original stays untouched');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="panel side-panel" data-testid="seis-panel">
      <div className="panel-head"><span><AudioWaveform size={14} /> Seismic</span><button className="icon-btn" onClick={() => st.togglePanel('seismic', false)}><X size={14} /></button></div>
      <div className="panel-body">
        <button className="btn" onClick={() => st.openDialog('seis-import', null)} data-testid="seis-open-import"><FileUp size={13} /> Import SEG-Y…</button>
        {!ds && <p className="muted small">No seismic line in this project.</p>}
        {ds && m && (
          <>
            <Field label="Line"><select value={ds.id} onChange={(e) => setSid(e.target.value)} data-testid="seis-dataset">{lines.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
            <div className="small" data-testid="seis-summary">
              {m.n_traces} traces × {m.n_samples} samples · Δt {fmtNum(m.dt_ms, 3)} {m.domain === 'time' ? 'ms' : 'm'} · {fmtNum(m.length_m, 0)} m long
              · trace spacing ≈ {fmtNum(m.trace_spacing_median_m, 2)} m · CDP {m.cdp_range[0]}–{m.cdp_range[1]} · positions from {m.coordinates}
              {!!m.processing?.length && <div>Processing: {m.processing.map((p) => `${p.operation}(${Object.entries((p.parameters ?? {}) as Record<string, unknown>).filter(([k, v]) => k !== 'output_name' && v != null).map(([k, v]) => `${k}=${v}`).join(', ')})`).join(' → ')}</div>}
            </div>
            <div className="row gap" style={{ marginTop: 6 }}>
              <button className="btn primary" onClick={() => st.openDialog('seis-view', { id: ds.id })} data-testid="seis-open-view"><Play size={13} /> Open section</button>
              <button className="btn" onClick={() => downloadUrl(api.seismicSegyUrl(ds.id))} data-testid="seis-download"><Download size={13} /> SEG-Y</button>
            </div>
            <h4>Band-pass / AGC → new SEG-Y</h4>
            <p className="small muted">Zero-phase Butterworth (order 4, forward–backward) and RMS AGC. Headers are copied; samples written as IEEE float.</p>
            <div className="row gap">
              <Field label="Low cut (Hz)"><input type="number" value={fp.low} onChange={(e) => setFp({ ...fp, low: e.target.value })} data-testid="seis-f-low" /></Field>
              <Field label="High cut (Hz)"><input type="number" value={fp.high} onChange={(e) => setFp({ ...fp, high: e.target.value })} data-testid="seis-f-high" /></Field>
              <Field label="AGC (ms)"><input type="number" value={fp.agc} onChange={(e) => setFp({ ...fp, agc: e.target.value })} data-testid="seis-f-agc" /></Field>
            </div>
            <Field label="Output name (optional)"><input value={fp.name} onChange={(e) => setFp({ ...fp, name: e.target.value })} /></Field>
            <button className="btn" disabled={busy || (!fp.low && !fp.high && !fp.agc)} onClick={runFilter} data-testid="seis-filter">Run filter</button>
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ viewer */

async function blobToDataUrl(b: Blob): Promise<string> {
  return new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result as string); r.onerror = rej; r.readAsDataURL(b); });
}

export function SeismicViewer({ payload, onClose }: { payload: { id: string } | null; onClose: () => void }) {
  const st = useStore();
  const ds = payload ? st.datasets[payload.id] : undefined;
  const m = smeta(ds);
  const [tab, setTab] = useState<'section' | 'spectrum' | 'header'>('section');
  const [d, setD] = useState({ low: '', high: '', agc: '', clip: 99, cmap: 'gray' as 'gray' | 'seismic' | 'RdBu_r' });
  const [applied, setApplied] = useState(d);
  const [axes, setAxes] = useState<Awaited<ReturnType<typeof api.seismicAxes>> | null>(null);
  const [img, setImg] = useState<string | null>(null);
  const [spec, setSpec] = useState<{ raw: Awaited<ReturnType<typeof api.seismicSpectrum>>; disp: Awaited<ReturnType<typeof api.seismicSpectrum>> | null } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  // ---- horizons (interpretation)
  const [hzs, setHzs] = useState<Horizon[]>([]);
  const [hid, setHid] = useState<string>('');
  const [mode, setMode] = useState<'none' | 'seed' | 'manual' | 'erase'>('none');
  const [pending, setPending] = useState<{ trace: number; t: number }[]>([]);
  const [eraseFrom, setEraseFrom] = useState<number | null>(null);
  const [onlyAuto, setOnlyAuto] = useState(true);
  const [tp, setTp] = useState({ low: '10', high: '60', search: 8, corr: 20, minc: 0.5, amp: '3' });
  const [newH, setNewH] = useState<{ name: string; event: Horizon['event']; colour: string } | null>(null);
  const [hbusy, setHbusy] = useState(false);
  const hz = hzs.find((h) => h.id === hid);
  const loadHz = async (keep?: string) => {
    if (!ds) return;
    const l = await api.horizons(ds.id);
    setHzs(l);
    setHid((cur) => keep ?? (l.some((h) => h.id === cur) ? cur : l[0]?.id ?? ''));
  };
  useEffect(() => { loadHz().catch((e) => setErr((e as Error).message)); }, [ds?.id]);
  const putHz = (h: Horizon & { notes?: string[] }) => {
    setHzs((l) => l.map((x) => (x.id === h.id ? h : x)));
    for (const n of (h.notes ?? []).slice(0, 4)) st.toast('info', n);
  };
  const hzCall = async (fn: () => Promise<Horizon & { notes?: string[] }>) => {
    setHbusy(true);
    try { putHz(await fn()); } catch (e) {
      st.toast('error', (e as Error).message);
      if (/version/.test((e as Error).message)) await loadHz(hid);
    } finally { setHbusy(false); }
  };
  const createHz = async () => {
    if (!ds || !newH?.name.trim()) return;
    try {
      const h = await api.createHorizon(ds.id, { ...newH, name: newH.name.trim() });
      setHzs((l) => [...l, h].sort((a, b) => a.name.localeCompare(b.name)));
      setHid(h.id); setNewH(null); setMode('seed'); setPending([]);
      st.toast('info', `Horizon ${h.name}: click on the ${h.event.replace('_', ' ')} to place seeds, then Track.`);
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  const trackHz = (retrack = false) => hz && hzCall(async () => {
    const r = await api.trackHorizon(hz.id, { base_version: hz.version, seeds: pending.map((s) => ({ trace: s.trace, t_ms: s.t })), retrack,
      low: tp.low === '' ? null : +tp.low, high: tp.high === '' ? null : +tp.high, search_ms: tp.search, corr_half_ms: tp.corr, min_corr: tp.minc,
      max_amp_ratio: tp.amp === '' ? null : +tp.amp });
    setPending([]);
    return r;
  });
  const exportHz = async () => {
    if (!st.project || !ds || !hz) return;
    try {
      trackJob((await api.submitJob(st.project.id, 'seismic.horizon_export', { line: ds.id }, { horizon: hz.name })).id);
      st.toast('info', `Exporting ${hz.name} as points (two-way time) — the layer appears when the job finishes`);
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  const params = useMemo(() => ({ low: applied.low || null, high: applied.high || null, agc_ms: applied.agc || null, clip_pct: applied.clip, cmap: applied.cmap }), [applied]);

  useEffect(() => { if (ds) api.seismicAxes(ds.id).then(setAxes).catch((e) => setErr((e as Error).message)); }, [ds?.id]);
  useEffect(() => {
    if (!ds) return;
    let gone = false;
    setErr(null);
    (async () => {
      try {
        const r = await fetch(api.seismicImageUrl(ds.id, { ...params, max_width: 1600, max_height: 900 }));
        if (!r.ok) { const j = await r.json().catch(() => ({ detail: r.statusText })); throw new Error(j.detail); }
        const u = await blobToDataUrl(await r.blob());
        if (!gone) setImg(u);
      } catch (e) { if (!gone) setErr((e as Error).message); }
    })();
    return () => { gone = true; };
  }, [ds?.id, params]);
  useEffect(() => {
    if (!ds || tab !== 'spectrum') return;
    const filtered = params.low || params.high || params.agc_ms;
    Promise.all([api.seismicSpectrum(ds.id, {}), filtered ? api.seismicSpectrum(ds.id, params) : Promise.resolve(null)])
      .then(([raw, disp]) => setSpec({ raw, disp })).catch((e) => setErr((e as Error).message));
  }, [ds?.id, tab, params]);

  if (!ds || !m) return null;
  const unit = m.domain === 'time' ? 'ms' : 'm';
  const VW = 1180, ML = 70, MR = 30, top = 64, H = 560;
  const W = VW - ML - MR;
  const n = m.n_traces;
  const tmax = (m.n_samples - 1) * m.dt_ms;
  const PX = (i: number) => ML + (i / Math.max(n - 1, 1)) * W;
  const PY = (t: number) => top + (t / tmax) * H;
  const dist = axes?.distance_m ?? [];
  const idxOf = (x: number) => { // distance → fractional trace index
    for (let i = 1; i < dist.length; i++) if (dist[i] >= x) return i - 1 + (x - dist[i - 1]) / ((dist[i] - dist[i - 1]) || 1);
    return dist.length - 1;
  };
  const xt = dist.length ? ticks(0, dist[dist.length - 1], 10) : [];
  const tt = ticks(0, tmax, 10);
  const proc = [applied.low || applied.high ? `band-pass ${applied.low || '—'}–${applied.high || '—'} Hz` : null, applied.agc ? `AGC ${applied.agc} ms` : null].filter(Boolean).join(' · ') || 'no display processing';
  const synthetic = /synthetic/i.test(`${ds.name} ${ds.source_filename ?? ''}`);
  const onSectionClick = (ev: React.MouseEvent<SVGSVGElement>) => {
    if (mode === 'none' || !hz || !svgRef.current) return;
    const ctm = svgRef.current.getScreenCTM();
    if (!ctm) return;
    const pt = new DOMPoint(ev.clientX, ev.clientY).matrixTransform(ctm.inverse());
    const at = toTraceTime(pt.x, pt.y, { left: ML, top, width: W, height: H }, n, tmax);
    if (!at) return;
    if (mode === 'seed') setPending((l) => [...l.filter((s) => s.trace !== at.trace), at]);
    else if (mode === 'manual') hzCall(() => api.editHorizon(hz.id, { base_version: hz.version, ops: [{ op: 'manual', trace: at.trace, t_ms: at.t, snap: true, search_ms: tp.search }] }));
    else if (eraseFrom === null) setEraseFrom(at.trace);
    else {
      const a = eraseFrom;
      setEraseFrom(null);
      hzCall(() => api.editHorizon(hz.id, { base_version: hz.version, ops: [{ op: 'erase', trace: a, trace_to: at.trace, only_auto: onlyAuto }] }));
    }
  };
  const overlay = () => (
    <g data-testid="seis-horizons" clipPath="url(#seis-clip)">
      {hzs.map((h) => (
        <g key={h.id} opacity={h.id === hid ? 1 : 0.55}>
          {runs(h.picks.trace, h.picks.t_ms, 2 * (Number(h.settings?.search_ms) || 8)).map((r, i) => r.trace.length > 1
            ? <polyline key={i} fill="none" stroke={h.colour} strokeWidth={h.id === hid ? 2 : 1.4} points={r.trace.map((tr, j) => `${PX(tr).toFixed(1)},${PY(r.t[j]).toFixed(1)}`).join(' ')} />
            : <circle key={i} cx={PX(r.trace[0])} cy={PY(r.t[0])} r={1.8} fill={h.colour} />)}
          {h.picks.trace.map((tr, j) => h.picks.kind[j] === 'seed'
            ? <rect key={`s${tr}`} x={PX(tr) - 4} y={PY(h.picks.t_ms[j]) - 4} width={8} height={8} transform={`rotate(45 ${PX(tr)} ${PY(h.picks.t_ms[j])})`} fill={h.colour} stroke="#fff" strokeWidth={1}><title>{`${h.name}: seed, trace ${tr}, ${fmtNum(h.picks.t_ms[j], 1)} ms`}</title></rect>
            : h.picks.kind[j] === 'manual' ? <rect key={`m${tr}`} x={PX(tr) - 3} y={PY(h.picks.t_ms[j]) - 3} width={6} height={6} fill="#fff" stroke={h.colour} strokeWidth={1.5}><title>{`${h.name}: manual pick, trace ${tr}`}</title></rect> : null)}
          <text x={PX(h.picks.trace[0] ?? 0) + 4} y={PY(h.picks.t_ms[0] ?? 0) - 6} fontSize={10.5} fontWeight={600} fill={h.colour} stroke="#fff" strokeWidth={3} paintOrder="stroke" fontFamily={FONT}>{h.picks.trace.length ? h.name : ''}</text>
        </g>
      ))}
      {pending.map((s) => <g key={`p${s.trace}`} stroke="#fa5252" strokeWidth={2}><line x1={PX(s.trace) - 6} x2={PX(s.trace) + 6} y1={PY(s.t) - 6} y2={PY(s.t) + 6} /><line x1={PX(s.trace) - 6} x2={PX(s.trace) + 6} y1={PY(s.t) + 6} y2={PY(s.t) - 6} /></g>)}
      {eraseFrom !== null && <line x1={PX(eraseFrom)} x2={PX(eraseFrom)} y1={top} y2={top + H} stroke="#fa5252" strokeDasharray="5 4" />}
    </g>
  );

  const section = () => (
    <svg ref={svgRef} viewBox={`0 0 ${VW} ${top + H + 70}`} width="100%" style={{ background: '#fff', maxWidth: VW, cursor: mode !== 'none' && hz ? 'crosshair' : 'default' }} xmlns="http://www.w3.org/2000/svg" data-testid="seis-svg" onClick={onSectionClick}>
      <rect width={VW} height={top + H + 70} fill="#fff" />
      <text x={ML} y={22} fontSize={15} fontWeight={700} fontFamily={FONT}>{ds.name}</text>
      <text x={ML} y={40} fontSize={11} fontFamily={FONT} fill="#333">{`${n} traces · Δt ${fmtNum(m.dt_ms, 3)} ${unit} · display: ${proc} · clip ${applied.clip} % · ${ds.crs?.name ?? ''}`}</text>
      {synthetic && <text x={VW - MR} y={22} textAnchor="end" fontSize={12} fontWeight={700} fill="#c92a2a" fontFamily={FONT}>SYNTHETIC DATA</text>}
      {img && <image href={img} x={ML} y={top} width={W} height={H} preserveAspectRatio="none" style={{ imageRendering: 'pixelated' }} data-testid="seis-image" />}
      <defs><clipPath id="seis-clip"><rect x={ML} y={top} width={W} height={H} /></clipPath></defs>
      {overlay()}
      {!!hzs.some((h) => h.n_picks) && <text x={VW - MR} y={40} textAnchor="end" fontSize={10.5} fill="#555" fontFamily={FONT} data-testid="hz-legend">{(() => { const k = hzs.filter((h) => h.n_picks).length; return `${k} horizon${k > 1 ? 's' : ''} (interpreted) · ◆ seed  □ manual`; })()}</text>}
      <rect x={ML} y={top} width={W} height={H} fill="none" stroke="#333" />
      {xt.map((x) => <g key={`x${x}`}><line x1={PX(idxOf(x))} x2={PX(idxOf(x))} y1={top + H} y2={top + H + 5} stroke="#333" /><text x={PX(idxOf(x))} y={top + H + 18} textAnchor="middle" fontSize={10.5} fontFamily={FONT}>{fmtNum(x, 0)}</text></g>)}
      <text x={ML + W / 2} y={top + H + 36} textAnchor="middle" fontSize={11} fontFamily={FONT}>Distance along line (m)</text>
      {axes && ticks(0, n - 1, 6).map((i) => <text key={`c${i}`} x={PX(i)} y={top - 6} textAnchor="middle" fontSize={9.5} fill="#555" fontFamily={FONT}>{`CDP ${axes.cdp[Math.round(i)]}`}</text>)}
      {tt.map((t) => <g key={`t${t}`}><line x1={ML - 5} x2={ML} y1={PY(t)} y2={PY(t)} stroke="#333" /><text x={ML - 8} y={PY(t) + 4} textAnchor="end" fontSize={10.5} fontFamily={FONT}>{fmtNum(t, 0)}</text></g>)}
      <text transform={`translate(${ML - 50},${top + H / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fontFamily={FONT}>{m.domain === 'time' ? 'Two-way time (ms)' : 'Depth (m)'}</text>
      <text x={ML} y={top + H + 58} fontSize={9.5} fill="#555" fontFamily={FONT}>Display-only filters do not change the stored data. Use “Band-pass / AGC → new SEG-Y” to save a processed copy with provenance.</text>
    </svg>
  );

  const spectrum = () => {
    if (!spec) return <Loader2 className="spin" />;
    const SW = 760, SH = 320, l = 60, b = 40, t0 = 20, r0 = 20;
    const fmax = spec.raw.frequency_hz[spec.raw.frequency_hz.length - 1];
    const dbMin = -60;
    const sx = (f: number) => l + (f / fmax) * (SW - l - r0);
    const sy = (db: number) => t0 + (Math.max(db, dbMin) / dbMin) * (SH - t0 - b);
    const path = (s: { frequency_hz: number[]; amplitude_db: number[] }) => s.frequency_hz.map((f, i) => `${i ? 'L' : 'M'}${sx(f).toFixed(1)},${sy(s.amplitude_db[i]).toFixed(1)}`).join('');
    return (
      <svg viewBox={`0 0 ${SW} ${SH}`} width="100%" style={{ maxWidth: SW, background: '#fff' }} data-testid="seis-spectrum">
        <rect x={l} y={t0} width={SW - l - r0} height={SH - t0 - b} fill="none" stroke="#333" />
        {ticks(0, fmax, 10).map((f) => <g key={f}><line x1={sx(f)} x2={sx(f)} y1={SH - b} y2={SH - b + 4} stroke="#333" /><text x={sx(f)} y={SH - b + 16} textAnchor="middle" fontSize={10}>{fmtNum(f, 0)}</text></g>)}
        {[0, -10, -20, -30, -40, -50, -60].map((v) => <g key={v}><line x1={l} x2={SW - r0} y1={sy(v)} y2={sy(v)} stroke="#eee" /><text x={l - 6} y={sy(v) + 4} textAnchor="end" fontSize={10}>{v}</text></g>)}
        <path d={path(spec.raw)} fill="none" stroke="#495057" strokeWidth={1.5} />
        {spec.disp && <path d={path(spec.disp)} fill="none" stroke="#1c7ed6" strokeWidth={1.5} />}
        <text x={(SW + l) / 2} y={SH - 6} textAnchor="middle" fontSize={11}>{m.domain === 'depth' ? 'Wavenumber (cycles/km)' : 'Frequency (Hz)'}</text>
        <text transform={`translate(16,${SH / 2}) rotate(-90)`} textAnchor="middle" fontSize={11}>Mean amplitude (dB re max)</text>
        <text x={SW - r0 - 4} y={t0 + 14} textAnchor="end" fontSize={10.5} fill="#495057">— stored data</text>
        {spec.disp && <text x={SW - r0 - 4} y={t0 + 28} textAnchor="end" fontSize={10.5} fill="#1c7ed6">— with display filter</text>}
      </svg>
    );
  };

  return (
    <div className="composer section-viewer" data-testid="seis-viewer">
      <div className="composer-head">
        <AudioWaveform size={16} /><strong>Seismic section</strong>
        <div className="tabs" style={{ marginLeft: 12 }}>
          <button className={`tab ${tab === 'section' ? 'active' : ''}`} onClick={() => setTab('section')} data-testid="seis-tab-section">Section</button>
          <button className={`tab ${tab === 'spectrum' ? 'active' : ''}`} onClick={() => setTab('spectrum')} data-testid="seis-tab-spectrum">Spectrum</button>
          <button className={`tab ${tab === 'header' ? 'active' : ''}`} onClick={() => setTab('header')} data-testid="seis-tab-header">Headers</button>
        </div>
        <span className="sb-spacer" />
        {tab === 'section' && <button className="btn" onClick={() => downloadSvg(svgRef.current, `${ds.name.replace(/[^\w-]+/g, '_')}_section.svg`)} data-testid="seis-export-svg"><FileDown size={14} /> SVG</button>}
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'flex-end', borderBottom: '1px solid var(--border, #ddd)' }}>
        <Field label="Low cut (Hz)"><input type="number" value={d.low} onChange={(e) => setD({ ...d, low: e.target.value })} style={{ width: 70 }} data-testid="seis-d-low" /></Field>
        <Field label="High cut (Hz)"><input type="number" value={d.high} onChange={(e) => setD({ ...d, high: e.target.value })} style={{ width: 70 }} data-testid="seis-d-high" /></Field>
        <Field label={`AGC window (${unit})`}><input type="number" value={d.agc} onChange={(e) => setD({ ...d, agc: e.target.value })} style={{ width: 70 }} data-testid="seis-d-agc" /></Field>
        <Field label="Clip percentile"><input type="number" min={51} max={100} value={d.clip} onChange={(e) => setD({ ...d, clip: +e.target.value })} style={{ width: 64 }} /></Field>
        <Field label="Colours"><select value={d.cmap} onChange={(e) => setD({ ...d, cmap: e.target.value as typeof d.cmap })} data-testid="seis-d-cmap"><option value="gray">Grey (black = +)</option><option value="seismic">Seismic (blue–white–red)</option><option value="RdBu_r">Red–blue</option></select></Field>
        <button className="btn primary" onClick={() => setApplied(d)} data-testid="seis-apply">Apply</button>
      </div>
      {tab === 'section' && (
        <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'flex-end', borderBottom: '1px solid var(--border, #ddd)' }} data-testid="hz-bar">
          <Waypoints size={15} />
          <Field label="Horizon"><select value={hid} onChange={(e) => { setHid(e.target.value); setPending([]); setEraseFrom(null); }} data-testid="hz-select">
            {!hzs.length && <option value="">— none —</option>}{hzs.map((h) => <option key={h.id} value={h.id}>{`${h.name} (${h.event.replace('_', ' ')}, ${h.n_picks} picks)`}</option>)}</select></Field>
          <button className="btn" onClick={() => setNewH({ name: `Horizon ${hzs.length + 1}`, event: 'peak', colour: ['#e8590c', '#1c7ed6', '#2f9e44', '#ae3ec9', '#f08c00', '#0b7285'][hzs.length % 6] })} data-testid="hz-new"><Plus size={13} /> New</button>
          {newH && <>
            <Field label="Name"><input value={newH.name} onChange={(e) => setNewH({ ...newH, name: e.target.value })} style={{ width: 130 }} data-testid="hz-new-name" /></Field>
            <Field label="Event"><select value={newH.event} onChange={(e) => setNewH({ ...newH, event: e.target.value as Horizon['event'] })} data-testid="hz-new-event">
              <option value="peak">peak</option><option value="trough">trough</option><option value="zero_pos">zero crossing − → +</option><option value="zero_neg">zero crossing + → −</option></select></Field>
            <Field label="Colour"><input type="color" value={newH.colour} onChange={(e) => setNewH({ ...newH, colour: e.target.value })} /></Field>
            <button className="btn primary" onClick={createHz} data-testid="hz-create">Create</button>
            <button className="btn" onClick={() => setNewH(null)}>Cancel</button>
          </>}
          {hz && !newH && <>
            <div className="tabs" role="group" aria-label="Picking tool">
              <button className={`tab ${mode === 'none' ? 'active' : ''}`} title="No picking (pan/inspect)" onClick={() => { setMode('none'); setEraseFrom(null); }}><MousePointer2 size={13} /></button>
              <button className={`tab ${mode === 'seed' ? 'active' : ''}`} title="Place seeds for tracking (click near the event)" onClick={() => { setMode('seed'); setEraseFrom(null); }} data-testid="hz-mode-seed"><Crosshair size={13} /> Seeds</button>
              <button className={`tab ${mode === 'manual' ? 'active' : ''}`} title="Manual pick on one trace (snapped to the event); never moved by tracking" onClick={() => { setMode('manual'); setEraseFrom(null); }} data-testid="hz-mode-manual">Manual</button>
              <button className={`tab ${mode === 'erase' ? 'active' : ''}`} title="Erase picks: click the first and the last trace of the range" onClick={() => setMode('erase')} data-testid="hz-mode-erase"><Eraser size={13} /> Erase</button>
            </div>
            {mode === 'erase' && <label className="small"><input type="checkbox" checked={onlyAuto} onChange={(e) => setOnlyAuto(e.target.checked)} /> auto picks only{eraseFrom !== null ? ` · from trace ${eraseFrom}: click the last trace` : ''}</label>}
            <button className="btn primary" disabled={hbusy || (!pending.length && !hz.n_seeds && !hz.n_manual)} onClick={() => trackHz(false)} data-testid="hz-track">{hbusy ? <Loader2 size={13} className="spin" /> : null} Track{pending.length ? ` (${pending.length} new seed${pending.length > 1 ? 's' : ''})` : ''}</button>
            <button className="btn" disabled={hbusy || (!hz.n_seeds && !hz.n_manual)} title="Remove the auto picks and track again from the seeds and manual picks" onClick={() => trackHz(true)} data-testid="hz-retrack">Retrack</button>
            <details className="small"><summary>Tracking settings</summary>
              <div className="row gap wrap" style={{ marginTop: 4 }}>
                <Field label="Band-pass (Hz)"><span><input type="number" value={tp.low} onChange={(e) => setTp({ ...tp, low: e.target.value })} style={{ width: 50 }} />–<input type="number" value={tp.high} onChange={(e) => setTp({ ...tp, high: e.target.value })} style={{ width: 50 }} /></span></Field>
                <Field label={`Search ± (${unit})`}><input type="number" min={1} value={tp.search} onChange={(e) => setTp({ ...tp, search: +e.target.value })} style={{ width: 55 }} data-testid="hz-search" /></Field>
                <Field label={`Correlation ± (${unit})`}><input type="number" min={2} value={tp.corr} onChange={(e) => setTp({ ...tp, corr: +e.target.value })} style={{ width: 55 }} /></Field>
                <Field label="Min. similarity"><input type="number" min={0.05} max={1} step={0.05} value={tp.minc} onChange={(e) => setTp({ ...tp, minc: +e.target.value })} style={{ width: 55 }} data-testid="hz-minc" /></Field>
                <Field label="Max. amplitude ratio"><input type="number" min={1} value={tp.amp} onChange={(e) => setTp({ ...tp, amp: e.target.value })} style={{ width: 55 }} /></Field>
              </div>
              <p className="muted" style={{ maxWidth: 520 }}>Best-first tracking: on each next trace, the event within ± search whose waveform best matches (normalised cross-correlation over ± correlation) is kept if the similarity and amplitude ratio are within the limits. It stops at faults, pinch-outs and noise — add a seed on the other side.</p>
            </details>
            <button className="btn" disabled={hbusy || !hz.n_picks} onClick={() => hzCall(() => api.editHorizon(hz.id, { base_version: hz.version, ops: [{ op: 'clear_auto' }] }))} data-testid="hz-clear-auto">Clear auto</button>
            <button className="btn" disabled={!hz.n_picks} onClick={exportHz} title="Point layer with the two-way time at each picked CDP" data-testid="hz-export">Export as points</button>
            <button className="btn" disabled={!hz.n_picks} onClick={() => downloadUrl(api.horizonCsvUrl(hz.id))}><Download size={13} /> CSV</button>
            <button className="btn" disabled={!hz.n_picks} title="Convert the horizons of this line to depth (checkshot table, linear or constant velocity, or layer cake) in the processing toolbox (closes this viewer)" onClick={() => { st.openOperation('seismic.horizons_to_depth', { line: payload!.id }); onClose(); }} data-testid="hz-depth">To depth…</button>
            <button className="icon-btn" title="Delete horizon" onClick={async () => {
              if (!window.confirm(`Delete horizon ${hz.name}?`)) return;
              try { await api.deleteHorizon(hz.id); setPending([]); await loadHz(''); } catch (e) { st.toast('error', (e as Error).message); }
            }}><Trash2 size={14} /></button>
            <span className="muted" data-testid="hz-status">{(() => { const c = coverage(hz.picks.trace, n); return `${c.picked}/${n} traces · ${hz.n_seeds} seeds · ${hz.n_manual} manual${c.gaps.length ? ` · ${c.gaps.length} gap${c.gaps.length > 1 ? 's' : ''}` : ''} · v${hz.version}`; })()}</span>
          </>}
        </div>
      )}
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        {err && <div className="box warn-text" data-testid="seis-error">{err}</div>}
        {tab === 'section' && (img ? section() : <Loader2 className="spin" />)}
        {tab === 'spectrum' && spectrum()}
        {tab === 'header' && (
          <div className="row gap" style={{ alignItems: 'flex-start' }} data-testid="seis-headers">
            <pre className="mono small box" style={{ whiteSpace: 'pre', maxHeight: 600, overflow: 'auto', flex: '0 0 auto' }}>{m.textual_header || '(empty textual header)'}</pre>
            <div className="box small">
              <div>Traces: {m.n_traces}; samples: {m.n_samples}; Δt {m.dt_ms} {unit}; record length {fmtNum(m.record_length, 1)} {unit}</div>
              <div>Sample format code: {m.format_code}</div>
              <div>Coordinate scalars (byte 71): {[...new Set(m.coordinate_scalars)].join(', ')}</div>
              <div>Positions from: {m.coordinates}; CDP range {m.cdp_range.join('–')}</div>
              {!!m.import_notes?.length && <div>Notes: {m.import_notes.join(' ')}</div>}
              <div>Source file: {ds.source_filename}</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
