import { FileDown, Plus, Trash2, X, Zap } from 'lucide-react';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Dataset, EmInfo, EmProfile, EmSounding, FdemChannel, GeoSurveyMeta } from '../api/types';
import { useStore } from '../store/store';
import { Em1DSection } from './EMModel';
import { trackJob } from './ProcessingPanel';
import { downloadSvg } from './StructuralPanel';
import { Field, fmtNum } from './ui';
import { parseVertices, parseWaveform, polygonArea, verticesText, waveformSummary, waveformText } from '../utils/emSystem';

const numericFields = (d: Dataset) => (d.metadata.fields ?? []).filter((f) => ['real', 'integer', 'float', 'int'].includes(f.type)).map((f) => f.name);
const allFields = (d: Dataset) => (d.metadata.fields ?? []).map((f) => f.name);
const FONT = 'Inter, Arial, sans-serif';
const TDEM_UNITS = ['V/(A·m⁴)', 'µV/(A·m⁴)', 'nV/(A·m⁴)', 'pV/(A·m⁴)'] as const;

export function emInfoDefaults(d: Dataset): EmInfo {
  const nums = numericFields(d);
  const gates = nums.filter((n) => /^(g|gate|ch)_?\d+$/i.test(n));
  const qs = nums.filter((n) => /^q(uad)?[_-]?/i.test(n));
  const fdem = qs.length > 0 && gates.length < 3;
  const chans: FdemChannel[] = qs.map((q) => {
    const tail = q.replace(/^q(uad)?[_-]?/i, '');
    const i = nums.find((n) => n !== q && /^i(nph)?[_-]?/i.test(n) && n.replace(/^i(nph)?[_-]?/i, '') === tail) ?? null;
    const sep = /(\d+(?:\.\d+)?)\s*m/i.exec(tail);
    const hz = /(\d+(?:\.\d+)?)\s*(k?)hz/i.exec(tail);
    return { frequency_hz: hz ? Number(hz[1]) * (hz[2] ? 1000 : 1) : 0, coil: 'HCP', separation_m: sep ? Number(sep[1]) : 0, inphase_field: i, quadrature_field: q,
      units: /ppt/i.test(q) ? 'ppt' : /pct|percent/i.test(q) ? 'percent' : 'ppm' };
  });
  return {
    system: fdem ? 'fdem' : 'tdem', fdem_channels: fdem ? chans : [], quadrature_sign: 1,
    tdem_gates: fdem ? [] : gates.map((g) => ({ field: g, time_s: 0 })), tdem_units: 'nV/(A·m⁴)', configuration: 'central_loop',
    tx_loop_side_m: null, turn_off_ramp_s: null, height_field: null, height_m: null,
    station_field: allFields(d).find((n) => /^(station|stn|sounding)/i.test(n)) ?? null,
  };
}

