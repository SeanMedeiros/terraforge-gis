import { ChevronLeft, ChevronRight, Compass, Play, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import { flattenLayers, useStore } from '../store/store';
import { buildTour, type PanelKey, type TourAction, type TourStep } from '../utils/demoTour';

const DOCK: PanelKey[] = ['structural', 'boreholes', 'sections', 'geophysics', 'ert', 'seismic', 'geomodels', 'pointclouds', 'history'];

/** Guided tour of the SYNTHETIC demo project: one step per capability, each with a "Show me" action that turns on
 *  the right layers and opens the right panel or viewer. Steps whose data are missing are shown as unavailable. */
export function DemoTour() {
  const st = useStore();
  const steps = useMemo(
    () => buildTour(Object.values(st.datasets), st.layers, st.sections, st.layouts),
    [st.datasets, st.layers, st.sections, st.layouts],
  );
  const [i, setI] = useState(0);
  const cur: TourStep | undefined = steps[i];
  const run = (a: TourAction) => {
    const layers = flattenLayers(useStore.getState().layers);
    const idOf = (name: string) => layers.find((l) => l.name === name)?.id;
    for (const n of a.hide ?? []) { const id = idOf(n); if (id) st.updateLayer(id, { visible: false }); }
    for (const n of a.show ?? []) { const id = idOf(n); if (id) st.updateLayer(id, { visible: true }); }
    if (a.active) { const id = idOf(a.active); if (id) st.setActiveLayer(id); }
    if (a.zoomTo) { const b = st.datasets[a.zoomTo]?.bounds_wgs84; if (b) st.requestJump({ bounds: b }); }
    // one side panel at a time next to the tour, so that what the step opens is in view
    const panels = useStore.getState().panels;
    for (const k of DOCK) if (k !== a.panel && panels[k]) st.togglePanel(k, false);
    if (a.panel) st.togglePanel(a.panel, true);
    if (a.survey) st.focusGeophysics(a.survey);
    if (a.dialog) {
      const p = a.dialog.payload as { layerName?: string; tab?: string } | undefined;
      if (a.dialog.kind === 'layer-props' && p?.layerName) {
        const id = idOf(p.layerName);
        if (id) st.openDialog('layer-props', { layerId: id, tab: p.tab });
      } else st.openDialog(a.dialog.kind, a.dialog.payload);
    }
  };
  const go = (k: number) => setI(Math.max(0, Math.min(steps.length - 1, k)));
  return (
    <div className="panel side-panel tour-panel" data-testid="tour-panel">
      <div className="panel-head"><span><Compass size={14} /> Demo tour</span>
        <button className="icon-btn" onClick={() => st.togglePanel('tour', false)} title="Close (Help ▸ Demo tour reopens it)"><X size={14} /></button></div>
      <div className="panel-body">
        <p className="tour-synthetic small" data-testid="tour-synthetic">Every dataset in this project is <strong>synthetic</strong>, generated for the demonstration: not real observations.</p>
        <ol className="tour-list">
          {steps.map((s, k) => (
            <li key={s.id} className={`${k === i ? 'current' : ''} ${s.available ? '' : 'unavailable'}`}>
              <button className="link" onClick={() => go(k)} data-testid={`tour-step-${s.id}`}>{s.title}</button>
            </li>
          ))}
        </ol>
        {cur && (
          <div className="tour-card" data-testid="tour-card">
            <div className="small muted">Step {i + 1} of {steps.length}</div>
            <h4 data-testid="tour-title">{cur.title}</h4>
            <p className="small">{cur.text}</p>
            {cur.available
              ? <button className="btn primary" onClick={() => run(cur.action)} data-testid="tour-show"><Play size={13} /> Show me</button>
              : <p className="warn-text small" data-testid="tour-unavailable">Not in this copy of the demo (missing: {cur.missing.join(', ')}). Rebuild the demo from the start screen to get it.</p>}
            <div className="row gap tour-nav">
              <button className="btn" disabled={i === 0} onClick={() => go(i - 1)} data-testid="tour-prev"><ChevronLeft size={13} /> Previous</button>
              <button className="btn" disabled={i === steps.length - 1} onClick={() => go(i + 1)} data-testid="tour-next">Next <ChevronRight size={13} /></button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
