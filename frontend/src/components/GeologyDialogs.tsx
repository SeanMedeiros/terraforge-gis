import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Dataset, GeoSchema, LayerItem, QcReport, VectorStyle } from '../api/types';
import { addDatasetsAsLayers } from '../store/projectActions';
import { flattenLayers, useStore } from '../store/store';
import { CrsPicker } from './CrsPicker';
import { Field, KV, Modal } from './ui';

/** Default geological symbology for a dataset bound to a schema (uses schema roles, never guesses names). */
export function geologicalStyle(ds: Dataset, base: VectorStyle): VectorStyle {
  const g = ds.metadata.geology as { schema: GeoSchema; field_map: Record<string, string> } | undefined;
  if (!g) return base;
  const role = (r: string) => {
    const f = g.schema.fields.find((x) => x.role === r);
    return f ? g.field_map[f.name] : undefined;
  };
  switch (g.schema.object_type) {
    case 'structural_measurement':
      return { ...base, mode: 'structural', structural: { convention: 'dip_direction/dip', azimuthField: role('dip_direction') ?? 'dip_direction', inclinationField: role('dip') ?? 'dip', typeField: role('structure_type'), facingField: role('facing'), color: '#1d2a33', size: 1, labels: true } };
    case 'fault':
      return { ...base, mode: 'fault', fault: { typeField: role('fault_type'), certaintyField: role('certainty'), sideField: role('hanging_wall_side'), color: '#c92a2a', width: 2.2 } };
    case 'geological_contact':
    case 'fold_axis':
    case 'shear_zone':
      return { ...base, mode: 'fault', fault: { certaintyField: role('certainty'), color: g.schema.object_type === 'fold_axis' ? '#7b2cbf' : '#1d2a33', width: 1.4 } };
    case 'geological_unit':
      return { ...base, mode: 'single', fillOpacity: 0.6, patternField: role('pattern'), patternColor: '#333333' };
    default:
      return base;
  }
}

export function addGeologicalLayer(ds: Dataset) {
  addDatasetsAsLayers([ds], false);
  const st = useStore.getState();
  const l = flattenLayers(st.layers).find((x) => x.datasetId === ds.id);
  if (l?.vectorStyle) st.updateLayer(l.id, { vectorStyle: geologicalStyle(ds, l.vectorStyle) });
}

