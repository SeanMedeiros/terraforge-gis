import { jsPDF } from 'jspdf';
import 'svg2pdf.js';
import { Boxes, Columns2, Download, Eye, FileDown, Loader2, MousePointer2, PenLine, Pentagon, RefreshCw, Save, Spline, Trash2, Undo2, X } from 'lucide-react';
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { api, ApiError } from '../api/client';
import type { Dataset, InterpFeature, InterpRole, SectionData, SectionDisplay, SectionDoc, SectionSettings } from '../api/types';
import { LOG_W, logOffset, logScaleOf, type LogScale } from '../layout/sectionLog';
import { flattenLayers, PALETTE, useStore } from '../store/store';
import { geodesicLength } from '../utils/geo';
import {
  dipSegment, displayedAngle, fitFrame, fromX, fromY, MAX_COMPARE, MAX_FENCE, ML, MR, MT, padZ, pathOf, PROF_H, profileAt, runs, scaleBarLength, ticks, toX, toY, VW,
  type Frame,
} from '../utils/sectionGeom';
import { downloadSvg } from './StructuralPanel';
import { Field, Modal, downloadUrl, fmtNum } from './ui';

/* ------------------------------------------------------------------ data loading */

export async function loadSections() {
  const st = useStore.getState();
  if (!st.project) return;
  try { st.setSections(await api.sections(st.project.id)); } catch (e) { st.toast('error', `Sections: ${(e as Error).message}`); }
}

const isHex = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v);
const uid = () => Math.random().toString(36).slice(2, 10);

function guessDem(rasters: Dataset[]): string | null {
  const ok = rasters.filter((d) => !/hillshade|slope|aspect/i.test(`${d.name} ${d.metadata.descriptions?.[0] ?? ''}`));
  return (ok.find((d) => /dem|dtm|elev|srtm|topo|terrain/i.test(d.name)) ?? ok[0])?.id ?? null;
}

function utmFor(lon: number, lat: number): string {
  const zone = Math.min(60, Math.max(1, Math.floor((lon + 180) / 6) + 1));
  return `EPSG:${lat >= 0 ? 326 : 327}${String(zone).padStart(2, '0')}`;
}

/* ------------------------------------------------------------------ panel */

