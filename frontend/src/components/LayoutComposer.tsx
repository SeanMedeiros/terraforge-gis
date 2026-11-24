import { Download, FileImage, FileText, Loader2, RefreshCw, Trash2, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { LayoutDoc } from '../api/types';
import { niceScale } from '../layout/geometry';
import { defaultSources, exportPdf, exportPng, exportSvg, renderLayout, type RenderResult } from '../layout/render';
import { mapHolder } from '../map/mapHolder';
import { newId, useStore } from '../store/store';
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

  const refresh = async () => {
    setBusy('preview');
    try {
      const r = await renderLayout(L, 110);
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
      const r = await renderLayout(L, L.exportDpi, kind === 'pdf' ? 'jpeg' : 'png');
      for (const w of r.warnings) st.toast('warning', w);
      if (kind === 'svg') exportSvg(r.svg, L.name);
      else if (kind === 'png') await exportPng(r.svg, r.page, L.exportDpi, L.name);
      else await exportPdf(r.svg, L, r.page);
      st.toast('success', `${kind.toUpperCase()} exported (${r.effectiveDpi} dpi map frame)`);
    } catch (e) { st.toast('error', `Export failed: ${(e as Error).message}`); } finally { setBusy(null); }
  };

  const save = () => { st.saveLayout(L); st.toast('success', `Layout "${L.name}" stored in the project (save the project to persist)`); };

  return (
    <div className="composer" data-testid="layout-composer">
      <div className="composer-head">
        <strong>Layout composer</strong>
        <input className="composer-name" value={L.name} onChange={(e) => set({ name: e.target.value })} />
        <span className="sb-spacer" />
        <button className="btn" onClick={refresh} disabled={!!busy} data-testid="layout-refresh">{busy === 'preview' ? <Loader2 size={14} className="spin" /> : <RefreshCw size={14} />} Refresh preview</button>
        <button className="btn" onClick={() => doExport('pdf')} disabled={!!busy} data-testid="export-pdf">{busy === 'pdf' ? <Loader2 size={14} className="spin" /> : <FileText size={14} />} PDF</button>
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
          <h4>Elements</h4>
          <div className="checks small">
            {(['legend', 'northArrow', 'scaleBar', 'crsInfo'] as const).map((k) => (
              <label key={k} className="check"><input type="checkbox" checked={L.show[k]} onChange={(e) => set({ show: { ...L.show, [k]: e.target.checked } })} /> {({ legend: 'Legend (visible layers)', northArrow: 'North arrow', scaleBar: 'Scale bar', crsInfo: 'Scale, CRS and grid information' })[k]}</label>
            ))}
            <label className="check"><input type="checkbox" checked={L.grid.show} onChange={(e) => set({ grid: { ...L.grid, show: e.target.checked } })} data-testid="grid-show" /> Coordinate grid</label>
          </div>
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
          {src && <img src={src} alt="Layout preview" data-testid="layout-preview" style={{ aspectRatio: `${preview?.page.w} / ${preview?.page.h}` }} />}
        </div>
      </div>
    </div>
  );
}
