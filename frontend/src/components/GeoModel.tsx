import { ArrowDown, ArrowUp, Box, Download, FileDown, Loader2, Play, Plus, Trash2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { api } from '../api/client';
import type { Dataset, GmPreview, GmScene, GmSeries, GmSource, GmSpec } from '../api/types';
import { useStore } from '../store/store';
import { trackJob } from './ProcessingPanel';
import { UncertaintySummary } from './GeoModelUncertainty';
import { Field, Modal, downloadUrl, fmtNum } from './ui';
import { buildFence, type Fence } from '../utils/fence';
import { MAX_FENCE } from '../utils/sectionGeom';

const fieldsOf = (d?: Dataset) => (d?.metadata.fields ?? []).map((f) => f.name);
const isPoly = (d: Dataset) => d.kind === 'vector' && /Polygon/.test(d.geometry_type ?? '');
const isLine = (d: Dataset) => d.kind === 'vector' && /LineString/.test(d.geometry_type ?? '');
const isPoint = (d: Dataset) => d.kind === 'vector' && /Point/.test(d.geometry_type ?? '');
const units = (spec: GmSpec) => spec.series.filter((s) => s.kind === 'stratigraphic').flatMap((s) => s.units);
const surfaces = (spec: GmSpec) => spec.series.flatMap((s) => s.units);

const SOURCE_LABEL: Record<GmSource['type'], string> = {
  map_units: 'Mapped contacts between unit polygons', contact_lines: 'Contact lines', points: 'Interface points',
  orientations: 'Structural measurements (orientations)', drillholes: 'Downhole contacts', section: 'Section interpretation', fault_traces: 'Fault traces',
};

/* ------------------------------------------------------------------ builder */

export function GeoModelBuilder({ payload, onClose }: { payload: { spec?: GmSpec; demId?: string } | null; onClose: () => void }) {
  const st = useStore();
  const ds = Object.values(st.datasets);
  const dems = ds.filter((d) => d.kind === 'raster' && !(d.metadata as any).geophysics && (d.metadata.count ?? 1) === 1);
  const [demId, setDemId] = useState(payload?.demId ?? dems.find((d) => /dem|elev/i.test(d.name))?.id ?? dems[0]?.id ?? '');
  const [spec, setSpec] = useState<GmSpec>(payload?.spec ?? {
    name: '3-D geological model', extent: [0, 0, 0, 0, 0, 0], resolution: [50, 50, 40],
    series: [{ name: 'Series 1', kind: 'stratigraphic', relation: 'erode', units: [] }], basement: 'Basement', colors: {}, sources: [],
  });
  const [unitText, setUnitText] = useState<string[]>(() => spec.series.map((s) => s.units.join(', ')));
  const [pv, setPv] = useState<GmPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (p: Partial<GmSpec>) => { setSpec((s) => ({ ...s, ...p })); setPv(null); };
  useEffect(() => {
    if (!demId || !st.project || payload?.spec) return;
    api.gmDefaults(st.project.id, demId).then((d) => set({ extent: d.extent, resolution: d.resolution })).catch((e) => st.toast('error', e.message));
  }, [demId]);
  const setSeries = (i: number, p: Partial<GmSeries>) => set({ series: spec.series.map((s, k) => (k === i ? { ...s, ...p } : s)) });
  const parseUnits = (i: number, txt: string) => {
    const t = [...unitText]; t[i] = txt; setUnitText(t);
    setSeries(i, { units: txt.split(',').map((u) => u.trim()).filter(Boolean) });
  };
  const moveSeries = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= spec.series.length) return;
    const s = [...spec.series]; [s[i], s[j]] = [s[j], s[i]];
    const t = [...unitText]; [t[i], t[j]] = [t[j], t[i]];
    setUnitText(t); set({ series: s });
  };
  const setSrc = (i: number, p: Partial<GmSource>) => set({ sources: spec.sources.map((s, k) => (k === i ? ({ ...s, ...p } as GmSource) : s)) });
  const addSrc = (type: GmSource['type']) => {
    const first = (f: (d: Dataset) => boolean) => ds.find(f)?.id ?? '';
    const s: GmSource = type === 'map_units' ? { type, dataset_id: first(isPoly), unit_field: '', spacing_m: 100 }
      : type === 'orientations' ? { type, dataset_id: first(isPoint), unit: units(spec)[units(spec).length - 1] ?? '', convention: 'dip_direction', azimuth_field: '', dip_field: '', azimuth_reference: 'true_north', filter_field: null, filter_values: [] }
        : type === 'drillholes' ? { type, dataset_id: first((d) => d.kind === 'boreholes'), table: '', field: '', mapping: {} }
          : type === 'section' ? { type, section_id: st.sections[0]?.id ?? '', unit_property: 'unit', spacing_m: 50 }
            : type === 'fault_traces' ? { type, dataset_id: first(isLine), fault: spec.series.find((x) => x.kind === 'fault')?.units[0] ?? '', dip_direction: null, dip: null, azimuth_reference: 'true_north', filter_field: null, filter_values: [], spacing_m: 100 }
              : type === 'contact_lines' ? { type, dataset_id: first(isLine), unit: null, unit_field: null, spacing_m: 100 }
                : { type: 'points', dataset_id: first(isPoint), unit: null, unit_field: null, z_field: null };
    set({ sources: [...spec.sources, s] });
  };
  const coloursFromLayer = async (src: Extract<GmSource, { type: 'map_units' }>) => {
    const d = st.datasets[src.dataset_id];
    if (!d || !fieldsOf(d).includes('color')) { st.toast('info', 'The layer has no "color" field'); return; }
    const r = await api.features(d.id, { limit: 500 });
    const c: Record<string, string> = { ...spec.colors };
    for (const f of r.features) { const u = String(f.properties[src.unit_field] ?? ''); const col = f.properties.color; if (u && typeof col === 'string') c[u] = col; }
    set({ colors: c });
    st.toast('success', 'Unit colours taken from the layer');
  };
  const pileFromLayer = async (src: Extract<GmSource, { type: 'map_units' }>) => {
    if (!src.unit_field) return;
    const v = (await api.uniqueValues(src.dataset_id, src.unit_field)).map((x) => String(x.value));
    st.toast('info', `Units in the layer: ${v.join(', ')}. Order them youngest first in the series and choose the basement — the order is not inferred.`);
  };
  const preview = async () => {
    if (!st.project || !demId) return;
    setBusy(true);
    try { setPv(await api.gmPreview(st.project.id, demId, spec)); } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      const v = await api.validateJob(st.project.id, 'geomodel.compute', { dem: demId }, spec as unknown as Record<string, unknown>);
      if (!v.valid) { st.toast('error', v.errors.join('; ')); return; }
      trackJob((await api.submitJob(st.project.id, 'geomodel.compute', { dem: demId }, spec as unknown as Record<string, unknown>)).id);
      st.toast('info', 'Model queued — progress in the processing panel');
      st.togglePanel('geomodels', true);
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const nCells = spec.resolution.reduce((a, b) => a * b, 1);
  const dsSel = (v: string, on: (id: string) => void, f: (d: Dataset) => boolean, id?: string) => (
    <select value={v} onChange={(e) => on(e.target.value)} data-testid={id}><option value="">—</option>{ds.filter(f).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>);
  const fSel = (d: string, v: string | null | undefined, on: (x: string | null) => void, id?: string) => (
    <select value={v ?? ''} onChange={(e) => on(e.target.value || null)} data-testid={id}><option value="">—</option>{fieldsOf(st.datasets[d]).map((n) => <option key={n}>{n}</option>)}</select>);
  const surfSel = (v: string, on: (x: string) => void, list: string[], id?: string) => (
    <select value={v} onChange={(e) => on(e.target.value)} data-testid={id}><option value="">—</option>{list.map((u) => <option key={u}>{u}</option>)}</select>);

  return (
    <Modal title="3-D geological model" onClose={onClose} width={900} testId="gm-builder"
      footer={<>
        <span className="small muted" style={{ marginRight: 'auto' }}>{nCells.toLocaleString('en-US')} cells</span>
        <button className="btn" onClick={preview} disabled={busy || !demId} data-testid="gm-preview">{busy ? <Loader2 size={14} className="spin" /> : null} Check constraints</button>
        <button className="btn primary" onClick={run} disabled={busy || !pv?.ok} title={pv?.ok ? '' : 'Check the constraints first'} data-testid="gm-run"><Play size={14} /> Compute model</button>
      </>}>
      <div className="row gap">
        <Field label="Name"><input value={spec.name} onChange={(e) => set({ name: e.target.value })} data-testid="gm-name" /></Field>
        <Field label="Topography (DEM; defines the model CRS)">{dsSel(demId, setDemId, (d) => dems.includes(d), 'gm-dem')}</Field>
      </div>
      <div className="row gap wrap small">
        {['x min', 'x max', 'y min', 'y max', 'z min', 'z max'].map((l, i) => (
          <Field key={l} label={`${l} (m)`}><input type="number" value={spec.extent[i]} onChange={(e) => { const x = [...spec.extent]; x[i] = +e.target.value; set({ extent: x }); }} style={{ width: 96 }} data-testid={`gm-ext-${i}`} /></Field>))}
        {['nx', 'ny', 'nz'].map((l, i) => (
          <Field key={l} label={l}><input type="number" value={spec.resolution[i]} onChange={(e) => { const r = [...spec.resolution]; r[i] = Math.round(+e.target.value); set({ resolution: r }); }} style={{ width: 56 }} data-testid={`gm-res-${i}`} /></Field>))}
      </div>
      <h4>Stratigraphic pile (youngest at the top)</h4>
      <p className="small muted">List each series' units youngest first. The interface points of a unit mark its <strong>base</strong>; the basement is below everything. Faults are separate series placed above the series they offset.</p>
      <table className="grid small" data-testid="gm-pile"><thead><tr><th /><th>Series</th><th>Kind</th><th>Relation to older</th><th>Units (youngest first) / fault name</th><th /></tr></thead>
        <tbody>{spec.series.map((s, i) => (
          <tr key={i}>
            <td><button className="icon-btn" onClick={() => moveSeries(i, -1)} aria-label="Up"><ArrowUp size={12} /></button><button className="icon-btn" onClick={() => moveSeries(i, 1)} aria-label="Down"><ArrowDown size={12} /></button></td>
            <td><input value={s.name} onChange={(e) => setSeries(i, { name: e.target.value })} style={{ width: 130 }} data-testid={`gm-series-name-${i}`} /></td>
            <td><select value={s.kind} onChange={(e) => setSeries(i, { kind: e.target.value as GmSeries['kind'] })}><option value="stratigraphic">stratigraphic</option><option value="fault">fault</option></select></td>
            <td>{s.kind === 'stratigraphic' ? <select value={s.relation} onChange={(e) => setSeries(i, { relation: e.target.value as GmSeries['relation'] })}><option value="erode">erodes older series</option><option value="onlap">onlaps older series</option></select> : 'offsets older series'}</td>
            <td><input value={unitText[i] ?? ''} onChange={(e) => parseUnits(i, e.target.value)} placeholder="UnitA, UnitB" style={{ width: 220 }} data-testid={`gm-series-units-${i}`} /></td>
            <td><button className="icon-btn" onClick={() => { set({ series: spec.series.filter((_, k) => k !== i) }); setUnitText(unitText.filter((_, k) => k !== i)); }} aria-label="Remove series"><Trash2 size={12} /></button></td>
          </tr>))}
          <tr><td /><td colSpan={3}><strong>Basement</strong></td><td><input value={spec.basement} onChange={(e) => set({ basement: e.target.value })} data-testid="gm-basement" /></td><td /></tr>
        </tbody></table>
      <button className="btn small" onClick={() => { set({ series: [...spec.series, { name: `Series ${spec.series.length + 1}`, kind: 'stratigraphic', relation: 'erode', units: [] }] }); setUnitText([...unitText, '']); }}><Plus size={12} /> Series</button>
      <div className="row gap wrap small" style={{ marginTop: 6 }}>
        {[...units(spec), spec.basement].map((u) => (
          <label key={u} className="check"><input type="color" value={spec.colors[u] ?? '#bbbbbb'} onChange={(e) => set({ colors: { ...spec.colors, [u]: e.target.value } })} /> {u}</label>))}
      </div>
      <h4>Constraints</h4>
      {spec.sources.map((s, i) => (
        <div key={i} className="box small" data-testid={`gm-src-${i}`}>
          <div className="row gap"><strong>{SOURCE_LABEL[s.type]}</strong><span className="sb-spacer" /><button className="icon-btn" onClick={() => set({ sources: spec.sources.filter((_, k) => k !== i) })} aria-label="Remove source"><Trash2 size={12} /></button></div>
          {s.type === 'map_units' && <div className="row gap wrap">
            <Field label="Polygon layer">{dsSel(s.dataset_id, (v) => setSrc(i, { dataset_id: v }), isPoly, `gm-src-${i}-ds`)}</Field>
            <Field label="Unit field">{fSel(s.dataset_id, s.unit_field, (v) => setSrc(i, { unit_field: v ?? '' }), `gm-src-${i}-field`)}</Field>
            <Field label="Spacing (m)"><input type="number" value={s.spacing_m} onChange={(e) => setSrc(i, { spacing_m: +e.target.value })} style={{ width: 70 }} /></Field>
            <button className="btn small" onClick={() => pileFromLayer(s)}>List units</button><button className="btn small" onClick={() => coloursFromLayer(s)} data-testid={`gm-src-${i}-colours`}>Colours from layer</button>
            <span className="muted">Shared boundaries between polygons of two units in the pile become points on the base of the younger unit (z from the DEM).</span></div>}
          {s.type === 'orientations' && <div className="row gap wrap">
            <Field label="Point layer">{dsSel(s.dataset_id, (v) => setSrc(i, { dataset_id: v }), isPoint, `gm-src-${i}-ds`)}</Field>
            <Field label="Constrains surface">{surfSel(s.unit, (v) => setSrc(i, { unit: v }), surfaces(spec), `gm-src-${i}-unit`)}</Field>
            <Field label="Convention"><select value={s.convention} onChange={(e) => setSrc(i, { convention: e.target.value as 'dip_direction' })}><option value="dip_direction">dip direction / dip</option><option value="strike_rhr">strike (RHR) / dip</option></select></Field>
            <Field label="Azimuth field">{fSel(s.dataset_id, s.azimuth_field, (v) => setSrc(i, { azimuth_field: v ?? '' }), `gm-src-${i}-az`)}</Field>
            <Field label="Dip field">{fSel(s.dataset_id, s.dip_field, (v) => setSrc(i, { dip_field: v ?? '' }), `gm-src-${i}-dip`)}</Field>
            <Field label="Azimuth reference"><select value={s.azimuth_reference} onChange={(e) => setSrc(i, { azimuth_reference: e.target.value as 'true_north' })}><option value="true_north">true north</option><option value="grid_north">grid north</option></select></Field>
            <Field label="Only where field">{fSel(s.dataset_id, s.filter_field, (v) => setSrc(i, { filter_field: v }), `gm-src-${i}-ff`)}</Field>
            <Field label="is one of (comma-separated)"><input value={s.filter_values.join(', ')} onChange={(e) => setSrc(i, { filter_values: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} data-testid={`gm-src-${i}-fv`} /></Field></div>}
          {s.type === 'drillholes' && <DrillholeSourceEditor s={s} onChange={(p) => setSrc(i, p)} unitNames={[...units(spec), spec.basement]} idx={i} />}
          {s.type === 'section' && <div className="row gap wrap">
            <Field label="Section"><select value={s.section_id} onChange={(e) => setSrc(i, { section_id: e.target.value })}><option value="">—</option>{st.sections.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
            <Field label="Feature property naming the unit/fault"><input value={s.unit_property} onChange={(e) => setSrc(i, { unit_property: e.target.value })} /></Field>
            <span className="muted">Interpreted contact/horizon/fault lines whose property names a model surface.</span></div>}
          {s.type === 'fault_traces' && <div className="row gap wrap">
            <Field label="Line layer">{dsSel(s.dataset_id, (v) => setSrc(i, { dataset_id: v }), isLine)}</Field>
            <Field label="Fault surface">{surfSel(s.fault, (v) => setSrc(i, { fault: v }), spec.series.filter((x) => x.kind === 'fault').map((x) => x.units[0]))}</Field>
            <Field label="Only where field">{fSel(s.dataset_id, s.filter_field, (v) => setSrc(i, { filter_field: v }))}</Field>
            <Field label="is one of"><input value={s.filter_values.join(', ')} onChange={(e) => setSrc(i, { filter_values: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} /></Field>
            <Field label="Dip direction (°)"><input type="number" value={s.dip_direction ?? ''} onChange={(e) => setSrc(i, { dip_direction: e.target.value === '' ? null : +e.target.value })} style={{ width: 70 }} /></Field>
            <Field label="Dip (°)"><input type="number" value={s.dip ?? ''} onChange={(e) => setSrc(i, { dip: e.target.value === '' ? null : +e.target.value })} style={{ width: 60 }} /></Field></div>}
          {(s.type === 'contact_lines' || s.type === 'points') && <div className="row gap wrap">
            <Field label="Layer">{dsSel(s.dataset_id, (v) => setSrc(i, { dataset_id: v }), s.type === 'points' ? isPoint : isLine)}</Field>
            <Field label="Unit (fixed)">{surfSel(s.unit ?? '', (v) => setSrc(i, { unit: v || null }), surfaces(spec))}</Field>
            <Field label="or unit field">{fSel(s.dataset_id, s.unit_field, (v) => setSrc(i, { unit_field: v }))}</Field>
            {s.type === 'points' && <Field label="Elevation field (else DEM)">{fSel(s.dataset_id, s.z_field, (v) => setSrc(i, { z_field: v }))}</Field>}</div>}
        </div>))}
      <div className="row gap wrap">
        {(Object.keys(SOURCE_LABEL) as GmSource['type'][]).map((t) => <button key={t} className="btn small" onClick={() => addSrc(t)} data-testid={`gm-add-${t}`}><Plus size={11} /> {SOURCE_LABEL[t]}</button>)}
      </div>
      {pv && (
        <div className={`box small ${pv.ok ? '' : 'warn-text'}`} data-testid="gm-preview-result" style={{ marginTop: 8 }}>
          {pv.error && <div className="err-text"><strong>Cannot compute:</strong> {pv.error}</div>}
          {pv.constraints && <table className="grid small"><thead><tr><th>Surface</th><th>Interface points</th><th>Orientations</th></tr></thead>
            <tbody>{Object.keys(pv.constraints.points).map((u) => <tr key={u}><td>{u}</td><td className="num">{pv.constraints!.points[u]}</td><td className="num">{pv.constraints!.orientations[u]}</td></tr>)}</tbody></table>}
          {pv.warnings.map((w, k) => <div key={k} className="warn-text">{w}</div>)}
          {pv.ok && <div className="muted">Constraints are sufficient for the engine. The model is an interpolation of these data and the pile you defined.</div>}
        </div>
      )}
    </Modal>
  );
}

function DrillholeSourceEditor({ s, onChange, unitNames, idx }: { s: Extract<GmSource, { type: 'drillholes' }>; onChange: (p: Partial<GmSource>) => void; unitNames: string[]; idx: number }) {
  const st = useStore();
  const d = st.datasets[s.dataset_id];
  const tables = Object.keys((d?.metadata as any)?.tables ?? {});
  const fields = ((d?.metadata as any)?.tables?.[s.table]?.fields ?? []).map((f: { name: string }) => f.name);
  const [vals, setVals] = useState<{ value: string; count: number }[]>([]);
  useEffect(() => { if (d && s.table && s.field) api.bhValues(d.id, s.table, s.field).then(setVals).catch(() => setVals([])); }, [s.dataset_id, s.table, s.field]);
  return (
    <div>
      <div className="row gap wrap">
        <Field label="Drillholes"><select value={s.dataset_id} onChange={(e) => onChange({ dataset_id: e.target.value })} data-testid={`gm-src-${idx}-ds`}><option value="">—</option>{Object.values(st.datasets).filter((x) => x.kind === 'boreholes').map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
        <Field label="Interval table"><select value={s.table} onChange={(e) => onChange({ table: e.target.value })}><option value="">—</option>{tables.map((t) => <option key={t}>{t}</option>)}</select></Field>
        <Field label="Field"><select value={s.field} onChange={(e) => onChange({ field: e.target.value, mapping: {} })}><option value="">—</option>{fields.map((f: string) => <option key={f}>{f}</option>)}</select></Field>
      </div>
      {!!vals.length && <table className="grid small"><thead><tr><th>Logged value</th><th>n</th><th>Model unit</th></tr></thead><tbody>
        {vals.map((v) => <tr key={v.value}><td>{v.value}</td><td className="num">{v.count}</td><td>
          <select value={s.mapping[v.value] ?? ''} onChange={(e) => { const m = { ...s.mapping }; if (e.target.value) m[v.value] = e.target.value; else delete m[v.value]; onChange({ mapping: m }); }}>
            <option value="">— not used —</option>{unitNames.map((u) => <option key={u}>{u}</option>)}</select></td></tr>)}
      </tbody></table>}
      <span className="muted">A change of mapped unit down the hole gives an interface point on the base of the younger unit.</span>
    </div>
  );
}

/* ------------------------------------------------------------------ panel */

export function GeoModelPanel() {
  const st = useStore();
  const models = Object.values(st.datasets).filter((d) => d.kind === 'geomodel');
  return (
    <div className="panel side-panel" data-testid="gm-panel">
      <div className="panel-head"><span><Box size={14} /> 3-D geological models</span><button className="icon-btn" onClick={() => st.togglePanel('geomodels', false)}><X size={14} /></button></div>
      <div className="panel-body">
        <button className="btn" onClick={() => st.openDialog('gm-builder', null)} data-testid="gm-new"><Plus size={13} /> New model…</button>
        {!models.length && <p className="muted small">No model yet. Models are interpolations of mapped contacts, drillhole contacts, section interpretations and structural data.</p>}
        {models.map((m) => {
          const g = (m.metadata as any).geomodel;
          return (
            <div key={m.id} className="box small" data-testid={`gm-model-${m.name}`}>
              <div><strong>{m.name}</strong> <span className="badge">interpreted</span></div>
              <div className="muted">{g.resolution.join(' × ')} cells of {g.cell_size.map((c: number) => fmtNum(c, 1)).join(' × ')} m · {Object.values(g.unit_ids).join(', ')}</div>
              <div className="muted">{Object.entries(g.constraints.points).map(([u, n]) => `${u}: ${n} pts / ${g.constraints.orientations[u]} or.`).join(' · ')}</div>
              {!!g.warnings.length && <details><summary className="warn-text">{g.warnings.length} warning(s)</summary>{g.warnings.map((w: string, i: number) => <div key={i}>{w}</div>)}</details>}
              <div className="row gap wrap" style={{ marginTop: 4 }}>
                <button className="btn small primary" onClick={() => st.openDialog('gm-view', { id: m.id })} data-testid="gm-open-view"><Box size={12} /> 3-D view</button>
                <button className="btn small" onClick={() => st.openDialog('gm-builder', { spec: g.spec, demId: g.dem_id })}>Edit &amp; recompute…</button>
                <button className="btn small" onClick={() => downloadUrl(api.gmDownloadUrl(m.id, 'model.vti'))}><Download size={11} /> VTI</button>
                <button className="btn small" onClick={() => downloadUrl(api.gmDownloadUrl(m.id, 'surfaces.obj'))}><Download size={11} /> OBJ</button>
                <button className="btn small" onClick={() => downloadUrl(api.gmDownloadUrl(m.id, 'inputs.json'))}><Download size={11} /> Inputs</button>
                <button className="btn small" onClick={() => st.openDialog('gm-uncertainty', { modelId: m.id })} data-testid="gm-unc-open">Uncertainty…</button>
              </div>
              {Object.values(st.datasets).filter((d) => d.kind === 'geomodel_uncertainty' && (d.metadata as any).uncertainty?.model_id === m.id).map((u) => (
                <UncertaintySummary key={u.id} ds={u} onView={() => st.openDialog('gm-view', { id: m.id, unc: u.id })} />
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ 3-D viewer */

const hex = (c?: string) => new THREE.Color(c ?? '#999999');

// Entropy ramp (low → high): pale yellow → orange → dark purple (perceptually ordered, colour-blind safe ends)
const ENT_RAMP = ['#fcfdbf', '#fec287', '#fb8861', '#e3555d', '#b63679', '#7e2482', '#451077', '#1c1044'];
export function rampColour(t: number, ramp: string[] = ENT_RAMP): THREE.Color {
  const x = Math.max(0, Math.min(1, t)) * (ramp.length - 1);
  const i = Math.min(ramp.length - 2, Math.floor(x));
  return new THREE.Color(ramp[i]).lerp(new THREE.Color(ramp[i + 1]), x - i);
}

export function GeoModelViewer({ payload, onClose }: { payload: { id: string; unc?: string } | null; onClose: () => void }) {
  const st = useStore();
  const ds = payload ? st.datasets[payload.id] : undefined;
  const host = useRef<HTMLDivElement>(null);
  const [scene, setScene] = useState<GmScene | null>(null);
  const [block, setBlock] = useState<Uint8Array | null>(null);
  const [ve, setVe] = useState(2);
  const [show, setShow] = useState({ topo: true, surfaces: true, faults: true, points: true, orientations: true, holes: true, slice: false, box: true, sections: false });
  const [fence, setFence] = useState<Fence | null>(null);
  const sectionIds = st.sections.map((s) => s.id);
  useEffect(() => {
    if (!show.sections || !scene || !st.project || !sectionIds.length) { setFence(null); return; }
    api.fence(st.project.id, sectionIds.slice(0, MAX_FENCE), { crs: scene.crs_code ?? null })
      .then(setFence).catch((e: Error) => { st.toast('error', e.message); setShow((x) => ({ ...x, sections: false })); });
  }, [show.sections, scene, st.project?.id, sectionIds.join(',')]);
  const [opacity, setOpacity] = useState(0.85);
  const [slice, setSlice] = useState<{ axis: 'x' | 'y' | 'z'; index: number }>({ axis: 'y', index: 0 });
  const uncs = Object.values(st.datasets).filter((d) => d.kind === 'geomodel_uncertainty' && (d.metadata as any).uncertainty?.model_id === payload?.id);
  const [uncId, setUncId] = useState<string>(payload?.unc ?? '');
  const [colourBy, setColourBy] = useState<string>(payload?.unc ? 'entropy' : 'lith');
  const [field, setField] = useState<Uint8Array | null>(null);
  const unc = uncId ? (st.datasets[uncId]?.metadata as any)?.uncertainty : null;
  useEffect(() => {
    if (!uncId || colourBy === 'lith') { setField(null); return; }
    fetch(api.gmUncBinUrl(uncId, colourBy)).then((r) => r.arrayBuffer()).then((b) => setField(new Uint8Array(b))).catch((e) => st.toast('error', e.message));
  }, [uncId, colourBy]);
  useEffect(() => { if (payload?.unc) setShow((x) => ({ ...x, slice: true, surfaces: false, topo: false })); }, [payload?.unc]);
  const three = useRef<{ renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera; controls: OrbitControls; group: THREE.Group; raf: number } | null>(null);

  useEffect(() => {
    if (!ds) return;
    api.gmScene(ds.id).then((s) => { setScene(s); setSlice({ axis: 'y', index: Math.floor(s.resolution[1] / 2) }); }).catch((e) => st.toast('error', e.message));
    fetch(api.gmBlockUrl(ds.id)).then((r) => r.arrayBuffer()).then((b) => setBlock(new Uint8Array(b))).catch((e) => st.toast('error', e.message));
  }, [ds?.id]);

  // renderer lifecycle
  useEffect(() => {
    const el = host.current;
    if (!el) return;
    const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(el.clientWidth, el.clientHeight);
    renderer.setClearColor(0xf4f6f8);
    el.appendChild(renderer.domElement);
    const sc = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(40, el.clientWidth / el.clientHeight, 1, 1e7);
    camera.up.set(0, 0, 1);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    sc.add(new THREE.AmbientLight(0xffffff, 0.65));
    const sun = new THREE.DirectionalLight(0xffffff, 0.9);
    sun.position.set(-1, -1.5, 2);
    sc.add(sun);
    const group = new THREE.Group();
    sc.add(group);
    const loop = () => { controls.update(); renderer.render(sc, camera); three.current!.raf = requestAnimationFrame(loop); };
    three.current = { renderer, scene: sc, camera, controls, group, raf: 0 };
    loop();
    const onResize = () => { renderer.setSize(el.clientWidth, el.clientHeight); camera.aspect = el.clientWidth / el.clientHeight; camera.updateProjectionMatrix(); };
    window.addEventListener('resize', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      cancelAnimationFrame(three.current?.raf ?? 0);
      controls.dispose();
      renderer.dispose();
      el.removeChild(renderer.domElement);
      three.current = null;
    };
  }, []);

  const centre = useMemo(() => scene && { x: (scene.extent[0] + scene.extent[1]) / 2, y: (scene.extent[2] + scene.extent[3]) / 2, z: (scene.extent[4] + scene.extent[5]) / 2 }, [scene]);

  // camera placement once
  useEffect(() => {
    if (!scene || !three.current) return;
    const { camera, controls } = three.current;
    const w = scene.extent[1] - scene.extent[0], h = scene.extent[3] - scene.extent[2];
    camera.position.set(-0.4 * w, -1.1 * h, 0.9 * Math.max(w, h));
    controls.target.set(0, 0, 0);
    camera.far = 20 * Math.max(w, h); camera.near = Math.max(w, h) / 5000; camera.updateProjectionMatrix();
  }, [scene]);

  // (re)build geometry
  useEffect(() => {
    if (!scene || !centre || !three.current) return;
    const { group } = three.current;
    group.traverse((o) => { const m = o as THREE.Mesh; m.geometry?.dispose?.(); const mat = m.material as THREE.Material | THREE.Material[] | undefined; if (Array.isArray(mat)) mat.forEach((x) => x.dispose()); else mat?.dispose?.(); });
    group.clear();
    const P = (x: number, y: number, z: number) => new THREE.Vector3(x - centre.x, y - centre.y, (z - centre.z) * ve);
    const unitColour = (name?: string | null) => hex(name ? scene.colors[name] : undefined);
    const [nx, ny, nz] = scene.resolution;
    const id = (i: number, j: number, k: number) => (block ? block[i + nx * (j + ny * k)] : 0);
    // topography coloured by the modelled unit at the ground
    if (show.topo && scene.topography) {
      const t = scene.topography;
      const pos: number[] = [], col: number[] = [], idx: number[] = [];
      t.y.forEach((y, j) => t.x.forEach((x, i) => {
        const z = t.z[j][i] ?? NaN;
        const p = P(x, y, Number.isFinite(z) ? z : scene.extent[4]);
        pos.push(p.x, p.y, p.z);
        let top = 0;
        if (block) for (let k = nz - 1; k >= 0; k--) { const v = id(i, j, k); if (v) { top = v; break; } }
        const c = top ? unitColour(scene.units[String(top)]) : new THREE.Color(0xcccccc);
        col.push(c.r, c.g, c.b);
      }));
      for (let j = 0; j < t.y.length - 1; j++) for (let i = 0; i < t.x.length - 1; i++) {
        const a = j * t.x.length + i, b = a + 1, c = a + t.x.length, d = c + 1;
        if ([t.z[j][i], t.z[j][i + 1], t.z[j + 1][i], t.z[j + 1][i + 1]].some((v) => v === null)) continue;
        idx.push(a, b, d, a, d, c);
      }
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
      g.setIndex(idx);
      g.computeVertexNormals();
      const m = new THREE.Mesh(g, new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide }));
      m.name = 'topography';
      group.add(m);
    }
    for (const s of scene.surfaces) {
      if ((s.kind === 'fault' && !show.faults) || (s.kind === 'interface' && !show.surfaces)) continue;
      const pos = new Float32Array(s.vertices.length);
      for (let i = 0; i < s.vertices.length; i += 3) { const p = P(s.vertices[i], s.vertices[i + 1], s.vertices[i + 2]); pos[i] = p.x; pos[i + 1] = p.y; pos[i + 2] = p.z; }
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
      g.setIndex(s.faces);
      g.computeVertexNormals();
      const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: s.kind === 'fault' ? 0xc92a2a : unitColour(s.name), side: THREE.DoubleSide, transparent: opacity < 1, opacity, roughness: 0.8 }));
      m.name = `surface:${s.name}`;
      group.add(m);
    }
    if (show.points && scene.points.length) {
      const pos: number[] = [], col: number[] = [];
      for (const p of scene.points) { const v = P(p.x, p.y, p.z); pos.push(v.x, v.y, v.z); const c = unitColour(p.surface).multiplyScalar(0.6); col.push(c.r, c.g, c.b); }
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
      group.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 5, sizeAttenuation: false, vertexColors: true })));
    }
    if (show.orientations && scene.orientations.length) {
      const r = Math.max(scene.cell_size[0], scene.cell_size[1]) * 0.35;
      const disc = new THREE.CircleGeometry(r, 16);
      for (const o of scene.orientations.slice(0, 3000)) {
        const n = new THREE.Vector3(o.gx, o.gy, o.gz / ve).normalize();  // normals scale with 1/VE
        const m = new THREE.Mesh(disc, new THREE.MeshBasicMaterial({ color: 0x343a40, side: THREE.DoubleSide }));
        m.position.copy(P(o.x, o.y, o.z));
        m.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), n);
        group.add(m);
      }
    }
    if (show.holes) {
      for (const h of scene.boreholes) {
        const g = new THREE.BufferGeometry().setFromPoints(h.trace.map((p) => P(p[0], p[1], p[2])));
        group.add(new THREE.Line(g, new THREE.LineBasicMaterial({ color: 0x1d2a33 })));
        for (const iv of h.intervals) {
          if (!iv.unit) continue;
          const a = P(iv.xyz[0][0], iv.xyz[0][1], iv.xyz[0][2]), b = P(iv.xyz[1][0], iv.xyz[1][1], iv.xyz[1][2]);
          const len = a.distanceTo(b);
          if (len <= 0) continue;
          const cyl = new THREE.Mesh(new THREE.CylinderGeometry(scene.cell_size[0] * 0.25, scene.cell_size[0] * 0.25, len, 8), new THREE.MeshLambertMaterial({ color: unitColour(iv.unit) }));
          cyl.position.copy(a.clone().add(b).multiplyScalar(0.5));
          cyl.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize());
          group.add(cyl);
        }
      }
    }
    if (show.slice && block) {
      const ax = scene.axes;
      const dims = slice.axis === 'x' ? [ny, nz] : slice.axis === 'y' ? [nx, nz] : [nx, ny];
      const data = new Uint8Array(dims[0] * dims[1] * 4);
      for (let b = 0; b < dims[1]; b++) for (let a = 0; a < dims[0]; a++) {
        const v = slice.axis === 'x' ? id(slice.index, a, b) : slice.axis === 'y' ? id(a, slice.index, b) : id(a, b, slice.index);
        let c = unitColour(scene.units[String(v)]);
        if (field && colourBy !== 'lith') {
          const fi = slice.axis === 'x' ? slice.index + nx * (a + ny * b) : slice.axis === 'y' ? a + nx * (slice.index + ny * b) : a + nx * (b + ny * slice.index);
          const f = field[fi];
          if (colourBy === 'entropy') c = rampColour((f - 1) / 254);
          else if (colourBy.startsWith('p:')) c = new THREE.Color('#ffffff').lerp(unitColour(scene.units[colourBy.slice(2)]), (f - 1) / 254);
          else c = unitColour(scene.units[String(f)]);
        }
        const o = 4 * (a + dims[0] * b);
        data[o] = c.r * 255; data[o + 1] = c.g * 255; data[o + 2] = c.b * 255; data[o + 3] = v ? 235 : 0;
      }
      const tex = new THREE.DataTexture(data, dims[0], dims[1], THREE.RGBAFormat);
      tex.magFilter = THREE.NearestFilter; tex.minFilter = THREE.NearestFilter; tex.needsUpdate = true;
      const [x0, x1, y0, y1, z0, z1] = scene.extent;
      let geo: THREE.PlaneGeometry, pos: THREE.Vector3;
      const mat = new THREE.MeshBasicMaterial({ map: tex, side: THREE.DoubleSide, alphaTest: 0.5 });  // air cells discarded (no depth write)
      const plane = new THREE.Mesh(undefined, mat);
      if (slice.axis === 'z') {
        geo = new THREE.PlaneGeometry(x1 - x0, y1 - y0); pos = P((x0 + x1) / 2, (y0 + y1) / 2, ax.z[slice.index]);
      } else if (slice.axis === 'y') {
        geo = new THREE.PlaneGeometry(x1 - x0, (z1 - z0) * ve); pos = P((x0 + x1) / 2, ax.y[slice.index], (z0 + z1) / 2);
        plane.rotation.x = Math.PI / 2;
      } else {
        geo = new THREE.PlaneGeometry(y1 - y0, (z1 - z0) * ve); pos = P(ax.x[slice.index], (y0 + y1) / 2, (z0 + z1) / 2);
        plane.rotation.set(Math.PI / 2, Math.PI / 2, 0);
      }
      plane.geometry = geo;
      plane.position.copy(pos);
      plane.name = 'slice';
      group.add(plane);
    }
    if (show.box) {
      const [x0, x1, y0, y1, z0, z1] = scene.extent;
      const box = new THREE.Box3(P(x0, y0, z0), P(x1, y1, z1));
      group.add(new THREE.Box3Helper(box, new THREE.Color(0x868e96)));
      const north = new THREE.ArrowHelper(new THREE.Vector3(0, 1, 0), P(x0, y1, z1), (y1 - y0) * 0.12, 0x1d2a33);
      group.add(north);
    }
    if (show.sections && fence) {
      // geological sections in place: their interpretation, on the vertical plane of each section (section-to-3-D)
      const resolution = new THREE.Vector2();
      three.current.renderer.getSize(resolution);
      const span = Math.max(scene.extent[1] - scene.extent[0], scene.extent[3] - scene.extent[2]);
      group.add(buildFence(fence, P, { show: { panels: true, interpretation: true, topography: false, holes: false, ties: false, terrain: false },
        terrainOpacity: 1, ve, holeRadius: 1, fat: { resolution, dashScale: span / 150 } }));
    }
  }, [scene, block, ve, show, opacity, slice, centre, field, colourBy, fence]);

  if (!ds) return null;
  const savePng = () => {
    const r = three.current?.renderer;
    if (!r) return;
    const a = document.createElement('a');
    a.href = r.domElement.toDataURL('image/png');
    a.download = `${ds.name.replace(/[^\w-]+/g, '_')}_3d.png`;
    a.click();
  };
  const n = scene ? (slice.axis === 'x' ? scene.resolution[0] : slice.axis === 'y' ? scene.resolution[1] : scene.resolution[2]) : 1;
  const sliceCoord = scene ? scene.axes[slice.axis][Math.min(slice.index, n - 1)] : 0;
  const tog = (k: keyof typeof show, label: string) => <label className="check small"><input type="checkbox" checked={show[k]} onChange={(e) => setShow({ ...show, [k]: e.target.checked })} data-testid={`gm-show-${k}`} /> {label}</label>;
  return (
    <div className="composer section-viewer" data-testid="gm-viewer">
      <div className="composer-head">
        <Box size={16} /><strong>{ds.name}</strong><span className="badge" style={{ marginLeft: 8 }}>interpreted model</span>
        {/synthetic/i.test(ds.name) && <span className="err-text small" style={{ marginLeft: 8, fontWeight: 700 }}>SYNTHETIC DATA</span>}
        <span className="sb-spacer" />
        <button className="btn" onClick={savePng} data-testid="gm-png"><FileDown size={14} /> PNG</button>
        <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="row gap wrap small" style={{ padding: '6px 12px', alignItems: 'center', borderBottom: '1px solid var(--border, #ddd)' }}>
        {tog('topo', 'Topography (modelled map)')}{tog('surfaces', 'Unit bases')}{tog('faults', 'Faults')}{tog('points', 'Interface points')}{tog('orientations', 'Orientations')}{tog('holes', 'Drillholes')}{tog('box', 'Box & north')}
        {!!st.sections.length && tog('sections', `Sections (${Math.min(st.sections.length, MAX_FENCE)})`)}
        <label className="check small">V.E. ×<input type="number" min={1} max={10} step={0.5} value={ve} onChange={(e) => setVe(Math.max(1, +e.target.value))} style={{ width: 52 }} data-testid="gm-ve" /></label>
        <label className="check small">Opacity <input type="range" min={0.2} max={1} step={0.05} value={opacity} onChange={(e) => setOpacity(+e.target.value)} /></label>
        {tog('slice', 'Block slice')}
        {show.slice && scene && <>
          <select value={slice.axis} onChange={(e) => { const a = e.target.value as 'x' | 'y' | 'z'; setSlice({ axis: a, index: Math.floor(scene.resolution[a === 'x' ? 0 : a === 'y' ? 1 : 2] / 2) }); }} data-testid="gm-slice-axis"><option value="x">x (E)</option><option value="y">y (N)</option><option value="z">z (elevation)</option></select>
          <input type="range" min={0} max={n - 1} value={Math.min(slice.index, n - 1)} onChange={(e) => setSlice({ ...slice, index: +e.target.value })} data-testid="gm-slice-index" />
          <span>{slice.axis} = {fmtNum(sliceCoord, 0)} m</span></>}
        {show.slice && !!uncs.length && <>
          <select value={uncId} onChange={(e) => { setUncId(e.target.value); if (!e.target.value) setColourBy('lith'); else if (colourBy === 'lith') setColourBy('entropy'); }} data-testid="gm-unc-select">
            <option value="">slice: model lithology</option>
            {uncs.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
          {uncId && scene && (
            <select value={colourBy} onChange={(e) => setColourBy(e.target.value)} data-testid="gm-colour-by">
              <option value="entropy">information entropy</option>
              <option value="most_probable">most probable unit</option>
              {Object.entries(scene.units).map(([k, u]) => <option key={k} value={`p:${k}`}>P({u})</option>)}
              <option value="lith">model lithology</option>
            </select>
          )}
        </>}
      </div>
      <div style={{ position: 'relative', flex: 1, minHeight: 0 }}>
        <div ref={host} style={{ position: 'absolute', inset: 0 }} data-testid="gm-canvas" />
        {!scene && <Loader2 className="spin" style={{ position: 'absolute', top: 20, left: 20 }} />}
        {scene && (
          <div className="box small" style={{ position: 'absolute', right: 12, top: 12, background: 'rgba(255,255,255,0.92)' }} data-testid="gm-legend">
            {Object.entries(scene.units).map(([k, u]) => <div key={k}><span style={{ display: 'inline-block', width: 12, height: 12, background: scene.colors[u] ?? '#999', marginRight: 6, verticalAlign: 'middle' }} />{u}</div>)}
            {scene.surfaces.some((s) => s.kind === 'fault') && <div><span style={{ display: 'inline-block', width: 12, height: 3, background: '#c92a2a', marginRight: 6, verticalAlign: 'middle' }} />faults</div>}
            {unc && colourBy !== 'lith' && colourBy !== 'most_probable' && show.slice && (
              <div style={{ marginTop: 6 }} data-testid="gm-unc-legend">
                <div>{colourBy === 'entropy' ? 'Entropy (bits)' : `P(${scene.units[colourBy.slice(2)]})`}</div>
                <div style={{ height: 10, width: 140, background: colourBy === 'entropy' ? `linear-gradient(90deg, ${ENT_RAMP.join(',')})` : `linear-gradient(90deg, #ffffff, ${scene.colors[scene.units[colourBy.slice(2)]] ?? '#999'})`, border: '1px solid #ccc' }} />
                <div className="row" style={{ justifyContent: 'space-between', width: 140 }}><span>0</span><span>{colourBy === 'entropy' ? fmtNum(unc.stats.max_entropy_bits, 2) : '1'}</span></div>
                <div className="muted">{unc.stats.realizations} realisations · ±{fmtNum(unc.stats.probability_standard_error_max, 2)} max. MC error</div>
              </div>
            )}
            <div className="muted" style={{ marginTop: 4 }}>{scene.crs} · V.E. ×{ve}<br />{fmtNum(scene.extent[1] - scene.extent[0], 0)} × {fmtNum(scene.extent[3] - scene.extent[2], 0)} m, z {fmtNum(scene.extent[4], 0)} to {fmtNum(scene.extent[5], 0)} m<br />cells {scene.cell_size.map((c) => fmtNum(c, 1)).join(' × ')} m</div>
          </div>
        )}
      </div>
    </div>
  );
}
