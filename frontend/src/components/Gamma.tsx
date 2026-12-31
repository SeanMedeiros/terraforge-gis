import { Activity, FileJson, Play, X as XIcon } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Dataset } from '../api/types';
import { useStore } from '../store/store';
import { trackJob } from './ProcessingPanel';
import { Field, Modal, fmtNum } from './ui';
import { CALIB_KEYS, spectrumPrefixes, type GammaSystem } from '../utils/gamma';

const WIN_COLOURS: Record<string, string> = { K: '#e8590c', U: '#1c7ed6', Th: '#2f9e44', TC: '#adb5bd' };

/** Geophysics ▸ Process gamma-ray spectra: spectra layer + system file (calibration) → K, eU, eTh. */
export function GammaProcessDialog({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const layers = Object.values(st.datasets).filter((d) => d.kind === 'vector' && (d.geometry_type ?? '').endsWith('Point')
    && spectrumPrefixes(((d.metadata.fields as { name: string }[] | undefined) ?? []).map((f) => f.name)).length > 0);
  const [dsId, setDsId] = useState(layers[0]?.id ?? '');
  const ds = st.datasets[dsId] as Dataset | undefined;
  const names = ((ds?.metadata.fields as { name: string }[] | undefined) ?? []).map((f) => f.name);
  const prefixes = spectrumPrefixes(names);
  const [sys, setSys] = useState<GammaSystem | null>(null);
  const [sysName, setSysName] = useState('');
  const [f, setF] = useState({ prefix: prefixes[0]?.prefix ?? 'CH', live: '', cosmic: '', cosmicUnits: 'counts', height: '', temp: '', pres: '', nasvd: 8, name: '' });
  const fileRef = useRef<HTMLInputElement>(null);
  const pick = (want: string | undefined, ...pats: RegExp[]) => (want && names.includes(want) ? want : names.find((n) => pats.some((p) => p.test(n))) ?? '');
  useEffect(() => {
    setF((o) => ({ ...o, prefix: sys?.spectrum_prefix && prefixes.some((p) => p.prefix === sys.spectrum_prefix) ? sys.spectrum_prefix : prefixes[0]?.prefix ?? o.prefix,
      live: pick(sys?.live_time_field, /^live/i), cosmic: pick(sys?.cosmic_field, /^cosmic/i, /^cos/i), cosmicUnits: sys?.cosmic_units ?? 'counts',
      height: pick(sys?.height_field, /radalt/i, /^alt/i, /height/i, /clearance/i), temp: pick(sys?.temperature_field, /^temp/i, /^t_?c$/i),
      pres: pick(sys?.pressure_field, /^pres/i, /baro/i), name: ds ? `${ds.name} — K, eU, eTh` : '' }));
  }, [dsId, sys]);
  const loadSystem = async (file: File | undefined) => {
    if (!file) return;
    try {
      const j = JSON.parse(await file.text()) as GammaSystem;
      const missing = CALIB_KEYS.filter((k) => !(k in j));
      if (missing.length) { st.toast('error', `System file lacks: ${missing.join(', ')}`); return; }
      if (!(j.gain_kev > 0)) { st.toast('error', 'System file lacks the energy calibration (gain_kev)'); return; }
      setSys(j); setSysName(file.name);
    } catch (e) { st.toast('error', `Not a JSON system file: ${(e as Error).message}`); }
  };
  const nch = prefixes.find((p) => p.prefix === f.prefix)?.n ?? 0;
  const run = async () => {
    if (!st.project || !ds || !sys) return;
    const params: Record<string, unknown> = {
      spectrum_prefix: f.prefix, gain_kev: sys.gain_kev, offset_kev: sys.offset_kev ?? 0, cosmic_field: f.cosmic, cosmic_units: f.cosmicUnits,
      height_field: f.height, nasvd_components: f.nasvd, output_name: f.name || undefined,
      ...(f.live ? { live_time_field: f.live } : { live_time_s: sys.live_time_s ?? 1 }),
      ...(f.temp ? { temperature_field: f.temp } : { temperature_c: sys.temperature_c ?? 15 }),
      ...(f.pres ? { pressure_field: f.pres } : { pressure_kpa: sys.pressure_kpa ?? 101.325 }),
      calibration: Object.fromEntries(CALIB_KEYS.map((k) => [k, (sys as unknown as Record<string, unknown>)[k]])),
    };
    try {
      const v = await api.validateJob(st.project.id, 'radiometrics.spectral', { spectra: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, 'radiometrics.spectral', { spectra: ds.id }, params)).id);
      st.toast('info', 'Spectral processing queued — progress in the processing panel');
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  const outputs = Object.values(st.datasets).filter((d) => d.metadata.gamma_spectral && (d.metadata as any).derived_from === dsId);
  const sel = (v: string, set: (s: string) => void, testId: string, allowNone = false) => (
    <select value={v} onChange={(e) => set(e.target.value)} data-testid={testId}>
      {allowNone ? <option value="">— constant from the system file —</option> : <option value="">—</option>}
      {names.filter((n) => !/^\D+\d+$/.test(n) || !prefixes.some((p) => n.startsWith(p.prefix))).map((n) => <option key={n}>{n}</option>)}
    </select>
  );
  const c = sys;
  return (
    <Modal title="Process gamma-ray spectra" onClose={onClose} width={760} testId="gamma-dialog"
      footer={<><button className="btn" onClick={onClose}>Close</button>
        <button className="btn primary" disabled={!ds || !sys || !f.cosmic || !f.height || nch < 64} onClick={run} data-testid="gamma-run"><Play size={13} /> Process</button></>}>
      {!layers.length && <p className="small" style={{ color: '#c92a2a' }}>No point layer with spectrum fields (a prefix followed by the channel number, e.g. CH000 … CH255). Import the spectra first (Geophysics ▸ Import survey points).</p>}
      <Field label="Spectra layer"><select value={dsId} onChange={(e) => setDsId(e.target.value)} data-testid="gamma-layer">
        {layers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>
      {ds && <Field label="Spectrum fields"><select value={f.prefix} onChange={(e) => setF({ ...f, prefix: e.target.value })} data-testid="gamma-prefix">
        {prefixes.map((p) => <option key={p.prefix} value={p.prefix}>{`${p.prefix}0 … ${p.prefix}${p.n - 1} (${p.n} channels)`}</option>)}</select></Field>}
      <Field label="System file (calibration)" hint="JSON with the energy calibration, backgrounds, stripping ratios, attenuation coefficients and sensitivities of the spectrometer — from its calibration report. Nothing is assumed.">
        <div className="row gap">
          <button className="btn" onClick={() => fileRef.current?.click()} data-testid="gamma-system-btn"><FileJson size={13} /> Load system file…</button>
          <input ref={fileRef} type="file" accept=".json,application/json" style={{ display: 'none' }} onChange={(e) => loadSystem(e.target.files?.[0])} data-testid="gamma-system-file" />
          <span className="small muted" data-testid="gamma-system-name">{sysName || 'none loaded'}</span>
        </div>
      </Field>
      {c && <table className="grid small" data-testid="gamma-calibration"><thead><tr><th /><th>K</th><th>U</th><th>Th</th><th>TC</th></tr></thead><tbody>
        <tr><td>Window (keV)</td><td>1370–1570</td><td>1660–1860</td><td>2410–2810</td><td>400–2810</td></tr>
        <tr><td>Aircraft (cps)</td>{(['K', 'U', 'Th', 'TC'] as const).map((w) => <td key={w}>{fmtNum(c.aircraft_cps[w], 3)}</td>)}</tr>
        <tr><td>Cosmic (per cps)</td>{(['K', 'U', 'Th', 'TC'] as const).map((w) => <td key={w}>{fmtNum(c.cosmic_per_cps[w], 4)}</td>)}</tr>
        <tr><td>Radon (cps)</td>{(['K', 'U', 'Th', 'TC'] as const).map((w) => <td key={w}>{fmtNum(c.radon_cps[w], 3)}</td>)}</tr>
        <tr><td>μ (1/m)</td>{(['K', 'U', 'Th', 'TC'] as const).map((w) => <td key={w}>{c.attenuation_per_m[w] ? fmtNum(c.attenuation_per_m[w], 5) : '—'}</td>)}</tr>
        <tr><td>Sensitivity at {fmtNum(c.nominal_height_m, 0)} m</td><td>{fmtNum(c.sensitivity.K, 3)} cps/%</td><td>{fmtNum(c.sensitivity.U, 3)} cps/ppm</td><td>{fmtNum(c.sensitivity.Th, 3)} cps/ppm</td><td /></tr>
        <tr><td>Stripping</td><td colSpan={4}>{`α ${fmtNum(c.stripping.alpha, 4)}  β ${fmtNum(c.stripping.beta, 4)}  γ ${fmtNum(c.stripping.gamma, 4)}  a ${fmtNum(c.stripping.a ?? 0, 4)} · per metre: ${fmtNum(c.stripping.d_alpha ?? 0.00049, 6)}, ${fmtNum(c.stripping.d_beta ?? 0.00065, 6)}, ${fmtNum(c.stripping.d_gamma ?? 0.00069, 6)}`}</td></tr>
        <tr><td>Energy</td><td colSpan={4}>{`${fmtNum(c.gain_kev, 4)} keV/channel, channel 0 at ${fmtNum(c.offset_kev ?? 0, 2)} keV → ${nch} channels reach ${fmtNum((c.offset_kev ?? 0) + c.gain_kev * (nch - 0.5), 0)} keV`}</td></tr>
      </tbody></table>}
      {ds && <div className="row gap wrap">
        <Field label="Live time (s)">{sel(f.live, (v) => setF({ ...f, live: v }), 'gamma-live', true)}</Field>
        <Field label="Cosmic channel">{sel(f.cosmic, (v) => setF({ ...f, cosmic: v }), 'gamma-cosmic')}
          <select value={f.cosmicUnits} onChange={(e) => setF({ ...f, cosmicUnits: e.target.value })}><option value="counts">counts</option><option value="cps">cps</option></select></Field>
        <Field label="Height above ground (m)">{sel(f.height, (v) => setF({ ...f, height: v }), 'gamma-height')}</Field>
        <Field label="Air temperature (°C)">{sel(f.temp, (v) => setF({ ...f, temp: v }), 'gamma-temp', true)}</Field>
        <Field label="Air pressure (kPa)">{sel(f.pres, (v) => setF({ ...f, pres: v }), 'gamma-pres', true)}</Field>
        <Field label="NASVD components" hint="0 = no noise reduction. IAEA: typically 8. Look at the singular values in the viewer: components above the flat noise tail carry signal.">
          <input type="number" min={0} max={64} value={f.nasvd} onChange={(e) => setF({ ...f, nasvd: Math.max(0, Math.min(64, Math.round(+e.target.value))) })} style={{ width: 60 }} data-testid="gamma-nasvd" /></Field>
        <Field label="Output name"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} style={{ width: 300 }} /></Field>
      </div>}
      <p className="small muted">Steps (IAEA-TECDOC-1363 ch. 5): live time → NASVD → standard windows → aircraft + cosmic background → radon → stripping at the STP height → attenuation to the nominal height → sensitivities. The result is a radiometric survey in % and ppm: grid it, compute dose rate and ratios or a ternary image in the Geophysics panel.</p>
      {!!outputs.length && <table className="grid small" data-testid="gamma-outputs"><tbody>
        {outputs.map((o) => { const g = o.metadata.gamma_spectral as Record<string, any>; return (
          <tr key={o.id}><td>{o.name}</td><td>{`${g.n_processed}/${g.n_spectra} spectra · NASVD ${g.nasvd_components || 'off'} · median K ${fmtNum(g.medians?.K, 2)} %, eU ${fmtNum(g.medians?.U, 2)}, eTh ${fmtNum(g.medians?.Th, 2)} ppm`}</td>
            <td><button className="icon-btn" title="Spectra and NASVD" onClick={() => st.openDialog('gamma-view', { datasetId: o.id })} data-testid={`gamma-open-${o.name}`}><Activity size={14} /></button></td></tr>); })}
      </tbody></table>}
    </Modal>
  );
}

interface Spectra {
  energy_kev: number[]; mean_raw: number[]; mean_clean: number[]; windows: Record<string, [number, number]>;
  nasvd: { n_components: number; singular_values: number[]; explained: number[]; components: number[][] };
  n_stored: number; sample: number; fid: number; raw: number[]; clean: number[]; summary: Record<string, any>;
}

function SpectrumPlot({ e, series, wins, w, h, log, title, testId }: {
  e: number[]; series: { y: (number | null)[]; colour: string; label: string; width?: number }[]; wins: Record<string, [number, number]>; w: number; h: number; log: boolean; title: string; testId?: string;
}) {
  const ML = 56, MR = 12, MT = 22, MB = 30;
  const vals = series.flatMap((s) => s.y).filter((v): v is number => v !== null && (log ? v > 0 : true));
  const emax = e[e.length - 1];
  let lo = log ? Math.max(Math.min(...vals), Math.max(...vals) * 1e-5) : Math.min(0, ...vals);
  let hi = Math.max(...vals);
  if (!(hi > lo)) { lo = log ? 1e-3 : 0; hi = 1; }
  const X = (x: number) => ML + (x / emax) * (w - ML - MR);
  const Y = (y: number) => MT + (h - MT - MB) * (1 - (log ? (Math.log10(Math.max(y, lo)) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) : (y - lo) / (hi - lo)));
  return (
    <svg viewBox={`0 0 ${w} ${h}`} width="100%" style={{ background: '#fff', border: '1px solid #ddd' }} data-testid={testId}>
      <text x={ML} y={14} fontSize={11} fontWeight={600}>{title}</text>
      {Object.entries(wins).filter(([k]) => k !== 'TC').map(([k, [a, b]]) => (
        <g key={k}><rect x={X(a)} y={MT} width={X(b) - X(a)} height={h - MT - MB} fill={WIN_COLOURS[k]} opacity={0.12} />
          <text x={(X(a) + X(b)) / 2} y={h - MB - 4} fontSize={10} fill={WIN_COLOURS[k]} textAnchor="middle">{k}</text></g>))}
      {series.map((s, i) => <polyline key={i} fill="none" stroke={s.colour} strokeWidth={s.width ?? 1.2}
        points={s.y.map((v, j) => (v === null || (log && v <= 0) ? '' : `${X(e[j]).toFixed(1)},${Y(v).toFixed(1)}`)).filter(Boolean).join(' ')} />)}
      <rect x={ML} y={MT} width={w - ML - MR} height={h - MT - MB} fill="none" stroke="#333" />
      {[0, 500, 1000, 1500, 2000, 2500, 3000].filter((x) => x <= emax).map((x) => <text key={x} x={X(x)} y={h - MB + 14} fontSize={9.5} textAnchor="middle" fill="#555">{x}</text>)}
      <text x={w - MR} y={h - 4} fontSize={9.5} textAnchor="end" fill="#555">keV</text>
      <text x={ML - 4} y={MT + 8} fontSize={9.5} textAnchor="end" fill="#555">{fmtNum(hi, 3)}</text>
      <text x={ML - 4} y={h - MB} fontSize={9.5} textAnchor="end" fill="#555">{fmtNum(lo, 3)}</text>
      {series.map((s, i) => <g key={`l${i}`}><line x1={w - MR - 220} x2={w - MR - 200} y1={MT + 12 + 13 * i} y2={MT + 12 + 13 * i} stroke={s.colour} strokeWidth={2} />
        <text x={w - MR - 196} y={MT + 15 + 13 * i} fontSize={10}>{s.label}</text></g>)}
    </svg>
  );
}

export function GammaViewer({ payload, onClose }: { payload: { datasetId: string }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [sample, setSample] = useState<number | undefined>();
  const [d, setD] = useState<Spectra | null>(null);
  useEffect(() => {
    api.gammaSpectra(payload.datasetId, sample).then((r) => setD(r as unknown as Spectra)).catch((e) => st.toast('error', (e as Error).message));
  }, [payload.datasetId, sample]);
  const scree = useMemo(() => (d ? d.nasvd.explained.slice(0, 40) : []), [d]);
  if (!d) return <div className="composer section-viewer" data-testid="gamma-viewer"><div className="composer-head"><strong>Loading…</strong></div></div>;
  const k = d.nasvd.n_components;
  const s = d.summary;
  const W = 1180;
  const sw = 520, sh = 230, SL = 56, SB = 30, ST = 22;
  const smin = Math.max(Math.min(...scree.filter((v) => v > 0)), 1e-8), smax = Math.max(...scree);
  const SX = (i: number) => SL + (i / Math.max(1, scree.length - 1)) * (sw - SL - 12);
  const SY = (v: number) => ST + (sh - ST - SB) * (1 - (Math.log10(Math.max(v, smin)) - Math.log10(smin)) / Math.max(1e-9, Math.log10(smax) - Math.log10(smin)));
  const comps = ['#1c7ed6', '#e8590c', '#2f9e44', '#ae3ec9', '#f08c00', '#0b7285', '#c92a2a', '#5c940d'];
  return (
    <div className="composer section-viewer" data-testid="gamma-viewer">
      <div className="composer-head">
        <strong>{ds?.name ?? 'Spectra'}</strong>
        <span className="small muted">{`${s.n_processed}/${s.n_spectra} spectra · ${s.n_channels} channels × ${fmtNum(s.gain_kev, 3)} keV · NASVD ${k ? `${k} components` : 'off'}`}</span>
        <span style={{ flex: 1 }} />
        <button className="icon-btn" onClick={onClose} aria-label="Close"><XIcon size={16} /></button>
      </div>
      <div className="composer-body" style={{ display: 'block', overflow: 'auto', padding: 12 }}>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, alignItems: 'start' }}>
          <div><SpectrumPlot e={d.energy_kev} wins={d.windows} w={W / 2} h={260} log title="Mean spectrum (cps per channel, log)" testId="gamma-mean"
            series={[{ y: d.mean_raw, colour: '#868e96', label: k ? 'raw (same mean: under the blue line)' : 'raw', width: 3 }, { y: d.mean_clean, colour: '#1c7ed6', label: k ? `after NASVD (${k})` : 'used' }]} /></div>
          <div>
            {k > 0 ? <svg viewBox={`0 0 ${sw} ${sh + 30}`} width="100%" style={{ background: '#fff', border: '1px solid #ddd' }} data-testid="gamma-scree">
              <text x={SL} y={14} fontSize={11} fontWeight={600}>NASVD: fraction of the sum of squares per component (log)</text>
              <rect x={SL} y={ST} width={sw - SL - 12} height={sh - ST - SB} fill="none" stroke="#333" />
              <polyline fill="none" stroke="#495057" strokeWidth={1.2} points={scree.map((v, i) => `${SX(i)},${SY(v)}`).join(' ')} />
              {scree.map((v, i) => <circle key={i} cx={SX(i)} cy={SY(v)} r={3} fill={i < k ? '#1c7ed6' : '#adb5bd'}><title>{`component ${i + 1}: ${fmtNum(v, 4)}`}</title></circle>)}
              <line x1={(SX(k - 1) + SX(k)) / 2} x2={(SX(k - 1) + SX(k)) / 2} y1={ST} y2={sh - SB} stroke="#c92a2a" strokeDasharray="4 3" />
              <text x={(SX(k - 1) + SX(k)) / 2 + 4} y={ST + 12} fontSize={10} fill="#c92a2a">{`kept: ${k}`}</text>
              <text x={SL} y={sh - SB + 14} fontSize={9.5} fill="#555">1</text>
              <text x={sw - 12} y={sh - SB + 14} fontSize={9.5} textAnchor="end" fill="#555">{scree.length}</text>
              <text x={SL} y={sh + 22} fontSize={9.5} fill="#555">Signal stands above the flat noise tail: keep those components only.</text>
            </svg> : <p className="small muted">NASVD was not applied.</p>}
          </div>
        </div>
        <div className="row gap" style={{ alignItems: 'center', margin: '8px 0' }}>
          <label className="small">Spectrum <input type="range" min={0} max={d.n_stored - 1} value={d.sample} onChange={(e) => setSample(+e.target.value)} style={{ width: 360 }} data-testid="gamma-sample" /></label>
          <span className="small" data-testid="gamma-sample-label">{`${d.sample + 1} of ${d.n_stored} stored (feature ${d.fid})`}</span>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, alignItems: 'start' }}>
          <div><SpectrumPlot e={d.energy_kev} wins={d.windows} w={W / 2} h={260} log={false} title="One spectrum (cps per channel)" testId="gamma-one"
            series={[{ y: d.raw, colour: '#adb5bd', label: 'raw', width: 1 }, ...(k ? [{ y: d.clean, colour: '#c92a2a', label: 'after NASVD', width: 1.6 }] : [])]} /></div>
          <div>{k > 0 && <SpectrumPlot e={d.energy_kev} wins={d.windows} w={W / 2} h={260} log={false} title="NASVD components (normalised space)" testId="gamma-components"
            series={d.nasvd.components.slice(0, Math.min(k, 6)).map((c, i) => ({ y: c, colour: comps[i % comps.length], label: `component ${i + 1}` }))} />}</div>
        </div>
        <p className="small muted" data-testid="gamma-chain">{`Chain: ${(s.chain as string[]).join(' → ')}. Median K ${fmtNum(s.medians?.K, 3)} %, eU ${fmtNum(s.medians?.U, 3)} ppm, eTh ${fmtNum(s.medians?.Th, 3)} ppm.`}</p>
      </div>
    </div>
  );
}
