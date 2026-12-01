import { FileUp, Loader2 } from 'lucide-react';
import { useRef, useState } from 'react';
import { api } from '../api/client';
import type { Dataset, InspectItem, UploadResult } from '../api/types';
import { addDatasetsAsLayers } from '../store/projectActions';
import { useStore } from '../store/store';
import { CrsPicker } from './CrsPicker';
import { Field, Modal, fmtNum } from './ui';

interface Choice { item: InspectItem; layers: string[]; name: string; assignCrs: string | null; x?: string; y?: string; z?: string; noCoords?: boolean }

export function ImportWizard({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [step, setStep] = useState<'files' | 'configure' | 'done'>('files');
  const [busy, setBusy] = useState(false);
  const [up, setUp] = useState<UploadResult | null>(null);
  const [sel, setSel] = useState<number>(0);
  const [choice, setChoice] = useState<Choice | null>(null);
  const [preview, setPreview] = useState<InspectItem | null>(null);
  const [results, setResults] = useState<{ ok: Dataset[]; errors: string[] }>({ ok: [], errors: [] });
  const fileRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);

  const pick = (u: UploadResult, i: number) => {
    const item = u.items[i];
    setSel(i);
    setPreview(item);
    setChoice({
      item, layers: item.layer ? [item.layer] : [], name: item.file.replace(/\.[^.]+$/, ''),
      assignCrs: null, x: item.guess_x ?? undefined, y: item.guess_y ?? undefined, z: undefined,
    });
  };

  const doUpload = async (files: File[]) => {
    if (!files.length) return;
    setBusy(true);
    try {
      const r = await api.upload(files);
      setUp(r);
      if (!r.items.length) { st.toast('error', r.errors.map((e) => `${e.file}: ${e.error}`).join('\n') || 'No supported data found'); return; }
      pick(r, 0);
      setStep('configure');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  const changeLayerPreview = async (layer: string) => {
    if (!up || !choice) return;
    try { setPreview(await api.inspect(up.upload_id, choice.item.path, layer)); } catch (e) { st.toast('error', (e as Error).message); }
  };

  const runImport = async () => {
    if (!up || !choice || !st.project) return;
    const it = choice.item;
    const attrTable = it.kind === 'table' && !!choice.noCoords;
    if (it.crs_missing && !attrTable && !choice.assignCrs) { st.toast('warning', 'This source has no CRS. Select the CRS of its coordinates.'); return; }
    if (it.kind === 'table' && !attrTable && (!choice.x || !choice.y)) { st.toast('warning', 'Choose the X and Y columns'); return; }
    setBusy(true);
    const ok: Dataset[] = [];
    const errors: string[] = [];
    const layers = it.kind === 'vector' ? (choice.layers.length ? choice.layers : [it.layer!]) : [undefined];
    for (const layer of layers) {
      try {
        const d = await api.importDataset(st.project.id, up.upload_id, {
          path: it.path, layer, name: (it.layers?.length ?? 0) > 1 ? layer : choice.name,
          assign_crs: it.crs_missing && !attrTable ? choice.assignCrs : null,
          ...(attrTable ? { attribute_table: true } : { x_field: choice.x, y_field: choice.y, z_field: choice.z || null }),
        });
        ok.push(d);
      } catch (e) { errors.push(`${layer ?? it.file}: ${(e as Error).message}`); }
    }
    setResults({ ok, errors });
    if (ok.length) addDatasetsAsLayers(ok);
    for (const d of ok.filter((x) => x.kind === 'pointcloud')) {
      const fp = (d.metadata as any).pointcloud?.footprint_layer as string | undefined;
      if (fp) addDatasetsAsLayers([await api.getDataset(fp)]);
      st.togglePanel('pointclouds', true);
    }
    setBusy(false);
    setStep('done');
  };

  const it = choice?.item;
  return (
    <Modal title="Add data — import wizard" onClose={onClose} width={820} testId="import-wizard"
      footer={step === 'configure' ? (
        <>
          <button className="btn" onClick={() => { setStep('files'); setUp(null); }}>Back</button>
          <button className="btn primary" disabled={busy || it?.kind === 'ert' || it?.kind === 'seismic' || it?.kind === 'welllog'} onClick={runImport} data-testid="do-import">{busy ? <Loader2 className="spin" size={14} /> : null} Import</button>
        </>
      ) : step === 'done' ? <button className="btn primary" onClick={onClose} data-testid="import-close">Close</button> : undefined}>
      {step === 'files' && (
        <div className={`dropzone ${dragOver ? 'over' : ''}`} onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)}
          onDrop={(e) => { e.preventDefault(); setDragOver(false); void doUpload(Array.from(e.dataTransfer.files)); }}>
          {busy ? <Loader2 className="spin" size={28} /> : <FileUp size={28} />}
          <p>Drop files here or <button className="link" onClick={() => fileRef.current?.click()}>browse</button></p>
          <p className="muted small">Shapefiles: select all component files (.shp .shx .dbf .prj …) or a .zip. Files are inspected before anything is imported. The original files are preserved unchanged.</p>
          <input ref={fileRef} type="file" multiple hidden data-testid="file-input" onChange={(e) => void doUpload(Array.from(e.target.files ?? []))} />
        </div>
      )}
      {step === 'configure' && up && it && choice && (
        <div className="import-grid">
          <div className="import-items">
            <div className="muted small">Detected sources</div>
            {up.items.map((x, i) => (
              <button key={x.path} className={`import-item ${i === sel ? 'active' : ''}`} onClick={() => pick(up, i)}>
                <strong>{x.file}</strong>
                <span className="muted small">{x.kind}{x.driver ? ` · ${x.driver}` : ''}{x.layers && x.layers.length > 1 ? ` · ${x.layers.length} layers` : ''}</span>
                <span className={`small ${x.crs_missing ? 'warn-text' : 'muted'}`}>{x.crs ? x.crs.auth ?? x.crs.name : 'CRS missing'}</span>
              </button>
            ))}
            {up.errors.map((e) => <div key={e.file} className="err-text small">{e.file}: {e.error}</div>)}
          </div>
          <div className="import-config">
            {it.kind === 'ert' && (
              <div className="box" data-testid="import-ert-note">
                <p><strong>Resistivity / IP data</strong> (unified data format): {it.n_electrodes} electrodes, {it.n_data} quadripoles{it.has_topography ? ', with topography' : ''}.</p>
                <p className="small muted">These are not map features: the line must be georeferenced (start point and azimuth) and the conventions stated.</p>
                <button className="btn primary" onClick={() => { st.openDialog('ert-import', { uploadId: up.upload_id, item: it }); }} data-testid="import-open-ert">Continue in the resistivity/IP import…</button>
              </div>
            )}
            {it.kind === 'welllog' && (
              <div className="box" data-testid="import-welllog-note">
                <p><strong>Downhole log</strong> {it.file} (well {it.well || '—'}): {(it.curves ?? []).join(', ')}.</p>
                <p className="small muted">Logs are not map layers: they are attached to the holes of a drillhole dataset, with an explicit depth unit and depth reference.</p>
                <button className="btn primary" onClick={() => st.openDialog('las-import', null)} data-testid="import-open-las">Open the downhole-log import…</button>
              </div>
            )}
            {it.kind === 'pointcloud' && (
              <div className="box" data-testid="import-pc-note">
                <p><strong>Point cloud</strong> {it.file}: {fmtNum(it.point_count ?? 0)} points, LAS {it.version}, point format {it.point_format}{it.system_identifier ? ` · ${it.system_identifier}` : ''}.</p>
                <p className="small muted">The original file is preserved; statistics are computed by streaming and a reproducible subset is kept for the 3-D view. A footprint layer is added to the map.</p>
              </div>
            )}
            {it.kind === 'seismic' && (
              <div className="box" data-testid="import-seis-note">
                <p><strong>SEG-Y seismic</strong>: {it.n_traces} traces × {it.n_samples} samples, Δt {it.dt_ms}.</p>
                <p className="small muted">Trace positions come from the trace headers (with the coordinate scalar) or from manual georeferencing; the CRS must be stated.</p>
                <button className="btn primary" onClick={() => { st.openDialog('seis-import', { uploadId: up.upload_id, item: it }); }} data-testid="import-open-seis">Continue in the SEG-Y import…</button>
              </div>
            )}
            {it.kind === 'vector' && it.layers && it.layers.length > 1 && (
              <Field label="Layers to import">
                <div className="checks">
                  {it.layers.map((l) => (
                    <label key={l} className="check">
                      <input type="checkbox" checked={choice.layers.includes(l)} onChange={(e) => {
                        const layers = e.target.checked ? [...choice.layers, l] : choice.layers.filter((x) => x !== l);
                        setChoice({ ...choice, layers });
                        if (e.target.checked) void changeLayerPreview(l);
                      }} data-testid={`layer-check-${l}`} /> {l}
                    </label>
                  ))}
                </div>
              </Field>
            )}
            {!(it.layers && it.layers.length > 1) && (
              <Field label="Dataset name"><input value={choice.name} onChange={(e) => setChoice({ ...choice, name: e.target.value })} /></Field>
            )}
            {it.kind === 'table' && (
              <label className="check small"><input type="checkbox" checked={!!choice.noCoords} onChange={(e) => setChoice({ ...choice, noCoords: e.target.checked })} data-testid="no-coords" /> No coordinates: import as an attribute table (e.g. a base-station record)</label>
            )}
            {it.kind === 'table' && !choice.noCoords && (
              <div className="row gap">
                {(['x', 'y', 'z'] as const).map((k) => (
                  <Field key={k} label={`${k.toUpperCase()} column${k === 'z' ? ' (optional)' : ''}`}>
                    <select value={choice[k] ?? ''} onChange={(e) => setChoice({ ...choice, [k]: e.target.value || undefined })} data-testid={`col-${k}`}>
                      <option value="">—</option>
                      {(it.numeric_columns ?? it.columns ?? []).map((c) => <option key={c}>{c}</option>)}
                    </select>
                  </Field>
                ))}
              </div>
            )}
            {!(it.kind === 'table' && choice.noCoords) && <Field label="Coordinate reference system">
              {it.crs_missing ? (
                <div>
                  <div className="warn-box">{it.note ?? 'The source does not declare a CRS.'} Select the CRS in which the coordinates were recorded. It will be recorded as <em>user-assigned</em> in the dataset provenance. No transformation is applied.</div>
                  <CrsPicker value={choice.assignCrs} onChange={(c) => setChoice({ ...choice, assignCrs: c })} testId="assign-crs" />
                </div>
              ) : (
                <div className="ok-box">Detected from source: <strong>{it.crs?.name}</strong> {it.crs?.auth ? `(${it.crs.auth})` : '(custom definition preserved)'}. To change it, import first and then run a reprojection.</div>
              )}
            </Field>}
            {preview && (
              <div className="preview">
                <div className="muted small">
                  Preview{preview.layer ? ` of “${preview.layer}”` : ''}: {preview.kind === 'raster'
                    ? `${preview.width} × ${preview.height} px, ${preview.count} band(s), ${preview.bands?.map((b) => b.dtype).join('/')} · nodata ${preview.bands?.map((b) => b.nodata).join('/')}`
                    : `${preview.feature_count !== undefined && preview.feature_count >= 0 ? fmtNum(preview.feature_count) + ' features · ' : ''}${preview.geometry_type ?? ''}`}
                </div>
                {preview.preview && preview.preview.length > 0 && (
                  <div className="preview-table">
                    <table className="grid small">
                      <thead><tr>{Object.keys(preview.preview[0]).map((k) => <th key={k}>{k}</th>)}</tr></thead>
                      <tbody>{preview.preview.map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j}>{fmtNum(v)}</td>)}</tr>)}</tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}
      {step === 'done' && (
        <div data-testid="import-summary">
          <h4>Import summary</h4>
          {results.ok.map((d) => (
            <div key={d.id} className="ok-box small">
              ✓ <strong>{d.name}</strong> — {d.kind === 'vector' ? `${fmtNum(d.feature_count ?? 0)} features (${d.geometry_type})` : `${d.metadata.width}×${d.metadata.height} raster`} · {d.crs.code ?? d.crs.name}
              {(d.metadata.validation?.invalid_count ?? 0) > 0 && <span className="warn-text"> · {d.metadata.validation!.invalid_count} invalid geometries (imported unchanged; see Metadata)</span>}
              {typeof d.metadata.rows_without_coordinates === 'number' && (d.metadata.rows_without_coordinates as number) > 0 && <span className="warn-text"> · {String(d.metadata.rows_without_coordinates)} rows without coordinates</span>}
            </div>
          ))}
          {results.errors.map((e, i) => <div key={i} className="err-box small">✗ {e}</div>)}
        </div>
      )}
    </Modal>
  );
}