export function NewGeoLayerDialog({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [schemas, setSchemas] = useState<GeoSchema[]>([]);
  const [sid, setSid] = useState('builtin:structural_measurement');
  const [name, setName] = useState('');
  const [crs, setCrs] = useState(st.project!.crs);
  useEffect(() => { api.geoSchemas(st.project!.id).then(setSchemas).catch((e) => st.toast('error', e.message)); }, []);
  const schema = schemas.find((s) => s.id === sid);
  const create = async () => {
    try {
      const ds = await api.createGeoLayer(st.project!.id, sid, name || schema?.name || 'Geological layer', crs);
      addGeologicalLayer(ds);
      st.toast('success', `Created "${ds.name}". Use the pencil to start digitising.`);
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  return (
    <Modal title="New geological layer" onClose={onClose} width={720} testId="new-geo-layer" footer={<button className="btn primary" onClick={create} data-testid="geo-create">Create layer</button>}>
      <div className="row gap top">
        <div style={{ flex: 1 }}>
          <Field label="Object type (attribute schema)">
            <select value={sid} onChange={(e) => setSid(e.target.value)} data-testid="geo-schema">
              {schemas.map((s) => <option key={s.id} value={s.id}>{s.name} — {s.geometry}{s.custom ? ' (custom)' : ''}</option>)}
            </select>
          </Field>
          <Field label="Layer name"><input value={name} placeholder={schema?.name} onChange={(e) => setName(e.target.value)} data-testid="geo-name" /></Field>
          <Field label="Storage CRS" hint="Coordinates are stored in this CRS; drawing on the map is transformed with PROJ."><CrsPicker value={crs} onChange={setCrs} /></Field>
        </div>
        {schema && (
          <div style={{ flex: 1 }}>
            <p className="small">{schema.description}</p>
            <table className="grid small"><thead><tr><th>Field</th><th>Type</th><th>Constraints</th></tr></thead>
              <tbody>{schema.fields.map((f) => (
                <tr key={f.name}><td>{f.name}{f.required ? ' *' : ''}</td><td>{f.type}</td>
                  <td className="muted">{[f.min !== null && f.min !== undefined ? `≥${f.min}` : '', f.max !== null && f.max !== undefined ? `≤${f.max}` : '', f.unit ?? '', f.domain ? `${f.domain.length} values` : ''].filter(Boolean).join(' ')}</td></tr>
              ))}</tbody></table>
            {schema.rules.map((r, i) => <div key={i} className="small muted">Rule: {r.message}</div>)}
          </div>
        )}
      </div>
    </Modal>
  );
}

export function OrientationConverter({ onClose }: { onClose: () => void }) {
  const [mode, setMode] = useState<'text' | 'dip_direction/dip' | 'strike_rhr/dip' | 'trend/plunge'>('text');
  const [text, setText] = useState('N30E 45SE');
  const [az, setAz] = useState('120');
  const [inc, setInc] = useState('45');
  const [rake, setRake] = useState('');
  const [out, setOut] = useState<Record<string, any> | null>(null);
  const [err, setErr] = useState('');
  const [p1, setP1] = useState('0/45');
  const [p2, setP2] = useState('90/45');
  const [ix, setIx] = useState<{ trend: number; plunge: number; angle_between_planes: number } | null>(null);
  const run = async () => {
    setErr('');
    try {
      const body: Record<string, unknown> = mode === 'text' ? { text } : { kind: mode === 'trend/plunge' ? 'line' : 'plane', convention: mode, azimuth: Number(az), inclination: Number(inc) };
      if (rake && mode !== 'trend/plunge') body.rake = Number(rake);
      setOut(await api.convertOrientation(body));
    } catch (e) { setOut(null); setErr((e as Error).message); }
  };
  const plane = out?.plane ?? out?.line?.normal_plane;
  return (
    <Modal title="Orientation converter" onClose={onClose} width={640} testId="orientation-converter" footer={<button className="btn primary" onClick={run} data-testid="conv-run">Convert</button>}>
      <Field label="Input">
        <select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)} data-testid="conv-mode">
          <option value="text">Plane notation (quadrant / prefixed)</option>
          <option value="dip_direction/dip">Plane: dip direction / dip</option>
          <option value="strike_rhr/dip">Plane: strike (right-hand rule) / dip</option>
          <option value="trend/plunge">Line: trend / plunge</option>
        </select>
      </Field>
      {mode === 'text' ? (
        <Field label="Notation" hint="Examples: N30E 45SE · 030/45SE · dd:120/45 · rhr:030/45. A bare '030/45' is rejected as ambiguous."><input className="mono" value={text} onChange={(e) => setText(e.target.value)} data-testid="conv-text" /></Field>
      ) : (
        <div className="row gap">
          <Field label={mode === 'trend/plunge' ? 'Trend (°)' : mode === 'strike_rhr/dip' ? 'Strike RHR (°)' : 'Dip direction (°)'}><input type="number" value={az} onChange={(e) => setAz(e.target.value)} /></Field>
          <Field label={mode === 'trend/plunge' ? 'Plunge (°)' : 'Dip (°)'}><input type="number" value={inc} onChange={(e) => setInc(e.target.value)} /></Field>
        </div>
      )}
      {mode !== 'trend/plunge' && <Field label="Rake of a line in the plane (optional, 0–180° from RHR strike)"><input type="number" value={rake} onChange={(e) => setRake(e.target.value)} /></Field>}
      {err && <div className="err-box small">{err}</div>}
      {plane && (
        <div data-testid="conv-output">
          {out?.line && <KV rows={[['Line trend → plunge', `${out.line.trend} → ${out.line.plunge}`], ['Trend (quadrant)', out.line.quadrant], ['Plane normal to the line', '']]} />}
          <KV rows={[
            ['Dip direction / dip', <span key="a" className="mono">{plane.notation_dd}</span>],
            ['Strike (RHR) / dip', <span key="b" className="mono">{plane.notation_rhr}</span>],
            ['Quadrant notation', <span key="c" className="mono">{plane.quadrant}</span>],
            ['Pole trend → plunge', <span key="d" className="mono">{plane.pole.trend} → {plane.pole.plunge}</span>],
            ...(out?.line_from_rake ? [['Line from rake (trend → plunge)', <span key="e" className="mono">{out.line_from_rake.trend} → {out.line_from_rake.plunge}</span>] as [string, React.ReactNode]] : []),
          ]} />
        </div>
      )}
      <h4>Intersection of two planes (dip direction/dip)</h4>
      <div className="row gap">
        <input className="mono" value={p1} onChange={(e) => setP1(e.target.value)} />
        <input className="mono" value={p2} onChange={(e) => setP2(e.target.value)} />
        <button className="btn" onClick={async () => {
          try {
            const a = p1.split(/[/\s,]+/).map(Number) as [number, number];
            const b = p2.split(/[/\s,]+/).map(Number) as [number, number];
            setIx(await api.planeIntersection(a, b));
          } catch (e) { setErr((e as Error).message); }
        }}>Intersect</button>
      </div>
      {ix && <div className="small mono" data-testid="intersection">Line {ix.trend} → {ix.plunge} · angle between planes {ix.angle_between_planes}°</div>}
    </Modal>
  );
}

export function GeologyTab({ layer, ds }: { layer: LayerItem; ds: Dataset }) {
  const st = useStore();
  const [schemas, setSchemas] = useState<GeoSchema[]>([]);
  const g = ds.metadata.geology as { schema_id: string; schema: GeoSchema; field_map: Record<string, string> } | undefined;
  const [sid, setSid] = useState(g?.schema_id ?? 'builtin:structural_measurement');
  const [map, setMap] = useState<Record<string, string>>(g?.field_map ?? {});
  const [qc, setQc] = useState<QcReport | null>(null);
  useEffect(() => { api.geoSchemas(st.project!.id).then(setSchemas).catch(() => undefined); }, []);
  const schema = schemas.find((s) => s.id === sid);
  const fields = ds.metadata.fields ?? [];
  useEffect(() => {
    if (!schema || (g && g.schema_id === sid)) return;
    const auto: Record<string, string> = {};
    for (const f of schema.fields) { const m = fields.find((x) => x.name.toLowerCase() === f.name.toLowerCase()); if (m) auto[f.name] = m.name; }
    setMap(auto);
  }, [sid, schemas.length]);
  const bind = async () => {
    try {
      const r = await api.bindSchema(ds.id, sid, map);
      st.upsertDataset(r);
      for (const w of r.warnings) st.toast('warning', w);
      st.toast('success', 'Schema bound. Edits are now checked against its ranges and domains.');
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  return (
    <div data-testid="geology-tab">
      <p className="muted small">Bind this layer to a geological attribute schema to validate values, enable QC reports and geological symbology.</p>
      <div className="row gap">
        <Field label="Schema"><select value={sid} onChange={(e) => setSid(e.target.value)}>{schemas.filter((s) => (ds.geometry_type ?? '').includes(s.geometry)).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        <button className="btn primary" onClick={bind} data-testid="geo-bind">{g ? 'Update binding' : 'Bind schema'}</button>
        {g && <button className="btn" onClick={async () => st.upsertDataset(await api.unbindSchema(ds.id))}>Unbind</button>}
        {g && layer.vectorStyle && <button className="btn" onClick={() => st.updateLayer(layer.id, { vectorStyle: geologicalStyle(ds, layer.vectorStyle!) })} data-testid="geo-apply-style">Apply geological symbology</button>}
      </div>
      {schema && (
        <table className="grid small"><thead><tr><th>Schema field</th><th>Type</th><th>Dataset field</th></tr></thead>
          <tbody>{schema.fields.map((f) => (
            <tr key={f.name}><td>{f.name}{f.required ? ' *' : ''}{f.role ? <span className="muted"> ({f.role})</span> : null}</td><td>{f.type}</td>
              <td><select value={map[f.name] ?? ''} onChange={(e) => { const m = { ...map }; if (e.target.value) m[f.name] = e.target.value; else delete m[f.name]; setMap(m); }}>
                <option value="">— not mapped —</option>{fields.map((x) => <option key={x.name} value={x.name}>{x.name} ({x.type})</option>)}
              </select></td></tr>
          ))}</tbody></table>
      )}
      {g && (
        <>
          <h4>Quality control</h4>
          <button className="btn" onClick={async () => setQc(await api.qc(ds.id))} data-testid="geo-qc">Run QC</button>
          {qc && (
            <div data-testid="qc-report">
              <div className={qc.features_with_issues ? 'warn-box small' : 'ok-box small'}>{qc.features_with_issues} of {qc.feature_count} feature(s) with issues {Object.entries(qc.issue_counts).map(([k, v]) => `· ${k}: ${v}`).join(' ')}</div>
              <table className="grid small"><tbody>{qc.issues.slice(0, 200).map((i, k) => (
                <tr key={k} onClick={() => { st.setSelection({ layerId: layer.id, ids: [i.feature_id] }); }} style={{ cursor: 'pointer' }}>
                  <td className="mono">#{i.feature_id}</td><td>{i.rule}</td><td>{i.message}</td></tr>
              ))}</tbody></table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