/** Registration fields for an electromagnetic survey; `onInfo` also sets the registered channel/units. */
export function EmFields({ ds, em, setEm }: { ds: Dataset; em: EmInfo; setEm: (e: EmInfo) => void }) {
  const st = useStore();
  const nums = numericFields(ds);
  const names = allFields(ds);
  const [times, setTimes] = useState('');
  const set = (p: Partial<EmInfo>) => setEm({ ...em, ...p });
  const setCh = (i: number, p: Partial<FdemChannel>) => set({ fdem_channels: em.fdem_channels.map((c, k) => (k === i ? { ...c, ...p } : c)) });
  const fsel = (v: string | null | undefined, on: (x: string | null) => void, id?: string, opt = true) => (
    <select value={v ?? ''} onChange={(e) => on(e.target.value || null)} data-testid={id}>{opt && <option value="">—</option>}{nums.map((n) => <option key={n}>{n}</option>)}</select>);
  const loadJson = async (f: File | undefined) => {
    if (!f) return;
    try {
      const j = JSON.parse(await f.text());
      if (Array.isArray(j.channels)) {
        setEm({ ...em, system: 'fdem', tdem_gates: [], quadrature_sign: j.quadrature_sign === -1 ? -1 : 1, height_m: j.height_m ?? em.height_m,
          fdem_channels: j.channels.map((c: any) => ({ label: c.label ?? null, frequency_hz: +c.frequency_hz, separation_m: +c.separation_m, coil: c.coil ?? j.coil ?? 'HCP',
            inphase_field: c.inphase_field ?? null, quadrature_field: c.quadrature_field ?? null, units: c.units ?? j.units ?? 'ppm' })) });
      } else if (Array.isArray(j.gates)) {
        setEm({ ...em, system: 'tdem', fdem_channels: [], tdem_gates: j.gates.map((g: any) => ({ field: g.field, time_s: +g.time_s })),
          tdem_units: (TDEM_UNITS as readonly string[]).includes(j.units) ? j.units : em.tdem_units, configuration: j.configuration ?? em.configuration,
          tx_loop_side_m: j.tx_loop_side_m ?? null, tx_loop_radius_m: j.tx_loop_radius_m ?? null, tx_loop_area_m2: j.tx_loop_area_m2 ?? null,
          turn_off_ramp_s: j.turn_off_ramp_s ?? em.turn_off_ramp_s, tx_model: j.tx_model === 'dipole' ? 'dipole' : 'loop',
          tx_loop_vertices_m: Array.isArray(j.tx_loop_vertices_m) ? j.tx_loop_vertices_m.map((v: number[]) => [+v[0], +v[1]]) : null,
          rx_offset_m: Array.isArray(j.rx_offset_m) && j.rx_offset_m.length === 3 ? j.rx_offset_m.map(Number) : null,
          rx_component: j.rx_component === 'x' ? 'x' : 'z', tdem_sign: j.tdem_sign === -1 ? -1 : 1,
          waveform: Array.isArray(j.waveform) ? j.waveform.map((w: any) => ({ time_s: +w.time_s, current: +w.current })) : null,
          height_field: j.height_field && nums.includes(j.height_field) ? j.height_field : em.height_field });
      } else throw new Error('Expected "channels" (FDEM) or "gates" (TDEM)');
      st.toast('success', `System description loaded from ${f.name} — check every value before saving`);
    } catch (e) { st.toast('error', `${f.name}: ${(e as Error).message}`); }
  };
  const applyTimes = () => {
    const v = times.split(/[,;\s]+/).filter(Boolean).map(Number);
    if (v.length !== em.tdem_gates.length || v.some((x) => !(x > 0))) { st.toast('warning', `Give ${em.tdem_gates.length} positive times (ms)`); return; }
    set({ tdem_gates: em.tdem_gates.map((g, i) => ({ ...g, time_s: v[i] / 1000 })) });
  };
  return (
    <div className="box" data-testid="geo-em">
      <div className="row gap">
        <Field label="System"><select value={em.system} onChange={(e) => set({ system: e.target.value as 'fdem' | 'tdem' })} data-testid="em-system">
          <option value="fdem">Frequency domain (FDEM)</option><option value="tdem">Time domain (TDEM, dBz/dt)</option></select></Field>
        <Field label="System description (JSON)" hint="Optional: channels/gates, units, loop. Values are shown for checking."><input type="file" accept=".json" onChange={(e) => loadJson(e.target.files?.[0])} data-testid="em-json" /></Field>
      </div>
      {em.system === 'fdem' ? (
        <>
          <table className="grid small" data-testid="em-fdem-table"><thead><tr><th>f (Hz)</th><th>coil</th><th>sep. (m)</th><th>in-phase</th><th>quadrature</th><th>units</th><th /></tr></thead>
            <tbody>{em.fdem_channels.map((c, i) => (
              <tr key={i}>
                <td><input type="number" value={c.frequency_hz || ''} onChange={(e) => setCh(i, { frequency_hz: +e.target.value })} style={{ width: 70 }} data-testid={`em-f-${i}`} /></td>
                <td><select value={c.coil} onChange={(e) => setCh(i, { coil: e.target.value as 'HCP' | 'VCP' })}><option>HCP</option><option>VCP</option></select></td>
                <td><input type="number" value={c.separation_m || ''} onChange={(e) => setCh(i, { separation_m: +e.target.value })} style={{ width: 56 }} data-testid={`em-s-${i}`} /></td>
                <td>{fsel(c.inphase_field, (x) => setCh(i, { inphase_field: x }))}</td>
                <td>{fsel(c.quadrature_field, (x) => setCh(i, { quadrature_field: x }))}</td>
                <td><select value={c.units} onChange={(e) => setCh(i, { units: e.target.value as FdemChannel['units'] })}><option>ppm</option><option>ppt</option><option>percent</option><option>fraction</option></select></td>
                <td><button className="icon-btn" onClick={() => set({ fdem_channels: em.fdem_channels.filter((_, k) => k !== i) })} aria-label="Remove channel"><Trash2 size={12} /></button></td>
              </tr>))}</tbody></table>
          <button className="btn small" onClick={() => set({ fdem_channels: [...em.fdem_channels, { frequency_hz: 0, coil: 'HCP', separation_m: 0, inphase_field: null, quadrature_field: null, units: 'ppm' }] })}><Plus size={12} /> Channel</button>
          <div className="row gap">
            <Field label="Quadrature sign in the file"><select value={em.quadrature_sign} onChange={(e) => set({ quadrature_sign: +e.target.value as 1 | -1 })}><option value={1}>+ for conductors</option><option value={-1}>− for conductors</option></select></Field>
          </div>
        </>
      ) : (
        <>
          <div className="row gap wrap">
            <Field label="Units of dBz/dt / moment"><select value={em.tdem_units ?? 'nV/(A·m⁴)'} onChange={(e) => set({ tdem_units: e.target.value as EmInfo['tdem_units'] })} data-testid="em-tunits">{TDEM_UNITS.map((u) => <option key={u}>{u}</option>)}</select></Field>
            <Field label="Configuration"><select value={em.configuration} onChange={(e) => set({ configuration: e.target.value as EmInfo['configuration'] })} data-testid="em-config">
              <option value="central_loop">Central loop</option><option value="coincident_loop">Coincident loop</option><option value="offset_loop">Offset loop</option><option value="airborne">Airborne</option><option value="other">Other</option></select></Field>
            <Field label="Tx loop side (m)"><input type="number" value={em.tx_loop_side_m ?? ''} onChange={(e) => set({ tx_loop_side_m: e.target.value ? +e.target.value : null })} style={{ width: 70 }} data-testid="em-side" /></Field>
            <Field label="Turn-off ramp (µs)"><input type="number" value={em.turn_off_ramp_s != null ? em.turn_off_ramp_s * 1e6 : ''} onChange={(e) => set({ turn_off_ramp_s: e.target.value === '' ? null : +e.target.value / 1e6 })} style={{ width: 70 }} data-testid="em-ramp" /></Field>
          </div>
          {(em.configuration === 'offset_loop' || em.configuration === 'airborne') && <TdemGeometryFields em={em} set={set} fsel={fsel} />}
          <div className="small">{em.tdem_gates.length} gate(s): {em.tdem_gates.map((g) => `${g.field}${g.time_s ? ` @ ${fmtNum(g.time_s * 1000, 4)} ms` : ' (time?)'}`).join(', ')}</div>
          <div className="row gap"><Field label="Gate centre times (ms), in field order"><input value={times} onChange={(e) => setTimes(e.target.value)} placeholder="0.010, 0.0133, …" /></Field><button className="btn small" onClick={applyTimes}>Apply</button></div>
        </>
      )}
      <div className="row gap">
        <Field label="Sensor height field (m)">{fsel(em.height_field, (x) => set({ height_field: x }))}</Field>
        <Field label="or constant height (m)"><input type="number" value={em.height_m ?? ''} onChange={(e) => set({ height_m: e.target.value === '' ? null : +e.target.value })} style={{ width: 70 }} data-testid="em-height" /></Field>
        <Field label="Station field"><select value={em.station_field ?? ''} onChange={(e) => set({ station_field: e.target.value || null })}><option value="">—</option>{names.map((n) => <option key={n}>{n}</option>)}</select></Field>
      </div>
      <p className="small muted">Responses are used as delivered: calibration, drift, levelling and system-response deconvolution are not performed by TerraForge.</p>
    </div>
  );
}

