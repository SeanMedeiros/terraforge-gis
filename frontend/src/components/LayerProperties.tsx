import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { AttrFilter, Dataset, LabelStyle, LayerItem, RasterStyle, Run, VectorStyle } from '../api/types';
import { equalIntervalClasses } from '../map/styleExpr';
import { PALETTE, flattenLayers, useStore } from '../store/store';
import { Field, KV, Modal, Tabs, downloadUrl, fmtNum } from './ui';
import { GeologyTab } from './GeologyDialogs';
import { PATTERNS } from '../map/geoSymbols';
import { DEFAULT_LABEL } from '../map/labels';
import { zoomForScale } from '../utils/geo';
import { MVT_PALETTE } from '../map/layerSync';

type Tab = 'general' | 'style' | 'filter' | 'geology' | 'metadata' | 'stats' | 'provenance';

let cmapCache: { name: string; colors: string[] }[] | null = null;
function useColormaps() {
  const [c, setC] = useState(cmapCache ?? []);
  useEffect(() => { if (!cmapCache) api.colormaps().then((r) => { cmapCache = r; setC(r); }).catch(() => undefined); }, []);
  return c;
}

export function LayerProperties({ layerId, onClose, initialTab }: { layerId: string; onClose: () => void; initialTab?: string }) {
  const st = useStore();
  const layer = flattenLayers(st.layers).find((l) => l.id === layerId);
  const ds = layer?.datasetId ? st.datasets[layer.datasetId] : undefined;
  const [tab, setTab] = useState<Tab>((initialTab as Tab) ?? 'style');
  if (!layer) return null;
  const tabs: { id: Tab; label: string }[] = [
    { id: 'general', label: 'General' }, { id: 'style', label: 'Symbology' },
    ...(layer.kind === 'vector' ? [{ id: 'filter' as Tab, label: 'Filter' }, { id: 'geology' as Tab, label: 'Geology' }] : []),
    ...(ds ? [{ id: 'metadata' as Tab, label: 'Metadata' }, { id: 'stats' as Tab, label: 'Statistics' }, { id: 'provenance' as Tab, label: 'Provenance' }] : []),
  ];
  return (
    <Modal title={`Layer properties — ${layer.name}`} onClose={onClose} width={720} testId="layer-props">
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      <div className="tab-body">
        {tab === 'general' && <General layer={layer} ds={ds} />}
        {tab === 'style' && layer.kind === 'vector' && ds && <VectorSymbology layer={layer} ds={ds} />}
        {tab === 'style' && layer.kind === 'raster' && ds && <RasterSymbology layer={layer} ds={ds} />}
        {tab === 'style' && (layer.kind === 'xyz' || layer.kind === 'wms') && <p className="muted">Service layers are styled by the server. Adjust opacity in General.</p>}
        {tab === 'style' && layer.kind === 'mvt' && <VectorTileSymbology layer={layer} />}
        {tab === 'filter' && ds && <FilterTab layer={layer} ds={ds} />}
        {tab === 'geology' && ds && <GeologyTab layer={layer} ds={ds} />}
        {tab === 'metadata' && ds && <Metadata ds={ds} />}
        {tab === 'stats' && ds && <Stats ds={ds} />}
        {tab === 'provenance' && ds && <Provenance ds={ds} />}
      </div>
    </Modal>
  );
}

/** Vector tiles: one colour and a visibility switch per source layer (geometry and attribute keys as the service
 *  declares them or as read from a sample tile). */
function VectorTileSymbology({ layer }: { layer: LayerItem }) {
  const st = useStore();
  const vls = layer.service?.vector_layers ?? [];
  const set = (k: number, patch: Partial<NonNullable<typeof vls>[number]>) => {
    if (!layer.service) return;
    st.updateLayer(layer.id, { service: { ...layer.service, vector_layers: vls.map((v, i) => (i === k ? { ...v, ...patch } : v)) } });
  };
  return (
    <div data-testid="mvt-style">
      <p className="muted small">Vector tiles drawn here from the service's data: polygons filled at 35 % with an outline, lines 1.6 px, points as circles. The opacity in General scales all of them.</p>
      <table className="data small"><thead><tr><th>Show</th><th>Source layer</th><th>Geometry</th><th>Colour</th><th>Attributes</th></tr></thead><tbody>
        {vls.map((v, k) => (
          <tr key={v.id}>
            <td><input type="checkbox" checked={v.visible !== false} onChange={(e) => set(k, { visible: e.target.checked })} /></td>
            <td title={v.id}>{v.title || v.id}</td>
            <td>{v.geometry.join(', ') || 'unknown'}</td>
            <td><input type="color" value={v.color ?? MVT_PALETTE[k % MVT_PALETTE.length]} onChange={(e) => set(k, { color: e.target.value })} /></td>
            <td className="muted">{v.fields.slice(0, 8).join(', ')}{v.fields.length > 8 ? ` … (+${v.fields.length - 8})` : ''}</td>
          </tr>
        ))}
      </tbody></table>
    </div>
  );
}

