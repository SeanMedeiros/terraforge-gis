import { FileUp, Loader2 } from 'lucide-react';
import { useEffect, useRef, useState, type ReactElement } from 'react';
import { api } from '../api/client';
import type { BhCurve, LasImportResult, LasInspectFile } from '../api/types';
import { refreshDatasets } from '../store/projectActions';
import { useStore } from '../store/store';
import { Field, Modal, fmtNum } from './ui';

interface Row { include: boolean; hole: string; offset: string; unit: '' | 'm' | 'ft' }

/** Import downhole logs (LAS 1.2/2.0/3.0, DLIS) into a drillhole dataset. One row per data set (a LAS 3.0 data section or
 * a DLIS frame); depth unit and depth reference are explicit. */
export function LasImportDialog({ payload, onClose }: { payload: { datasetId?: string } | null; onClose: () => void }) {
  const st = useStore();
  const sets = Object.values(st.datasets).filter((d) => d.kind === 'boreholes');
  const [dsId, setDsId] = useState(payload?.datasetId ?? sets[0]?.id ?? '');
  const ds = st.datasets[dsId];
  const [busy, setBusy] = useState(false);
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [files, setFiles] = useState<LasInspectFile[]>([]);
  const [errors, setErrors] = useState<{ path: string; error: string }[]>([]);
  const [holes, setHoles] = useState<string[]>([]);
  const [rows, setRows] = useState<Record<string, Row>>({});
  const [logSet, setLogSet] = useState(`logs-${new Date().toISOString().slice(0, 10)}`);
  const [replace, setReplace] = useState(false);
  const [result, setResult] = useState<LasImportResult | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const existing = Object.keys((ds?.metadata.logs ?? {}) as Record<string, unknown>);

  const onFiles = async (list: FileList | null) => {
    if (!list?.length || !ds) return;
    setBusy(true); setMsg(null); setResult(null);
    try {
      const up = await api.upload([...list]);
      const r = await api.bhLogsInspect(ds.id, up.upload_id);
      setUploadId(up.upload_id); setFiles(r.files); setErrors(r.errors); setHoles(r.holes);
      setRows(Object.fromEntries(r.files.map((f) => [f.key, { include: f.importable, hole: f.suggested_hole ?? '', offset: '0', unit: '' }])));
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };

  const set = (key: string, patch: Partial<Row>) => setRows({ ...rows, [key]: { ...rows[key], ...patch } });
  const label = (f: LasInspectFile) => (f.data_set ? `${f.file} [${f.data_set}]` : f.file);
  const tid = (f: LasInspectFile) => (f.data_set ? `${f.file}#${f.data_set}` : f.file);
  const chosen = files.filter((f) => f.importable && rows[f.key]?.include);
  const problems = chosen.flatMap((f) => {
    const r = rows[f.key];
    const out: string[] = [];
    if (!r.hole) out.push(`${label(f)}: choose the drillhole`);
    if (!f.depth_unit && !r.unit) out.push(`${label(f)}: the file states no depth unit — choose metres or feet`);
    if (!Number.isFinite(Number(r.offset)) || r.offset.trim() === '') out.push(`${label(f)}: depth offset must be a number`);
    return out;
  });
  const dupHoles = chosen.map((f) => rows[f.key].hole).filter((h, i, a) => h && a.indexOf(h) !== i);

  const run = async () => {
    if (!ds || !uploadId) return;
    setBusy(true); setMsg(null);
    try {
      const r = await api.bhLogsImport(ds.id, uploadId, {
        log_set: logSet, replace,
        files: chosen.map((f) => ({ path: f.path, data_set: f.data_set, hole_id: rows[f.key].hole, depth_offset_m: Number(rows[f.key].offset), depth_unit: rows[f.key].unit || null })),
      });
      setResult(r);
      await refreshDatasets();
      st.toast('success', `Imported ${r.files.reduce((n, f) => n + f.curves.length, 0)} curves into log set ${r.log_set}`);
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <Modal title="Import downhole logs (LAS / DLIS)" onClose={onClose} width={1080} testId="las-import"
      footer={result ? <button className="btn primary" onClick={onClose} data-testid="las-close">Close</button> : <>
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" disabled={busy || !chosen.length || !!problems.length || !logSet} onClick={run} data-testid="las-do-import">
          {busy ? <Loader2 size={14} className="spin" /> : null} Import {chosen.length} data set(s)</button>
      </>}>
      {!sets.length ? <p className="muted">Import a drillhole dataset first; logs are attached to its holes.</p> : (
        <>
          <div className="row gap wrap">
            <Field label="Drillhole dataset"><select value={dsId} onChange={(e) => { setDsId(e.target.value); setFiles([]); }}>{sets.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
            <Field label="Log set name" hint="Groups the curves of this import (e.g. one logging campaign).">
              <input value={logSet} onChange={(e) => setLogSet(e.target.value)} data-testid="las-set" pattern="[A-Za-z0-9][A-Za-z0-9_.\-]*" />
            </Field>
            {existing.includes(logSet) && <label className="check warn-text"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> replace the existing set “{logSet}”</label>}
          </div>
          <input ref={fileRef} type="file" multiple accept=".las,.LAS,.dlis,.DLIS" hidden onChange={(e) => onFiles(e.target.files)} data-testid="las-file-input" />
          <button className="btn" onClick={() => fileRef.current?.click()} disabled={busy}><FileUp size={14} /> Choose LAS or DLIS files…</button>
          <p className="small muted">
            LAS 1.2, 2.0 and 3.0 (unwrapped) and DLIS (RP66 v1), indexed by measured depth; each LAS 3.0 data section and each DLIS frame is
            a separate row. Text, date/time and array channels with more than 16 elements are skipped and listed.
            Stored depth = <strong>log depth − depth offset</strong>, in metres from the collar.
            The offset is 0 when the logs are referenced to the collar; enter the height of the logging datum (e.g. rig floor) above the collar otherwise.
            Only the file’s NULL value is treated as missing data.
          </p>
          {!!files.length && (
            <div className="table-scroll" style={{ maxHeight: 360 }}>
              <table className="grid-table small" data-testid="las-files">
                <thead><tr><th /><th>File / WELL</th><th>Curves</th><th>Depth</th><th>Drillhole</th><th>Depth offset (m)</th><th>Notes</th></tr></thead>
                <tbody>{files.map((f) => {
                  const r = rows[f.key];
                  const k = tid(f);
                  const hint = f.depth_reference_hint;
                  const off = hint.datum_minus_ground_m;
                  return (
                    <tr key={f.key} data-testid={`las-row-${k}`} className={f.importable ? undefined : 'muted'}>
                      <td><input type="checkbox" checked={f.importable && r.include} disabled={!f.importable} onChange={(e) => set(f.key, { include: e.target.checked })} data-testid={`las-include-${k}`} /></td>
                      <td><strong>{f.file}</strong>{f.data_set && <div data-testid={`las-set-${k}`}>{f.data_set_label}</div>}
                        <div className="muted">{f.well.WELL || '—'} · {f.format === 'DLIS' ? `DLIS ${f.version}` : `LAS ${f.version}`}</div></td>
                      <td>{f.curves.map((c) => `${c.mnemonic}${c.unit ? ` (${c.unit})` : ''}`).join(', ')}</td>
                      <td className="nowrap">{fmtNum(f.start, 2)}–{fmtNum(f.stop, 2)}{' '}
                        {f.depth_unit || !f.importable ? <span data-testid={`las-unit-${k}`}>{f.depth_unit ?? f.index.unit}</span> : (
                          <select value={r.unit} onChange={(e) => set(f.key, { unit: e.target.value as Row['unit'] })}>
                            <option value="">unit?</option><option value="m">m</option><option value="ft">ft</option></select>)}
                        <div className="muted">{f.samples} samples{f.step != null ? `, step ${fmtNum(f.step, 4)}` : ', irregular step'}</div>
                        {f.depth_factor && f.depth_unit !== 'm' && f.depth_unit !== 'ft' && f.start != null && f.stop != null && (
                          <div className="muted" data-testid={`las-metres-${k}`}>= {fmtNum(f.start * f.depth_factor, 3)}–{fmtNum(f.stop * f.depth_factor, 3)} m before the offset</div>)}</td>
                      {!f.importable ? <td colSpan={2} className="muted">—</td> : <><td>
                        <select value={r.hole} onChange={(e) => set(f.key, { hole: e.target.value })} data-testid={`las-hole-${k}`}>
                          <option value="">— choose —</option>{holes.map((h) => <option key={h} value={h}>{h}</option>)}
                        </select>
                        <div className="muted">{f.suggested_hole ? `matched: ${f.match}` : 'no name match'}</div>
                      </td>
                      <td>
                        <input type="number" step="0.01" value={r.offset} onChange={(e) => set(f.key, { offset: e.target.value })} style={{ width: 80 }} data-testid={`las-offset-${k}`} />
                        {hint.reference && <div className="muted">DREF: {hint.reference}</div>}
                        {off !== undefined && off !== 0 && Number(r.offset) !== off && (
                          <div className="warn-text">Header: datum {fmtNum(off, 3)} m above ground.{' '}
                            <button className="btn small" onClick={() => set(f.key, { offset: String(off) })} data-testid={`las-use-hint-${k}`}>use {fmtNum(off, 3)} m</button></div>)}
                      </td></>}
                      <td className="small">{f.refused && <div className="error-text" data-testid={`las-refused-${k}`}>Not importable: {f.refused}</div>}
                        {f.warnings.map((w) => <div key={w} className="warn-text">{w}</div>)}
                        {f.other && <div className="muted" title={f.other}>{f.other.slice(0, 80)}{f.other.length > 80 ? '…' : ''}</div>}</td>
                    </tr>
                  );
                })}</tbody>
              </table>
            </div>
          )}
          {errors.map((e) => <p key={e.path} className="error-text small">{e.path}: {e.error}</p>)}
          {!!dupHoles.length && <p className="warn-text small">Several data sets assigned to {[...new Set(dupHoles)].join(', ')}: their curves must have different mnemonics.</p>}
          {problems.map((p) => <p key={p} className="error-text small">{p}</p>)}
          {msg && <p className="error-text" data-testid="las-error">{msg}</p>}
          {result && (
            <div data-testid="las-summary">
              <h3>Imported into “{result.log_set}”</h3>
              <table className="grid-table small"><thead><tr><th>File</th><th>Hole</th><th>Curves</th><th>MD from collar (m)</th><th>Source unit / offset</th><th>Warnings</th></tr></thead>
                <tbody>{result.files.map((f) => (
                  <tr key={`${f.file}#${f.data_set ?? ''}`}><td>{f.file}{f.data_set ? ` [${f.data_set}]` : ''}</td><td>{f.hole_id}</td><td>{f.curves.join(', ')}</td><td>{fmtNum(f.md_range_m[0], 2)}–{fmtNum(f.md_range_m[1], 2)}</td>
                    <td>{f.depth_unit_source} / {fmtNum(f.depth_offset_m, 3)} m</td><td>{f.warnings.join(' ')}</td></tr>
                ))}</tbody></table>
              <p className="small muted">Originals are kept with their SHA-256 and the import is recorded in the processing history.</p>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

const CURVE_W = 110;
const CURVE_COLORS = ['#2b8a3e', '#c92a2a', '#1864ab', '#e8590c', '#5f3dc4', '#0b7285'];

/** Downhole curves drawn as log tracks beside the interval tracks of the log viewer. */
export function useHoleCurves(datasetId: string, holeId: string, has: boolean) {
  const [curves, setCurves] = useState<BhCurve[]>([]);
  useEffect(() => {
    if (!has) return;
    api.holeLogs(datasetId, holeId).then(setCurves).catch(() => setCurves([]));
  }, [datasetId, holeId, has]);
  return curves;
}

export function curveTracks(curves: BhCurve[], x0: number, top: number, td: number, y: (md: number) => number, logScale: Record<number, boolean>): { els: ReactElement[]; width: number } {
  const els: ReactElement[] = [];
  curves.forEach((c, k) => {
    const x = x0 + k * (CURVE_W + 14);
    const vals = c.value.filter((v): v is number => v !== null);
    const lo = c.min ?? 0;
    const hi = c.max ?? 1;
    const ls = logScale[c.id] ?? (lo > 0 && hi / lo > 100);
    const sx = (v: number) => {
      const t = ls ? (Math.log10(Math.max(v, lo)) - Math.log10(lo)) / Math.max(1e-9, Math.log10(hi) - Math.log10(lo)) : (v - lo) / Math.max(1e-12, hi - lo);
      return x + 2 + Math.max(0, Math.min(1, t)) * (CURVE_W - 4);
    };
    const segs: string[] = [];
    let cur: string[] = [];
    c.md.forEach((m, i) => {
      const v = c.value[i];
      if (v === null || m > td + 1e-6) { if (cur.length > 1) segs.push(cur.join('L')); cur = []; return; }
      cur.push(`${sx(v).toFixed(1)},${y(m).toFixed(1)}`);
    });
    if (cur.length > 1) segs.push(cur.join('L'));
    const col = CURVE_COLORS[k % CURVE_COLORS.length];
    els.push(
      <g key={`curve-${c.id}`} data-testid={`bh-curve-${c.mnemonic}`}>
        <text x={x} y={32} fontSize={11} fontWeight={700} fill={col}>{c.mnemonic}</text>
        <text x={x} y={44} fontSize={9} fill="#555">{`${c.unit || '—'} · ${c.log_set}`}</text>
        <rect x={x} y={top} width={CURVE_W} height={td * (y(1) - y(0))} fill="#fcfcfd" stroke="#bbb" strokeWidth={0.6} />
        {[0.25, 0.5, 0.75].map((f) => <line key={f} x1={x + f * CURVE_W} x2={x + f * CURVE_W} y1={top} y2={y(td)} stroke="#eee" />)}
        {segs.map((d, i) => <path key={i} d={`M${d}`} fill="none" stroke={col} strokeWidth={0.9} />)}
        <text x={x} y={top - 4} fontSize={8} fill="#555">{`${fmtNum(lo, 3)}–${fmtNum(hi, 3)}${ls ? ' (log)' : ''}`}</text>
        <title>{`${c.mnemonic} (${c.unit}) ${c.description} — ${vals.length} valid samples; ${c.source_file}, depth offset ${c.depth_offset_m ?? 0} m`}</title>
      </g>,
    );
  });
  return { els, width: curves.length * (CURVE_W + 14) };
}