/** Offset-loop / airborne TDEM: transmitter model, loop polygon, receiver offset and component, data sign, waveform. */
function TdemGeometryFields({ em, set, fsel }: { em: EmInfo; set: (p: Partial<EmInfo>) => void;
  fsel: (v: string | null | undefined, on: (x: string | null) => void, id?: string, opt?: boolean) => ReactNode }) {
  const st = useStore();
  const [vtx, setVtx] = useState(verticesText(em.tx_loop_vertices_m));
  const [wav, setWav] = useState(waveformText(em.waveform));
  useEffect(() => setVtx(verticesText(em.tx_loop_vertices_m)), [em.tx_loop_vertices_m]);
  useEffect(() => setWav(waveformText(em.waveform)), [em.waveform]);
  const off = em.rx_offset_m ?? [0, 0, 0];
  const setOff = (k: number, v: string) => { const o = [...off] as [number, number, number]; o[k] = v === '' ? 0 : +v; set({ rx_offset_m: o }); };
  const applyVtx = () => {
    if (!vtx.trim()) { set({ tx_loop_vertices_m: null }); return; }
    try { set({ tx_loop_vertices_m: parseVertices(vtx) }); } catch (e) { st.toast('warning', `Loop: ${(e as Error).message}`); }
  };
  const applyWav = () => {
    if (!wav.trim()) { set({ waveform: null }); return; }
    try { set({ waveform: parseWaveform(wav) }); } catch (e) { st.toast('warning', `Waveform: ${(e as Error).message}`); }
  };
  const dipole = em.tx_model === 'dipole';
  return (
    <div className="box" data-testid="em-geometry">
      <div className="small muted">System frame: x in-line (flight direction), y cross-line, z up; offsets from the loop centre. The height is the transmitter's above the ground.</div>
      <div className="row gap wrap">
        <Field label="Transmitter"><select value={em.tx_model ?? 'loop'} onChange={(e) => set({ tx_model: e.target.value as 'loop' | 'dipole', rx_component: e.target.value === 'loop' ? 'z' : em.rx_component })} data-testid="em-txmodel">
          <option value="loop">Wire loop</option><option value="dipole">Vertical dipole (data per unit moment)</option></select></Field>
        <Field label="Rx offset x, y, z (m)">
          <span className="row gap">{[0, 1, 2].map((k) => <input key={k} type="number" value={off[k]} onChange={(e) => setOff(k, e.target.value)} style={{ width: 60 }} data-testid={`em-rx-${'xyz'[k]}`} />)}</span></Field>
        <Field label="Rx in-line offset field">{fsel(em.rx_dx_field, (x) => set({ rx_dx_field: x }), 'em-rx-dx-field')}</Field>
        <Field label="Rx vertical offset field">{fsel(em.rx_dz_field, (x) => set({ rx_dz_field: x }), 'em-rx-dz-field')}</Field>
        <Field label="Component"><select value={em.rx_component ?? 'z'} onChange={(e) => set({ rx_component: e.target.value as 'z' | 'x' })} data-testid="em-component">
          <option value="z">z (dBz/dt)</option>{dipole && <option value="x">x in-line (dBx/dt)</option>}</select></Field>
        <Field label="Sign in the file"><select value={em.tdem_sign ?? 1} onChange={(e) => set({ tdem_sign: +e.target.value as 1 | -1 })} data-testid="em-sign">
          <option value={1}>−dB/dt (decay positive)</option><option value={-1}>+dB/dt</option></select></Field>
      </div>
      <div className="row gap wrap" style={{ alignItems: 'flex-start' }}>
        {!dipole && <Field label="Loop polygon (x, y per line, m)" hint={em.tx_loop_vertices_m ? `${em.tx_loop_vertices_m.length} vertices, ${fmtNum(polygonArea(em.tx_loop_vertices_m), 4)} m²` : 'Empty: the side, radius or area above (square / circle)'}>
          <textarea rows={5} cols={18} value={vtx} onChange={(e) => setVtx(e.target.value)} onBlur={applyVtx} data-testid="em-vertices" /></Field>}
        <Field label="Waveform (time µs, current per line)" hint={em.waveform ? waveformSummary(em.waveform) : 'Empty: the ramp above, or an ideal step-off'}>
          <textarea rows={5} cols={18} value={wav} onChange={(e) => setWav(e.target.value)} onBlur={applyWav} data-testid="em-waveform" /></Field>
      </div>
    </div>
  );
}

