import { Bookmark as BookmarkIcon, Trash2, X } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { GeoSchema, IdentifyResult, WmsInfoResult } from '../api/types';
import { EditController } from '../map/editor';
import { mapHolder } from '../map/mapHolder';
import { recoverProject } from '../store/projectActions';
import { flattenLayers, newId, useStore } from '../store/store';
import { CrsPicker } from './CrsPicker';
import { Field, KV, Modal, downloadUrl, fmtNum } from './ui';

export function IdentifyPanel({ payload, onClose }: { payload: { lon: number; lat: number; results: IdentifyResult[]; wms?: WmsInfoResult[] }; onClose: () => void }) {
  const wms = payload.wms ?? [];
  return (
    <div className="floating-panel" data-testid="identify-panel">
      <div className="panel-head"><span>Identify · {payload.lat.toFixed(6)}, {payload.lon.toFixed(6)}</span><button className="icon-btn" onClick={onClose}><X size={14} /></button></div>
      <div className="panel-body">
        {payload.results.length === 0 && wms.length === 0 && <p className="muted small">No features or raster values at this location in visible layers.</p>}
        {payload.results.map((r, i) => (
          <div key={i} className="identify-item">
            <div className="small"><strong>{r.dataset_name}</strong> {r.kind === 'vector' ? <span className="muted">· feature {r.feature_id} · {r.geometry_type} · {fmtNum(r.distance_m, 2)} m</span> : <span className="muted">· pixel row {r.row}, col {r.col}</span>}</div>
            {r.kind === 'vector' && typeof r.properties?.hole_id === 'string' && useStore.getState().datasets[r.dataset_id]?.metadata.borehole_dataset ? (
              <button className="link small" data-testid="open-log" onClick={() => useStore.getState().openDialog('bh-log', { datasetId: useStore.getState().datasets[r.dataset_id].metadata.borehole_dataset as string, holeId: r.properties!.hole_id as string })}>Open drillhole log of {String(r.properties.hole_id)}</button>
            ) : null}
            {r.kind === 'vector' ? (
              <KV rows={Object.entries(r.properties ?? {}).map(([k, v]) => [k, fmtNum(v, 6)])} />
            ) : (
              <KV rows={(r.bands ?? []).map((b) => [`Band ${b.band}${b.description ? ` (${b.description})` : ''}`, b.nodata ? 'NoData' : fmtNum(b.value, 6)])} />
            )}
          </div>
        ))}
        {wms.map((w) => (
          <div key={w.layer_id} className="identify-item" data-testid="identify-wms">
            <div className="small"><strong>{w.layer_name}</strong> <span className="muted">· {w.protocol ?? 'WMS'} {w.service}{w.format ? ` · ${w.format}` : ''}</span></div>
            {w.error ? <p className="small error-text" data-testid="identify-wms-error">The service did not answer the query: {w.error}</p>
              : !w.features.length && !w.text ? <p className="muted small">No features at this point.</p> : null}
            {w.features.map((f, k) => (
              <div key={k}>
                {(f.type || f.layer || f.id !== undefined) && <div className="muted small">{[f.layer ?? f.type, f.id != null ? `id ${f.id}` : null].filter(Boolean).join(' · ')}</div>}
                <KV rows={Object.entries(f.properties).map(([key, v]) => [key, fmtNum(v, 6)])} />
              </div>
            ))}
            {w.text && <pre className="small wms-text" data-testid="identify-wms-text">{w.text}</pre>}
          </div>
        ))}
      </div>
    </div>
  );
}

