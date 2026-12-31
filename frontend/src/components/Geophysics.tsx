import { Activity, Grid3x3, Loader2, Play, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Dataset, GeoProfile, GeoSurveyMeta, SurveyVariogram } from '../api/types';
import { KRIGE_DEFAULTS, krigeParams, type KrigeForm } from '../utils/krige';
import { EmFields, EmProducts, emChannelFields, emInfoDefaults } from './EM';
import { flattenLayers, useStore } from '../store/store';
import { niceStep, ticks } from '../utils/sectionGeom';
import { trackJob } from './ProcessingPanel';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, fmtNum } from './ui';

const numericFields = (d: Dataset) => (d.metadata.fields ?? []).filter((f) => ['real', 'integer', 'float', 'int'].includes(f.type)).map((f) => f.name);
const allFields = (d: Dataset) => (d.metadata.fields ?? []).map((f) => f.name);
const pick = (names: string[], ...cands: RegExp[]) => names.find((n) => cands.some((c) => c.test(n))) ?? null;
const metaOf = (d: Dataset | undefined) => (d?.metadata.geophysics as GeoSurveyMeta | undefined) ?? undefined;

type RegForm = Omit<GeoSurveyMeta, 'qc' | 'registered_at'>;

function initialFormMag(d: Dataset): RegForm {
  const nums = numericFields(d);
  const names = allFields(d);
  return {
    method: 'magnetics', channel: pick(nums, /^tmi$/i, /mag/i, /^t$/i, /nt$/i) ?? nums[0] ?? '', channel_kind: 'total_field', units: 'nT',
    line_field: pick(names, /^line/i, /^ln$/i, /linha/i), order_field: pick(nums, /^fid/i, /fiducial/i, /^time/i, /^t_?s$/i),
    data_status: 'raw', survey: { platform: 'unknown' }, field: null,
  };
}

function initialForm(d: Dataset): RegForm {
  const m = metaOf(d);
  if (m) { const { qc: _q, registered_at: _r, ...rest } = m; return rest; }
  const isGrav = numericFields(d).some((n) => /^(reading|grav|g_?obs|dial)/i.test(n));
  if (isGrav) return gravityDefaults(d);
  const nn = numericFields(d);
  if (pick(nn, /^k(_|$)/i, /^k_?pct/i, /potass/i) && pick(nn, /^e?th/i) && pick(nn, /^e?u(_|$)/i, /^eu/i)) return radioDefaults(d);
  if (nn.some((n) => /^q(uad)?[_-]/i.test(n)) || nn.filter((n) => /^(g|gate|ch)_?\d+$/i.test(n)).length >= 3) return emDefaults(d);
  const nums = numericFields(d);
  const names = allFields(d);
  return {
    method: 'magnetics', channel: pick(nums, /^tmi$/i, /mag/i, /^t$/i, /nt$/i) ?? nums[0] ?? '', channel_kind: 'total_field', units: 'nT',
    line_field: pick(names, /^line/i, /^ln$/i, /linha/i), order_field: pick(nums, /^fid/i, /fiducial/i, /^time/i, /^t_?s$/i),
    data_status: 'raw', survey: { platform: 'unknown' }, field: null,
  };
}

function gravityDefaults(d: Dataset): RegForm {
  const nums = numericFields(d);
  const names = allFields(d);
  const reading = pick(nums, /^reading/i, /^dial/i);
  const gobs = pick(nums, /^g_?obs/i, /^grav/i);
  return {
    method: 'gravity', channel: reading ?? gobs ?? nums[0] ?? '', channel_kind: reading ? 'relative_reading' : 'observed_gravity',
    units: reading ? 'meter units' : 'mGal', line_field: null, order_field: null, data_status: 'raw', survey: { platform: 'ground' }, field: null,
    gravity: { elevation_field: pick(nums, /^elev/i, /^alt/i, /^h$/i, /^z$/i, /height/i) ?? '', height_type: 'orthometric', geoid_field: pick(nums, /geoid/i, /^n$/i, /undul/i),
      station_field: pick(names, /^station/i, /^stn/i, /^est/i), time_field: pick(names, /^time/i, /date/i, /hora/i), base_field: pick(names, /^base/i),
      base_gravity_mgal: null, calibration_factor: 1, datum: null },
  };
}

function radioDefaults(d: Dataset): RegForm {
  const nums = numericFields(d);
  const names = allFields(d);
  const k = pick(nums, /^k_?pct/i, /^k(_|$)/i, /potass/i) ?? nums[0] ?? '';
  return {
    method: 'radiometrics', channel: k, channel_kind: 'concentration', units: '%', line_field: pick(names, /^line/i), order_field: pick(nums, /^fid/i, /^time/i),
    data_status: 'corrected', survey: { platform: 'airborne' }, field: null, gravity: null,
    radiometrics: { k_field: k, u_field: pick(nums, /^eu/i, /^u(_|$)/i) ?? '', th_field: pick(nums, /^eth/i, /^th(_|$)/i) ?? '', tc_field: pick(nums, /^tc/i, /^dose/i, /total/i),
      k_units: '%', u_units: 'ppm', th_units: 'ppm', tc_units: null, corrections_applied: null },
  };
}

function emDefaults(d: Dataset): RegForm {
  const e = emInfoDefaults(d);
  const names = allFields(d);
  const nums = numericFields(d);
  const ch = e.system === 'fdem' ? (e.fdem_channels[0]?.quadrature_field ?? nums[0] ?? '') : (e.tdem_gates[Math.floor(e.tdem_gates.length / 2)]?.field ?? nums[0] ?? '');
  return {
    method: 'electromagnetics', channel: ch, channel_kind: 'em_response', units: e.system === 'fdem' ? 'ppm' : (e.tdem_units ?? ''),
    line_field: pick(names, /^line/i), order_field: pick(nums, /^fid/i, /^dist/i, /^time/i), data_status: 'corrected',
    survey: { platform: 'ground' }, field: null, gravity: null, radiometrics: null, em: e,
  };
}

function RadioFields({ f, setF, ds }: { f: RegForm; setF: (f: RegForm) => void; ds: Dataset }) {
  const r = f.radiometrics!;
  const nums = numericFields(ds);
  const set = (p: Partial<typeof r>) => setF({ ...f, radiometrics: { ...r, ...p } });
  const sel = (v: string, on: (x: string) => void, id: string) => <select value={v} onChange={(e) => on(e.target.value)} data-testid={id}><option value="">—</option>{nums.map((n) => <option key={n}>{n}</option>)}</select>;
  return (
    <div className="box" data-testid="geo-radio">
      <div className="row gap">
        <Field label="K field">{sel(r.k_field, (x) => set({ k_field: x }), 'rad-k')}</Field>
        <Field label="eU field">{sel(r.u_field, (x) => set({ u_field: x }), 'rad-u')}</Field>
        <Field label="eTh field">{sel(r.th_field, (x) => set({ th_field: x }), 'rad-th')}</Field>
      </div>
      <div className="row gap">
        <Field label="K units"><select value={r.k_units} onChange={(e) => set({ k_units: e.target.value as '%' | 'cps' })}><option>%</option><option>cps</option></select></Field>
        <Field label="eU units"><select value={r.u_units} onChange={(e) => set({ u_units: e.target.value as 'ppm' | 'cps' })}><option>ppm</option><option>cps</option></select></Field>
        <Field label="eTh units"><select value={r.th_units} onChange={(e) => set({ th_units: e.target.value as 'ppm' | 'cps' })}><option>ppm</option><option>cps</option></select></Field>
      </div>
      <Field label="Corrections applied by the source" hint="For data corrected elsewhere. Raw multichannel spectra: Geophysics ▸ Process gamma-ray spectra."><input value={r.corrections_applied ?? ''} onChange={(e) => set({ corrections_applied: e.target.value || null })} placeholder="IAEA-TECDOC-1363 processing by contractor…" /></Field>
    </div>
  );
}

/* ------------------------------------------------------------------ IGRF */

/** Decimal year or ISO date taken from the registered acquisition date, when it is a single date. */
export function igrfDateGuess(acq: string): string {
  const t = acq.trim();
  return /^\d{4}(\.\d+)?$/.test(t) || /^\d{4}-\d{2}-\d{2}([T ][\d:.]+Z?)?$/.test(t) ? t : '';
}

type FieldVal = NonNullable<RegForm['field']>;

/** A value typed over an IGRF-computed field direction is no longer the computed one: drop the IGRF attribution. */
export function manual(v: FieldVal): FieldVal {
  return v.model?.startsWith('IGRF-14 (computed') ? { ...v, model: '', epoch: null, latitude: null, longitude: null, height_m: null } : v;
}