export function emChannelFields(m: GeoSurveyMeta): string[] {
  const e = m.em;
  if (!e) return [m.channel];
  const f = e.system === 'fdem'
    ? e.fdem_channels.flatMap((c) => [c.sigma_field, c.quadrature_field, c.inphase_field]).filter((x): x is string => !!x)
    : e.tdem_gates.map((g) => g.field);
  return [...new Set([m.channel, ...f])];
}

export function EmProducts({ ds, meta }: { ds: Dataset; meta: GeoSurveyMeta }) {
  const st = useStore();
  const e = meta.em!;
  const submit = async (op: string, params: Record<string, unknown>, msg: string) => {
    if (!st.project) return;
    try {
      const v = await api.validateJob(st.project.id, op, { survey: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, op, { survey: ds.id }, params)).id);
      st.toast('info', msg);
    } catch (err) { st.toast('error', (err as Error).message); }
  };
  const d = meta.derived;
  return (
    <div data-testid="em-products">
      <h4><Zap size={13} /> Electromagnetics</h4>
      <button className="btn" onClick={() => st.openDialog('em-view', { datasetId: ds.id })} data-testid="em-open-view">Profiles and soundings…</button>
      {meta.channel_kind === 'em_response' && e.system === 'fdem' && (
        <div className="row gap wrap" style={{ marginTop: 6 }}>
          <button className="btn" onClick={() => submit('em.fdem_apparent_conductivity', { method: 'halfspace' }, 'Half-space apparent conductivity queued')} data-testid="em-sigma-hs">σa — exact half-space</button>
          <button className="btn" onClick={() => submit('em.fdem_apparent_conductivity', { method: 'lin' }, 'LIN apparent conductivity queued')} data-testid="em-sigma-lin">σa — low induction number</button>
        </div>
      )}
      {meta.channel_kind === 'em_response' && e.system === 'tdem' && (
        <div className="row gap wrap" style={{ marginTop: 6 }}>
          <button className="btn" onClick={() => submit('em.tdem_apparent_resistivity', { method: 'late_time' }, 'Late-time apparent resistivity queued')} data-testid="em-rho-late">ρa — late time</button>
          <button className="btn" onClick={() => submit('em.tdem_apparent_resistivity', { method: 'halfspace' }, 'Half-space apparent resistivity queued')} data-testid="em-rho-hs">ρa — exact half-space</button>
        </div>
      )}
      {d && (
        <div className="small" data-testid="em-derived">
          <div>{d.formula}{d.heights ? ` · heights: ${d.heights}` : ''}{d.loop_radius_m ? ` · loop radius ${fmtNum(d.loop_radius_m, 2)} m` : ''}</div>
          {Array.isArray(d.channels) && d.channels.map((c: any) => <div key={c.field}>{c.channel}: median {fmtNum(c.median_mS_m, 3)} mS/m · {c.n_blank} blank{c.n_lin_b_over_0_3 ? ` · ${c.n_lin_b_over_0_3} with B > 0.3` : ''}</div>)}
          {!!d.ramp_affected?.length && <div className="warn-text">Ramp-affected gates: {d.ramp_affected.join(', ')}</div>}
        </div>
      )}
      <p className="small muted">Apparent values are transforms of the data for a homogeneous half-space, not a layered model.</p>
      {meta.channel_kind === 'em_response' && (e.system === 'fdem' || (e.system === 'tdem' && ['central_loop', 'offset_loop', 'airborne'].includes(e.configuration))) && <Em1DSection ds={ds} system={e.system} />}
    </div>
  );
}

