import { Download, FileImage, FileText, Loader2, Move, Plus, RefreshCw, RotateCcw, Trash2, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { LayoutAnnotation, LayoutAtlas, LayoutDoc } from '../api/types';
import { ELEMENT_LABEL, MIN_SIZE, annotationBox, clampRect, type ElementKey } from '../layout/compose';
import type { Rect } from '../layout/geometry';
import { niceScale, snapRect, type Guide } from '../layout/geometry';
import { MAX_ATLAS_PAGES, atlasPage, sortFeatures, type AtlasFeature } from '../layout/atlas';
import { frameRect } from '../layout/compose';
import { template } from '../layout/geometry';
import { atlasPdf, defaultSources, downloadPdf, exportPdf, exportPng, exportSvg, renderLayout, type RenderResult } from '../layout/render';
import { api } from '../api/client';
import { mapHolder } from '../map/mapHolder';
import { effectiveLayers, flattenLayers, newId, useStore } from '../store/store';
import { scaleDenominator } from '../utils/geo';
import { CrsPicker } from './CrsPicker';
import { Field } from './ui';

export function newLayout(): LayoutDoc {
  const st = useStore.getState();
  const m = mapHolder.current;
  const c = m ? m.getCenter() : { lng: st.view.center[0], lat: st.view.center[1] };
  // The live map is ~4x smaller than an A3 frame; start from the current view's scale, rounded
  const scale = niceScale(scaleDenominator(c.lat, st.view.zoom, 0.0254 / 96));
  return {
    id: newId(), name: `Layout ${st.layouts.length + 1}`,
    page: { size: 'A3', orientation: 'landscape' }, center: [c.lng, c.lat], scale,
    title: st.project?.name ?? 'Geological map', subtitle: '', author: '', organization: '', date: new Date().toISOString().slice(0, 10),
    notes: '', sources: defaultSources(),
    grid: { show: true, crs: st.project?.crs ?? 'EPSG:4326', interval: null },
    show: { legend: true, northArrow: true, scaleBar: true, crsInfo: true }, exportDpi: 300,
  };
}

export function LayoutComposer({ payload, onClose }: { payload?: { layoutId?: string }; onClose: () => void }) {
  const st = useStore();
  const existing = st.layouts.find((l) => l.id === payload?.layoutId);
  const [L, setL] = useState<LayoutDoc>(existing ?? newLayout());
  const [preview, setPreview] = useState<RenderResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [gridCrsOpen, setGridCrsOpen] = useState(false);
  const imgUrl = useRef<string | null>(null);
  const [src, setSrc] = useState<string | null>(null);
  const set = (p: Partial<LayoutDoc>) => setL((x) => ({ ...x, ...p }));

  /* ---------- atlas ---------- */
  const [atlasFeats, setAtlasFeats] = useState<AtlasFeature[] | null>(null);
  const [atlasIdx, setAtlasIdx] = useState(0);
  const atlasRef = useRef<{ feats: AtlasFeature[] | null; idx: number }>({ feats: null, idx: 0 });
  atlasRef.current = { feats: atlasFeats, idx: atlasIdx };
  const atlasOn = (doc: LayoutDoc) => !!(doc.atlas?.enabled && doc.atlas.layerId);
  const atlasDataset = (a?: LayoutAtlas) => flattenLayers(st.layers).find((l) => l.id === a?.layerId)?.datasetId ?? null;
  useEffect(() => {
    const ds = atlasOn(L) ? atlasDataset(L.atlas) : null;
    if (!ds) { setAtlasFeats(null); return; }
    let live = true;
    api.features(ds, { limit: MAX_ATLAS_PAGES + 1, geometry: true }).then((p) => {
      if (!live) return;
      if (p.total > MAX_ATLAS_PAGES) st.toast('warning', `The coverage layer has ${p.total} features; an atlas is limited to ${MAX_ATLAS_PAGES} pages (filter or split the layer).`);
      const fs = p.features.slice(0, MAX_ATLAS_PAGES).map((f) => ({ id: Number(f.id), properties: f.properties ?? {}, geometry: (f.geometry ?? null) as GeoJSON.Geometry | null }));
      setAtlasFeats(sortFeatures(fs, L.atlas?.sortField));
      setAtlasIdx(0);
    }).catch((e) => st.toast('error', `Atlas features not loaded: ${(e as Error).message}`));
    return () => { live = false; };
  }, [L.atlas?.enabled, L.atlas?.layerId, L.atlas?.sortField]); // eslint-disable-line react-hooks/exhaustive-deps
  /** The layout as drawn: the current atlas page when an atlas is on. */
  type Highlight = { geometry: GeoJSON.Geometry; dim: boolean } | null;
  const pageDoc = (doc: LayoutDoc, idx = atlasRef.current.idx): { doc: LayoutDoc; warning: string | null; highlight: Highlight } => {
    const fs = atlasRef.current.feats;
    if (!atlasOn(doc) || !fs || !fs.length) return { doc, warning: null, highlight: null };
    const i = Math.min(idx, fs.length - 1);
    const fr = frameRect(doc, template(doc.page.size, doc.page.orientation));
    const mode = doc.atlas!.highlight ?? 'outline';
    const highlight = mode !== 'none' && fs[i].geometry ? { geometry: fs[i].geometry!, dim: mode === 'dim' } : null;
    return { ...atlasPage(doc, doc.atlas!, fs[i], i + 1, fs.length, { w: fr.w, h: fr.h }), highlight };
  };
  useEffect(() => { if (atlasFeats) void refresh(); }, [atlasFeats, atlasIdx, L.atlas?.highlight, L.atlas?.scaleMode, L.atlas?.margin, L.atlas?.roundScale]); // eslint-disable-line react-hooks/exhaustive-deps
  const setAtlas = (p: Partial<LayoutAtlas>) => set({ atlas: { enabled: false, layerId: null, sortField: null, scaleMode: 'fit', margin: 10, roundScale: true, ...L.atlas, ...p } });

  const refresh = async (raw: LayoutDoc = L) => {
    setBusy('preview');
    try {
      const pd = pageDoc(raw);
      if (pd.warning) st.toast('warning', pd.warning);
      const r = await renderLayout(pd.doc, 110, 'png', { highlight: pd.highlight });
      setPreview(r);
      if (imgUrl.current) URL.revokeObjectURL(imgUrl.current);
      imgUrl.current = URL.createObjectURL(new Blob([r.svg], { type: 'image/svg+xml' }));
      setSrc(imgUrl.current);
      for (const w of r.warnings) st.toast('warning', w);
    } catch (e) { st.toast('error', `Preview failed: ${(e as Error).message}`); } finally { setBusy(null); }
  };
  useEffect(() => { void refresh(); return () => { if (imgUrl.current) URL.revokeObjectURL(imgUrl.current); }; }, []);

  const doExport = async (kind: 'pdf' | 'svg' | 'png') => {
    setBusy(kind);
    try {
      if (kind === 'pdf' && atlasOn(L) && atlasFeats?.length) {
        const pages = atlasFeats.map((_, i) => pageDoc(L, i));
        const { blob, warnings } = await atlasPdf(pages, L.exportDpi, (i, n) => setBusy(`pdf ${i}/${n}`));
        for (const w of [...new Set(warnings)].slice(0, 5)) st.toast('warning', w);
        downloadPdf(blob, `${L.name || L.title} atlas`);
        st.toast('success', `Atlas PDF exported (${pages.length} pages)`);
        return;
      }
      const pd = pageDoc(L);
      const r = await renderLayout(pd.doc, L.exportDpi, kind === 'pdf' ? 'jpeg' : 'png', { highlight: pd.highlight });
      for (const w of r.warnings) st.toast('warning', w);
      if (kind === 'svg') exportSvg(r.svg, L.name);
      else if (kind === 'png') await exportPng(r.svg, r.page, L.exportDpi, L.name);
      else await exportPdf(r.svg, L, r.page);
      st.toast('success', `${kind.toUpperCase()} exported (${r.effectiveDpi} dpi map frame)`);
    } catch (e) { st.toast('error', `Export failed: ${(e as Error).message}`); } finally { setBusy(null); }
  };

  /** Apply a layout change and re-render the preview (positions and annotations). */
  const commit = (next: LayoutDoc) => { setL(next); void refresh(next); };
  const [arrange, setArrange] = useState(true);
  const visible: Record<ElementKey, boolean> = {
    frame: true, title: true, legend: L.show.legend, info: true, northArrow: L.show.northArrow, scaleBar: L.show.scaleBar,
    inset: !!L.show.inset,
  };
  const addAnnotation = () => {
    const pg = preview?.page ?? { w: 420, h: 297 };
    const a: LayoutAnnotation = { id: newId(), text: 'New text', x: Math.round(pg.w / 2 - 15), y: Math.round(pg.h / 2), size: 10, bold: false, color: '#1d1d1d', rotate: 0 };
    commit({ ...L, annotations: [...(L.annotations ?? []), a] });
  };
  const setAnn = (id: string, patch: Partial<LayoutAnnotation>) => setL((x) => ({ ...x, annotations: (x.annotations ?? []).map((a) => (a.id === id ? { ...a, ...patch } : a)) }));

  const save = () => { st.saveLayout(L); st.toast('success', `Layout "${L.name}" stored in the project (save the project to persist)`); };

  return (
    <div className="composer" data-testid="layout-composer">
      <div className="composer-head">
        <strong>Layout composer</strong>
        <input className="composer-name" value={L.name} onChange={(e) => set({ name: e.target.value })} />
        <span className="sb-spacer" />
        <button className="btn" onClick={() => refresh()} disabled={!!busy} data-testid="layout-refresh">{busy === 'preview' ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />} Refresh preview</button>
        <button className="btn" onClick={() => doExport('pdf')} disabled={!!busy} data-testid="export-pdf">{busy?.startsWith('pdf') ? <Loader2 size={14} className="spin" /> : <FileText size={14} />} {busy?.startsWith('pdf ') ? busy.slice(4) : atlasOn(L) && atlasFeats?.length ? `PDF (${atlasFeats.length} pages)` : 'PDF'}</button>
        <button className="btn" onClick={() => doExport('svg')} disabled={!!busy} data-testid="export-svg">{busy === 'svg' ? <Loader2 size={14} className="spin" /> : <Download size={14} />} SVG</button>
        <button className="btn" onClick={() => doExport('png')} disabled={!!busy} data-testid="export-png">{busy === 'png' ? <Loader2 size={14} className="spin" /> : <FileImage size={14} />} PNG</button>
        <button className="btn primary" onClick={save} data-testid="layout-save">Store in project</button>
        <button className="icon-btn" onClick={onClose} title="Close"><X size={16} /></button>
      </div>
      <div className="composer-body">
        <div className="composer-form">
          <h4>Page</h4>
          <div className="row gap">
            <Field label="Size"><select value={L.page.size} onChange={(e) => set({ page: { ...L.page, size: e.target.value as LayoutDoc['page']['size'] } })} data-testid="page-size">{['A4', 'A3', 'A2', 'A1', 'Letter'].map((s) => <option key={s}>{s}</option>)}</select></Field>
            <Field label="Orientation"><select value={L.page.orientation} onChange={(e) => set({ page: { ...L.page, orientation: e.target.value as 'landscape' | 'portrait' } })}><option>landscape</option><option>portrait</option></select></Field>
            <Field label="Export DPI"><select value={L.exportDpi} onChange={(e) => set({ exportDpi: Number(e.target.value) })}>{[150, 200, 300, 400, 600].map((d) => <option key={d} value={d}>{d}</option>)}</select></Field>
          </div>
          <h4>Map frame</h4>
          <div className="row gap">
            <Field label="Scale 1:" hint="Exact at the map centre"><input type="number" min={100} value={L.scale} onChange={(e) => set({ scale: Number(e.target.value) })} data-testid="layout-scale" /></Field>
            <button className="btn" onClick={() => {
              const m = mapHolder.current;
              if (!m) return;
              const c = m.getCenter();
              set({ center: [c.lng, c.lat] });
            }} title="Use the centre of the main map">Use map centre</button>
          </div>
          <div className="small muted">Centre {L.center[1].toFixed(5)}, {L.center[0].toFixed(5)} · north up</div>
          <h4>Atlas</h4>
          <label className="check small"><input type="checkbox" checked={!!L.atlas?.enabled} onChange={(e) => setAtlas({ enabled: e.target.checked })} data-testid="atlas-enable" /> One page per feature of a coverage layer</label>
          {L.atlas?.enabled && (() => {
            const a = L.atlas;
            const vec = flattenLayers(st.layers).filter((l) => l.kind === 'vector' && l.datasetId);
            const ds = atlasDataset(a);
            const fields = ds ? (st.datasets[ds]?.metadata.fields ?? []).map((f) => f.name) : [];
            const n = atlasFeats?.length ?? 0;
            const cur = n ? pageDoc(L).doc : null;
            return (
              <div data-testid="atlas-settings">
                <div className="row gap wrap">
                  <Field label="Coverage layer"><select value={a.layerId ?? ''} onChange={(e) => setAtlas({ layerId: e.target.value || null, sortField: null })} data-testid="atlas-layer">
                    <option value="">— choose —</option>{vec.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select></Field>
                  <Field label="Page order"><select value={a.sortField ?? ''} onChange={(e) => setAtlas({ sortField: e.target.value || null })} data-testid="atlas-sort">
                    <option value="">feature id</option>{fields.map((f) => <option key={f}>{f}</option>)}</select></Field>
                </div>
                <div className="row gap wrap">
                  <Field label="Scale"><select value={a.scaleMode} onChange={(e) => setAtlas({ scaleMode: e.target.value as LayoutAtlas['scaleMode'] })} data-testid="atlas-scale-mode">
                    <option value="fit">fit each feature</option><option value="fixed">layout scale (1:{L.scale})</option></select></Field>
                  {a.scaleMode === 'fit' && (
                    <>
                      <Field label="Margin %"><input type="number" min={0} max={200} value={a.margin} onChange={(e) => setAtlas({ margin: Math.max(0, Math.min(200, Number(e.target.value) || 0)) })} data-testid="atlas-margin" /></Field>
                      <label className="check small"><input type="checkbox" checked={a.roundScale} onChange={(e) => setAtlas({ roundScale: e.target.checked })} data-testid="atlas-round" /> round the scale up</label>
                    </>
                  )}
                  <Field label="Page feature"><select value={a.highlight ?? 'outline'} onChange={(e) => setAtlas({ highlight: e.target.value as LayoutAtlas['highlight'] })} data-testid="atlas-highlight">
                    <option value="outline">outlined</option><option value="dim">outlined, rest lightened</option><option value="none">not marked</option></select></Field>
                </div>
                {a.layerId && (
                  <div className="row gap" data-testid="atlas-nav">
                    <button className="btn small" disabled={atlasIdx <= 0 || !!busy} onClick={() => setAtlasIdx(atlasIdx - 1)} data-testid="atlas-prev">◀</button>
                    <span className="small" data-testid="atlas-page">{n ? `Page ${atlasIdx + 1} of ${n}` : 'Loading features…'}{cur ? ` · 1:${cur.scale}` : ''}</span>
                    <button className="btn small" disabled={atlasIdx >= n - 1 || !!busy} onClick={() => setAtlasIdx(atlasIdx + 1)} data-testid="atlas-next">▶</button>
                  </div>
                )}
                <p className="muted small">Each page is centred on its feature. Write <code>{'{field}'}</code> in the title, subtitle or notes for the feature's value, and <code>{'{page}'}</code>, <code>{'{pages}'}</code> for the page numbers. PDF export writes all pages in one file; SVG and PNG export the page shown. At most {MAX_ATLAS_PAGES} pages.</p>
              </div>
            );
          })()}
          <h4>Text</h4>
          <Field label="Title"><input value={L.title} onChange={(e) => set({ title: e.target.value })} data-testid="layout-title" /></Field>
          <Field label="Subtitle"><input value={L.subtitle} onChange={(e) => set({ subtitle: e.target.value })} /></Field>
          <div className="row gap">
            <Field label="Author"><input value={L.author} onChange={(e) => set({ author: e.target.value })} data-testid="layout-author" /></Field>
            <Field label="Organization"><input value={L.organization} onChange={(e) => set({ organization: e.target.value })} /></Field>
            <Field label="Date"><input value={L.date} onChange={(e) => set({ date: e.target.value })} /></Field>
          </div>
          <Field label="Data sources" hint="Pre-filled from the visible layers"><textarea rows={3} value={L.sources} onChange={(e) => set({ sources: e.target.value })} /></Field>
          <Field label="Notes"><textarea rows={2} value={L.notes} onChange={(e) => set({ notes: e.target.value })} /></Field>
          <h4>Arrangement</h4>
          <div className="row gap wrap">
            <label className="check small"><input type="checkbox" checked={arrange} onChange={(e) => setArrange(e.target.checked)} data-testid="layout-arrange" /> <Move size={13} /> move and resize elements on the page</label>
            <button className="btn small" disabled={!L.items || !Object.keys(L.items).length} onClick={() => commit({ ...L, items: {} })} data-testid="layout-reset-positions"><RotateCcw size={13} /> Automatic arrangement</button>
          </div>
          <p className="muted small">Drag a box to move it and its corner to resize it (1 mm steps). Resizing the map frame changes the area shown; the scale stays 1:{L.scale}.</p>
          <h4>Text annotations</h4>
          {(L.annotations ?? []).map((a) => (
            <div key={a.id} className="annot-row" data-testid={`annot-${a.id}`}>
              <textarea rows={2} value={a.text} onChange={(e) => setAnn(a.id, { text: e.target.value })} data-testid="annot-text" />
              <div className="row gap wrap small">
                <label>pt <input type="number" min={4} max={72} value={a.size} onChange={(e) => setAnn(a.id, { size: Number(e.target.value) || 10 })} style={{ width: 52 }} /></label>
                <label>rotation ° <input type="number" min={-180} max={180} value={a.rotate} onChange={(e) => setAnn(a.id, { rotate: Number(e.target.value) || 0 })} style={{ width: 56 }} /></label>
                <label className="check"><input type="checkbox" checked={a.bold} onChange={(e) => setAnn(a.id, { bold: e.target.checked })} /> bold</label>
                <input type="color" value={a.color} onChange={(e) => setAnn(a.id, { color: e.target.value })} />
                <button className="icon-btn" title="Delete annotation" onClick={() => commit({ ...L, annotations: (L.annotations ?? []).filter((x) => x.id !== a.id) })}><Trash2 size={13} /></button>
              </div>
            </div>
          ))}
          <button className="btn small" onClick={addAnnotation} data-testid="annot-add"><Plus size={13} /> Add text</button>
          <h4>Elements</h4>
          <div className="checks small">
            {(['legend', 'northArrow', 'scaleBar', 'crsInfo'] as const).map((k) => (
              <label key={k} className="check"><input type="checkbox" checked={L.show[k]} onChange={(e) => set({ show: { ...L.show, [k]: e.target.checked } })} /> {({ legend: 'Legend (visible layers)', northArrow: 'North arrow', scaleBar: 'Scale bar', crsInfo: 'Scale, CRS and grid information' })[k]}</label>
            ))}
            <label className="check"><input type="checkbox" checked={L.grid.show} onChange={(e) => set({ grid: { ...L.grid, show: e.target.checked } })} data-testid="grid-show" /> Coordinate grid</label>
            <label className="check"><input type="checkbox" checked={!!L.show.inset} onChange={(e) => set({ show: { ...L.show, inset: e.target.checked } })} data-testid="inset-show" /> Location map (inset)</label>
          </div>
          {L.show.inset && (
            <>
              <Field label="Location map scale 1: (empty = automatic)" hint="At a smaller scale than the frame; the frame's extent is outlined in red">
                <input type="number" min={100} value={L.inset?.scale ?? ''} onChange={(e) => set({ inset: { ...L.inset, scale: e.target.value ? Number(e.target.value) : null } })} data-testid="inset-scale" />
              </Field>
              <div className="checks small" data-testid="inset-layers">
                <label className="check"><input type="checkbox" checked={!L.inset?.layerIds} data-testid="inset-same-layers"
                  onChange={(e) => set({ inset: { scale: L.inset?.scale ?? null, layerIds: e.target.checked ? null : effectiveLayers(st.layers).filter((l) => l.effectiveVisible).map((l) => l.id) } })} /> Location map: same layers as the map frame</label>
                {L.inset?.layerIds && flattenLayers(st.layers).map((l) => (
                  <label key={l.id} className="check"><input type="checkbox" checked={L.inset!.layerIds!.includes(l.id)} data-testid={`inset-layer-${l.name}`}
                    onChange={(e) => set({ inset: { scale: L.inset?.scale ?? null, layerIds: e.target.checked ? [...L.inset!.layerIds!, l.id] : L.inset!.layerIds!.filter((x) => x !== l.id) } })} /> {l.name}</label>
                ))}
                {L.inset?.layerIds && <span className="muted">Drawn whatever their visibility in the main map, in the main draw order; not listed in the legend.</span>}
              </div>
            </>
          )}
          {L.grid.show && (
            <div className="row gap">
              <Field label="Grid CRS"><button className="btn" onClick={() => setGridCrsOpen(!gridCrsOpen)}>{L.grid.crs}</button></Field>
              <Field label="Interval (CRS units, empty = auto)"><input type="number" value={L.grid.interval ?? ''} onChange={(e) => set({ grid: { ...L.grid, interval: e.target.value ? Number(e.target.value) : null } })} /></Field>
            </div>
          )}
          {gridCrsOpen && <CrsPicker value={L.grid.crs} onChange={(c) => { set({ grid: { ...L.grid, crs: c } }); setGridCrsOpen(false); }} />}
          <p className="muted small">The preview uses a lower resolution; exports render the map frame at the selected DPI. Layer visibility and styles are taken from the current map.</p>
          {!!st.layouts.length && (
            <>
              <h4>Stored layouts</h4>
              {st.layouts.map((x) => (
                <div key={x.id} className="bookmark-row">
                  <button className="link" onClick={() => { setL(x); }}>{x.name}</button>
                  <span className="muted small">{x.page.size} {x.page.orientation} · 1:{x.scale}</span>
                  <button className="icon-btn" onClick={() => st.removeLayout(x.id)}><Trash2 size={13} /></button>
                </div>
              ))}
            </>
          )}
        </div>
        <div className="composer-preview">
          {busy === 'preview' && !src && <div className="muted"><Loader2 className="spin" size={18} /> Rendering…</div>}
          {src && preview && (
            <div className="composer-page" style={{ aspectRatio: `${preview.page.w} / ${preview.page.h}` }}>
              <img src={src} alt="Layout preview" data-testid="layout-preview" />
              {arrange && (
                <ArrangeOverlay page={preview.page} rects={preview.rects} visible={visible} annotations={L.annotations ?? []}
                  onRect={(k, r) => commit({ ...L, items: { ...(L.items ?? {}), [k]: r } })}
                  onAnnotation={(id, x, y) => commit({ ...L, annotations: (L.annotations ?? []).map((a) => (a.id === id ? { ...a, x, y } : a)) })} />
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

type Drag = { key: string; mode: 'move' | 'resize'; start: [number, number]; orig: Rect; cur: Rect; guides: Guide[] } | null;

/** Boxes over the preview, in page millimetres scaled to the preview's width. */
function ArrangeOverlay({ page, rects, visible, annotations, onRect, onAnnotation }: {
  page: { w: number; h: number }; rects: Record<ElementKey, Rect>; visible: Record<ElementKey, boolean>; annotations: LayoutAnnotation[];
  onRect: (k: ElementKey, r: Rect) => void; onAnnotation: (id: string, x: number, y: number) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<Drag>(null);
  const k = () => (ref.current?.clientWidth ?? 1) / page.w; // px per mm
  const begin = (e: React.PointerEvent, key: string, mode: 'move' | 'resize', orig: Rect) => {
    e.preventDefault();
    e.stopPropagation();
    (e.target as Element).setPointerCapture(e.pointerId);
    setDrag({ key, mode, start: [e.clientX, e.clientY], orig, cur: orig, guides: [] });
  };
  const move = (e: React.PointerEvent) => {
    if (!drag) return;
    const s = k();
    const dx = Math.round((e.clientX - drag.start[0]) / s);
    const dy = Math.round((e.clientY - drag.start[1]) / s);
    const o = drag.orig;
    const raw = drag.mode === 'move' ? { ...o, x: o.x + dx, y: o.y + dy } : { ...o, w: o.w + dx, h: o.h + dy };
    const min = (MIN_SIZE as Record<string, [number, number]>)[drag.key] ?? [3, 3];
    // Alignment guides: snap to the edges and centres of the other elements and of the page (2 mm), unless Alt is held
    const others = (Object.keys(rects) as ElementKey[]).filter((key) => visible[key] && key !== drag.key).map((key) => rects[key]);
    const snapped = e.altKey ? { rect: raw, guides: [] } : snapRect(raw, others, page, drag.mode);
    setDrag({ ...drag, cur: clampRect(snapped.rect, page, min), guides: snapped.guides });
  };
  const end = () => {
    if (!drag) return;
    // Snapped positions are kept to 0.1 mm (aligned edges may fall between whole millimetres); free moves to 1 mm
    const q = (v: number) => (drag.guides.length ? Math.round(v * 10) / 10 : Math.round(v));
    const r = { x: q(drag.cur.x), y: q(drag.cur.y), w: q(drag.cur.w), h: q(drag.cur.h) };
    const moved = JSON.stringify(r) !== JSON.stringify(drag.orig);
    if (moved) {
      if (drag.key.startsWith('annot:')) onAnnotation(drag.key.slice(6), r.x, r.y);
      else onRect(drag.key as ElementKey, r);
    }
    setDrag(null);
  };
  const box = (key: string, r: Rect, label: string, resizable: boolean) => {
    const cur = drag?.key === key ? drag.cur : r;
    const s = k();
    return (
      <div key={key} className={`arrange-box${drag?.key === key ? ' active' : ''}`} data-testid={`arrange-${key}`} title={label}
        style={{ left: cur.x * s, top: cur.y * s, width: cur.w * s, height: cur.h * s }}
        onPointerDown={(e) => begin(e, key, 'move', r)}>
        <span className="arrange-label">{label}{drag?.key === key ? ` · ${Math.round(cur.x)}, ${Math.round(cur.y)} mm${resizable ? ` · ${Math.round(cur.w)}×${Math.round(cur.h)}` : ''}` : ''}</span>
        {resizable && <span className="arrange-handle" data-testid={`arrange-${key}-resize`} onPointerDown={(e) => begin(e, key, 'resize', r)} />}
      </div>
    );
  };
  return (
    <div ref={ref} className="arrange-overlay" onPointerMove={move} onPointerUp={end} onPointerCancel={end} data-testid="arrange-overlay">
      {(Object.keys(rects) as ElementKey[]).filter((key) => visible[key]).map((key) => box(key, rects[key], ELEMENT_LABEL[key], true))}
      {annotations.map((a) => box(`annot:${a.id}`, annotationBox(a), 'Text', false))}
      {drag?.guides.map((g, i) => (
        <div key={i} className={`arrange-guide ${g.axis}`} data-testid="arrange-guide"
          style={g.axis === 'x' ? { left: g.at * k(), top: 0, bottom: 0 } : { top: g.at * k(), left: 0, right: 0 }} />
      ))}
    </div>
  );
}