function General({ layer, ds }: { layer: LayerItem; ds?: Dataset }) {
  const st = useStore();
  return (
    <div className="form-grid">
      <Field label="Layer name"><input value={layer.name} onChange={(e) => st.updateLayer(layer.id, { name: e.target.value })} /></Field>
      <Field label={`Opacity (${Math.round(layer.opacity * 100)}%)`}><input type="range" min={0} max={1} step={0.05} value={layer.opacity} onChange={(e) => st.updateLayer(layer.id, { opacity: Number(e.target.value) })} /></Field>
      {ds && (
        <>
          <Field label="Dataset name"><input defaultValue={ds.name} onBlur={async (e) => { if (e.target.value && e.target.value !== ds.name) st.upsertDataset(await api.updateDataset(ds.id, { name: e.target.value })); }} /></Field>
          <Field label="Data status" hint="Distinguishes raw, corrected, processed and interpreted data (recorded on the dataset).">
            <select value={ds.data_status} onChange={async (e) => st.upsertDataset(await api.updateDataset(ds.id, { data_status: e.target.value }))}>
              {['raw', 'corrected', 'processed', 'interpreted'].map((s) => <option key={s}>{s}</option>)}
            </select>
          </Field>
        </>
      )}
      <Field label="Visible scale range (scale denominators; empty = always)" hint="Hidden when zoomed out beyond the minimum scale or in beyond the maximum scale. Converted to zoom at the layer's latitude.">
        <div className="row gap">
          <span className="small muted">from 1:</span><input type="number" min={1} placeholder="e.g. 250000" value={layer.minScale ?? ''} onChange={(e) => st.updateLayer(layer.id, { minScale: e.target.value ? Number(e.target.value) : null })} data-testid="min-scale" />
          <span className="small muted">to 1:</span><input type="number" min={1} placeholder="e.g. 1000" value={layer.maxScale ?? ''} onChange={(e) => st.updateLayer(layer.id, { maxScale: e.target.value ? Number(e.target.value) : null })} />
        </div>
        {ds?.bounds_wgs84 && (layer.minScale || layer.maxScale) ? <span className="field-hint">≈ zoom {layer.minScale ? zoomForScale((ds.bounds_wgs84[1] + ds.bounds_wgs84[3]) / 2, layer.minScale).toFixed(1) : '0'} – {layer.maxScale ? zoomForScale((ds.bounds_wgs84[1] + ds.bounds_wgs84[3]) / 2, layer.maxScale).toFixed(1) : '24'}</span> : null}
      </Field>
      {layer.service && <KV rows={[['Service URL', <code key="u">{layer.service.url}</code>], ['Layers', layer.service.layers], ['Attribution', layer.service.attribution]]} />}
    </div>
  );
}