/* ------------------------------------------------------------------ viewer */

const PALETTE = ['#1c7ed6', '#e8590c', '#2f9e44', '#9c36b5', '#f08c00', '#0ca678', '#d6336c', '#5c940d', '#1864ab', '#c92a2a'];
/** Log-axis ticks inside [lo, hi]: decades, plus 2× and 5× (then every integer multiple) when the range is short. */
export function logTicks(lo: number, hi: number): number[] {
  for (const mult of [[1], [1, 2, 5], [1, 2, 3, 4, 5, 6, 7, 8, 9]]) {
    const out: number[] = [];
    for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) for (const m of mult) { const v = m * 10 ** e; if (v >= lo / 1.0001 && v <= hi * 1.0001) out.push(Number(v.toPrecision(6))); }
    if (out.length >= 3) return out;
  }
  return [lo, hi];
}

export function EmViewer({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const meta = ds?.metadata.geophysics as GeoSurveyMeta | undefined;
  const [lines, setLines] = useState<string[]>([]);
  const [line, setLine] = useState<string | null>(null);
  const [prof, setProf] = useState<EmProfile | null>(null);
  const [sel, setSel] = useState<number | null>(null);
  const [snd, setSnd] = useState<EmSounding | null>(null);
  const [comp, setComp] = useState<'quadrature' | 'inphase'>('quadrature');
  const svgRef = useRef<SVGSVGElement>(null);
  useEffect(() => { if (ds) api.geoLines(ds.id).then((l) => { setLines(l.map((x) => x.line)); setLine(l[0]?.line ?? null); }).catch((e) => st.toast('error', e.message)); }, [ds?.id]);
  useEffect(() => { if (ds && line !== null) api.emProfile(ds.id, meta?.line_field ? line : null).then((p) => { setProf(p); setSel(0); }).catch((e) => st.toast('error', e.message)); }, [ds?.id, line]);
  useEffect(() => { if (ds && prof && sel !== null && prof.ids[sel] !== undefined) api.emSounding(ds.id, prof.ids[sel]).then(setSnd).catch((e) => st.toast('error', e.message)); }, [prof, sel]);
  const tdem = prof?.system === 'tdem';
  const shown = useMemo(() => prof?.channels.filter((c) => (prof.system === 'fdem' ? (c.component === 'sigma_a' || c.component === comp) : true)) ?? [], [prof, comp]);
  const logY = tdem || shown.some((c) => c.component === 'sigma_a');
  if (!ds || !meta) return null;

  const W = 1000, L = 80, R = 150, T = 50, PH = 330;
  const profile = () => {
    if (!prof) return null;
    const d = prof.distance;
    const vals = shown.flatMap((c) => c.values).filter((v): v is number => v !== null && (!logY || v > 0));
    if (!vals.length) return <text x={L} y={T + 20}>No positive values to plot on a log axis.</text>;
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (!logY) { const p = (hi - lo) * 0.05 || 1; lo -= p; hi += p; }
    const dmax = d[d.length - 1] || 1;
    const X = (x: number) => L + (x / dmax) * (W - L - R);
    const Y = (v: number) => T + PH * (1 - (logY ? (Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo) || 1) : (v - lo) / (hi - lo)));
    const yt = logY ? logTicks(lo, hi) : Array.from({ length: 6 }, (_, i) => lo + (i * (hi - lo)) / 5);
    return (
      <g>
        {shown.map((c, k) => {
          let p = '', pen = false;
          c.values.forEach((v, i) => { if (v === null || (logY && v <= 0)) { pen = false; return; } p += `${pen ? 'L' : 'M'}${X(d[i]).toFixed(1)},${Y(v).toFixed(1)}`; pen = true; });
          const col = PALETTE[k % PALETTE.length];
          const lab = c.time_s !== undefined ? `${fmtNum(c.time_s * 1000, 3)} ms` : `${c.coil} ${fmtNum(c.frequency_hz, 0)} Hz ${fmtNum(c.separation_m, 1)} m`;
          return <g key={c.field}><path d={p} fill="none" stroke={col} strokeWidth={1.3} />{(!tdem || k % Math.ceil(shown.length / 12) === 0) && <text x={W - R + 8} y={T + 12 + (tdem ? Math.floor(k / Math.ceil(shown.length / 12)) : k) * 14} fontSize={10.5} fill={col} fontFamily={FONT}>{lab}</text>}</g>;
        })}
        {sel !== null && <line x1={X(d[sel])} x2={X(d[sel])} y1={T} y2={T + PH} stroke="#c92a2a" strokeDasharray="4 3" />}
        <rect x={L} y={T} width={W - L - R} height={PH} fill="transparent" stroke="#333" style={{ cursor: 'crosshair' }} data-testid="em-profile-hit"
          onClick={(e) => { const r = (e.currentTarget as SVGRectElement).getBoundingClientRect(); const x = ((e.clientX - r.left) / r.width) * dmax; let best = 0; d.forEach((v, i) => { if (Math.abs(v - x) < Math.abs(d[best] - x)) best = i; }); setSel(best); }} />
        {yt.map((v) => <g key={v}><line x1={L - 5} x2={L} y1={Y(v)} y2={Y(v)} stroke="#333" /><text x={L - 8} y={Y(v) + 4} textAnchor="end" fontSize={10} fontFamily={FONT}>{fmtNum(v, 3)}</text></g>)}
        {Array.from({ length: 6 }, (_, i) => (i * dmax) / 5).map((x) => <text key={x} x={X(x)} y={T + PH + 16} textAnchor="middle" fontSize={10} fontFamily={FONT}>{fmtNum(x, 0)}</text>)}
        <text x={L + (W - L - R) / 2} y={T + PH + 34} textAnchor="middle" fontSize={11} fontFamily={FONT}>Distance along line (m)</text>
        <text transform={`translate(${L - 58},${T + PH / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fontFamily={FONT}>{shown[0]?.component === 'sigma_a' ? 'σa (mS/m)' : shown[0]?.component === 'rho_a' ? 'ρa (Ω·m)' : `${prof.system === 'fdem' ? comp : 'dBz/dt'} (${shown[0]?.units ?? ''})`}</text>
      </g>
    );
  };
  const sounding = () => {
    if (!snd) return null;
    const pts = snd.channels.filter((c) => (snd.system === 'tdem' ? c.time_s !== undefined : true));
    const oy = T + PH + 90, w = 300, h = 220;
    const isT = snd.system === 'tdem';
    const xs = pts.map((c) => (isT ? c.time_s! : c.frequency_hz!)).filter((v) => v > 0);
    const ys = pts.map((c) => c.value).filter((v): v is number => v !== null && v > 0);
    if (!xs.length || !ys.length) return <text x={L} y={oy}>No positive values at this station.</text>;
    const [x0, x1] = [Math.min(...xs) / 1.3, Math.max(...xs) * 1.3];
    const [y0, y1] = [Math.min(...ys) / 1.5, Math.max(...ys) * 1.5];
    const X = (v: number) => L + ((Math.log10(v) - Math.log10(x0)) / (Math.log10(x1) - Math.log10(x0))) * w;
    const Y = (v: number) => oy + h * (1 - (Math.log10(v) - Math.log10(y0)) / (Math.log10(y1) - Math.log10(y0)));
    const groups = isT ? [pts] : (['sigma_a', 'quadrature', 'inphase'] as const).map((k) => pts.filter((c) => c.component === k)).filter((g) => g.length);
    return (
      <g data-testid="em-sounding">
        <text x={L} y={oy - 14} fontSize={12} fontWeight={600} fontFamily={FONT}>{`Station ${snd.station ?? snd.fid} · E ${fmtNum(snd.x, 1)} N ${fmtNum(snd.y, 1)}`}</text>
        <rect x={L} y={oy} width={w} height={h} fill="none" stroke="#333" />
        {groups.map((g, k) => {
          const sorted = [...g].sort((a, b) => (isT ? a.time_s! - b.time_s! : a.frequency_hz! - b.frequency_hz!));
          const col = PALETTE[k];
          const p = sorted.filter((c) => c.value !== null && c.value > 0).map((c, i) => `${i ? 'L' : 'M'}${X(isT ? c.time_s! : c.frequency_hz!).toFixed(1)},${Y(c.value!).toFixed(1)}`).join('');
          return <g key={k}><path d={p} fill="none" stroke={col} strokeWidth={1.4} />{sorted.map((c) => c.value !== null && c.value > 0 && <circle key={c.field} cx={X(isT ? c.time_s! : c.frequency_hz!)} cy={Y(c.value)} r={2.6} fill={col} />)}
            {!isT && <text x={L + w + 10} y={oy + 14 + k * 14} fontSize={10.5} fill={col} fontFamily={FONT}>{g[0].component === 'sigma_a' ? 'σa (mS/m)' : `${g[0].component} (${g[0].units})`}</text>}</g>;
        })}
        {logTicks(x0, x1).map((v) => <text key={v} x={X(v)} y={oy + h + 14} textAnchor="middle" fontSize={10} fontFamily={FONT}>{isT ? fmtNum(v * 1000, 3) : fmtNum(v, 0)}</text>)}
        {logTicks(y0, y1).map((v) => <text key={v} x={L - 6} y={Y(v) + 4} textAnchor="end" fontSize={10} fontFamily={FONT}>{fmtNum(v, 3)}</text>)}
        <text x={L + w / 2} y={oy + h + 30} textAnchor="middle" fontSize={11} fontFamily={FONT}>{isT ? 'Time after turn-off (ms)' : 'Frequency (Hz)'}</text>
        {isT && <text transform={`translate(${L - 58},${oy + h / 2}) rotate(-90)`} textAnchor="middle" fontSize={11} fontFamily={FONT}>{snd.channel_kind === 'apparent_resistivity' ? 'ρa (Ω·m)' : `dBz/dt (${pts[0]?.units})`}</text>}
      </g>
    );
  };
  const totalH = T + PH + 90 + 220 + 50;
  return (
    <div className="composer section-viewer" data-testid="em-viewer">
      <div className="composer-head">
        <Zap size={16} /><strong>Electromagnetics — {ds.name}</strong>
        {lines.length > 1 && <select value={line ?? ''} onChange={(e) => setLine(e.target.value)} style={{ marginLeft: 12 }} data-testid="em-line">{lines.map((l) => <option key={l}>{l}</option>)}</select>}
        {prof?.system === 'fdem' && meta.channel_kind === 'em_response' && <select value={comp} onChange={(e) => setComp(e.target.value as 'quadrature' | 'inphase')} style={{ marginLeft: 8 }}><option value="quadrature">Quadrature</option><option value="inphase">In-phase</option></select>}
        <span className="sb-spacer" />
        <button className="btn" onClick={() => downloadSvg(svgRef.current, `${ds.name.replace(/[^\w-]+/g, '_')}_em_${line ?? ''}.svg`)} data-testid="em-export-svg"><FileDown size={14} /> SVG</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        <svg ref={svgRef} viewBox={`0 0 ${W} ${totalH}`} width="100%" style={{ background: '#fff', maxWidth: W }} xmlns="http://www.w3.org/2000/svg" data-testid="em-svg">
          <rect width={W} height={totalH} fill="#fff" />
          <text x={L} y={22} fontSize={14} fontWeight={700} fontFamily={FONT}>{`${ds.name}${line && meta.line_field ? ` — line ${line}` : ''}`}</text>
          <text x={L} y={38} fontSize={10.5} fill="#444" fontFamily={FONT}>{`${meta.em?.system?.toUpperCase()} · ${meta.channel_kind.replace(/_/g, ' ')}${logY ? ' · log scale' : ''} · click the profile to choose a station`}</text>
          {/synthetic/i.test(`${ds.name} ${ds.source_filename ?? ''}`) && <text x={W - 20} y={22} textAnchor="end" fontSize={12} fontWeight={700} fill="#c92a2a" fontFamily={FONT}>SYNTHETIC DATA</text>}
          {profile()}
          {sounding()}
        </svg>
      </div>
    </div>
  );
}