function IgrfFill({ ds, date, onResult }: { ds: Dataset; date: string; onResult: (v: FieldVal) => void }) {
  const st = useStore();
  const b = ds.bounds_wgs84;
  const [p, setP] = useState(() => ({
    date: igrfDateGuess(date),
    lat: b ? ((b[1] + b[3]) / 2).toFixed(5) : '',
    lon: b ? ((b[0] + b[2]) / 2).toFixed(5) : '',
    h: '',
  }));
  const [res, setRes] = useState<{ definitive: boolean; warnings: string[]; sv: number[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const ready = p.date && p.lat !== '' && p.lon !== '' && p.h !== '';
  const run = async () => {
    setBusy(true);
    try {
      const r = await api.igrf({ latitude: +p.lat, longitude: +p.lon, height_m: +p.h, date: p.date });
      onResult({ inclination: +r.field.i.toFixed(3), declination: +r.field.d.toFixed(3), intensity_nt: +r.field.f.toFixed(1),
        model: 'IGRF-14 (computed by TerraForge)', epoch: r.date.toFixed(3), latitude: +p.lat, longitude: +p.lon, height_m: +p.h });
      setRes({ definitive: r.definitive, warnings: r.warnings, sv: [r.secular_variation.i, r.secular_variation.d, r.secular_variation.f] });
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="box" data-testid="igrf-fill">
      <div className="small"><b>Compute with IGRF-14</b> at the survey centre (defaults: centre of the layer extent, registered acquisition date).</div>
      <div className="row gap">
        <Field label="Date" hint="Decimal year (2024.62) or ISO date (2024-08-14)"><input value={p.date} onChange={(e) => setP({ ...p, date: e.target.value })} placeholder="2024-08-14" style={{ width: 110 }} data-testid="igrf-date" /></Field>
        <Field label="Latitude (°)"><input type="number" value={p.lat} onChange={(e) => setP({ ...p, lat: e.target.value })} style={{ width: 90 }} data-testid="igrf-lat" /></Field>
        <Field label="Longitude (°)"><input type="number" value={p.lon} onChange={(e) => setP({ ...p, lon: e.target.value })} style={{ width: 90 }} data-testid="igrf-lon" /></Field>
        <Field label="Height (m)" hint="Above the WGS84 ellipsoid: ground elevation + sensor height, or GNSS height"><input type="number" value={p.h} onChange={(e) => setP({ ...p, h: e.target.value })} style={{ width: 80 }} data-testid="igrf-h" /></Field>
        <button className="btn" onClick={run} disabled={busy || !ready} data-testid="igrf-run">{busy ? <Loader2 size={14} className="spin" /> : null} Compute</button>
      </div>
      {res && <div className="small muted" data-testid="igrf-result">
        Filled from IGRF-14{res.definitive ? ' (definitive model)' : ' (non-definitive model)'}. Secular variation: I {fmtNum(res.sv[0], 2)}′/yr, D {fmtNum(res.sv[1], 2)}′/yr, F {fmtNum(res.sv[2], 1)} nT/yr.
        {res.warnings.map((w) => <div key={w} className="warn-text">{w}</div>)}
      </div>}
    </div>
  );
}

/* ------------------------------------------------------------------ registration */

function RegisterForm({ ds, onDone }: { ds: Dataset; onDone: (d: Dataset) => void }) {
  const st = useStore();
  const [f, setF] = useState<RegForm>(() => initialForm(ds));
  const [busy, setBusy] = useState(false);
  const nums = numericFields(ds);
  const names = allFields(ds);
  const S = f.survey;
  const fld = f.field;
  const setS = (p: Partial<RegForm['survey']>) => setF({ ...f, survey: { ...S, ...p } });
  const numOrNull = (v: string) => (v === '' ? null : Number(v));
  const submit = async () => {
    setBusy(true);
    try {
      const r = await api.registerSurvey(ds.id, f);
      st.upsertDataset(r);
      for (const w of r.warnings) st.toast('warning', w);
      st.toast('success', `${ds.name} registered as a ${f.method} survey`);
      onDone(r);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="box" data-testid="geo-register">
      <div className="row gap">
        <Field label="Method">
          <select value={f.method} onChange={(e) => setF(e.target.value === 'gravity' ? gravityDefaults(ds) : e.target.value === 'radiometrics' ? radioDefaults(ds) : e.target.value === 'electromagnetics' ? emDefaults(ds) : { ...initialFormMag(ds) })} data-testid="geo-method">
            <option value="magnetics">Magnetics</option>
            <option value="gravity">Gravity</option><option disabled>Resistivity / IP — planned</option>
            <option value="radiometrics">Radiometrics</option><option value="electromagnetics">Electromagnetics (FDEM / TDEM)</option>
          </select>
        </Field>
        <Field label="Status of the values">
          <select value={f.data_status} onChange={(e) => setF({ ...f, data_status: e.target.value as RegForm['data_status'] })} data-testid="geo-status">
            <option value="raw">raw</option><option value="corrected">corrected (diurnal/levelling applied)</option><option value="processed">processed</option>
          </select>
        </Field>
      </div>
      <div className="row gap">
        <Field label="Channel"><select value={f.channel} onChange={(e) => setF({ ...f, channel: e.target.value })} data-testid="geo-channel">{nums.map((n) => <option key={n}>{n}</option>)}</select></Field>
        <Field label="Quantity"><select value={f.channel_kind} onChange={(e) => setF({ ...f, channel_kind: e.target.value as RegForm['channel_kind'] })} data-testid="geo-kind">
          {f.method === 'magnetics'
            ? <><option value="total_field">Total field (TMI)</option><option value="anomaly">Anomaly (IGRF removed)</option></>
            : f.method === 'gravity'
              ? <><option value="relative_reading">Relative meter reading (drift + base tie)</option><option value="observed_gravity">Observed (absolute) gravity, mGal</option></>
              : f.method === 'radiometrics'
                ? <><option value="concentration">Concentration (K %, eU/eTh ppm)</option><option value="count_rate">Count rate (cps)</option><option value="dose_rate">Dose rate</option></>
                : <><option value="em_response">Measured response (ppm / dBz/dt)</option><option value="apparent_conductivity">Apparent conductivity (delivered)</option><option value="apparent_resistivity">Apparent resistivity (delivered)</option></>}
        </select></Field>
        <Field label="Units"><input value={f.units} onChange={(e) => setF({ ...f, units: e.target.value })} style={{ width: 60 }} /></Field>
      </div>
      {f.method === 'gravity' && f.gravity && <GravityFields f={f} setF={setF} ds={ds} />}
      {f.method === 'radiometrics' && f.radiometrics && <RadioFields f={f} setF={setF} ds={ds} />}
      {f.method === 'electromagnetics' && f.em && <EmFields ds={ds} em={f.em} setEm={(em) => setF({ ...f, em, units: em.system === 'fdem' ? (em.fdem_channels[0]?.units ?? f.units) : (em.tdem_units ?? f.units) })} />}
      {f.method !== 'gravity' && <div className="row gap">
        <Field label="Line field"><select value={f.line_field ?? ''} onChange={(e) => setF({ ...f, line_field: e.target.value || null })} data-testid="geo-line"><option value="">— single line —</option>{names.map((n) => <option key={n}>{n}</option>)}</select></Field>
        <Field label="Order (fiducial/time)"><select value={f.order_field ?? ''} onChange={(e) => setF({ ...f, order_field: e.target.value || null })}><option value="">— storage order —</option>{nums.map((n) => <option key={n}>{n}</option>)}</select></Field>
      </div>}
      <div className="row gap">
        <Field label="Platform"><select value={S.platform} onChange={(e) => setS({ platform: e.target.value })}>{['unknown', 'ground', 'airborne', 'drone', 'marine'].map((p) => <option key={p}>{p}</option>)}</select></Field>
        <Field label="Line spacing (m)"><input type="number" value={S.line_spacing_m ?? ''} onChange={(e) => setS({ line_spacing_m: numOrNull(e.target.value) })} data-testid="geo-spacing" /></Field>
        <Field label="Sensor height (m)"><input type="number" value={S.sensor_height_m ?? ''} onChange={(e) => setS({ sensor_height_m: numOrNull(e.target.value) })} /></Field>
      </div>
      <div className="row gap">
        <Field label="Instrument"><input value={S.instrument ?? ''} onChange={(e) => setS({ instrument: e.target.value || null })} /></Field>
        <Field label="Acquisition date"><input value={S.acquisition_date ?? ''} onChange={(e) => setS({ acquisition_date: e.target.value || null })} placeholder="2026-08-14" /></Field>
      </div>
      <Field label="Corrections already applied by the source"><input value={S.processing_applied ?? ''} onChange={(e) => setS({ processing_applied: e.target.value || null })} placeholder="diurnal, tie-line levelling, IGRF-14 removed…" /></Field>
      {f.method === 'magnetics' && <><label className="check small"><input type="checkbox" checked={!!fld} onChange={(e) => setF({ ...f, field: e.target.checked ? { inclination: 0, declination: 0, model: '' } : null })} data-testid="geo-has-field" /> Geomagnetic field direction known (needed for RTP/RTE)</label>
      {fld && (
        <div className="row gap">
          <Field label="Inclination (°, + down)"><input type="number" value={fld.inclination} onChange={(e) => setF({ ...f, field: { ...manual(fld), inclination: +e.target.value } })} data-testid="geo-inc" /></Field>
          <Field label="Declination (°, east +)"><input type="number" value={fld.declination} onChange={(e) => setF({ ...f, field: { ...manual(fld), declination: +e.target.value } })} data-testid="geo-dec" /></Field>
          <Field label="F (nT)"><input type="number" value={fld.intensity_nt ?? ''} onChange={(e) => setF({ ...f, field: { ...manual(fld), intensity_nt: numOrNull(e.target.value) } })} /></Field>
          <Field label="Source / model"><input value={fld.model ?? ''} onChange={(e) => setF({ ...f, field: { ...fld, model: e.target.value } })} placeholder="IGRF-14, NOAA calculator" /></Field>
        </div>
      )}
      {fld && <IgrfFill ds={ds} date={S.acquisition_date ?? ''} onResult={(v) => setF({ ...f, field: v })} />}</>}
      <button className="btn primary" onClick={submit} disabled={busy || !f.channel} data-testid="geo-register-btn">{busy ? <Loader2 size={14} className="spin" /> : null} Save survey metadata</button>
    </div>
  );
}

function GravityFields({ f, setF, ds }: { f: RegForm; setF: (f: RegForm) => void; ds: Dataset }) {
  const g = f.gravity!;
  const nums = numericFields(ds);
  const names = allFields(ds);
  const set = (p: Partial<typeof g>) => setF({ ...f, gravity: { ...g, ...p } });
  const opt = (arr: string[], none: string) => <><option value="">{none}</option>{arr.map((n) => <option key={n}>{n}</option>)}</>;
  const rel = f.channel_kind === 'relative_reading';
  return (
    <div className="box" data-testid="geo-gravity">
      <div className="row gap">
        <Field label="Survey" hint="Marine: the water below the sea surface is replaced by rock in the Bouguer correction. Airborne: the terrain below the aircraft is the Bouguer layer.">
          <select value={g.survey_type ?? 'ground'} onChange={(e) => {
            const t = e.target.value as 'ground' | 'marine' | 'airborne';
            setF({ ...f, survey: { ...f.survey, platform: t }, gravity: { ...g, survey_type: t,
              water_depth_field: t === 'marine' ? (g.water_depth_field ?? pick(nums, /depth/i, /bathy/i, /prof/i)) : null,
              terrain_height_field: t === 'airborne' ? (g.terrain_height_field ?? pick(nums, /terrain/i, /ground/i, /dem/i, /topo/i)) : null } });
          }} data-testid="grav-survey-type"><option value="ground">Ground stations</option><option value="marine">Marine (ship)</option><option value="airborne">Airborne</option></select></Field>
        <Field label={g.survey_type === 'airborne' ? 'Aircraft altitude field (m)' : g.survey_type === 'marine' ? 'Sensor height above sea level (m)' : 'Elevation field (m)'}><select value={g.elevation_field} onChange={(e) => set({ elevation_field: e.target.value })} data-testid="grav-elev">{opt(nums, '—')}</select></Field>
        <Field label="Height type" hint="Ellipsoidal heights give the 'gravity disturbance' style anomaly (Hinze et al. 2005)"><select value={g.height_type} onChange={(e) => set({ height_type: e.target.value as typeof g.height_type })} data-testid="grav-htype"><option value="orthometric">Orthometric (above geoid / sea level)</option><option value="ellipsoidal">Ellipsoidal (GNSS)</option></select></Field>
      </div>
      {g.survey_type === 'marine' && <Field label="Water depth field (m, positive)"><select value={g.water_depth_field ?? ''} onChange={(e) => set({ water_depth_field: e.target.value || null })} data-testid="grav-depth">{opt(nums, '—')}</select></Field>}
      {g.survey_type === 'airborne' && <Field label="Terrain elevation below the aircraft (m)" hint="Same height type as the altitude"><select value={g.terrain_height_field ?? ''} onChange={(e) => set({ terrain_height_field: e.target.value || null })} data-testid="grav-terrain">{opt(nums, '—')}</select></Field>}
      <div className="row gap">
        {g.height_type === 'orthometric' && <Field label="Geoid undulation N (optional)" hint="Without it, choose a geoid model in the reduction (built-in EGM96 or an imported grid)"><select value={g.geoid_field ?? ''} onChange={(e) => set({ geoid_field: e.target.value || null })}>{opt(nums, '— none —')}</select></Field>}
        <Field label="Station id"><select value={g.station_field ?? ''} onChange={(e) => set({ station_field: e.target.value || null })}>{opt(names, '— none —')}</select></Field>
      </div>
      {rel && (
        <>
          <div className="row gap">
            <Field label="Time field"><select value={g.time_field ?? ''} onChange={(e) => set({ time_field: e.target.value || null })} data-testid="grav-time">{opt(names, '—')}</select></Field>
            <Field label="Base-reading flag"><select value={g.base_field ?? ''} onChange={(e) => set({ base_field: e.target.value || null })} data-testid="grav-base">{opt(names, '—')}</select></Field>
          </div>
          <div className="row gap">
            <Field label="Base-station gravity (mGal)"><input type="number" value={g.base_gravity_mgal ?? ''} onChange={(e) => set({ base_gravity_mgal: e.target.value === '' ? null : +e.target.value })} data-testid="grav-base-g" /></Field>
            <Field label="Calibration factor"><input type="number" step="0.00001" value={g.calibration_factor} onChange={(e) => set({ calibration_factor: +e.target.value })} data-testid="grav-cf" /></Field>
          </div>
        </>
      )}
      <Field label="Gravity datum / base tie"><input value={g.datum ?? ''} onChange={(e) => set({ datum: e.target.value || null })} placeholder="IGSN71 via national base …" /></Field>
    </div>
  );
}

function GravityReduce({ ds }: { ds: Dataset }) {
  const st = useStore();
  const rasters = Object.values(st.datasets).filter((d) => d.kind === 'raster' && !d.metadata.geophysics && !/hillshade|slope|aspect/i.test(d.name));
  const [p, setP] = useState({ density: 2.67, atmospheric: true, dem: rasters.find((d) => /dem|elev|srtm|topo/i.test(d.name))?.id ?? '', r1: 1000, r2: 5000, geometry: 'slab', regional: '',
    tide: false, tideDate: '', utcOffset: -3, geoid: 'none', waterDensity: 1.03, blq: '', blqName: '', blqSign: 'positive_up', blqUnits: 'scf' });
  const gmeta = (ds.metadata.geophysics as { gravity?: { survey_type?: string | null; height_type?: string; geoid_field?: string | null } } | undefined)?.gravity;
  const stype = gmeta?.survey_type ?? 'ground';
  const needsGeoid = gmeta?.height_type === 'orthometric' && !gmeta?.geoid_field;
  const relative = (ds.metadata.geophysics as { channel_kind?: string } | undefined)?.channel_kind === 'relative_reading';
  const [busy, setBusy] = useState(false);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      const ground = stype === 'ground';
      const params: Record<string, unknown> = { density: p.density, atmospheric: p.atmospheric, tc_inner_radius: p.r1, tc_outer_radius: p.r2, terrain_dem_id: p.dem || null, bouguer_geometry: p.geometry,
        tc_regional_dem_id: ground && p.geometry === 'spherical_cap' && p.dem && p.regional ? p.regional : null,
        ...(needsGeoid && p.geoid !== 'none' ? (p.geoid === 'egm96' ? { geoid_model: 'egm96' } : { geoid_dataset_id: p.geoid }) : {}),
        ...(stype === 'marine' ? { water_density: p.waterDensity } : {}),
        ...(relative && p.tide ? { earth_tide: true } : {}),
        ...(relative && (p.tide || p.blq) ? { tide_date: p.tideDate || null, tide_utc_offset_h: p.utcOffset } : {}),
        ...(relative && p.blq ? { ocean_loading_blq: p.blq, ocean_loading_convention: p.blqSign, ocean_loading_units: p.blqUnits } : {}) };
      const v = await api.validateJob(st.project.id, 'gravity.reduce', { survey: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      const r = await api.submitJob(st.project.id, 'gravity.reduce', { survey: ds.id }, params);
      trackJob(r.id);
      st.toast('info', 'Gravity reduction queued');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <>
      <h4>Gravity reduction</h4>
      <p className="small muted">WGS 84 normal gravity, second-order free-air, atmospheric, Bouguer slab or spherical cap (Bullard B) and prism terrain correction (Hinze et al. 2005). Every term is written to a new station layer.</p>
      <div className="row gap wrap">
        <Field label="Density (g/cm³)"><input type="number" step="0.01" value={p.density} onChange={(e) => setP({ ...p, density: +e.target.value })} style={{ width: 70 }} data-testid="grav-density" /></Field>
        <Field label="Bouguer" hint="Spherical cap: a shell of the station's height out to 166.735 km (slab + Bullard B); the terrain correction is then measured from the sphere"><select value={p.geometry} onChange={(e) => setP({ ...p, geometry: e.target.value })} data-testid="grav-bouguer"><option value="slab">Infinite slab</option><option value="spherical_cap">Spherical cap (Bullard B)</option></select></Field>
        {<Field label={stype === 'marine' ? 'Bathymetry DEM (negative below sea level)' : 'Terrain DEM'}><select value={p.dem} onChange={(e) => setP({ ...p, dem: e.target.value })} data-testid="grav-dem"><option value="">— none (simple Bouguer) —</option>{rasters.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field>}
        {stype === 'marine' && <Field label="Sea-water density (g/cm³)"><input type="number" step="0.01" value={p.waterDensity} onChange={(e) => setP({ ...p, waterDensity: +e.target.value })} style={{ width: 70 }} data-testid="grav-water-density" /></Field>}
      </div>
      {stype !== 'ground' && <p className="small muted" data-testid="grav-survey-note">{stype === 'marine' ? 'Marine survey: the water layer is replaced by rock (marine Bouguer anomaly); with a bathymetry DEM the terrain correction replaces the uniform layer by the real sea floor.' : 'Airborne survey: the terrain below the aircraft is the Bouguer layer, seen from the aircraft altitude; with a DEM the terrain correction replaces it by the real terrain.'} This correction can be negative.</p>}
      {needsGeoid && <Field label="Geoid model" hint="Orthometric heights without N: with a geoid model the reduction uses ellipsoidal heights h = H + N and reports the indirect effect">
        <select value={p.geoid} onChange={(e) => setP({ ...p, geoid: e.target.value })} data-testid="grav-geoid"><option value="none">— none (classical anomalies) —</option><option value="egm96">EGM96 (built-in, 15′)</option>{rasters.map((d) => <option key={d.id} value={d.id}>Grid: {d.name}</option>)}</select></Field>}
      {p.dem && <div className="row gap"><Field label="Inner zone (m)"><input type="number" value={p.r1} onChange={(e) => setP({ ...p, r1: +e.target.value })} style={{ width: 80 }} /></Field>
        <Field label="Outer radius (m)"><input type="number" value={p.r2} onChange={(e) => setP({ ...p, r2: +e.target.value })} style={{ width: 80 }} /></Field></div>}
      {stype === 'ground' && p.dem && p.geometry === 'spherical_cap' && <div className="row gap">
        <Field label="Regional terrain (to 166.7 km)" hint="Optional coarser terrain model (e.g. 30 arc seconds) for the zone from the outer radius to 166.7 km; any CRS (resampled to longitude/latitude)"><select value={p.regional} onChange={(e) => setP({ ...p, regional: e.target.value })} data-testid="grav-regional"><option value="">— none —</option>{rasters.filter((d) => d.id !== p.dem).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Field></div>}
      <label className="check small"><input type="checkbox" checked={p.atmospheric} onChange={(e) => setP({ ...p, atmospheric: e.target.checked })} /> Atmospheric correction</label>
      {relative && <div className="row gap wrap">
        <label className="check small" title="Moon and Sun (astropy ephemerides, offline), gravimetric factor 1.16. Leave off if the meter already applied a tide correction."><input type="checkbox" checked={p.tide} onChange={(e) => setP({ ...p, tide: e.target.checked })} data-testid="grav-tide" /> Remove Earth tide</label>
        <Field label="Ocean loading (BLQ file)" hint="Gravity coefficients of the stations' area in BLQ format, e.g. from the Onsala ocean-loading service ('gravity + tilt'); each station uses the nearest site">
          <input type="file" accept=".blq,.txt" onChange={async (e) => { const f = e.target.files?.[0]; setP({ ...p, blq: f ? await f.text() : '', blqName: f?.name ?? '' }); }} data-testid="grav-blq" /></Field>
        {(p.tide || p.blq) && <>
          <Field label="Survey date" hint="Needed when the times are hours of the day"><input type="date" value={p.tideDate} onChange={(e) => setP({ ...p, tideDate: e.target.value })} data-testid="grav-tide-date" /></Field>
          <Field label="Local time − UTC (h)" hint="For times without a time zone, e.g. −3 for Brasília"><input type="number" step={0.5} value={p.utcOffset} onChange={(e) => setP({ ...p, utcOffset: +e.target.value })} style={{ width: 70 }} data-testid="grav-tide-utc" /></Field>
        </>}
        {p.blq && <>
          <Field label="BLQ gravity sign" hint="Onsala and SPOTL give gravity positive upwards, i.e. a positive value is a decrease of the measured g"><select value={p.blqSign} onChange={(e) => setP({ ...p, blqSign: e.target.value })} data-testid="grav-blq-sign"><option value="positive_up">Positive upwards = decrease of g (Onsala, SPOTL)</option><option value="positive_increase">Positive = increase of g</option></select></Field>
          <Field label="BLQ gravity units"><select value={p.blqUnits} onChange={(e) => setP({ ...p, blqUnits: e.target.value })} data-testid="grav-blq-units"><option value="scf">From the record (SCF)</option><option value="nm/s2">nm/s²</option><option value="ugal">µGal</option><option value="mgal">mGal</option></select></Field>
        </>}
      </div>}
      <button className="btn primary" onClick={run} disabled={busy} data-testid="grav-reduce"><Play size={13} /> Reduce</button>
    </>
  );
}

function ReductionSummary({ m }: { m: GeoSurveyMeta }) {
  const r = m.reduction ?? {};
  const t = r.terrain as Record<string, any> | undefined;
  return (
    <div className="box small" data-testid="grav-summary">
      <div><strong>{m.quantity ?? m.channel}</strong> ({m.units}) — channel <code>{m.channel}</code></div>
      <div className="muted">ρ = {r.density_g_cm3} g/cm³ · {r.normal_gravity} · {r.free_air} · {r.bouguer} · atmospheric {r.atmospheric ? 'applied' : 'not applied'} · heights {r.height_type}</div>
      {r.drift_rates_per_time_unit && <div>Drift rates between base readings: {(r.drift_rates_per_time_unit as number[]).map((v) => fmtNum(v, 4)).join(', ')} (mGal per time unit); calibration {r.calibration_factor}</div>}
      {r.repeats && <div data-testid="grav-repeats">Repeated stations: {r.repeats.n_stations}, max range {fmtNum(r.repeats.max_range_mgal, 3)} mGal</div>}
      {t && <div>Terrain: {t.dem_name}, zones {t.inner_radius_m} m / {t.outer_radius_m} m ({t.inner_cell_m} / {t.outer_cell_m} m cells); station–DEM misfit median {fmtNum(t.station_dem_misfit_m?.median, 2)} m, max {fmtNum(t.station_dem_misfit_m?.max, 2)} m</div>}
      {r.ocean_loading && <div data-testid="grav-ocean-loading">Ocean loading: {((r.ocean_loading as Record<string, unknown>).sites as { name: string }[]).map((x) => x.name).join(', ')}, {fmtNum(((r.ocean_loading as Record<string, number[]>).range_mgal)[0] * 1000, 2)} to {fmtNum(((r.ocean_loading as Record<string, number[]>).range_mgal)[1] * 1000, 2)} µGal{(r.ocean_loading as Record<string, number | null>).max_distance_km != null ? `; stations up to ${fmtNum((r.ocean_loading as Record<string, number>).max_distance_km, 1)} km from the site` : ''}</div>}
      {r.tide && <div data-testid="grav-tide-summary">Earth tide: {fmtNum(((r.tide as Record<string, number[]>).range_mgal)[0], 3)} to {fmtNum(((r.tide as Record<string, number[]>).range_mgal)[1], 3)} mGal (factor {(r.tide as Record<string, number>).gravimetric_factor})</div>}
      {r.indirect_effect && <div data-testid="grav-indirect">Geoid: {String((r.indirect_effect as Record<string, unknown>).geoid)}, N {fmtNum((r.indirect_effect as Record<string, number>).n_min_m, 2)} to {fmtNum((r.indirect_effect as Record<string, number>).n_max_m, 2)} m; indirect effect (classical − ellipsoidal) on the Bouguer anomaly {((r.indirect_effect as Record<string, number[]>).sba_mgal_range).map((v) => fmtNum(v, 3)).join(' to ')} mGal</div>}
      {(r.notes as string[] | undefined)?.map((n, i) => <div key={i} className="muted">{n}</div>)}
    </div>
  );
}

function radioChannels(m: GeoSurveyMeta, ds?: Dataset): string[] {
  const r = m.radiometrics;
  const base = r ? [r.k_field, r.u_field, r.th_field, r.tc_field].filter((x): x is string => !!x) : [m.channel];
  const extra = ds ? numericFields(ds).filter((n) => ['dose_ngy_h', 'u_th', 'u_k', 'th_k'].includes(n)) : [];
  return [...new Set([m.channel, ...base, ...extra])];
}

type GridMethod = 'cubic' | 'linear' | 'minimum_curvature' | 'ordinary_kriging';
function VariogramPlot({ v }: { v: SurveyVariogram }) {
  const W = 300, H = 170, L = 46, B = 26, T = 8, R = 8;
  const hmax = Math.max(...v.curves.flatMap((c) => c.h), ...v.experimental.map((e) => e.h)) || 1;
  const gmax = Math.max(v.data_variance, ...v.experimental.map((e) => e.gamma), ...v.curves.flatMap((c) => c.gamma)) * 1.08 || 1;
  const sx = (h: number) => L + (h / hmax) * (W - L - R);
  const sy = (g: number) => H - B - (g / gmax) * (H - B - T);
  const pmax = Math.max(...v.experimental.map((e) => e.pairs));
  const colours: Record<string, string> = { spherical: '#2f6fb3', exponential: '#c9741d', gaussian: '#3f8f5a' };
  return (
    <svg width={W} height={H} data-testid="kv-plot" style={{ background: '#fff', border: '1px solid var(--line)', borderRadius: 4 }}>
      {ticks(0, gmax, 4).map((t) => <g key={`g${t}`}><line x1={L} x2={W - R} y1={sy(t)} y2={sy(t)} stroke="var(--line-2)" /><text x={L - 4} y={sy(t) + 3} fontSize={9} textAnchor="end" fill="var(--muted)">{fmtNum(t)}</text></g>)}
      {ticks(0, hmax, 5).map((t) => <text key={`h${t}`} x={sx(t)} y={H - B + 12} fontSize={9} textAnchor="middle" fill="var(--muted)">{fmtNum(t)}</text>)}
      <text x={(L + W) / 2} y={H - 2} fontSize={9} textAnchor="middle" fill="var(--muted)">distance (m)</text>
      <line x1={sx(0)} x2={W - R} y1={sy(v.data_variance)} y2={sy(v.data_variance)} stroke="var(--muted)" strokeDasharray="3 3" />
      {v.curves.map((c) => <polyline key={c.type} fill="none" stroke={colours[c.type]} strokeWidth={c.type === v.chosen.type ? 2 : 1} opacity={c.type === v.chosen.type ? 1 : 0.55}
        points={c.h.map((h, i) => `${sx(h)},${sy(c.gamma[i])}`).join(' ')} data-testid={`kv-curve-${c.type}`} />)}
      {v.experimental.map((e) => <circle key={e.lag} cx={sx(e.h)} cy={sy(e.gamma)} r={1.5 + 2.5 * Math.sqrt(e.pairs / pmax)} fill="var(--ink)" data-testid="kv-point"><title>{`${fmtNum(e.h)} m: γ = ${fmtNum(e.gamma)} (${e.pairs} pairs)`}</title></circle>)}
    </svg>
  );
}

function KrigingOptions({ ds, kv, setKv, body, units }: { ds: Dataset; kv: KrigeForm; setKv: (k: KrigeForm) => void; body: () => Record<string, unknown>; units?: string | null }) {
  const st = useStore();
  const [vg, setVg] = useState<SurveyVariogram | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setVg(null), [ds.id]);
  const fitIt = async () => {
    setBusy(true);
    try {
      const r = await api.surveyVariogram(ds.id, { ...body(), ...(kv.type === 'auto' ? {} : { variogram_type: kv.type }) });
      setVg(r);
      for (const n of r.notes) st.toast('info', n);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  // 4 significant digits; a fitted nugget below 1e-9 of the sill is zero (the optimiser's bound, not an estimate)
  const sig = (x: number | undefined, sill = 1) => (x === undefined || Math.abs(x) < 1e-9 * Math.abs(sill) ? '0' : String(Number(x.toPrecision(4))));
  const useFit = (f: SurveyVariogram['chosen']) => setKv({ ...kv, type: f.type, nugget: sig(f.nugget, f.sill), sill: sig(f.sill), range: sig(f.range), rangeMinor: '', azimuth: '0' });
  const u2 = units ? (units === 'log10' ? ' (log10 units²)' : ` (${units}²)`) : '';
  return (
    <div className="kv-box" data-testid="kv-options">
      <div className="row gap wrap">
        <Field label="Variogram"><select data-testid="kv-type" value={kv.type} onChange={(e) => setKv({ ...kv, type: e.target.value as KrigeForm['type'] })}>
          <option value="auto">Fitted to the data (best type)</option><option value="spherical">Spherical</option><option value="exponential">Exponential</option><option value="gaussian">Gaussian</option></select></Field>
        <Field label="Neighbours"><input type="number" min={4} max={64} value={kv.neighbours} onChange={(e) => setKv({ ...kv, neighbours: Math.max(1, Math.min(64, Math.round(+e.target.value) || 24)) })} style={{ width: 56 }} data-testid="kv-neighbours" /></Field>
      </div>
      {kv.type !== 'auto' && <div className="row gap wrap">
        <Field label={`Nugget${u2}`}><input value={kv.nugget} onChange={(e) => setKv({ ...kv, nugget: e.target.value })} style={{ width: 64 }} placeholder="0" data-testid="kv-nugget" /></Field>
        <Field label={`Sill${u2}`}><input value={kv.sill} onChange={(e) => setKv({ ...kv, sill: e.target.value })} style={{ width: 64 }} placeholder="fit" data-testid="kv-sill" /></Field>
        <Field label="Range (m)"><input value={kv.range} onChange={(e) => setKv({ ...kv, range: e.target.value })} style={{ width: 64 }} placeholder="fit" data-testid="kv-range" /></Field>
        <Field label="Across (m)" hint="Range across the major axis; empty = isotropic"><input value={kv.rangeMinor} onChange={(e) => setKv({ ...kv, rangeMinor: e.target.value })} style={{ width: 64 }} data-testid="kv-range-minor" /></Field>
        <Field label="Azimuth (°)" hint="Major axis, clockwise from north"><input value={kv.azimuth} onChange={(e) => setKv({ ...kv, azimuth: e.target.value })} style={{ width: 48 }} data-testid="kv-azimuth" /></Field>
      </div>}
      {kv.type !== 'auto' && (kv.sill === '' || kv.range === '') && <p className="small muted">Sill and range empty: the {kv.type} model is fitted to the data when gridding.</p>}
      <label className="check small"><input type="checkbox" checked={kv.quadrant} onChange={(e) => setKv({ ...kv, quadrant: e.target.checked })} data-testid="kv-quadrant" /> Quadrant search (neighbours from both sides of the lines)</label>
      <button className="btn" onClick={fitIt} disabled={busy} data-testid="kv-fit">{busy ? <Loader2 size={13} className="spin" /> : <Activity size={13} />} Fit variogram</button>
      {vg && <div data-testid="kv-result">
        <VariogramPlot v={vg} />
        <p className="small muted">Omnidirectional, lag {fmtNum(vg.lag)} m, {vg.block_means} block means{vg.subset ? ` (random subset of ${vg.subset.points})` : ''}; dashed: data variance.</p>
        <table className="grid small"><thead><tr><th>Model</th><th>Nugget</th><th>Sill</th><th>Range (m)</th><th></th></tr></thead><tbody>
          {vg.fits.map((f) => <tr key={f.type} data-testid={`kv-fit-${f.type}`}><td>{f.type}{f.type === vg.chosen.type ? ' ★' : ''}</td>
            {f.error ? <td colSpan={4} className="muted">{f.error}</td> : <><td>{sig(f.nugget, f.sill)}</td><td>{sig(f.sill)}</td><td>{sig(f.range)}</td>
            <td><button className="btn small" onClick={() => useFit(f)} data-testid={`kv-use-${f.type}`}>Use</button></td></>}</tr>)}
        </tbody></table>
        {vg.chosen.warnings?.map((w) => <p key={w} className="warn-text small">{w}</p>)}
      </div>}
    </div>
  );
}

function RadioProducts({ ds, meta }: { ds: Dataset; meta: GeoSurveyMeta }) {
  const st = useStore();
  const grids = Object.values(st.datasets).filter((d) => d.kind === 'raster' && (d.metadata.geophysics as GeoSurveyMeta | undefined)?.method === 'radiometrics' && (d.metadata.geophysics as any)?.channel);
  const r = meta.radiometrics!;
  const find = (field: string) => grids.find((g) => (g.metadata.geophysics as any).channel === field)?.id ?? '';
  const [t, setT] = useState({ k: find(r.k_field), th: find(r.th_field), u: find(r.u_field) });
  useEffect(() => { setT({ k: find(r.k_field), th: find(r.th_field), u: find(r.u_field) }); }, [grids.length]);
  const submit = async (op: string, inputs: Record<string, string>, params: Record<string, unknown>, msg: string) => {
    if (!st.project) return;
    try {
      const v = await api.validateJob(st.project.id, op, inputs, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      trackJob((await api.submitJob(st.project.id, op, inputs, params)).id);
      st.toast('info', msg);
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  const opt = <><option value="">—</option>{grids.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}</>;
  return (
    <div data-testid="rad-products">
      <h4>Radiometric products</h4>
      {!!ds.metadata.gamma_spectral && <p className="small">From spectra (TerraForge spectral processing). <button className="btn" onClick={() => st.openDialog('gamma-view', { datasetId: ds.id })} data-testid="rad-spectra">Spectra and NASVD</button></p>}
      {(r.k_units === '%' && r.u_units === 'ppm' && r.th_units === 'ppm')
        ? <button className="btn" onClick={() => submit('radiometrics.derived', { survey: ds.id }, {}, 'Dose rate and ratios queued')} data-testid="rad-derived">Dose rate and ratios (IAEA 2003)</button>
        : <p className="small muted">Dose rate and ratios need K in % and eU/eTh in ppm.</p>}
      <div className="row gap wrap">
        <Field label="Red = K grid"><select value={t.k} onChange={(e) => setT({ ...t, k: e.target.value })} data-testid="rad-tk">{opt}</select></Field>
        <Field label="Green = eTh grid"><select value={t.th} onChange={(e) => setT({ ...t, th: e.target.value })} data-testid="rad-tth">{opt}</select></Field>
        <Field label="Blue = eU grid"><select value={t.u} onChange={(e) => setT({ ...t, u: e.target.value })} data-testid="rad-tu">{opt}</select></Field>
      </div>
      <button className="btn" disabled={!(t.k && t.th && t.u)} onClick={() => submit('radiometrics.ternary', t, {}, 'Ternary image queued')} data-testid="rad-ternary">Ternary K–eTh–eU image</button>
    </div>
  );
}

/* ------------------------------------------------------------------ panel */

export function GeophysicsPanel() {
  const st = useStore();
  const points = Object.values(st.datasets).filter((d) => d.kind === 'vector' && (d.geometry_type ?? '').endsWith('Point') && !d.metadata.borehole_dataset);
  const [sid, setSid] = useState<string | undefined>(() => (points.find((d) => metaOf(d)) ?? points[0])?.id);
  const ds = points.find((d) => d.id === sid) ?? points[0];
  const meta = metaOf(ds);
  // An explicit request to show a survey (the demo tour). Not the active layer: a new output layer becomes active
  // when an operation finishes, and the panel must not switch away from the survey being processed.
  const focus = st.geoFocus;
  useEffect(() => { if (focus && points.some((d) => d.id === focus.id)) setSid(focus.id); }, [focus?.n]);
  const [edit, setEdit] = useState(false);
  const [qcp, setQcp] = useState({ spike_k: 8, spike_floor: 0, gap_factor: 3, vmin: '', vmax: '', dummies: '-99999, -9999, 1e30, -1e30' });
  const [busy, setBusy] = useState(false);
  const qc = meta?.qc;
  const [qcChannel, setQcChannel] = useState<string | null>(null);
  const [gridChannel, setGridChannel] = useState<string | null>(null);
  useEffect(() => { setQcChannel(null); setGridChannel(null); }, [ds?.id]);
  const spacing = meta?.survey.line_spacing_m ?? null;
  const [grid, setGrid] = useState<{ cell: number; method: GridMethod; tension: number; blank: string; exclude: boolean; log: boolean }>({ cell: spacing ? spacing / 4 : 25, method: 'cubic', tension: 0.25, blank: spacing ? String(spacing * 1.25) : '', exclude: true, log: false });
  const [kv, setKv] = useState<KrigeForm>(KRIGE_DEFAULTS);
  useEffect(() => setKv(KRIGE_DEFAULTS), [ds?.id]);
  useEffect(() => {
    // "exclude" stays on by default: it only takes effect once a QC run exists for the channel (see the checkbox).
    if (spacing) setGrid((g) => ({ ...g, cell: spacing / 4, blank: String(spacing * 1.25), exclude: true }));
    else if (meta?.method === 'gravity') setGrid((g) => ({ ...g, cell: 100, blank: '', method: 'linear' }));
    setGrid((g) => ({ ...g, log: meta?.channel_kind === 'apparent_conductivity' || meta?.channel_kind === 'apparent_resistivity' }));
  }, [spacing, ds?.id, meta?.method]);

  const runQc = async () => {
    if (!ds) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = { spike_k: qcp.spike_k, spike_floor: qcp.spike_floor, gap_factor: qcp.gap_factor, channel: qcChannel ?? undefined,
        dummies: qcp.dummies.split(/[,;\s]+/).filter(Boolean).map(Number).filter(Number.isFinite) };
      if (qcp.vmin !== '') body.vmin = Number(qcp.vmin);
      if (qcp.vmax !== '') body.vmax = Number(qcp.vmax);
      const r = await api.runQc(ds.id, body);
      st.upsertDataset(await api.getDataset(ds.id));
      for (const n of r.notes) st.toast('info', n);
      st.toast(r.counts.flagged ? 'warning' : 'success', `QC: ${r.counts.flagged} flagged record(s) of ${r.n_records}`);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const selectFlagged = () => {
    if (!ds || !qc) return;
    const layer = flattenLayers(st.layers).find((l) => l.datasetId === ds.id);
    if (!layer) { st.toast('info', 'Add the survey layer to the map to see the flagged records'); return; }
    st.setSelection(qc.flagged_ids.length ? { layerId: layer.id, ids: qc.flagged_ids.slice(0, 5000) } : null);
  };
  const gridExclude = () => grid.exclude && (meta?.qc_by_channel ? !!meta.qc_by_channel[gridChannel ?? meta?.channel ?? ''] : !!qc);
  const runGrid = async () => {
    if (!ds || !st.project) return;
    setBusy(true);
    try {
      const params: Record<string, unknown> = { cell_size: grid.cell, method: grid.method, ...(grid.method === 'minimum_curvature' ? { tension: grid.tension } : {}), exclude_flagged: gridExclude(), channel: gridChannel ?? undefined,
        transform: grid.log ? 'log10' : 'none', ...(grid.method === 'ordinary_kriging' ? krigeParams(kv) : {}) };
      if (grid.blank !== '') params.blank_distance = Number(grid.blank);
      const v = await api.validateJob(st.project.id, 'geophysics.grid', { survey: ds.id }, params);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      for (const w of v.warnings) st.toast('warning', w);
      const r = await api.submitJob(st.project.id, 'geophysics.grid', { survey: ds.id }, params);
      trackJob(r.id);
      st.toast('info', 'Gridding queued');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="panel side-panel" data-testid="geo-panel">
      <div className="panel-head"><span><Activity size={14} /> Geophysics</span><button className="icon-btn" onClick={() => st.togglePanel('geophysics', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {!points.length && <p className="muted small">Import survey points first (Layer ▸ Add data: CSV/XYZ with X, Y and channels).</p>}
        {ds && (
          <>
            <Field label="Survey layer">
              <select value={ds.id} onChange={(e) => { setSid(e.target.value); setEdit(false); }} data-testid="geo-dataset">
                {points.map((d) => <option key={d.id} value={d.id}>{d.name}{metaOf(d) ? ' — survey' : ''}</option>)}
              </select>
            </Field>
            {(!meta || edit) ? <RegisterForm key={ds.id} ds={ds} onDone={() => setEdit(false)} /> : (
              <div className="box small" data-testid="geo-meta">
                <div><strong>{meta.method}</strong> · {meta.channel} ({meta.units}, {meta.channel_kind.replace(/_/g, ' ')}) · <span className="badge">{meta.data_status}</span></div>
                <div className="muted">{meta.survey.platform}{meta.survey.line_spacing_m ? ` · lines ${meta.survey.line_spacing_m} m` : ''}{meta.survey.sensor_height_m != null ? ` · sensor ${meta.survey.sensor_height_m} m` : ''}{meta.survey.acquisition_date ? ` · ${meta.survey.acquisition_date}` : ''}</div>
                {meta.method === 'magnetics' && <div className="muted">{meta.field ? `Field I ${meta.field.inclination}°, D ${meta.field.declination}°${meta.field.model ? ` (${meta.field.model})` : ''}` : 'Field direction not given (RTP/RTE will ask for it)'}</div>}
                {meta.method === 'electromagnetics' && meta.em && <div className="muted">{meta.em.system === 'fdem' ? `FDEM · ${meta.em.fdem_channels.map((c) => `${c.coil} ${c.frequency_hz} Hz ${c.separation_m} m`).join(', ')}` : `TDEM · ${meta.em.tdem_gates.length} gates ${fmtNum(meta.em.tdem_gates[0]?.time_s * 1000, 3)}–${fmtNum(meta.em.tdem_gates[meta.em.tdem_gates.length - 1]?.time_s * 1000, 3)} ms · ${meta.em.configuration.replace('_', ' ')}${meta.em.tx_loop_side_m ? ` ${meta.em.tx_loop_side_m} m loop` : ''}`}</div>}
                {meta.method === 'gravity' && meta.gravity && <div className="muted">elevation {meta.gravity.elevation_field} ({meta.gravity.height_type}){meta.gravity.base_gravity_mgal ? ` · base ${meta.gravity.base_gravity_mgal} mGal` : ''}{meta.gravity.datum ? ` · ${meta.gravity.datum}` : ''}</div>}
                {meta.field && Math.abs(meta.field.inclination) < 20 && <div className="warn-text">Low magnetic latitude: RTP is unstable.</div>}
                <button className="btn small" onClick={() => setEdit(true)}>Edit metadata</button>
              </div>
            )}
            {meta && !edit && meta.method === 'gravity' && (meta.channel_kind === 'relative_reading' || meta.channel_kind === 'observed_gravity') && <GravityReduce ds={ds} />}
            {meta && !edit && meta.reduction && <ReductionSummary m={meta} />}
            {meta && !edit && (
              <>
                {(meta.method === 'magnetics' || meta.method === 'radiometrics' || meta.method === 'electromagnetics') && <>
                <h4>Quality control</h4>
                {(meta.method === 'radiometrics' || meta.method === 'electromagnetics') && <Field label="Channel"><select value={qcChannel ?? meta.channel} onChange={(e) => setQcChannel(e.target.value)} data-testid="geo-qc-channel">{(meta.method === 'radiometrics' ? radioChannels(meta) : emChannelFields(meta)).map((c) => <option key={c}>{c}</option>)}</select></Field>}
                <div className="row gap wrap">
                  <Field label="Spike k (robust z)"><input type="number" value={qcp.spike_k} onChange={(e) => setQcp({ ...qcp, spike_k: +e.target.value })} style={{ width: 60 }} /></Field>
                  <Field label="Spike floor"><input type="number" value={qcp.spike_floor} onChange={(e) => setQcp({ ...qcp, spike_floor: +e.target.value })} style={{ width: 60 }} /></Field>
                  <Field label="Gap factor"><input type="number" value={qcp.gap_factor} onChange={(e) => setQcp({ ...qcp, gap_factor: +e.target.value })} style={{ width: 60 }} /></Field>
                </div>
                <div className="row gap wrap">
                  <Field label="Min valid"><input type="number" value={qcp.vmin} placeholder={meta.channel_kind === 'total_field' ? '20000' : ''} onChange={(e) => setQcp({ ...qcp, vmin: e.target.value })} style={{ width: 80 }} /></Field>
                  <Field label="Max valid"><input type="number" value={qcp.vmax} placeholder={meta.channel_kind === 'total_field' ? '70000' : ''} onChange={(e) => setQcp({ ...qcp, vmax: e.target.value })} style={{ width: 80 }} /></Field>
                  <Field label="Dummy values"><input value={qcp.dummies} onChange={(e) => setQcp({ ...qcp, dummies: e.target.value })} /></Field>
                </div>
                <button className="btn" onClick={runQc} disabled={busy} data-testid="geo-run-qc"><Play size={13} /> Run QC</button>
                {qc && (
                  <div data-testid="geo-qc">
                    <table className="kv small"><tbody>
                      <tr><th>Records / lines</th><td>{qc.n_records} / {qc.n_lines}</td></tr>
                      <tr><th>Missing / out of range</th><td>{qc.counts.missing} / {qc.counts.out_of_range}</td></tr>
                      <tr><th>Spikes (4th difference)</th><td>{qc.counts.spikes}</td></tr>
                      <tr><th>Gaps / bad coords / repeated</th><td>{qc.counts.gaps} / {qc.counts.bad_coordinates} / {qc.counts.repeated_positions}</td></tr>
                      <tr><th>Flagged records</th><td><strong>{qc.counts.flagged}</strong> <button className="btn small" onClick={selectFlagged}>Select on map</button></td></tr>
                    </tbody></table>
                    <div className="small muted">QC run {qc.at.slice(0, 16).replace('T', ' ')} UTC · values are never modified; flags are used by gridding when requested.</div>
                    <table className="grid small" data-testid="geo-lines"><thead><tr><th>Line</th><th>n</th><th>spacing</th><th>noise d4</th><th>issues</th></tr></thead>
                      <tbody>{qc.lines.map((l) => (
                        <tr key={l.line} style={{ cursor: 'pointer' }} onClick={() => st.openDialog('geo-profile', { datasetId: ds.id, line: l.line, lines: qc.lines.map((x) => x.line) })} data-testid={`geo-line-${l.line}`}>
                          <td>{l.line}</td><td className="num">{l.n}</td><td className="num">{fmtNum(l.median_spacing_m, 1)}</td><td className="num">{fmtNum(l.noise_d4_mad, 3)}</td>
                          <td>{l.spikes.length ? <span className="warn-text">{l.spikes.length} spike </span> : null}{l.gaps.length ? <span className="warn-text">{l.gaps.length} gap </span> : null}{l.n_missing ? <span className="err-text">{l.n_missing} missing</span> : null}</td>
                        </tr>
                      ))}</tbody></table>
                  </div>
                )}
                </>}
                {meta.method === 'electromagnetics' && <EmProducts ds={ds} meta={meta} />}
                {(meta.method === 'magnetics' || meta.method === 'radiometrics' || meta.method === 'electromagnetics' || meta.channel_kind === 'bouguer_anomaly' || meta.channel_kind === 'free_air_anomaly') && <>
                <h4><Grid3x3 size={13} /> Gridding</h4>
                {(meta.method === 'radiometrics' || meta.method === 'electromagnetics') && <Field label="Channel"><select value={gridChannel ?? meta.channel} onChange={(e) => setGridChannel(e.target.value)} data-testid="geo-grid-channel">{(meta.method === 'radiometrics' ? radioChannels(meta, ds) : emChannelFields(meta)).map((c) => <option key={c}>{c}</option>)}</select></Field>}
                <div className="row gap wrap">
                  <Field label="Cell (m)"><input type="number" value={grid.cell} onChange={(e) => setGrid({ ...grid, cell: +e.target.value })} style={{ width: 70 }} data-testid="geo-cell" /></Field>
                  <Field label="Method"><select data-testid="grid-method" value={grid.method} onChange={(e) => setGrid({ ...grid, method: e.target.value as GridMethod })}><option value="cubic">Clough-Tocher cubic</option><option value="linear">Delaunay linear</option><option value="minimum_curvature">Minimum curvature (with tension)</option><option value="ordinary_kriging">Ordinary kriging (+ standard deviation)</option></select></Field>
                  {grid.method === 'minimum_curvature' && (
                    <Field label="Tension (0–1)" hint="0 = minimum curvature (smoothest, may overshoot); 1 = harmonic. 0.25 is usual for potential fields, 0.75 for topography."><input data-testid="grid-tension" type="number" min={0} max={1} step={0.05} value={grid.tension} onChange={(e) => setGrid({ ...grid, tension: Math.min(1, Math.max(0, Number(e.target.value) || 0)) })} /></Field>
                  )}
                  <Field label="Blank beyond (m)"><input type="number" value={grid.blank} onChange={(e) => setGrid({ ...grid, blank: e.target.value })} style={{ width: 70 }} /></Field>
                </div>
                {grid.method === 'ordinary_kriging' && <KrigingOptions ds={ds} kv={kv} setKv={setKv} body={() => ({ cell_size: grid.cell, channel: gridChannel ?? undefined, exclude_flagged: gridExclude(), transform: grid.log ? 'log10' : 'none' })} units={grid.log ? 'log10' : meta.units} />}
                <label className="check small"><input type="checkbox" checked={grid.log} onChange={(e) => setGrid({ ...grid, log: e.target.checked })} data-testid="geo-grid-log" /> Interpolate log10(value) (positive quantities spanning decades)</label>
                {(() => {
                  const ch = gridChannel ?? meta.channel;
                  const hasQc = meta.qc_by_channel ? !!meta.qc_by_channel[ch] : !!qc && ch === meta.channel;
                  return <label className="check small" title={hasQc ? '' : `No QC run on ${ch}: flags from other channels are never applied`}>
                    <input type="checkbox" checked={grid.exclude && hasQc} disabled={!hasQc} onChange={(e) => setGrid({ ...grid, exclude: e.target.checked })} data-testid="geo-grid-exclude" /> Exclude QC-flagged records{hasQc ? ` (${ch})` : ' — no QC on this channel'}</label>;
                })()}
                <button className="btn primary" onClick={runGrid} disabled={busy} data-testid="geo-grid"><Grid3x3 size={13} /> Grid {gridChannel ?? meta.channel}</button>
                {meta.method === 'radiometrics' && <RadioProducts ds={ds} meta={meta} />}
                </>}
                <p className="small muted">Potential-field operators (upward/downward continuation, derivatives, analytic signal, RTP/RTE, regional–residual) are in <a href="#" onClick={(e) => { e.preventDefault(); st.togglePanel('processing', true); }}>Processing ▸ Geophysics</a>; the grid inherits the field direction and units. Diurnal correction (base station) and tie-line levelling are there too: each writes a corrected survey layer that keeps the QC flags.</p>
              </>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ profile */

export function ProfileViewer({ payload, onClose }: { payload: { datasetId: string; line: string; lines: string[] }; onClose: () => void }) {
  const st = useStore();
  const [line, setLine] = useState(payload.line);
  const [p, setP] = useState<GeoProfile | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  useEffect(() => { api.geoProfile(payload.datasetId, line).then(setP).catch((e) => st.toast('error', e.message)); }, [line]);
  const W = 960;
  const H1 = 260;
  const H2 = 110;
  const M = { l: 70, r: 20, t: 20, gap: 36, b: 40 };
  const chart = useMemo(() => {
    if (!p) return null;
    const dd = p.distance.map((v) => v ?? NaN);
    const vv = p.value.map((v) => v ?? NaN);
    const d4 = p.fourth_difference.map((v) => v ?? NaN);
    const fin = (a: number[]) => a.filter(Number.isFinite);
    const dmax = Math.max(...fin(dd), 1);
    const [vmin, vmax] = [Math.min(...fin(vv)), Math.max(...fin(vv))];
    const pad = (vmax - vmin) * 0.05 || 1;
    const d4a = Math.max(...fin(d4).map(Math.abs), 1e-6);
    const X = (d: number) => M.l + (d / dmax) * (W - M.l - M.r);
    const Y1 = (v: number) => M.t + (1 - (v - (vmin - pad)) / (vmax - vmin + 2 * pad)) * H1;
    const y2top = M.t + H1 + M.gap;
    const Y2 = (v: number) => y2top + (1 - (v + d4a) / (2 * d4a)) * H2;
    const path = (Y: (v: number) => number, arr: number[]) => {
      let s = '';
      let pen = false;
      arr.forEach((v, i) => {
        if (!Number.isFinite(v) || !Number.isFinite(dd[i])) { pen = false; return; }
        s += `${pen ? 'L' : 'M'}${X(dd[i]).toFixed(1)},${Y(v).toFixed(1)}`;
        pen = true;
      });
      return s;
    };
    const flagged = new Set(p.flagged);
    const spikes = new Set(p.spikes);
    return { dd, vv, d4, dmax, vmin: vmin - pad, vmax: vmax + pad, d4a, X, Y1, Y2, y2top, path, flagged, spikes };
  }, [p]);
  const idx = payload.lines.indexOf(line);
  return (
    <Modal title={`Profile — line ${line}`} onClose={onClose} width={W + 40} testId="geo-profile">
      <div className="row gap small">
        <button className="btn small" disabled={idx <= 0} onClick={() => setLine(payload.lines[idx - 1])}>◀ Previous</button>
        <button className="btn small" disabled={idx >= payload.lines.length - 1} onClick={() => setLine(payload.lines[idx + 1])} data-testid="geo-next-line">Next ▶</button>
        <span className="muted">{p ? `${p.ids.length} samples · ${p.channel} (${p.units ?? ''}) · red = QC flag, ▲ = spike` : ''}</span>
        <span className="sb-spacer" />
        <button className="btn small" onClick={() => downloadSvg(svgRef.current, `profile_${line}.svg`)}>SVG</button>
      </div>
      {!chart || !p ? <Loader2 size={18} className="spin" /> : (
        <svg ref={svgRef} viewBox={`0 0 ${W} ${M.t + H1 + M.gap + H2 + M.b}`} width="100%" style={{ background: '#fff' }} xmlns="http://www.w3.org/2000/svg" data-testid="geo-profile-svg">
          {ticks(chart.vmin, chart.vmax, 5).map((v) => (
            <g key={`v${v}`}><line x1={M.l} x2={W - M.r} y1={chart.Y1(v)} y2={chart.Y1(v)} stroke="#eee" /><text x={M.l - 6} y={chart.Y1(v) + 4} textAnchor="end" fontSize={11}>{fmtNum(v, 1)}</text></g>
          ))}
          {ticks(0, chart.dmax, 8).map((d) => (
            <g key={`d${d}`}><line x1={chart.X(d)} x2={chart.X(d)} y1={M.t} y2={chart.y2top + H2} stroke="#f1f3f5" /><text x={chart.X(d)} y={chart.y2top + H2 + 16} textAnchor="middle" fontSize={11}>{fmtNum(d, 0)}</text></g>
          ))}
          <path d={chart.path(chart.Y1, chart.vv)} fill="none" stroke="#1c7ed6" strokeWidth={1.3} />
          {p.ids.map((id, i) => chart.flagged.has(id) && Number.isFinite(chart.vv[i]) ? (
            <g key={id}>
              {chart.spikes.has(id) ? <path d={`M${chart.X(chart.dd[i])},${chart.Y1(chart.vv[i]) - 9}l-5,-8h10z`} fill="#e03131" /> : null}
              <circle cx={chart.X(chart.dd[i])} cy={chart.Y1(chart.vv[i])} r={3.5} fill="none" stroke="#e03131" strokeWidth={1.5}><title>{`id ${id} at ${fmtNum(chart.dd[i], 1)} m: ${fmtNum(chart.vv[i], 3)}`}</title></circle>
            </g>
          ) : null)}
          <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H1} fill="none" stroke="#333" />
          <text transform={`translate(16,${M.t + H1 / 2}) rotate(-90)`} textAnchor="middle" fontSize={11.5}>{`${p.channel} (${p.units ?? ''})`}</text>
          <line x1={M.l} x2={W - M.r} y1={chart.Y2(0)} y2={chart.Y2(0)} stroke="#ccc" />
          <path d={chart.path(chart.Y2, chart.d4)} fill="none" stroke="#495057" strokeWidth={1} />
          <rect x={M.l} y={chart.y2top} width={W - M.l - M.r} height={H2} fill="none" stroke="#333" />
          <text x={M.l - 6} y={chart.Y2(chart.d4a) + 4} textAnchor="end" fontSize={10}>{fmtNum(chart.d4a, 2)}</text>
          <text x={M.l - 6} y={chart.Y2(-chart.d4a) + 4} textAnchor="end" fontSize={10}>{fmtNum(-chart.d4a, 2)}</text>
          <text transform={`translate(16,${chart.y2top + H2 / 2}) rotate(-90)`} textAnchor="middle" fontSize={11}>4th difference</text>
          <text x={(M.l + W - M.r) / 2} y={chart.y2top + H2 + 34} textAnchor="middle" fontSize={11.5}>{`Distance along line ${line} (m), ordered by fiducial · tick ${fmtNum(niceStep(chart.dmax, 8), 0)} m`}</text>
        </svg>
      )}
    </Modal>
  );
}