export function FeatureForm({ payload, onClose }: { payload: { datasetId: string; fid: number }; onClose: () => void }) {
  const st = useStore();
  const ds = st.datasets[payload.datasetId];
  const [vals, setVals] = useState<Record<string, string>>({});
  const [orig, setOrig] = useState<{ properties: Record<string, unknown>; geometry: GeoJSON.Geometry | null } | null>(null);
  useEffect(() => {
    api.feature(payload.datasetId, payload.fid).then((f) => {
      setOrig({ properties: f.properties, geometry: f.geometry });
      setVals(Object.fromEntries(Object.entries(f.properties).map(([k, v]) => [k, v === null ? '' : String(v)])));
    });
  }, [payload.fid]);
  const loaded = orig !== null;
  const save = async () => {
    if (!loaded) return;
    try {
      const props: Record<string, unknown> = {};
      for (const f of ds.metadata.fields ?? []) if ((vals[f.name] ?? '') !== String(orig?.properties[f.name] ?? '')) props[f.name] = vals[f.name] === '' ? null : vals[f.name];
      if (Object.keys(props).length) {
        const r = await api.patchFeature(payload.datasetId, payload.fid, { properties: props });
        if (orig?.geometry) EditController.recordAttributeEdit(payload.datasetId, payload.fid, orig.geometry, orig.properties, r.properties);
        st.bumpTiles(payload.datasetId);
      }
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  return (
    <Modal title={`Feature attributes — ${ds?.name} #${payload.fid}`} onClose={onClose} testId="feature-form"
      footer={<><button className="btn" onClick={onClose}>Skip</button><button className="btn primary" onClick={save} disabled={!loaded} data-testid="feature-form-save">Save attributes</button></>}>
      {/* Fields stay disabled until the stored attributes arrive: typing earlier would be overwritten by them. */}
      {!loaded && <div className="small muted" data-testid="feature-form-loading">Loading attributes…</div>}
      <fieldset className="form-grid two plain" disabled={!loaded}>
        {(ds?.metadata.fields ?? []).map((f) => {
          const g = ds.metadata.geology as { schema: GeoSchema; field_map: Record<string, string> } | undefined;
          const sname = g ? Object.entries(g.field_map).find(([, v]) => v === f.name)?.[0] : undefined;
          const sf = sname ? g!.schema.fields.find((x) => x.name === sname) : undefined;
          const hint = sf ? [sf.unit, sf.min !== null && sf.min !== undefined ? `min ${sf.min}` : '', sf.max !== null && sf.max !== undefined ? `max ${sf.max}` : '', sf.description ?? ''].filter(Boolean).join(' · ') : undefined;
          return (
          <Field key={f.name} label={`${f.name}${sf?.required ? ' *' : ''} (${f.type})`} hint={hint || undefined}>
            {sf?.domain ? (
              <select value={vals[f.name] ?? ''} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })} data-testid={`ff-${f.name}`}>
                <option value="">—</option>{sf.domain.map((d) => <option key={d}>{d}</option>)}
                {vals[f.name] && !sf.domain.includes(vals[f.name]) && <option>{vals[f.name]}</option>}
              </select>
            ) : f.type === 'boolean' ? (
              <select value={vals[f.name] ?? ''} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })}><option value="">null</option><option>true</option><option>false</option></select>
            ) : (
              <input type={f.type === 'integer' || f.type === 'real' ? 'number' : f.type === 'date' ? 'date' : 'text'} step="any" value={vals[f.name] ?? ''} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })} data-testid={`ff-${f.name}`} />
            )}
          </Field>
          );
        })}
      </fieldset>
    </Modal>
  );
}