function VectorSymbology({ layer, ds }: { layer: LayerItem; ds: Dataset }) {
  const st = useStore();
  const s = layer.vectorStyle!;
  const set = (p: Partial<VectorStyle>) => st.updateLayer(layer.id, { vectorStyle: { ...s, ...p } });
  const fields = ds.metadata.fields ?? [];
  const numeric = fields.filter((f) => f.type === 'integer' || f.type === 'real');
  const cmaps = useColormaps();
  const [nClasses, setN] = useState(s.classes?.length ?? 5);
  const [busy, setBusy] = useState(false);

  const classify = async () => {
    if (!s.field) return;
    setBusy(true);
    try {
      if (s.mode === 'categorized') {
        const vals = await api.uniqueValues(ds.id, s.field);
        if (vals.length > 60) st.toast('warning', `${vals.length} distinct values; showing the 60 most frequent. Others use the default colour.`);
        const colorField = fields.find((f) => f.name === 'color' || f.name === 'colour');
        let colorBy: Record<string, string> = {};
        if (colorField) {
          const page = await api.features(ds.id, { limit: 5000 });
          for (const f of page.features) {
            const v = f.properties[s.field]; const c = f.properties[colorField.name];
            if (typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c)) colorBy[String(v)] = c;
          }
        } else colorBy = {};
        set({ colorSource: undefined, categories: vals.slice(0, 60).filter((v) => v.value !== null).map((v, i) => ({ value: v.value as string, color: colorBy[String(v.value)] ?? PALETTE[i % PALETTE.length], label: `${v.value} (${v.count})` })) });
      } else {
        const stats = await api.stats(ds.id) as { fields: { field: string; min: number; max: number }[] };
        const f = stats.fields.find((x) => x.field === s.field);
        if (!f || f.min === null || f.max === null) { st.toast('warning', 'Field has no numeric values'); return; }
        const ramp = cmaps.find((c) => c.name === (s.ramp ?? 'viridis'))?.colors ?? PALETTE;
        set({ classes: equalIntervalClasses(f.min, f.max, nClasses, ramp) });
      }
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  /** Colours of the International Chronostratigraphic Chart (CGMW) for categories naming an ICS unit. */
  const applyIcs = async () => {
    if (!s.categories?.length) return;
    setBusy(true);
    try {
      const r = await api.chronoMatch(s.categories.map((c) => String(c.value)));
      let n = 0;
      const cats = s.categories.map((c) => {
        const m = r.matches[String(c.value)];
        if (!m) return c;
        n += 1;
        return { ...c, color: m.color.toLowerCase() };
      });
      const missing = s.categories.length - n;
      set({ categories: cats, colorSource: n ? `Colours: ICS chart v${r.version} (CGMW)` : s.colorSource });
      st.toast(n ? 'success' : 'warning', n ? `${n} categor${n === 1 ? 'y' : 'ies'} coloured from the ICS chart v${r.version}${missing ? `; ${missing} not an ICS unit, colour kept` : ''}`
        : 'No category value is an ICS unit name or CCGM notation');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div>
      <div className="row gap">
        <Field label="Renderer">
          <select value={s.mode} onChange={(e) => set({ mode: e.target.value as VectorStyle['mode'] })} data-testid="renderer">
            <option value="single">Single symbol</option>
            <option value="categorized">Categorized</option>
            <option value="graduated">Graduated (equal interval)</option>
            {(ds.geometry_type ?? '').includes('Point') && <option value="structural">Structural symbols (strike/dip, lineations)</option>}
            {(ds.geometry_type ?? '').includes('Line') && <option value="fault">Geological lines (faults, contacts)</option>}
          </select>
        </Field>
        {(s.mode === 'categorized' || s.mode === 'graduated') && (
          <Field label="Field">
            <select value={s.field ?? ''} onChange={(e) => set({ field: e.target.value })} data-testid="style-field">
              <option value="">—</option>
              {(s.mode === 'graduated' ? numeric : fields).map((f) => <option key={f.name}>{f.name}</option>)}
            </select>
          </Field>
        )}
        {s.mode === 'graduated' && (
          <>
            <Field label="Classes"><input type="number" min={2} max={12} value={nClasses} onChange={(e) => setN(Number(e.target.value))} /></Field>
            <Field label="Ramp"><select value={s.ramp ?? 'viridis'} onChange={(e) => set({ ramp: e.target.value })}>{cmaps.map((c) => <option key={c.name}>{c.name}</option>)}</select></Field>
          </>
        )}
        {(s.mode === 'categorized' || s.mode === 'graduated') && <button className="btn" disabled={!s.field || busy} onClick={classify} data-testid="classify">Classify</button>}
      </div>
      {s.mode === 'structural' && <StructuralStyleEditor s={s} set={set} fields={fields.map((f) => f.name)} />}
      {s.mode === 'fault' && <FaultStyleEditor s={s} set={set} fields={fields.map((f) => f.name)} />}
      {(ds.geometry_type ?? '').includes('Polygon') && (
        <div className="row gap">
          <Field label="Pattern from field (pattern names)" hint={`Values: ${PATTERNS.join(', ')}`}>
            <select value={s.patternField ?? ''} onChange={(e) => set({ patternField: e.target.value || undefined })}><option value="">— none / per category —</option>{fields.map((f) => <option key={f.name}>{f.name}</option>)}</select>
          </Field>
          <Field label="Pattern colour"><input type="color" value={s.patternColor ?? '#333333'} onChange={(e) => set({ patternColor: e.target.value })} /></Field>
        </div>
      )}
      <div className="row gap wrap">
        <Field label="Fill"><input type="color" value={s.fill} onChange={(e) => set({ fill: e.target.value })} /></Field>
        <Field label={`Fill opacity ${s.fillOpacity.toFixed(2)}`}><input type="range" min={0} max={1} step={0.05} value={s.fillOpacity} onChange={(e) => set({ fillOpacity: Number(e.target.value) })} /></Field>
        <Field label="Stroke"><input type="color" value={s.stroke} onChange={(e) => set({ stroke: e.target.value })} /></Field>
        <Field label="Stroke width"><input type="number" min={0} max={20} step={0.5} value={s.strokeWidth} onChange={(e) => set({ strokeWidth: Number(e.target.value) })} /></Field>
        <Field label="Point radius"><input type="number" min={1} max={30} step={0.5} value={s.pointRadius} onChange={(e) => set({ pointRadius: Number(e.target.value) })} /></Field>
      </div>
      <LabelEditor s={s} set={set} fields={fields.map((f) => ({ name: f.name, numeric: numeric.some((n) => n.name === f.name) }))} />
      {s.mode === 'categorized' && s.categories && (
        <div className="row gap">
          <button className="btn small" onClick={applyIcs} disabled={busy} data-testid="ics-colours"
            title="Colour categories whose value is an ICS chronostratigraphic unit (name in English or Portuguese, or CCGM notation) with the CGMW colour">
            ICS chart colours
          </button>
          {s.colorSource && <span className="small muted" data-testid="colour-source">{s.colorSource}</span>}
        </div>
      )}
      {s.mode === 'categorized' && s.categories && (
        <div className="legend-edit">
          {s.categories.map((c, i) => (
            <div key={i} className="legend-row">
              <input type="color" value={c.color} onChange={(e) => set({ categories: s.categories!.map((x, j) => (j === i ? { ...x, color: e.target.value } : x)) })} />
              {(ds.geometry_type ?? '').includes('Polygon') && (
                <select className="small" value={c.pattern ?? 'none'} onChange={(e) => set({ categories: s.categories!.map((x, j) => (j === i ? { ...x, pattern: e.target.value } : x)) })} title="Lithological pattern">
                  {PATTERNS.map((p) => <option key={p}>{p}</option>)}
                </select>
              )}
              <span>{c.label ?? String(c.value)}</span>
            </div>
          ))}
          <div className="legend-row muted"><span className="swatch" style={{ background: s.fill }} /> all other values</div>
        </div>
      )}
      {s.mode === 'graduated' && s.classes && (
        <div className="legend-edit">
          {s.classes.map((c, i) => (
            <div key={i} className="legend-row">
              <input type="color" value={c.color} onChange={(e) => set({ classes: s.classes!.map((x, j) => (j === i ? { ...x, color: e.target.value } : x)) })} />
              <span className="mono">{fmtNum(c.min)} – {fmtNum(c.max)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function LabelEditor({ s, set, fields }: { s: VectorStyle; set: (p: Partial<VectorStyle>) => void; fields: { name: string; numeric: boolean }[] }) {
  const l = s.label ?? DEFAULT_LABEL;
  const up = (p: Partial<LabelStyle>) => set({ label: { ...l, ...p } });
  const numericField = fields.find((f) => f.name === l.field)?.numeric ?? false;
  return (
    <fieldset className="plain geo-style" data-testid="label-editor">
      <div className="row gap wrap">
        <Field label="Labels from field">
          <select value={l.field} onChange={(e) => up({ field: e.target.value })} data-testid="label-field">
            <option value="">— no labels —</option>{fields.map((f) => <option key={f.name}>{f.name}</option>)}
          </select>
        </Field>
        {l.field && (
          <>
            <Field label="Size (px)"><input type="number" min={6} max={48} step={1} value={l.size} onChange={(e) => up({ size: Math.max(6, Math.min(48, Number(e.target.value) || 12)) })} data-testid="label-size" /></Field>
            <Field label="Colour"><input type="color" value={l.color} onChange={(e) => up({ color: e.target.value })} data-testid="label-color" /></Field>
            {numericField && (
              <Field label="Decimals"><input type="number" min={0} max={10} step={1} value={l.decimals ?? ''} placeholder="as stored"
                onChange={(e) => up({ decimals: e.target.value === '' ? null : Math.max(0, Math.min(10, Math.round(Number(e.target.value)))) })} data-testid="label-decimals" /></Field>
            )}
            <Field label="Only at scales above 1:" hint="empty = every scale"><input type="number" min={1} step={1000} value={l.maxScale ?? ''} placeholder="every scale"
              onChange={(e) => up({ maxScale: e.target.value === '' ? null : Math.max(1, Number(e.target.value)) })} data-testid="label-max-scale" /></Field>
          </>
        )}
      </div>
      {l.field && (
        <div className="row gap wrap">
          <label className="check small"><input type="checkbox" checked={l.halo} onChange={(e) => up({ halo: e.target.checked })} data-testid="label-halo" /> white halo</label>
          <label className="check small"><input type="checkbox" checked={l.allowOverlap} onChange={(e) => up({ allowOverlap: e.target.checked })} data-testid="label-overlap" /> draw overlapping labels</label>
          <span className="muted small">Overlapping labels are otherwise left out (symbols are never hidden). Polygons get one label per map tile they cross.</span>
        </div>
      )}
    </fieldset>
  );
}

function StructuralStyleEditor({ s, set, fields }: { s: VectorStyle; set: (p: Partial<VectorStyle>) => void; fields: string[] }) {
  const t = s.structural ?? { convention: 'dip_direction/dip' as const, azimuthField: '', inclinationField: '', color: '#1d2a33', size: 1, labels: true };
  const up = (p: Partial<typeof t>) => set({ structural: { ...t, ...p } });
  return (
    <div className="geo-style">
      <div className="row gap wrap">
        <Field label="Convention"><select value={t.convention} onChange={(e) => up({ convention: e.target.value as typeof t.convention })} data-testid="sym-convention">
          <option value="dip_direction/dip">dip direction / dip</option><option value="strike_rhr/dip">strike (RHR) / dip</option><option value="trend/plunge">trend / plunge (lines)</option></select></Field>
        <Field label={t.convention === 'dip_direction/dip' ? 'Dip direction field' : t.convention === 'strike_rhr/dip' ? 'Strike (RHR) field' : 'Trend field'}>
          <select value={t.azimuthField} onChange={(e) => up({ azimuthField: e.target.value })}><option value="">—</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
        <Field label={t.convention === 'trend/plunge' ? 'Plunge field' : 'Dip field'}>
          <select value={t.inclinationField} onChange={(e) => up({ inclinationField: e.target.value })}><option value="">—</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
        <Field label="Symbol by type field"><select value={t.typeField ?? ''} onChange={(e) => up({ typeField: e.target.value || undefined })}><option value="">— (bedding / lineation symbol) —</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
        {t.convention !== 'trend/plunge' && (
          <Field label="Facing field"><select value={t.facingField ?? ''} onChange={(e) => up({ facingField: e.target.value || undefined })} data-testid="sym-facing" title="Bedding records whose value is &quot;overturned&quot; get the overturned-bedding symbol">
            <option value="">— (no facing) —</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
        )}
      </div>
      <div className="row gap wrap">
        <Field label="Colour"><input type="color" value={t.color} onChange={(e) => up({ color: e.target.value })} /></Field>
        <Field label="Size"><input type="number" min={0.4} max={3} step={0.1} value={t.size} onChange={(e) => up({ size: Number(e.target.value) })} /></Field>
        <label className="check small"><input type="checkbox" checked={t.labels} onChange={(e) => up({ labels: e.target.checked })} /> show dip / plunge values</label>
      </div>
      <p className="muted small">Symbols rotate with the RHR strike (planes) or trend (lines), aligned to map north; dip 0 shows the horizontal symbol, dip 90 the vertical one; bedding with facing "overturned" gets the overturned-bedding symbol (hooked dip tick). Records with missing or out-of-range orientation are drawn as hollow circles, never hidden.</p>
    </div>
  );
}

function FaultStyleEditor({ s, set, fields }: { s: VectorStyle; set: (p: Partial<VectorStyle>) => void; fields: string[] }) {
  const t = s.fault ?? { color: '#c92a2a', width: 2 };
  const up = (p: Partial<typeof t>) => set({ fault: { ...t, ...p } });
  const sel = (label: string, key: 'typeField' | 'certaintyField' | 'sideField', hint?: string) => (
    <Field label={label} hint={hint}><select value={t[key] ?? ''} onChange={(e) => up({ [key]: e.target.value || undefined })}><option value="">—</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
  );
  return (
    <div className="geo-style">
      <div className="row gap wrap">
        {sel('Certainty field', 'certaintyField', 'observed solid · approximate long dash · inferred dash · concealed dotted')}
        {sel('Fault type field', 'typeField', 'normal: ticks · thrust/reverse: teeth')}
        {sel('Hanging-wall side field', 'sideField', "'left' or 'right' of the digitising direction (default right)")}
      </div>
      <div className="row gap"><Field label="Colour"><input type="color" value={t.color} onChange={(e) => up({ color: e.target.value })} /></Field>
        <Field label="Width"><input type="number" min={0.5} max={8} step={0.1} value={t.width} onChange={(e) => up({ width: Number(e.target.value) })} /></Field></div>
    </div>
  );
}

function RasterSymbology({ layer, ds }: { layer: LayerItem; ds: Dataset }) {
  const st = useStore();
  const r = layer.rasterStyle!;
  const set = (p: Partial<RasterStyle>) => st.updateLayer(layer.id, { rasterStyle: { ...r, ...p } });
  const cmaps = useColormaps();
  const count = ds.metadata.count ?? 1;
  const stats = ds.metadata.stats ?? [];
  const stat = (b: number) => stats.find((s) => s.band === b);
  const stretch = (kind: 'minmax' | 'p2p98') => {
    set({
      vmin: r.bands.map((b) => (kind === 'minmax' ? stat(b)?.min : stat(b)?.p2) ?? 0),
      vmax: r.bands.map((b) => (kind === 'minmax' ? stat(b)?.max : stat(b)?.p98) ?? 1),
    });
  };
  const [hist, setHist] = useState<{ counts: number[]; edges: number[] } | null>(null);
  useEffect(() => { api.histogram(ds.id, r.bands[0], 64).then(setHist).catch(() => setHist(null)); }, [ds.id, r.bands[0]]);
  const maxC = hist ? Math.max(...hist.counts, 1) : 1;

  return (
    <div>
      <div className="row gap wrap">
        <Field label="Render type">
          <select value={r.mode} onChange={(e) => {
            const mode = e.target.value as RasterStyle['mode'];
            const bands = mode === 'rgb' ? [1, Math.min(2, count), Math.min(3, count)] : [r.bands[0]];
            set({ mode, bands, vmin: bands.map((b) => stat(b)?.p2 ?? 0), vmax: bands.map((b) => stat(b)?.p98 ?? 1) });
          }}>
            <option value="pseudocolor">Single-band pseudocolor</option>
            <option value="rgb" disabled={count < 3}>Multiband RGB composite</option>
          </select>
        </Field>
        {r.mode === 'pseudocolor' ? (
          <>
            <Field label="Band"><select value={r.bands[0]} onChange={(e) => { const b = Number(e.target.value); set({ bands: [b], vmin: [stat(b)?.p2 ?? 0], vmax: [stat(b)?.p98 ?? 1] }); }}>
              {Array.from({ length: count }, (_, i) => <option key={i} value={i + 1}>Band {i + 1}{ds.metadata.descriptions?.[i] ? ` — ${ds.metadata.descriptions[i]}` : ''}</option>)}
            </select></Field>
            <Field label="Colour ramp"><select value={r.cmap} onChange={(e) => set({ cmap: e.target.value })} data-testid="cmap">{cmaps.map((c) => <option key={c.name}>{c.name}</option>)}</select></Field>
            <Field label="Min"><input type="number" value={r.vmin[0]} onChange={(e) => set({ vmin: [Number(e.target.value)] })} /></Field>
            <Field label="Max"><input type="number" value={r.vmax[0]} onChange={(e) => set({ vmax: [Number(e.target.value)] })} /></Field>
          </>
        ) : (
          ['R', 'G', 'B'].map((c, i) => (
            <Field key={c} label={`${c} band / min / max`}>
              <div className="row gap">
                <select value={r.bands[i]} onChange={(e) => { const b = r.bands.slice(); b[i] = Number(e.target.value); set({ bands: b }); }}>
                  {Array.from({ length: count }, (_, k) => <option key={k} value={k + 1}>{k + 1}</option>)}
                </select>
                <input type="number" value={r.vmin[i]} onChange={(e) => { const v = r.vmin.slice(); v[i] = Number(e.target.value); set({ vmin: v }); }} />
                <input type="number" value={r.vmax[i]} onChange={(e) => { const v = r.vmax.slice(); v[i] = Number(e.target.value); set({ vmax: v }); }} />
              </div>
            </Field>
          ))
        )}
        <Field label="Resampling (display)"><select value={r.resampling} onChange={(e) => set({ resampling: e.target.value as RasterStyle['resampling'] })}><option value="bilinear">bilinear</option><option value="nearest">nearest</option></select></Field>
      </div>
      <div className="row gap">
        <button className="btn" onClick={() => stretch('p2p98')}>Stretch 2–98 %</button>
        <button className="btn" onClick={() => stretch('minmax')}>Stretch min–max</button>
        {stats[0]?.approximate && <span className="muted small">Statistics computed on a decimated read (approximate).</span>}
      </div>
      {r.mode === 'pseudocolor' && (
        <div className="ramp-preview" style={{ background: `linear-gradient(90deg, ${(cmaps.find((c) => c.name === r.cmap)?.colors ?? ['#000', '#fff']).join(',')})` }} />
      )}
      {hist && (
        <div className="histogram" title="Band histogram">
          {hist.counts.map((c, i) => {
            const x0 = hist.edges[i];
            const inside = x0 >= r.vmin[0] && x0 <= r.vmax[0];
            return <i key={i} style={{ height: `${(c / maxC) * 100}%`, opacity: inside ? 1 : 0.35 }} title={`${fmtNum(x0)}–${fmtNum(hist.edges[i + 1])}: ${c}`} />;
          })}
          <div className="hist-axis mono small"><span>{fmtNum(hist.edges[0])}</span><span>{fmtNum(hist.edges[hist.edges.length - 1])}</span></div>
        </div>
      )}
    </div>
  );
}

function FilterTab({ layer, ds }: { layer: LayerItem; ds: Dataset }) {
  const st = useStore();
  const [f, setF] = useState<AttrFilter>(layer.filter ?? { field: ds.metadata.fields?.[0]?.name ?? '', op: 'eq', value: '' });
  return (
    <div>
      <p className="muted small">Filter which features are drawn. The same filter is applied in the attribute table.</p>
      <div className="row gap">
        <Field label="Field"><select value={f.field} onChange={(e) => setF({ ...f, field: e.target.value })}>{(ds.metadata.fields ?? []).map((x) => <option key={x.name}>{x.name}</option>)}</select></Field>
        <Field label="Operator"><select value={f.op} onChange={(e) => setF({ ...f, op: e.target.value as AttrFilter['op'] })}>
          {[['eq', '='], ['ne', '≠'], ['lt', '<'], ['le', '≤'], ['gt', '>'], ['ge', '≥'], ['contains', 'contains'], ['is_null', 'is null'], ['not_null', 'is not null']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select></Field>
        {f.op !== 'is_null' && f.op !== 'not_null' && <Field label="Value"><input value={f.value ?? ''} onChange={(e) => setF({ ...f, value: e.target.value })} data-testid="filter-value" /></Field>}
      </div>
      <div className="row gap">
        <button className="btn primary" onClick={() => st.updateLayer(layer.id, { filter: f })} data-testid="apply-filter">Apply filter</button>
        <button className="btn" onClick={() => st.updateLayer(layer.id, { filter: null })}>Clear filter</button>
        {layer.filter && <span className="muted small">Active: {layer.filter.field} {layer.filter.op} {layer.filter.value}</span>}
      </div>
    </div>
  );
}

function Metadata({ ds }: { ds: Dataset }) {
  const m = ds.metadata;
  const bn = ds.bounds_native?.map((v) => fmtNum(v, 3)).join(', ');
  const bw = ds.bounds_wgs84?.map((v) => v.toFixed(6)).join(', ');
  return (
    <div>
      <KV rows={[
        ['Dataset id', <code key="i">{ds.id}</code>],
        ['Type', `${ds.kind}${ds.geometry_type ? ` · ${ds.geometry_type}` : ''}`],
        ['Data status', ds.data_status],
        ['CRS', `${ds.crs.name ?? '—'} ${ds.crs.code ? `(${ds.crs.code})` : '(no EPSG code; full WKT preserved)'}`],
        ['CRS origin', ds.crs.origin === 'user_assigned' ? 'assigned by the user at import (source had no CRS)' : ds.crs.origin],
        ['Extent (native)', bn],
        ['Extent (WGS 84)', bw],
        ['Source file', ds.source_filename ?? 'derived by processing (see Provenance)'],
        ['Source format / layer', [ds.source_format, ds.source_layer].filter(Boolean).join(' / ')],
        ['Source SHA-256', ds.source_sha256 ? <code key="s" className="small">{ds.source_sha256}</code> : null],
        ['Imported', new Date(ds.created_at).toLocaleString()],
        ...(ds.kind === 'vector' ? [
          ['Features', fmtNum(ds.feature_count ?? 0)] as [string, string],
          ['Invalid geometries', String(m.validation?.invalid_count ?? 0)] as [string, string],
        ] : [
          ['Size (cols × rows × bands)', `${m.width} × ${m.height} × ${m.count}`] as [string, string],
          ['Pixel size', m.resolution?.map((v) => fmtNum(v)).join(' × ') + ` ${m.crs_units ?? ''}`] as [string, string],
          ['Data types', m.dtypes?.join(', ')] as [string, string | undefined],
          ['NoData', m.nodata?.map((v) => String(v)).join(', ')] as [string, string | undefined],
        ]),
      ]} />
      {ds.kind === 'vector' && (
        <>
          <h4>Fields</h4>
          <table className="grid small"><thead><tr><th>Name</th><th>Type</th><th>Source type</th></tr></thead>
            <tbody>{(m.fields ?? []).map((f) => <tr key={f.name}><td>{f.name}</td><td>{f.type}</td><td className="muted">{f.source_dtype ?? (f.added_by_user ? 'added by user' : '')}</td></tr>)}</tbody></table>
        </>
      )}
      {!!m.validation?.invalid?.length && (
        <>
          <h4>Geometry validation</h4>
          <ul className="small">{m.validation.invalid.slice(0, 20).map((v) => <li key={v.row}>Row {v.row}: {v.reason}</li>)}</ul>
        </>
      )}
      <details><summary>CRS WKT</summary><pre className="wkt">{ds.crs.wkt}</pre></details>
      <div className="row gap">
        {ds.source_filename && <button className="btn" onClick={() => downloadUrl(api.sourceUrl(ds.id))}>Download original file</button>}
      </div>
    </div>
  );
}

function Stats({ ds }: { ds: Dataset }) {
  const [s, setS] = useState<Record<string, unknown> | null>(null);
  useEffect(() => { api.stats(ds.id).then(setS).catch(() => setS(null)); }, [ds.id]);
  if (!s) return <p className="muted">Computing…</p>;
  if (ds.kind === 'raster') {
    const bands = (s.bands as Record<string, number | boolean>[]) ?? [];
    return (
      <table className="grid"><thead><tr><th>Band</th><th>Min</th><th>Max</th><th>Mean</th><th>Std</th><th>P2</th><th>P98</th><th>Valid px</th><th>NoData px</th></tr></thead>
        <tbody>{bands.map((b) => <tr key={String(b.band)}>{['band', 'min', 'max', 'mean', 'std', 'p2', 'p98', 'valid_count', 'nodata_count'].map((k) => <td key={k} className="mono">{fmtNum(b[k])}</td>)}</tr>)}</tbody></table>
    );
  }
  const fields = (s.fields as Record<string, number | string | null>[]) ?? [];
  return (
    <div>
      <KV rows={[['Features', fmtNum(s.feature_count)], ['Null geometries', fmtNum(s.null_geometries)], ['Invalid geometries', fmtNum(s.invalid_geometries)]]} />
      <table className="grid small" data-testid="stats-table"><thead><tr><th>Field</th><th>Type</th><th>Count</th><th>Min</th><th>Max</th><th>Mean</th><th>Std</th><th>Distinct</th><th>Nulls</th></tr></thead>
        <tbody>{fields.map((f) => <tr key={String(f.field)}><td>{f.field}</td><td>{f.type}</td>{['count', 'min', 'max', 'mean', 'std', 'distinct', 'null_count'].map((k) => <td key={k} className="mono">{fmtNum(f[k])}</td>)}</tr>)}</tbody></table>
    </div>
  );
}

export function RunCard({ r, names }: { r: Run; names?: Record<string, string> }) {
  const params = useMemo(() => Object.entries(r.parameters).filter(([k]) => k !== 'inputs'), [r.parameters]);
  return (
    <div className={`run-card ${r.status}`}>
      <div className="run-head">
        <strong>{r.operation}</strong> <span className="muted">v{r.operation_version}</span>
        <span className={`status-pill ${r.status}`}>{r.status}</span>
      </div>
      <div className="small muted">{new Date(r.created_at).toLocaleString()} · {r.software_version}</div>
      {r.message && <div className="small">{r.message}</div>}
      {!!params.length && <div className="small mono params">{params.map(([k, v]) => <span key={k}>{k}={JSON.stringify(v)}</span>)}</div>}
      {!!r.input_dataset_ids.length && <div className="small">Inputs: {r.input_dataset_ids.map((i) => names?.[i] ?? i.slice(0, 8)).join(', ')}</div>}
      {!!r.output_dataset_ids.length && <div className="small">Outputs: {r.output_dataset_ids.map((i) => names?.[i] ?? i.slice(0, 8)).join(', ')}</div>}
      {r.warnings.map((w, i) => <div key={i} className="small warn-text">⚠ {w}</div>)}
      {r.error && <details><summary className="err-text small">Error</summary><pre className="small">{r.error}</pre></details>}
      <details><summary className="small muted">Library versions</summary><div className="small mono">{Object.entries(r.library_versions).map(([k, v]) => `${k} ${v}`).join(' · ')}</div></details>
    </div>
  );
}

function Provenance({ ds }: { ds: Dataset }) {
  const [lin, setLin] = useState<Awaited<ReturnType<typeof api.lineage>> | null>(null);
  useEffect(() => { api.lineage(ds.id).then(setLin).catch(() => setLin(null)); }, [ds.id]);
  if (!lin) return <p className="muted">Loading…</p>;
  const names = Object.fromEntries(Object.entries(lin.datasets).map(([k, v]) => [k, v.name ?? k]));
  return (
    <div data-testid="provenance">
      <p className="muted small">How this dataset was produced, from the original import to the latest operation.</p>
      {lin.runs.slice().sort((a, b) => a.created_at.localeCompare(b.created_at)).map((r) => <RunCard key={r.id} r={r} names={names} />)}
      <button className="btn" onClick={() => downloadUrl(api.provenanceUrl(ds.id))}>Export provenance (JSON)</button>
    </div>
  );
}