export function SectionsPanel() {
  const st = useStore();
  useEffect(() => { void loadSections(); }, [st.project?.id]);
  const [cmp, setCmp] = useState<string[]>([]);
  const cmpIds = cmp.filter((id) => st.sections.some((s) => s.id === id));
  const toggleCmp = (id: string, on: boolean) => setCmp((c) => (on ? [...c.filter((x) => x !== id), id].slice(-MAX_FENCE) : c.filter((x) => x !== id)));
  const remove = async (s: SectionDoc) => {
    if (!confirm(`Delete section “${s.name}” and its interpretation?`)) return;
    try { await api.deleteSection(s.id); await loadSections(); } catch (e) { st.toast('error', (e as Error).message); }
  };
  const zoom = (s: SectionDoc) => {
    if (!s.line_wgs84) return;
    const xs = s.line_wgs84.map((p) => p[0]);
    const ys = s.line_wgs84.map((p) => p[1]);
    st.requestJump({ bounds: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] });
  };
  return (
    <div className="panel side-panel" data-testid="sections-panel">
      <div className="panel-head"><span><Spline size={14} /> Cross-sections</span><button className="icon-btn" onClick={() => st.togglePanel('sections', false)}><X size={14} /></button></div>
      <div className="panel-body">
        <button className={`btn ${st.tool === 'section-line' ? 'primary' : ''}`} onClick={() => st.setTool(st.tool === 'section-line' ? 'pan' : 'section-line')} data-testid="section-draw">
          <PenLine size={13} /> {st.tool === 'section-line' ? 'Drawing… (double-click to finish)' : 'Draw section line on map'}
        </button>
        <p className="small muted">Click vertices from A to A′; double-click to finish. Data within the projection width are projected orthogonally onto the section.</p>
        {!st.sections.length && <p className="muted small">No sections yet.</p>}
        <table className="grid small" data-testid="sections-list"><tbody>
          {st.sections.map((s) => (
            <tr key={s.id}>
              {<td style={{ width: 18 }}><input type="checkbox" title="Select for comparison or a fence diagram" checked={cmpIds.includes(s.id)} onChange={(e) => toggleCmp(s.id, e.target.checked)} data-testid={`section-cmp-${s.name}`} /></td>}
              <td><strong>{s.name}</strong><div className="muted">{fmtNum(s.length, 0)} m · ±{fmtNum(s.width, 0)} m · {s.interpretation.features.length} interp.</div></td>
              <td style={{ whiteSpace: 'nowrap', textAlign: 'right' }}>
                <button className="icon-btn" title="Open section" onClick={() => st.openDialog('section-view', { id: s.id })} data-testid={`section-open-${s.name}`}><Eye size={14} /></button>
                <button className="icon-btn" title="Zoom to line" onClick={() => zoom(s)}><MousePointer2 size={14} /></button>
                <button className="icon-btn" title="Delete" onClick={() => remove(s)}><Trash2 size={14} /></button>
              </td>
            </tr>
          ))}
        </tbody></table>
        {!!st.sections.length && (
          <>
            <div className="row gap wrap">
              {st.sections.length > 1 && (
                <button className="btn" disabled={cmpIds.length < 2 || cmpIds.length > MAX_COMPARE} onClick={() => st.openDialog('section-compare', { ids: cmpIds })} data-testid="section-compare-btn">
                  <Columns2 size={13} /> Compare selected ({cmpIds.length})
                </button>
              )}
              <button className="btn" disabled={!cmpIds.length} onClick={() => st.openDialog('fence-view', { ids: cmpIds })} data-testid="section-fence-btn">
                <Boxes size={13} /> Fence diagram (3-D)
              </button>
            </div>
            <p className="small muted">Tick sections: 2 to {MAX_COMPARE} to draw them at the same scale and check their ties; 1 to {MAX_FENCE} to see them in 3-D as a fence diagram.</p>
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ data selection (shared) */

function DataSelection({ value, onChange }: { value: SectionSettings; onChange: (s: SectionSettings) => void }) {
  const datasets = useStore((s) => s.datasets);
  const all = Object.values(datasets);
  const rasters = all.filter((d) => d.kind === 'raster');
  const vectors = all.filter((d) => d.kind === 'vector' && !d.metadata.borehole_dataset);
  const bhs = all.filter((d) => d.kind === 'boreholes');
  const tables = useMemo(() => {
    const t: Record<string, { name: string; type: string }[]> = {};
    for (const id of value.borehole_dataset_ids) {
      const tb = (datasets[id]?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string }[] }>;
      for (const [k, v] of Object.entries(tb)) t[k] = v.fields;
    }
    return t;
  }, [value.borehole_dataset_ids, datasets]);
  const toggle = (arr: string[], id: string) => (arr.includes(id) ? arr.filter((x) => x !== id) : [...arr, id]);
  const fields = value.interval_table ? tables[value.interval_table] ?? [] : [];
  return (
    <>
      <Field label="Topography (DEM)" hint="Sampled bilinearly along the line; NoData gaps are shown, not filled.">
        <select value={value.dem_id ?? ''} onChange={(e) => onChange({ ...value, dem_id: e.target.value || null })} data-testid="section-dem">
          <option value="">— none —</option>
          {rasters.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
      </Field>
      <div className="field"><span className="field-label">Grids to profile above the section (e.g. magnetics)</span>
        <div className="check-list">
          {rasters.filter((d) => d.id !== value.dem_id).map((d) => {
            const ids = value.profile_raster_ids ?? [];
            return (
              <label key={d.id} className="check"><input type="checkbox" checked={ids.includes(d.id)} onChange={() => onChange({ ...value, profile_raster_ids: toggle(ids, d.id) })} />
                {d.name}{d.metadata.geophysics ? <span className="muted"> (geophysics)</span> : null}</label>
            );
          })}
        </div>
      </div>
      <div className="field"><span className="field-label">Map layers to intersect / project</span>
        <div className="check-list">
          {vectors.map((d) => (
            <label key={d.id} className="check"><input type="checkbox" checked={value.layer_ids.includes(d.id)} onChange={() => onChange({ ...value, layer_ids: toggle(value.layer_ids, d.id) })} />
              {d.name} <span className="muted">({d.geometry_type ?? '?'}{d.metadata.geology ? ', geology' : ''})</span></label>
          ))}
          {!vectors.length && <span className="muted small">No vector layers.</span>}
        </div>
      </div>
      <div className="field"><span className="field-label">Drillholes</span>
        <div className="check-list">
          {bhs.map((d) => (
            <label key={d.id} className="check"><input type="checkbox" checked={value.borehole_dataset_ids.includes(d.id)} onChange={() => onChange({ ...value, borehole_dataset_ids: toggle(value.borehole_dataset_ids, d.id) })} />{d.name}</label>
          ))}
          {!bhs.length && <span className="muted small">No drillhole datasets.</span>}
        </div>
      </div>
      {!!value.borehole_dataset_ids.length && (
        <div className="row gap">
          <Field label="Interval table">
            <select value={value.interval_table ?? ''} onChange={(e) => {
              const t = e.target.value || null;
              const f = t ? (tables[t] ?? []).find((x) => x.type === 'string')?.name ?? tables[t]?.[0]?.name ?? null : null;
              onChange({ ...value, interval_table: t, interval_field: f });
            }} data-testid="section-table">
              <option value="">— none —</option>
              {Object.keys(tables).map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </Field>
          <Field label="Colour by field">
            <select value={value.interval_field ?? ''} onChange={(e) => onChange({ ...value, interval_field: e.target.value || null })} disabled={!fields.length}>
              {fields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
            </select>
          </Field>
        </div>
      )}
      {!!value.borehole_dataset_ids.length && (() => {
        const sets: Record<string, string[]> = {};
        for (const id of value.borehole_dataset_ids)
          for (const [k, v] of Object.entries((datasets[id]?.metadata.logs ?? {}) as Record<string, { curves: string[] }>)) sets[k] = [...new Set([...(sets[k] ?? []), ...v.curves])];
        const curves = [...new Set(Object.values(sets).flat())].sort();
        if (!curves.length) return null;
        return (
          <div className="row gap">
            <Field label="Downhole log beside the holes" hint="Block-averaged to 1 m and drawn as a curve beside each trace (one scale for all holes).">
              <select value={value.log_curve ?? ''} onChange={(e) => onChange({ ...value, log_curve: e.target.value || null })} data-testid="section-log-curve">
                <option value="">— none —</option>
                {curves.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </Field>
            <Field label="Log set">
              <select value={value.log_set ?? ''} onChange={(e) => onChange({ ...value, log_set: e.target.value || null })} disabled={!value.log_curve}>
                <option value="">any (first found)</option>
                {Object.entries(sets).filter(([, c]) => !value.log_curve || c.includes(value.log_curve)).map(([k]) => <option key={k} value={k}>{k}</option>)}
              </select>
            </Field>
          </div>
        );
      })()}
      <Field label="Structural azimuth reference (records without their own reference field)"
        hint="Azimuths are rotated to the section grid (meridian convergence) before apparent dips are computed. Magnetic azimuths use the declination field when present.">
        <select value={value.azimuth_reference_default} onChange={(e) => onChange({ ...value, azimuth_reference_default: e.target.value as SectionSettings['azimuth_reference_default'] })}>
          <option value="true_north">True north</option><option value="grid_north">Grid north (layer CRS)</option><option value="magnetic_north">Magnetic north</option>
        </select>
      </Field>
    </>
  );
}

function defaultSettings(): SectionSettings {
  const st = useStore.getState();
  const all = Object.values(st.datasets);
  const visible = new Set(flattenLayers(st.layers).filter((l) => l.visible).map((l) => l.datasetId));
  const bhs = all.filter((d) => d.kind === 'boreholes');
  const firstTables = (bhs[0]?.metadata.tables ?? {}) as Record<string, { fields: { name: string; type: string }[] }>;
  const t = Object.keys(firstTables).find((k) => /lith|geol|unit/i.test(k)) ?? Object.keys(firstTables)[0] ?? null;
  return {
    dem_id: guessDem(all.filter((d) => d.kind === 'raster')),
    layer_ids: all.filter((d) => d.kind === 'vector' && !d.metadata.borehole_dataset && d.metadata.geology && visible.has(d.id)).map((d) => d.id),
    borehole_dataset_ids: bhs.map((d) => d.id),
    interval_table: t,
    interval_field: t ? firstTables[t].fields.find((f) => f.type === 'string')?.name ?? null : null,
    profile_step: null, azimuth_reference_default: 'true_north', use_declination_field: true, profile_raster_ids: [],
  };
}

/* ------------------------------------------------------------------ new section */

export function NewSectionDialog({ payload, onClose }: { payload: { line: [number, number][] }; onClose: () => void }) {
  const st = useStore();
  const lenM = geodesicLength(payload.line);
  const n = st.sections.length;
  const [name, setName] = useState(`${String.fromCharCode(65 + (n % 26))}–${String.fromCharCode(65 + (n % 26))}′`);
  const [width, setWidth] = useState(Math.round(Math.min(1000, Math.max(25, lenM * 0.05))));
  const [ve, setVe] = useState(1);
  const [crs, setCrs] = useState('');
  const [crsNote, setCrsNote] = useState('');
  const [settings, setSettings] = useState<SectionSettings>(defaultSettings);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    (async () => {
      const mid = payload.line[Math.floor(payload.line.length / 2)];
      const cands: [string, string][] = [];
      if (st.project) cands.push([st.project.crs, 'project CRS']);
      for (const d of Object.values(st.datasets)) if (d.kind === 'boreholes' && d.crs.code) cands.push([d.crs.code, `CRS of ${d.name}`]);
      for (const [c, why] of cands) {
        try { const i = await api.crsInfo(c); if (!i.is_geographic) { setCrs(c); setCrsNote(`${i.name} (${why})`); return; } } catch { /* next */ }
      }
      const u = utmFor(mid[0], mid[1]);
      setCrs(u);
      setCrsNote(`${u} — UTM zone of the line midpoint (project CRS is geographic)`);
    })();
  }, []);

  const create = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      const s = await api.createSection(st.project.id, { name, crs, line: payload.line, line_crs: 'EPSG:4326', width, settings, display: { ve, z_min: null, z_max: null } });
      await loadSections();
      st.setTool('pan');
      st.toast('success', `Section ${s.name} created (${fmtNum(s.length, 0)} m)`);
      st.openDialog('section-view', { id: s.id });
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title="New geological cross-section" onClose={() => { st.setTool('pan'); onClose(); }} width={620} testId="section-new"
      footer={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" onClick={create} disabled={busy || !crs || !name} data-testid="section-create">{busy ? <Loader2 size={14} className="spin" /> : null} Create section</button></>}>
      <div className="row gap">
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} data-testid="section-name" /></Field>
        <Field label="Projection half-width (m)" hint="Data up to this distance either side of the line are projected."><input type="number" min={1} value={width} onChange={(e) => setWidth(+e.target.value)} data-testid="section-width" /></Field>
        <Field label="Vertical exaggeration"><input type="number" min={0.1} step={0.5} value={ve} onChange={(e) => setVe(+e.target.value)} /></Field>
      </div>
      <div className="small muted">{payload.line.length} vertices · {fmtNum(lenM, 0)} m (geodesic)</div>
      <Field label="Section CRS (projected, metres)" hint={crsNote}><input value={crs} onChange={(e) => { setCrs(e.target.value); setCrsNote('user selected'); }} data-testid="section-crs" /></Field>
      <DataSelection value={settings} onChange={setSettings} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ viewer */

const MB = 58;
const INTERP = '#7048e8';
const ROLE_STYLE: Record<InterpRole, { stroke: string; width: number; dash?: string }> = {
  contact: { stroke: '#212529', width: 1.6 }, fault: { stroke: '#c92a2a', width: 2.4 }, horizon: { stroke: '#1971c2', width: 1.6, dash: '8 4' },
  unit: { stroke: '#343a40', width: 0.8 }, other: { stroke: INTERP, width: 1.4, dash: '3 3' },
};

type Mode = 'select' | 'line' | 'polygon';

interface Snap { d: number; z: number; what: string }

export function useIntervalColors(data: SectionData | null, settings: SectionSettings | undefined) {
  const layers = useStore((s) => s.layers);
  const datasets = useStore((s) => s.datasets);
  return useMemo(() => {
    const map = new Map<string, string>();
    if (!data || !settings?.interval_field) return map;
    // reuse the colours of the categorised interval layer on the map when one exists
    for (const l of flattenLayers(layers)) {
      const d = l.datasetId ? datasets[l.datasetId] : undefined;
      if (d?.metadata.role === 'intervals' && d.metadata.table === settings.interval_table && l.vectorStyle?.field === settings.interval_field)
        for (const c of l.vectorStyle.categories ?? []) map.set(String(c.value), c.color);
    }
    const vals = [...new Set(data.boreholes.flatMap((h) => h.intervals.map((i) => String(i.value ?? ''))))].sort();
    let k = 0;
    for (const v of vals) if (!map.has(v)) map.set(v, PALETTE[k++ % PALETTE.length]);
    return map;
  }, [data, settings, layers, datasets]);
}

export function useUnitColors(data: SectionData | null) {
  return useMemo(() => {
    const m = new Map<string, string>();
    let k = 0;
    for (const u of data?.surface_units ?? []) {
      const key = String(u.unit ?? u.label ?? u.layer);
      if (!m.has(key)) m.set(key, isHex(u.color) ? u.color : PALETTE[(k++ + 3) % PALETTE.length]);
    }
    return m;
  }, [data]);
}

/** True when any input dataset of the section is labelled synthetic (the drawing then says so). */
export function useSynthetic(data: SectionData | null) {
  const datasets = useStore((s) => s.datasets);
  return useMemo(() => (data?.provenance.inputs ?? []).some((id) => {
    const d = datasets[id];
    return d && /synthetic/i.test(`${d.name} ${d.source_filename ?? ''}`);
  }), [data, datasets]);
}

export function SectionViewer({ payload, onClose }: { payload: { id: string }; onClose: () => void }) {
  const st = useStore();
  const [doc, setDoc] = useState<SectionDoc | null>(null);
  const [data, setData] = useState<SectionData | null>(null);
  const [loading, setLoading] = useState(false);
  const [disp, setDisp] = useState<SectionDisplay>({ ve: 1, z_min: null, z_max: null });
  const [settings, setSettings] = useState<SectionSettings | null>(null);
  const [feats, setFeats] = useState<InterpFeature[]>([]);
  const [version, setVersion] = useState(0);
  const [dirty, setDirty] = useState(false);
  const [undo, setUndo] = useState<InterpFeature[][]>([]);
  const [mode, setMode] = useState<Mode>('select');
  const [sel, setSel] = useState<string | null>(null);
  const [sketch, setSketch] = useState<[number, number][]>([]);
  const [hover, setHover] = useState<[number, number] | null>(null);
  const [snapOn, setSnapOn] = useState(true);
  const [newRole, setNewRole] = useState<InterpRole>('contact');
  const [newProps, setNewProps] = useState({ label: '', unit_code: '', color: '#e9c46a', certainty: 'inferred' });
  const [tab, setTab] = useState<'interp' | 'data' | 'notes'>('interp');
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ fid: string; idx: number } | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const [s, d] = await Promise.all([api.section(payload.id), api.sectionData(payload.id)]);
      setDoc(s); setData(d); setDisp(s.display); setSettings(s.settings);
      setFeats(s.interpretation.features ?? []); setVersion(s.interpretation_version); setDirty(false); setUndo([]);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setLoading(false); }
  }, [payload.id]);
  useEffect(() => { void reload(); }, [reload]);

  const refetchData = async () => {
    setLoading(true);
    try { setData(await api.sectionData(payload.id)); } catch (e) { st.toast('error', (e as Error).message); } finally { setLoading(false); }
  };

  const commit = (next: InterpFeature[]) => { setUndo((u) => [...u.slice(-49), feats]); setFeats(next); setDirty(true); };
  const doUndo = () => { setUndo((u) => { if (!u.length) return u; setFeats(u[u.length - 1]); setDirty(true); return u.slice(0, -1); }); };

  /* ---------- frame ---------- */
  const ve = disp.ve > 0 ? disp.ve : 1;
  const frame: Frame | null = useMemo(() => {
    if (!data) return null;
    const L = data.length;
    const auto = disp.z_min === null || disp.z_max === null || !(Number(disp.z_max) > Number(disp.z_min));
    let [z0, z1] = auto ? data.auto_z : [Number(disp.z_min), Number(disp.z_max)];
    if (auto) [z0, z1] = padZ(z0, z1, L, ve, VW - ML - MR, 220);
    const profH = (data.profiles?.length ?? 0) * PROF_H;
    try { return fitFrame(L, z0, z1, ve, VW - ML - MR, 640, ML, MT + profH); } catch { return null; }
  }, [data, disp, ve]);

  const colors = useIntervalColors(data, settings ?? undefined);
  const unitColors = useUnitColors(data);
  const synthetic = useSynthetic(data);

  /* ---------- snapping ---------- */
  const snaps: Snap[] = useMemo(() => {
    if (!data) return [];
    const out: Snap[] = [];
    for (const h of data.boreholes) {
      for (const iv of h.intervals) {
        const a = iv.path[0];
        const b = iv.path[iv.path.length - 1];
        if (a) out.push({ d: a[0], z: a[1], what: `${h.hole_id} ${fmtNum(iv.from, 1)} m` });
        if (b) out.push({ d: b[0], z: b[1], what: `${h.hole_id} ${fmtNum(iv.to, 1)} m` });
      }
    }
    for (const c of data.line_crossings) if (c.z_surface !== null) out.push({ d: c.d, z: c.z_surface, what: `${c.layer} at surface` });
    for (const s of data.structures) if (s.z !== null) out.push({ d: s.d, z: s.z, what: `${s.layer} measurement` });
    for (const u of data.surface_units) {
      const t = data.topography;
      for (const dd of [u.d0, u.d1]) { const z = t ? profileAt(t.d, t.z, dd) : null; if (z !== null) out.push({ d: dd, z, what: `${String(u.unit ?? u.layer)} boundary at surface` }); }
    }
    return out;
  }, [data]);

  const toSection = (ev: { clientX: number; clientY: number }): { d: number; z: number; snapped?: string } | null => {
    const svg = svgRef.current;
    if (!svg || !frame) return null;
    const pt = svg.createSVGPoint();
    pt.x = ev.clientX; pt.y = ev.clientY;
    const m = svg.getScreenCTM();
    if (!m) return null;
    const p = pt.matrixTransform(m.inverse());
    if (snapOn) {
      let best: Snap | null = null;
      let bd = 9;
      for (const s of snaps) {
        const dist = Math.hypot(toX(frame, s.d) - p.x, toY(frame, s.z) - p.y);
        if (dist < bd) { bd = dist; best = s; }
      }
      if (best) return { d: best.d, z: best.z, snapped: best.what };
    }
    return { d: fromX(frame, p.x), z: fromY(frame, p.y) };
  };

  const [readout, setReadout] = useState('');
  const onMove = (ev: React.MouseEvent) => {
    const p = toSection(ev);
    if (!p) return;
    setReadout(`d = ${fmtNum(p.d, 1)} m · z = ${fmtNum(p.z, 1)} m${p.snapped ? ` · snap: ${p.snapped}` : ''}`);
    if (drag.current) {
      const { fid, idx } = drag.current;
      setFeats((fs) => fs.map((f) => (f.id === fid ? { ...f, coords: f.coords.map((c, i) => (i === idx ? [p.d, p.z] as [number, number] : c)) } : f)));
      setDirty(true);
      return;
    }
    if (mode !== 'select' && sketch.length) setHover([p.d, p.z]);
  };
  const finishSketch = () => {
    const pts = sketch.filter((p, i, a) => i === 0 || p[0] !== a[i - 1][0] || p[1] !== a[i - 1][1]);
    const need = mode === 'polygon' ? 3 : 2;
    if (pts.length < need) { st.toast('info', `A ${mode} needs at least ${need} vertices`); return; }
    const props: InterpFeature['properties'] = { certainty: newProps.certainty };
    if (newProps.label) props.label = newProps.label;
    if (mode === 'polygon') { props.unit_code = newProps.unit_code || undefined; props.color = newProps.color; }
    const f: InterpFeature = { id: uid(), kind: mode === 'polygon' ? 'polygon' : 'line', role: mode === 'polygon' ? 'unit' : newRole, coords: pts, properties: props };
    commit([...feats, f]);
    setSketch([]); setHover(null); setSel(f.id); setMode('select');
    setNewProps((np) => ({ ...np, label: '', unit_code: '' }));
  };
  const onClick = (ev: React.MouseEvent) => {
    if (mode === 'select') { if ((ev.target as Element).getAttribute('data-bg')) setSel(null); return; }
    const p = toSection(ev);
    if (!p) return;
    setSketch((s) => [...s, [p.d, p.z]]);
  };
  const onDbl = (ev: React.MouseEvent) => { if (mode !== 'select') { ev.preventDefault(); finishSketch(); } };

  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input, textarea, select')) return;
      if (e.key === 'Escape' && sketch.length) { e.stopPropagation(); setSketch([]); setHover(null); }
      else if (e.key === 'Enter' && mode !== 'select') finishSketch();
      else if ((e.key === 'Delete' || e.key === 'Backspace') && sel && mode === 'select') { commit(feats.filter((f) => f.id !== sel)); setSel(null); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); doUndo(); }
    };
    window.addEventListener('keydown', k, true);
    return () => window.removeEventListener('keydown', k, true);
  });

  const save = async () => {
    try {
      const r = await api.saveInterpretation(payload.id, version, feats);
      setVersion(r.interpretation_version); setDirty(false);
      for (const w of r.warnings) st.toast('warning', w);
      st.toast('success', `Interpretation saved (version ${r.interpretation_version}, ${r.n_features} objects)`);
      void loadSections();
    } catch (e) {
      st.toast('error', e instanceof ApiError && e.status === 409 ? `${e.message}` : (e as Error).message);
    }
  };

  const patch = async (body: { name?: string; width?: number; settings?: SectionSettings; display?: SectionDisplay }, refetch = true) => {
    try {
      const s = await api.patchSection(payload.id, body);
      setDoc(s);
      if (refetch) await refetchData();
      void loadSections();
    } catch (e) { st.toast('error', (e as Error).message); }
  };

  const close = () => { if (dirty && !confirm('Discard unsaved interpretation changes?')) return; onClose(); };

  const exportSvg = () => {
    if (!svgRef.current) return;
    const clone = svgRef.current.cloneNode(true) as SVGSVGElement;
    clone.querySelectorAll('[data-noexport]').forEach((n) => n.remove());
    downloadSvg(clone, `${(doc?.name ?? 'section').replace(/[^\w-]+/g, '_')}.svg`);
  };
  const exportPdf = async () => {
    const svg = svgRef.current;
    if (!svg || !frame || !data) return;
    const clone = svg.cloneNode(true) as SVGSVGElement;
    clone.querySelectorAll('[data-noexport]').forEach((n) => n.remove());
    const H = Number(svg.getAttribute('height'));
    const pageW = 420;
    const pageH = (H / VW) * pageW;
    const plotMm = (frame.w / VW) * pageW;
    const note = document.createElementNS('http://www.w3.org/2000/svg', 'text');
    note.setAttribute('x', String(VW - MR)); note.setAttribute('y', String(H - 8)); note.setAttribute('text-anchor', 'end');
    note.setAttribute('font-size', '11'); note.setAttribute('fill', '#333'); note.setAttribute('font-family', 'Helvetica, Arial, sans-serif');
    note.textContent = `Printed at 420 mm width: horizontal scale 1:${Math.round((data.length * 1000) / plotMm).toLocaleString('en-US')}, vertical scale 1:${Math.round((data.length * 1000) / plotMm / ve).toLocaleString('en-US')}`;
    clone.appendChild(note);
    // PDF standard fonts are WinAnsi-encoded: replace the few non-Latin-1 symbols used in the drawing
    const PDF_SAFE: Record<string, string> = { '′': "'", '→': '->', '−': '-', '≈': '~' };
    clone.querySelectorAll('text, title').forEach((t) => { if (t.textContent) t.textContent = t.textContent.replace(/[′→−≈]/g, (c) => PDF_SAFE[c]); });
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;left:-30000px;top:0';
    host.appendChild(clone);
    document.body.appendChild(host);
    try {
      const pdf = new jsPDF({ orientation: 'landscape', unit: 'mm', format: [pageW, Math.max(pageH, 50)], compress: true });
      pdf.setProperties({ title: `Cross-section ${doc?.name}`, creator: 'TerraForge GIS', subject: `V.E. x${ve}; ${data.crs_name}` });
      await pdf.svg(clone, { x: 0, y: 0, width: pageW, height: pageH });
      const blob = pdf.output('blob');
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `${(doc?.name ?? 'section').replace(/[^\w-]+/g, '_')}.pdf`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    } catch (e) { st.toast('error', `PDF export failed: ${(e as Error).message}`); } finally { host.remove(); }
  };

  const selected = feats.find((f) => f.id === sel) ?? null;
  const setSelProps = (p: Partial<InterpFeature>) => { if (selected) commit(feats.map((f) => (f.id === selected.id ? { ...f, ...p } : f))); };

  return (
    <div className="composer section-viewer" data-testid="section-viewer">
      <div className="composer-head">
        <Spline size={16} />
        <strong>Cross-section</strong>
        <input className="composer-name" defaultValue={doc?.name ?? ''} key={doc?.id} onBlur={(e) => { if (doc && e.target.value && e.target.value !== doc.name) void patch({ name: e.target.value }, false); }} />
        {loading && <Loader2 size={14} className="spin" />}
        <span className="small muted">{readout}</span>
        <span className="sb-spacer" />
        <button className="btn" onClick={refetchData} title="Re-assemble data from the current datasets"><RefreshCw size={14} /> Refresh data</button>
        <button className="btn" onClick={exportSvg} data-testid="section-export-svg"><FileDown size={14} /> SVG</button>
        <button className="btn" onClick={exportPdf} data-testid="section-export-pdf"><FileDown size={14} /> PDF</button>
        <button className="btn" onClick={() => downloadUrl(api.interpretationUrl(payload.id))} title="Interpretation as 3-D GeoJSON (x, y, z in the section CRS)" data-testid="section-export-geojson"><Download size={14} /> Interp. GeoJSON</button>
        <button className="btn primary" onClick={save} disabled={!dirty} data-testid="section-save"><Save size={14} /> Save interpretation{dirty ? ' *' : ''}</button>
        <button className="icon-btn" onClick={close} aria-label="Close"><X size={16} /></button>
      </div>
      <div className="composer-body">
        <div className="composer-form">
          <div className="tabs">
            {(['interp', 'data', 'notes'] as const).map((t) => <button key={t} className={`tab ${tab === t ? 'active' : ''}`} onClick={() => setTab(t)} data-testid={`section-tab-${t}`}>{t === 'interp' ? 'Interpretation' : t === 'data' ? 'Section & data' : `Notes (${data?.warnings.length ?? 0})`}</button>)}
          </div>
          {tab === 'interp' && (
            <>
              <div className="row gap wrap">
                <button className={`btn small ${mode === 'select' ? 'primary' : ''}`} onClick={() => { setMode('select'); setSketch([]); }} data-testid="si-select"><MousePointer2 size={13} /> Select / edit</button>
                <button className={`btn small ${mode === 'line' ? 'primary' : ''}`} onClick={() => { setMode('line'); setSketch([]); setSel(null); }} data-testid="si-line"><PenLine size={13} /> Line</button>
                <button className={`btn small ${mode === 'polygon' ? 'primary' : ''}`} onClick={() => { setMode('polygon'); setSketch([]); setSel(null); }} data-testid="si-polygon"><Pentagon size={13} /> Unit polygon</button>
                <button className="btn small" onClick={doUndo} disabled={!undo.length} title="Ctrl+Z"><Undo2 size={13} /> Undo</button>
              </div>
              <label className="check small"><input type="checkbox" checked={snapOn} onChange={(e) => setSnapOn(e.target.checked)} /> Snap to observations (interval contacts, map crossings, measurements)</label>
              <p className="small muted">Click to add vertices; double-click or Enter to finish; Esc cancels. Interpretations are stored in true metres (no exaggeration), separately from observed data.</p>
              {mode !== 'select' && (
                <div className="box">
                  {mode === 'line' && <Field label="Role"><select value={newRole} onChange={(e) => setNewRole(e.target.value as InterpRole)} data-testid="si-role">
                    <option value="contact">Geological contact</option><option value="fault">Fault</option><option value="horizon">Horizon / marker</option><option value="other">Other</option></select></Field>}
                  <Field label="Label"><input value={newProps.label} onChange={(e) => setNewProps({ ...newProps, label: e.target.value })} data-testid="si-label" /></Field>
                  {mode === 'polygon' && <div className="row gap"><Field label="Unit code"><input value={newProps.unit_code} onChange={(e) => setNewProps({ ...newProps, unit_code: e.target.value })} data-testid="si-unit" /></Field>
                    <Field label="Colour"><input type="color" value={newProps.color} onChange={(e) => setNewProps({ ...newProps, color: e.target.value })} /></Field></div>}
                  <Field label="Certainty"><select value={newProps.certainty} onChange={(e) => setNewProps({ ...newProps, certainty: e.target.value })}><option value="certain">certain</option><option value="approximate">approximate</option><option value="inferred">inferred</option><option value="concealed">concealed</option></select></Field>
                  <div className="small">{sketch.length} vertex(es) {sketch.length ? <button className="btn small" onClick={finishSketch} data-testid="si-finish">Finish</button> : null}</div>
                </div>
              )}
              <table className="grid small" data-testid="si-list"><thead><tr><th>Object</th><th>Role</th><th>Vertices</th></tr></thead><tbody>
                {feats.map((f) => (
                  <tr key={f.id} className={f.id === sel ? 'selected' : ''} onClick={() => { setSel(f.id); setMode('select'); }} style={{ cursor: 'pointer' }}>
                    <td>{f.properties.label || f.properties.unit_code || f.id}</td><td>{f.role}</td><td className="num">{f.coords.length}</td></tr>
                ))}
                {!feats.length && <tr><td colSpan={3} className="muted">No interpretation yet.</td></tr>}
              </tbody></table>
              {selected && (
                <div className="box" data-testid="si-selected">
                  <div className="row gap"><strong>{selected.kind === 'polygon' ? 'Unit polygon' : 'Line'}</strong><span className="sb-spacer" />
                    <button className="btn small" onClick={() => { commit(feats.filter((f) => f.id !== selected.id)); setSel(null); }} data-testid="si-delete"><Trash2 size={13} /> Delete</button></div>
                  {selected.kind === 'line' && <Field label="Role"><select value={selected.role} onChange={(e) => setSelProps({ role: e.target.value as InterpRole })}>
                    <option value="contact">Geological contact</option><option value="fault">Fault</option><option value="horizon">Horizon / marker</option><option value="other">Other</option></select></Field>}
                  <Field label="Label"><input value={selected.properties.label ?? ''} onChange={(e) => setSelProps({ properties: { ...selected.properties, label: e.target.value } })} /></Field>
                  {selected.kind === 'polygon' && <div className="row gap"><Field label="Unit code"><input value={selected.properties.unit_code ?? ''} onChange={(e) => setSelProps({ properties: { ...selected.properties, unit_code: e.target.value } })} /></Field>
                    <Field label="Colour"><input type="color" value={isHex(selected.properties.color) ? selected.properties.color : '#e9c46a'} onChange={(e) => setSelProps({ properties: { ...selected.properties, color: e.target.value } })} /></Field></div>}
                  <Field label="Certainty"><select value={selected.properties.certainty ?? 'inferred'} onChange={(e) => setSelProps({ properties: { ...selected.properties, certainty: e.target.value } })}><option value="certain">certain</option><option value="approximate">approximate</option><option value="inferred">inferred</option><option value="concealed">concealed</option></select></Field>
                  <Field label="Notes"><textarea rows={2} value={String(selected.properties.notes ?? '')} onChange={(e) => setSelProps({ properties: { ...selected.properties, notes: e.target.value } })} /></Field>
                  <div className="small muted">Drag the vertex handles on the section to edit the geometry.</div>
                </div>
              )}
            </>
          )}
          {tab === 'data' && doc && settings && (
            <>
              <table className="kv small"><tbody>
                <tr><th>Length</th><td>{fmtNum(doc.length, 1)} m</td></tr>
                <tr><th>CRS</th><td>{doc.crs ?? ''} {doc.crs_name}</td></tr>
                <tr><th>Segment azimuths (grid)</th><td>{data?.segments.map((s) => `${fmtNum(s.azimuth_grid, 1)}°`).join(', ')}</td></tr>
              </tbody></table>
              <div className="row gap">
                <Field label="Vertical exaggeration"><input type="number" min={0.1} max={100} step={0.5} value={disp.ve} onChange={(e) => setDisp({ ...disp, ve: Math.max(0.1, +e.target.value || 1) })} data-testid="section-ve" /></Field>
                <Field label="z min (blank = auto)"><input type="number" value={disp.z_min ?? ''} onChange={(e) => setDisp({ ...disp, z_min: e.target.value === '' ? null : +e.target.value })} /></Field>
                <Field label="z max"><input type="number" value={disp.z_max ?? ''} onChange={(e) => setDisp({ ...disp, z_max: e.target.value === '' ? null : +e.target.value })} /></Field>
              </div>
              <button className="btn small" onClick={() => patch({ display: disp }, false)}>Save display settings</button>
              <Field label="Projection half-width (m)"><input type="number" min={1} defaultValue={doc.width} key={doc.width} onBlur={(e) => { const w = +e.target.value; if (w > 0 && w !== doc.width) void patch({ width: w }); }} data-testid="section-width-edit" /></Field>
              <DataSelection value={settings} onChange={setSettings} />
              <button className="btn" onClick={() => patch({ settings })} data-testid="section-apply-data"><RefreshCw size={13} /> Apply data selection</button>
            </>
          )}
          {tab === 'notes' && data && (
            <div className="small" data-testid="section-notes">
              <h4>Warnings</h4>
              {data.warnings.length ? <ul>{data.warnings.map((w, i) => <li key={i} className="warn-text">{w}</li>)}</ul> : <p className="muted">None.</p>}
              <h4>Assumptions</h4>
              <ul>{data.assumptions.map((w, i) => <li key={i}>{w}</li>)}</ul>
              <h4>Projected observations</h4>
              <ul>
                <li>{data.boreholes.length} drillhole(s): {data.boreholes.map((h) => `${h.hole_id} (offset ${fmtNum(h.collar.offset, 0)} m at collar, ${Math.round(h.fraction_in_corridor * 100)}% of trace in corridor)`).join('; ')}</li>
                <li>{data.line_crossings.length} map line crossing(s), {data.surface_units.length} surface unit interval(s)</li>
                <li>{data.structures.length} structural measurement(s), {data.points.length} other point(s)</li>
              </ul>
              <h4>Provenance</h4>
              <pre className="pre-small">{JSON.stringify(data.provenance, null, 1)}</pre>
            </div>
          )}
        </div>
        <div className="composer-preview section-canvas">
          {data && frame && doc ? (
            <SectionSvg svgRef={svgRef} data={data} doc={doc} frame={frame} ve={ve} colors={colors} unitColors={unitColors} synthetic={synthetic}
              feats={feats} sel={sel} mode={mode} sketch={sketch} hover={hover} intervalField={settings?.interval_field ?? null}
              onMove={onMove} onClick={onClick} onDbl={onDbl} onLeave={() => setReadout('')}
              onSelect={(id) => { if (mode === 'select') setSel(id); }}
              onHandleDown={(fid, idx) => { setUndo((u) => [...u.slice(-49), feats]); drag.current = { fid, idx }; }}
              onUp={() => { drag.current = null; }} />
          ) : <Loader2 size={20} className="spin" />}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ SVG */

interface SvgProps {
  svgRef: React.RefObject<SVGSVGElement | null>; data: SectionData; doc: SectionDoc; frame: Frame; ve: number;
  colors: Map<string, string>; unitColors: Map<string, string>; synthetic: boolean; intervalField: string | null;
  feats: InterpFeature[]; sel: string | null; mode: Mode; sketch: [number, number][]; hover: [number, number] | null;
  onMove: (e: React.MouseEvent) => void; onClick: (e: React.MouseEvent) => void; onDbl: (e: React.MouseEvent) => void; onLeave: () => void;
  onSelect: (id: string) => void; onHandleDown: (fid: string, idx: number) => void; onUp: () => void;
  /** Where other sections cross this one (chainage in m), drawn as vertical lines. */
  ties?: { d: number; label: string; title: string }[];
}

const FONT = 'Helvetica, Arial, sans-serif';
const LOG_COLOR = '#e8590c';
/** Curve drawn on the right-hand side of the trace (perpendicular to it on screen), filled towards the trace. */
function LogWiggle({ pts, xOf, yOf, scale, hole }: { pts: [number, number, number, number][]; xOf: (d: number) => number; yOf: (z: number) => number; scale: LogScale; hole: string }) {
  if (pts.length < 2) return null;
  const P = pts.map((p) => [xOf(p[0]), yOf(p[1])]);
  const curve: string[] = [];
  const base: string[] = [];
  P.forEach(([x, y], i) => {
    const [xa, ya] = P[Math.max(0, i - 1)];
    const [xb, yb] = P[Math.min(P.length - 1, i + 1)];
    let tx = xb - xa;
    let ty = yb - ya;
    const n = Math.hypot(tx, ty) || 1;
    tx /= n; ty /= n;
    // normal pointing to the +x side of the downward trace
    let nx = -ty;
    let ny = tx;
    if (nx < 0) { nx = -nx; ny = -ny; }
    const o = logOffset(pts[i][2], scale);
    curve.push(`${(x + nx * o).toFixed(1)},${(y + ny * o).toFixed(1)}`);
    base.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  });
  const area = `M${curve.join('L')}L${base.reverse().join('L')}Z`;
  return (
    <g data-testid={`sec-log-${hole}`}>
      <path d={area} fill={LOG_COLOR} fillOpacity={0.18} stroke="none" />
      <path d={`M${curve.join('L')}`} fill="none" stroke={LOG_COLOR} strokeWidth={1} />
      <title>{`${hole}: ${scale.label}, ${pts.length} samples (1 m means)`}</title>
    </g>
  );
}

export function SectionSvg(p: SvgProps) {
  const { data, doc, frame: f, ve } = p;
  // unique per drawing: several sections can be on the page at once (url(#id) resolves to the first match)
  const clipId = `sec-clip-${useId().replace(/[^\w-]/g, '')}`;
  const L = data.length;
  const xt = ticks(0, L, 8);
  const zt = ticks(f.z0, f.z1, 7);
  const topo = data.topography;
  const legendTop = f.y0 + f.h + MB;
  const logScale = useMemo(() => logScaleOf(data), [data]);
  const vbH = Math.max(niceVert(f), 1) * f.sz;
  const rowsTop = legendTop + Math.max(34, vbH + 14) + 16;
  const legendRows: ReactNode[] = [];
  const sw = (key: string, color: string, label: string, kind: 'box' | 'line' | 'dash' = 'box', extra?: string) => ({ key, color, label, kind, extra });
  const items: ReturnType<typeof sw>[] = [];
  for (const [k, c] of p.unitColors) items.push(sw(`u-${k}`, c, `${k} (surface, map)`));
  for (const [k, c] of p.colors) if (data.boreholes.some((h) => h.intervals.some((i) => String(i.value ?? '') === k))) items.push(sw(`i-${k}`, c, `${k || '(blank)'} — ${p.intervalField ?? 'interval'}`));
  const sym = [
    sw('s-bh', '#1d2a33', 'Drillhole trace (dashed: outside corridor)', 'line'),
    sw('s-st', '#2f9e44', 'Structural measurement, apparent dip', 'line'),
    sw('s-fx', '#c92a2a', 'Map line crossing (apparent dip where known)', 'line'),
    sw('s-in', INTERP, 'Interpretation (not observed data)', 'dash'),
  ];
  if (logScale) sym.push(sw('s-log', LOG_COLOR, `${logScale.label}: ${fmtNum(logScale.lo, 3)}–${fmtNum(logScale.hi, 3)}${logScale.log ? ' (log scale)' : ''}, ${LOG_W} px = full scale`, 'line'));
  const all = [...items, ...sym];
  const cols = 4;
  const colW = (VW - ML - MR) / cols;
  all.forEach((it, i) => {
    const x = ML + (i % cols) * colW;
    const y = rowsTop + Math.floor(i / cols) * 18;
    legendRows.push(
      <g key={it.key}>
        {it.kind === 'box' ? <rect x={x} y={y - 9} width={16} height={10} fill={it.color} stroke="#333" strokeWidth={0.4} />
          : <line x1={x} y1={y - 4} x2={x + 16} y2={y - 4} stroke={it.color} strokeWidth={2} strokeDasharray={it.kind === 'dash' ? '5 3' : undefined} />}
        <text x={x + 22} y={y} fontSize={11} fontFamily={FONT} fill="#222">{it.label.length > 48 ? `${it.label.slice(0, 46)}…` : it.label}</text>
      </g>,
    );
  });
  const H = rowsTop + Math.ceil(all.length / cols) * 18 + 30;
  const sb = scaleBarLength(L);
  const sbPx = sb * f.sx;
  const vb = Math.max(niceVert(f), 1);

  const xOf = (d: number) => toX(f, d);
  const yOf = (z: number) => toY(f, z);
  const topoAt = (d: number) => (topo ? profileAt(topo.d, topo.z, d) : null);

  return (
    <svg ref={p.svgRef} viewBox={`0 0 ${VW} ${H}`} width={VW} height={H} style={{ width: '100%', height: 'auto', maxWidth: VW, background: '#fff', userSelect: 'none', cursor: p.mode === 'select' ? 'default' : 'crosshair' }}
      xmlns="http://www.w3.org/2000/svg" onMouseMove={p.onMove} onClick={p.onClick} onDoubleClick={p.onDbl} onMouseLeave={p.onLeave} onMouseUp={p.onUp} data-testid="section-svg">
      <rect x={0} y={0} width={VW} height={H} fill="#fff" data-bg="1" />
      <defs><clipPath id={clipId}><rect x={f.x0} y={f.y0} width={f.w} height={f.h} /></clipPath></defs>
      {/* title */}
      <text x={ML} y={26} fontSize={18} fontWeight={700} fontFamily={FONT} fill="#111">Cross-section {doc.name}</text>
      <text x={ML} y={44} fontSize={11.5} fontFamily={FONT} fill="#333" data-testid="section-ve-label">
        {`V.E. ×${fmtNum(ve, 2)} · projection width ±${fmtNum(doc.width, 0)} m · ${doc.crs ?? ''} ${data.crs_name} · length ${fmtNum(L, 0)} m · azimuth ${data.segments.map((s) => `${fmtNum(s.azimuth_grid, 1)}°`).join(' / ')} (grid)`}
      </text>
      {p.synthetic && <text x={VW - MR} y={26} textAnchor="end" fontSize={13} fontWeight={700} fontFamily={FONT} fill="#c92a2a">SYNTHETIC DATA — not real field data</text>}
      {/* grid */}
      {xt.map((d) => <line key={`gx${d}`} x1={xOf(d)} x2={xOf(d)} y1={f.y0} y2={f.y0 + f.h} stroke="#e9ecef" strokeWidth={0.8} />)}
      {zt.map((z) => <line key={`gz${z}`} x1={f.x0} x2={f.x0 + f.w} y1={yOf(z)} y2={yOf(z)} stroke="#e9ecef" strokeWidth={0.8} />)}
      {/* bends */}
      {data.vertices.slice(1, -1).map((v, i) => (
        <g key={`v${i}`}><line x1={xOf(v.d)} x2={xOf(v.d)} y1={f.y0 - 6} y2={f.y0 + f.h} stroke="#868e96" strokeDasharray="4 3" strokeWidth={0.8} />
          <text x={xOf(v.d) + 3} y={f.y0 + f.h - 4} fontSize={10} fontFamily={FONT} fill="#666">bend {fmtNum(data.segments[i].azimuth_grid, 0)}°→{fmtNum(data.segments[i + 1].azimuth_grid, 0)}°</text></g>
      ))}
      {/* grid profiles (sampled along the line, same horizontal scale) */}
      {(data.profiles ?? []).map((pr, k) => {
        const top = MT - 14 + k * PROF_H;
        const h = PROF_H - 30;
        const vals = pr.v.filter((v): v is number => v !== null);
        if (!vals.length) return <text key={pr.dataset_id} x={f.x0} y={top + 20} fontSize={11} fontFamily={FONT} fill="#c92a2a">{`${pr.name}: no values along the line`}</text>;
        const lo = Math.min(...vals);
        const hi = Math.max(...vals);
        const span = hi - lo || 1;
        const Y = (v: number) => top + h - ((v - lo) / span) * h;
        const segs = runs(pr.d, pr.v).map((r) => r.map(([d, v], i) => `${i ? 'L' : 'M'}${xOf(d).toFixed(1)},${Y(v).toFixed(1)}`).join(''));
        return (
          <g key={pr.dataset_id} data-testid={`sec-profile-${k}`}>
            <rect x={f.x0} y={top} width={f.w} height={h} fill="#fbfbfd" stroke="#adb5bd" strokeWidth={0.6} />
            {segs.map((d, i) => <path key={i} d={d} fill="none" stroke="#1c7ed6" strokeWidth={1.4} />)}
            <text x={f.x0 - 6} y={top + 9} textAnchor="end" fontSize={10} fontFamily={FONT} fill="#333">{fmtNum(hi, 1)}</text>
            <text x={f.x0 - 6} y={top + h} textAnchor="end" fontSize={10} fontFamily={FONT} fill="#333">{fmtNum(lo, 1)}</text>
            <text x={f.x0} y={top - 3} fontSize={10.5} fontFamily={FONT} fill="#1c7ed6">{`${pr.name}${pr.units ? ` (${pr.units})` : ''} — ${pr.data_status}`}</text>
          </g>
        );
      })}
      {/* surface geology strip */}
      {data.surface_units.map((u, i) => {
        const key = String(u.unit ?? u.label ?? u.layer);
        return <rect key={`su${i}`} x={xOf(u.d0)} y={f.y0 - 18} width={Math.max(0.5, (u.d1 - u.d0) * f.sx)} height={10} fill={p.unitColors.get(key) ?? '#ccc'} stroke="#333" strokeWidth={0.3}><title>{`${key}: ${fmtNum(u.d0, 1)}–${fmtNum(u.d1, 1)} m (${u.layer})`}</title></rect>;
      })}
      {!!data.surface_units.length && <text x={f.x0 - 6} y={f.y0 - 9} textAnchor="end" fontSize={9.5} fontFamily={FONT} fill="#555">map</text>}
      {/* end labels */}
      <text x={f.x0} y={f.y0 - 26} fontSize={16} fontWeight={700} fontFamily={FONT} fill="#111">A</text>
      <text x={f.x0 + f.w} y={f.y0 - 26} textAnchor="end" fontSize={16} fontWeight={700} fontFamily={FONT} fill="#111">A′</text>
      <g clipPath={`url(#${clipId})`}>
        {/* interpretation polygons (below observations) */}
        {p.feats.filter((x) => x.kind === 'polygon').map((x) => (
          <path key={x.id} d={pathOf(f, x.coords, true)} fill={isHex(x.properties.color) ? x.properties.color : '#e9c46a'} fillOpacity={0.45}
            stroke={x.id === p.sel ? INTERP : '#495057'} strokeWidth={x.id === p.sel ? 2 : 0.8} onMouseDown={(e) => { e.stopPropagation(); p.onSelect(x.id); }} data-testid={`si-feat-${x.id}`}>
            <title>{`${x.properties.unit_code ?? ''} ${x.properties.label ?? ''} (interpreted, ${x.properties.certainty ?? ''})`}</title>
          </path>
        ))}
        {/* topography */}
        {topo && runs(topo.d, topo.z).map((r, i) => <path key={`t${i}`} d={pathOf(f, r)} fill="none" stroke="#6b4f2a" strokeWidth={1.8} />)}
        {/* drillholes */}
        {data.boreholes.map((h) => (
          <g key={`${h.dataset_id}-${h.hole_id}`} data-testid={`sec-hole-${h.hole_id}`}>
            {h.trace.slice(1).map((pt, i) => {
              const a = h.trace[i];
              const out = !pt[3] || !a[3];
              return <line key={i} x1={xOf(a[0])} y1={yOf(a[1])} x2={xOf(pt[0])} y2={yOf(pt[1])} stroke="#1d2a33" strokeWidth={out ? 0.9 : 1.3} strokeDasharray={out ? '4 3' : undefined} />;
            })}
            {h.log && logScale && <LogWiggle pts={h.log.points} xOf={xOf} yOf={yOf} scale={logScale} hole={h.hole_id} />}
            {h.intervals.map((iv, i) => (
              <path key={`iv${i}`} d={pathOf(f, iv.path)} fill="none" stroke={p.colors.get(String(iv.value ?? '')) ?? '#adb5bd'} strokeWidth={7} strokeLinecap="butt" opacity={0.9}>
                <title>{`${h.hole_id} ${fmtNum(iv.from, 2)}–${fmtNum(iv.to, 2)} m: ${String(iv.value ?? '')} (offset ${fmtNum(iv.offset_mean, 1)} m)`}</title>
              </path>
            ))}
          </g>
        ))}
        {/* interpretation lines */}
        {p.feats.filter((x) => x.kind === 'line').map((x) => {
          const s = ROLE_STYLE[x.role];
          return (
            <g key={x.id}>
              <path d={pathOf(f, x.coords)} fill="none" stroke="transparent" strokeWidth={10} onMouseDown={(e) => { e.stopPropagation(); p.onSelect(x.id); }} data-noexport="1" />
              <path d={pathOf(f, x.coords)} fill="none" stroke={s.stroke} strokeWidth={x.id === p.sel ? s.width + 1.5 : s.width}
                strokeDasharray={x.properties.certainty && x.properties.certainty !== 'certain' ? '9 4' : s.dash} pointerEvents="none" data-testid={`si-feat-${x.id}`} />
            </g>
          );
        })}
        {/* map line crossings */}
        {data.line_crossings.map((c, i) => {
          const z = c.z_surface ?? topoAt(c.d);
          const y = z !== null ? yOf(z) : f.y0 + 6;
          let seg = null;
          if (c.apparent_dip !== undefined && c.apparent_dip !== null) {
            const a = (Math.abs(displayedAngle(c.apparent_dip, ve)) * Math.PI) / 180;
            const s = c.apparent_dip >= 0 ? 1 : -1;
            seg = <line x1={xOf(c.d)} y1={y} x2={xOf(c.d) + s * Math.cos(a) * 46} y2={y + Math.sin(a) * 46} stroke="#c92a2a" strokeWidth={1.6} strokeDasharray="2 2" />;
          }
          return (
            <g key={`c${i}`}>
              {seg}
              <path d={`M${xOf(c.d) - 5},${y - 10}L${xOf(c.d) + 5},${y - 10}L${xOf(c.d)},${y}Z`} fill="#c92a2a" />
              <line x1={xOf(c.d)} x2={xOf(c.d)} y1={f.y0 + 14} y2={y - 10} stroke="#c92a2a" strokeWidth={0.6} strokeDasharray="1 2" />
              <text x={xOf(c.d) + 3} y={f.y0 + 11} fontSize={10} fontFamily={FONT} fill="#c92a2a">{`${String(c.label ?? c.layer)}${c.apparent_dip !== undefined ? ` ${fmtNum(Math.abs(c.apparent_dip), 0)}°` : ''}`}</text>
              <title>{`${c.layer} #${c.feature_id} at ${fmtNum(c.d, 1)} m; trace/section angle ${fmtNum(c.trace_section_angle, 1)}°${c.apparent_dip !== undefined ? `; true ${fmtNum(c.dip, 0)}°→${fmtNum(c.dip_direction, 0)}°, apparent ${fmtNum(c.apparent_dip, 1)}°` : ''}`}</title>
            </g>
          );
        })}
        {/* structures */}
        {data.structures.map((s, i) => {
          const z = s.z;
          const x = xOf(s.d);
          if (z === null) return <g key={`s${i}`}><circle cx={x} cy={f.y0 + 8} r={3.5} fill="#fff" stroke="#2f9e44" /><title>{`${s.layer} #${s.feature_id}: no elevation (DEM gap) — offset ${fmtNum(s.offset, 0)} m`}</title></g>;
          const y = yOf(z);
          const ang = s.kind === 'planar' ? s.apparent_dip ?? 0 : s.apparent_plunge ?? 0;
          const [x1, y1, x2, y2] = dipSegment(x, y, ang, ve, 28);
          return (
            <g key={`s${i}`}>
              <line x1={x1} y1={y1} x2={x2} y2={y2} stroke="#2f9e44" strokeWidth={2.2} strokeDasharray={s.kind === 'linear' ? '4 2' : undefined} />
              <circle cx={x} cy={y} r={2.4} fill="#2f9e44" />
              <text x={x + 5} y={y - 6} fontSize={9.5} fontFamily={FONT} fill="#2b8a3e">{`${fmtNum(Math.abs(ang), 0)}°${s.azimuth_uncorrected ? '*' : ''}`}</text>
              <title>{s.kind === 'planar'
                ? `${s.layer} #${s.feature_id}: ${fmtNum(s.dip, 0)}°→${fmtNum(s.dip_direction, 0)}° (${s.azimuth_reference}); apparent dip ${fmtNum(s.apparent_dip, 1)}°; strike/section angle ${fmtNum(s.strike_section_angle, 0)}°; offset ${fmtNum(s.offset, 0)} m; z from ${s.z_source}${s.azimuth_uncorrected ? '; magnetic azimuth NOT corrected' : ''}`
                : `${s.layer} #${s.feature_id}: ${fmtNum(s.plunge, 0)}°→${fmtNum(s.trend, 0)}°; apparent plunge ${fmtNum(s.apparent_plunge, 1)}°; ${fmtNum(s.angle_to_section, 0)}° to the section plane; offset ${fmtNum(s.offset, 0)} m`}</title>
            </g>
          );
        })}
        {data.points.map((s, i) => s.z !== null && (
          <g key={`p${i}`}><rect x={xOf(s.d) - 3} y={yOf(s.z) - 3} width={6} height={6} fill="#fff" stroke="#495057" /><title>{`${s.layer} #${s.feature_id} ${String(s.label ?? '')} offset ${fmtNum(s.offset, 0)} m`}</title></g>
        ))}
        {/* sketch */}
        {!!p.sketch.length && <path d={pathOf(f, p.hover ? [...p.sketch, p.hover] : p.sketch, p.mode === 'polygon' && p.sketch.length > 1)} fill={p.mode === 'polygon' ? 'rgba(112,72,232,.12)' : 'none'} stroke={INTERP} strokeWidth={1.5} strokeDasharray="5 3" data-noexport="1" />}
        {p.sketch.map((c, i) => <circle key={`sk${i}`} cx={xOf(c[0])} cy={yOf(c[1])} r={3.5} fill={INTERP} data-noexport="1" />)}
      </g>
      {/* hole labels (outside clip) */}
      {data.boreholes.map((h) => (
        <text key={`hl-${h.hole_id}`} x={xOf(h.collar.d)} y={yOf(h.collar.z) - 14} textAnchor="middle" fontSize={10} fontFamily={FONT} fill="#1d2a33">
          {`${h.hole_id} (${signedM(h.collar.offset)})`}
        </text>
      ))}
      {/* vertex handles of the selected interpretation */}
      {p.mode === 'select' && p.feats.filter((x) => x.id === p.sel).flatMap((x) => x.coords.map((c, i) => (
        <rect key={`h${i}`} x={xOf(c[0]) - 4.5} y={yOf(c[1]) - 4.5} width={9} height={9} fill="#fff" stroke={INTERP} strokeWidth={1.5} style={{ cursor: 'move' }}
          onMouseDown={(e) => { e.stopPropagation(); p.onHandleDown(x.id, i); }} data-noexport="1" data-testid={`si-handle-${i}`} />
      )))}
      {/* ties: where other sections cross this one */}
      {(p.ties ?? []).map((t, i) => (
        <g key={`tie${i}`} pointerEvents="none" data-testid={`sec-tie-${i}`}>
          <line x1={xOf(t.d)} x2={xOf(t.d)} y1={f.y0 - 10} y2={f.y0 + f.h} stroke="#0b7285" strokeWidth={1.4} strokeDasharray="8 3 2 3" />
          <text x={xOf(t.d) + 4} y={f.y0 + 12} fontSize={11} fontWeight={700} fontFamily={FONT} fill="#0b7285">{t.label}</text>
          <title>{t.title}</title>
        </g>
      ))}
      {/* frame and axes */}
      <rect x={f.x0} y={f.y0} width={f.w} height={f.h} fill="none" stroke="#212529" strokeWidth={1} pointerEvents="none" />
      {xt.map((d) => (
        <g key={`xt${d}`}><line x1={xOf(d)} x2={xOf(d)} y1={f.y0 + f.h} y2={f.y0 + f.h + 5} stroke="#212529" />
          <text x={xOf(d)} y={f.y0 + f.h + 18} textAnchor="middle" fontSize={11} fontFamily={FONT} fill="#222">{fmtNum(d, 0)}</text></g>
      ))}
      <text x={f.x0 + f.w / 2} y={f.y0 + f.h + 36} textAnchor="middle" fontSize={11.5} fontFamily={FONT} fill="#222">Distance along section A→A′ (m)</text>
      {zt.map((z) => (
        <g key={`zt${z}`}>
          <line x1={f.x0 - 5} x2={f.x0} y1={yOf(z)} y2={yOf(z)} stroke="#212529" />
          <text x={f.x0 - 8} y={yOf(z) + 4} textAnchor="end" fontSize={11} fontFamily={FONT} fill="#222">{fmtNum(z, 0)}</text>
          <line x1={f.x0 + f.w} x2={f.x0 + f.w + 5} y1={yOf(z)} y2={yOf(z)} stroke="#212529" />
          <text x={f.x0 + f.w + 8} y={yOf(z) + 4} fontSize={11} fontFamily={FONT} fill="#222">{fmtNum(z, 0)}</text>
        </g>
      ))}
      <text transform={`translate(${f.x0 - 52},${f.y0 + f.h / 2}) rotate(-90)`} textAnchor="middle" fontSize={11.5} fontFamily={FONT} fill="#222">Elevation (m)</text>
      {/* scale bars */}
      <g>
        <rect x={ML} y={legendTop + 8} width={sbPx / 2} height={5} fill="#222" /><rect x={ML + sbPx / 2} y={legendTop + 8} width={sbPx / 2} height={5} fill="#fff" stroke="#222" strokeWidth={0.8} />
        <text x={ML} y={legendTop + 26} fontSize={10.5} fontFamily={FONT}>0</text>
        <text x={ML + sbPx} y={legendTop + 26} textAnchor="middle" fontSize={10.5} fontFamily={FONT}>{`${fmtNum(sb, 0)} m (horizontal)`}</text>
        <rect x={ML + sbPx + 110} y={legendTop + 8} width={5} height={vb * f.sz} fill="#222" />
        <text x={ML + sbPx + 120} y={legendTop + 8 + vb * f.sz / 2 + 4} fontSize={10.5} fontFamily={FONT}>{`${fmtNum(vb, 0)} m (vertical, V.E. ×${fmtNum(ve, 2)})`}</text>
      </g>
      {legendRows}
      <text x={ML} y={H - 10} fontSize={9.5} fontFamily={FONT} fill="#555">
        {`TerraForge GIS · ${data.provenance.software} · data assembled ${data.provenance.computed_at.slice(0, 16).replace('T', ' ')} UTC · topography: ${topo ? `${topo.dem_name}, bilinear, step ${fmtNum(topo.step, 1)} m` : 'none'} · drillholes desurveyed by minimum curvature; data projected orthogonally (offsets in labels)`}
      </text>
    </svg>
  );
}

function signedM(v: number): string {
  const r = Math.round(v);
  return r === 0 ? '0 m' : `${r > 0 ? '+' : '−'}${Math.abs(r).toLocaleString('en-US')} m`;
}

function niceVert(f: Frame): number {
  // vertical scale bar ≈ 40 px tall
  const target = 40 / f.sz;
  const p = 10 ** Math.floor(Math.log10(target));
  const m = target / p;
  return (m < 1.5 ? 1 : m < 3.5 ? 2 : m < 7.5 ? 5 : 10) * p;
}