export function ProjectProps({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const p = st.project!;
  const [name, setName] = useState(p.name);
  const [desc, setDesc] = useState(p.description);
  const [crs, setCrs] = useState(p.crs);
  const save = async () => {
    try {
      const r = await api.updateProject(p.id, { name, description: desc, crs });
      st.setProjectMeta({ name: r.name, description: r.description, crs: r.crs });
      onClose();
    } catch (e) { st.toast('error', (e as Error).message); }
  };
  return (
    <Modal title="Project properties" onClose={onClose} footer={<button className="btn primary" onClick={save}>Apply</button>}>
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Description"><textarea rows={3} value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
      <Field label="Project CRS" hint="Changing the project CRS does not modify any dataset. Use reprojection to transform data."><CrsPicker value={crs} onChange={setCrs} /></Field>
    </Modal>
  );
}

export function CoordSettings({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [crs, setCrs] = useState(st.displayCrs);
  const [fmt, setFmt] = useState(st.coordFormat);
  return (
    <Modal title="Coordinate display" onClose={onClose} footer={<button className="btn primary" onClick={() => { st.setDisplay(crs, fmt); onClose(); }}>Apply</button>}>
      <Field label="Format">
        <select value={fmt} onChange={(e) => setFmt(e.target.value as typeof fmt)} data-testid="coord-format">
          <option value="dd">Geographic WGS 84 — decimal degrees</option>
          <option value="dms">Geographic WGS 84 — degrees, minutes, seconds</option>
          <option value="crs">Coordinates in a selected CRS</option>
        </select>
      </Field>
      {fmt === 'crs' && <Field label="Display CRS"><CrsPicker value={crs} onChange={setCrs} /></Field>}
    </Modal>
  );
}

export function TransformTool({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [src, setSrc] = useState('EPSG:4326');
  const [dst, setDst] = useState(st.project?.crs ?? 'EPSG:3857');
  const [text, setText] = useState(st.cursor ? `${st.cursor.lon.toFixed(8)}, ${st.cursor.lat.toFixed(8)}` : `${st.view.center[0].toFixed(8)}, ${st.view.center[1].toFixed(8)}`);
  const [out, setOut] = useState<Awaited<ReturnType<typeof api.transform>> | null>(null);
  const [err, setErr] = useState('');
  const run = async () => {
    setErr('');
    try {
      const coords = text.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => l.split(/[\s,;]+/).map(Number));
      if (coords.some((c) => c.length < 2 || c.some((v) => !Number.isFinite(v)))) { setErr('Each line needs numeric x, y (easting/longitude first).'); return; }
      setOut(await api.transform(src, dst, coords));
    } catch (e) { setErr((e as Error).message); }
  };
  return (
    <Modal title="Coordinate transformation (PROJ)" onClose={onClose} width={760} testId="transform-tool" footer={<button className="btn primary" onClick={run} data-testid="transform-run">Transform</button>}>
      <div className="row gap top">
        <Field label="Source CRS"><CrsPicker value={src} onChange={setSrc} /></Field>
        <Field label="Target CRS"><CrsPicker value={dst} onChange={setDst} /></Field>
      </div>
      <Field label="Coordinates — one point per line: x y (easting/longitude first)"><textarea rows={4} className="mono" value={text} onChange={(e) => setText(e.target.value)} data-testid="transform-input" /></Field>
      {err && <div className="err-box small">{err}</div>}
      {out && (
        <div data-testid="transform-output">
          <table className="grid small mono"><thead><tr><th>x</th><th>y</th></tr></thead><tbody>{out.coordinates.map((c, i) => <tr key={i}><td>{c[0].toFixed(6)}</td><td>{c[1].toFixed(6)}</td></tr>)}</tbody></table>
          <div className="small muted">Pipeline: {out.pipeline}{out.accuracy_m !== null ? ` · stated accuracy ${out.accuracy_m} m` : ' · accuracy unknown (ballpark or no datum shift information)'}</div>
        </div>
      )}
    </Modal>
  );
}

export function ServiceLayerDialog({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [kind, setKind] = useState<'xyz' | 'wms'>('xyz');
  const [name, setName] = useState('OpenStreetMap');
  const [url, setUrl] = useState('https://tile.openstreetmap.org/{z}/{x}/{y}.png');
  const [layers, setLayers] = useState('');
  const [attribution, setAttribution] = useState('© OpenStreetMap contributors (ODbL)');
  const [version, setVersion] = useState('1.3.0');
  const add = () => {
    if (!/^https?:\/\//.test(url)) { st.toast('warning', 'Enter an http(s) URL'); return; }
    if (kind === 'xyz' && !(url.includes('{z}') && url.includes('{x}') && url.includes('{y}'))) { st.toast('warning', 'XYZ URL needs {z}, {x} and {y} placeholders'); return; }
    if (kind === 'wms' && !layers) { st.toast('warning', 'Enter the WMS layer name(s)'); return; }
    st.addLayer({ id: newId(), type: 'layer', kind, name, visible: true, opacity: 1, service: { url, layers, attribution, version } });
    useStore.setState((s) => {
      // basemaps belong at the bottom of the stack
      const [first, ...rest] = s.layers;
      return { layers: [...rest, first] };
    });
    onClose();
  };
  return (
    <Modal title="Add service layer" onClose={onClose} footer={<button className="btn primary" onClick={add}>Add layer</button>}>
      <div className="warn-box small">Service layers load tiles from an external server: your browser will request map images from that host. Your project data is not sent. Respect each provider's usage policy and attribution. The application works fully offline without them.</div>
      <Field label="Type"><select value={kind} onChange={(e) => { const k = e.target.value as 'xyz' | 'wms'; setKind(k); if (k === 'wms') { setUrl(''); setName('WMS layer'); setAttribution(''); } }}><option value="xyz">XYZ tiles</option><option value="wms">OGC WMS (GetMap, EPSG:3857)</option></select></Field>
      <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label={kind === 'xyz' ? 'Tile URL template' : 'WMS endpoint URL'}><input value={url} onChange={(e) => setUrl(e.target.value)} /></Field>
      {kind === 'wms' && (<>
        <Field label="Layer name(s), comma separated"><input value={layers} onChange={(e) => setLayers(e.target.value)} /></Field>
        <Field label="WMS version"><select value={version} onChange={(e) => setVersion(e.target.value)}><option>1.3.0</option><option>1.1.1</option></select></Field>
      </>)}
      <Field label="Attribution"><input value={attribution} onChange={(e) => setAttribution(e.target.value)} /></Field>
    </Modal>
  );
}

export function ExportDialog({ payload, onClose }: { payload: { layerId: string }; onClose: () => void }) {
  const st = useStore();
  const layer = flattenLayers(st.layers).find((l) => l.id === payload.layerId);
  const ds = layer?.datasetId ? st.datasets[layer.datasetId] : undefined;
  const [fmt, setFmt] = useState(ds?.kind === 'raster' ? 'tif' : 'gpkg');
  const [crs, setCrs] = useState<string | null>(null);
  if (!ds) return null;
  return (
    <Modal title={`Export — ${ds.name}`} onClose={onClose} testId="export-dialog"
      footer={<button className="btn primary" onClick={() => { downloadUrl(api.exportUrl(ds.id, fmt, crs ?? undefined)); onClose(); }} data-testid="export-go">Export</button>}>
      {ds.kind === 'raster' ? (
        <p>Raster exports as Cloud Optimized GeoTIFF in its native CRS ({ds.crs.code ?? ds.crs.name}). Use <em>Reproject raster</em> to change CRS.</p>
      ) : (
        <>
          <Field label="Format"><select value={fmt} onChange={(e) => setFmt(e.target.value)} data-testid="export-format">
            <option value="gpkg">GeoPackage (.gpkg)</option><option value="geojson">GeoJSON (RFC 7946, WGS 84)</option><option value="fgb">FlatGeobuf</option>
            <option value="shp">ESRI Shapefile (.zip, field-name mapping included)</option><option value="csv">CSV with WKT geometry (+ .prj)</option>
          </select></Field>
          {fmt !== 'geojson' && (
            <Field label="Output CRS" hint={`Default: native CRS (${ds.crs.code ?? ds.crs.name}). Choosing another CRS transforms the coordinates.`}>
              <div className="row gap"><label className="check"><input type="checkbox" checked={crs === null} onChange={(e) => setCrs(e.target.checked ? null : ds.crs.code ?? 'EPSG:4326')} /> keep native CRS</label></div>
              {crs !== null && <CrsPicker value={crs} onChange={setCrs} />}
            </Field>
          )}
          <p className="muted small">All attributes are exported. A <code>tf_fid</code> column preserves the TerraForge feature id.</p>
        </>
      )}
    </Modal>
  );
}

export function ValidateDialog({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [r, setR] = useState<Awaited<ReturnType<typeof api.validateProject>> | null>(null);
  useEffect(() => { api.validateProject(st.project!.id).then(setR).catch((e) => st.toast('error', e.message)); }, []);
  return (
    <Modal title="Project validation" onClose={onClose} testId="validate-dialog">
      {!r ? <p className="muted">Validating (including source checksums)…</p> : (
        <>
          <div className={r.valid ? 'ok-box' : 'err-box'}>{r.valid ? 'Project is valid.' : 'Project has errors.'}</div>
          <ul className="small">{r.issues.map((i, k) => <li key={k} className={i.level === 'error' ? 'err-text' : i.level === 'warning' ? 'warn-text' : 'muted'}>[{i.level}] {i.message}</li>)}</ul>
        </>
      )}
    </Modal>
  );
}

export function RecoveryDialog({ payload, onClose }: { payload: { projectId: string; at: string }; onClose: () => void }) {
  const st = useStore();
  return (
    <Modal title="Recover unsaved changes?" onClose={onClose} testId="recovery-dialog"
      footer={<>
        <button className="btn" onClick={async () => { await api.discardRecovery(payload.projectId); onClose(); }}>Discard</button>
        <button className="btn primary" onClick={async () => { onClose(); await recoverProject(payload.projectId).catch((e) => st.toast('error', e.message)); }}>Recover</button>
      </>}>
      <p>An autosaved state from <strong>{new Date(payload.at).toLocaleString()}</strong> is newer than the last saved project (e.g. after an unexpected shutdown).</p>
    </Modal>
  );
}

export function AboutDialog({ onClose }: { onClose: () => void }) {
  const [h, setH] = useState<Awaited<ReturnType<typeof api.health>> | null>(null);
  useEffect(() => { api.health().then(setH).catch(() => undefined); }, []);
  return (
    <Modal title="About TerraForge GIS" onClose={onClose}>
      <p><strong>TerraForge GIS</strong> {h?.version} — open-source GIS for geology and geophysics. Licensed under Apache-2.0.</p>
      <p className="small">Built on MapLibre GL JS, React, FastAPI, PostgreSQL/PostGIS, GDAL, PROJ, Rasterio, GeoPandas, Shapely and NumPy. See THIRD_PARTY_NOTICES.md.</p>
      {h && <KV rows={Object.entries({ PostGIS: h.postgis, ...h.libraries })} />}
    </Modal>
  );
}

export function BookmarksPanel() {
  const st = useStore();
  const [name, setName] = useState('');
  return (
    <div className="panel side-panel" data-testid="bookmarks-panel">
      <div className="panel-head"><span><BookmarkIcon size={14} /> Spatial bookmarks</span><button className="icon-btn" onClick={() => st.togglePanel('bookmarks', false)}><X size={14} /></button></div>
      <div className="panel-body">
        <div className="row gap">
          <input placeholder="Bookmark name" value={name} onChange={(e) => setName(e.target.value)} data-testid="bookmark-name" />
          <button className="btn" onClick={() => { if (name.trim()) { st.addBookmark(name.trim()); setName(''); } }} data-testid="bookmark-add">Add current view</button>
        </div>
        {st.bookmarks.map((b) => (
          <div key={b.id} className="bookmark-row">
            <button className="link" onClick={() => mapHolder.current?.jumpTo(b.view)}>{b.name}</button>
            <span className="muted small">z{b.view.zoom.toFixed(1)}</span>
            <button className="icon-btn" onClick={() => st.removeBookmark(b.id)}><Trash2 size={13} /></button>
          </div>
        ))}
        {!st.bookmarks.length && <p className="muted small">No bookmarks. Bookmarks are saved with the project.</p>}
      </div>
    </div>
  );
}

export { downloadUrl };
