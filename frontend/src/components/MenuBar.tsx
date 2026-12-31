import { useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import { extentHistory } from '../map/mapHolder';
import { activeLayer, saveProject, startEditing, stopEditing, zoomToFullExtent } from '../store/projectActions';
import { MAX_MAP_VIEWS, useStore } from '../store/store';
import { UserMenu } from './Auth';
import { downloadUrl } from './ui';
import { isDemoProject } from '../utils/demoTour';

interface Item { label: string; action?: () => void; shortcut?: string; disabled?: boolean; reason?: string; sep?: boolean; testId?: string }

export function MenuBar() {
  const [open, setOpen] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const st = useStore();
  const project = st.project!;
  const act = activeLayer();
  const close = () => setOpen(null);

  useEffect(() => {
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(null); };
    window.addEventListener('mousedown', h);
    return () => window.removeEventListener('mousedown', h);
  }, []);

  const menus: Record<string, Item[]> = {
    Project: [
      { label: 'Save', shortcut: 'Ctrl+S', action: saveProject, testId: 'menu-save' },
      { label: 'Save as copy…', action: async () => {
        const p = await api.duplicateProject(project.id);
        st.toast('success', `Created "${p.name}"`);
      } },
      { label: 'Project properties…', action: () => st.openDialog('project-props') },
      { label: 'Validate project', action: () => st.openDialog('validate') },
      { sep: true, label: '' },
      { label: 'Export project file (.tfproj.json)', action: () => downloadUrl(api.projectExportUrl(project.id)) },
      { sep: true, label: '' },
      { label: 'Close project', action: () => {
        if (st.dirty && !confirm('Close without saving? Unsaved changes remain recoverable from autosave.')) return;
        st.closeProject();
      } },
    ],
    Layer: [
      { label: 'Add data (import)…', shortcut: 'Ctrl+I', action: () => st.openDialog('import'), testId: 'menu-import' },
      { label: 'Connect to OGC / STAC service (WMS, WMTS, WFS, OGC API, STAC)…', action: () => st.openDialog('ogc'), testId: 'menu-ogc' },
      { label: 'Add XYZ / WMS layer by URL…', action: () => st.openDialog('service') },
      { label: 'Add group', action: () => st.addGroup('New group') },
      { sep: true, label: '' },
      { label: 'Layer properties…', disabled: !act, reason: 'Select a layer', action: () => act && st.openDialog('layer-props', { layerId: act.id }) },
      { label: 'Open attribute table', disabled: act?.kind !== 'vector', reason: 'Select a vector layer', action: () => act && st.togglePanel('attributes', act.id) },
      { label: 'Export layer…', disabled: !act?.datasetId, reason: 'Select a data layer', action: () => act && st.openDialog('export', { layerId: act.id }) },
      { sep: true, label: '' },
      { label: st.edit ? 'Stop editing' : 'Start editing', disabled: !st.edit && act?.kind !== 'vector', reason: 'Select a vector layer',
        action: () => (st.edit ? stopEditing() : act && startEditing(act)) },
    ],
    View: [
      { label: 'Zoom to full extent', action: zoomToFullExtent },
      { label: 'Previous extent', action: () => extentHistory.go(-1) },
      { label: 'Next extent', action: () => extentHistory.go(1) },
      { sep: true, label: '' },
      { label: 'Add map view', action: () => st.addMapView(), disabled: st.mapViews.length >= MAX_MAP_VIEWS, reason: `At most ${MAX_MAP_VIEWS} additional map views`, testId: 'menu-add-map-view' },
      { sep: true, label: '' },
      { label: `${st.panels.bookmarks ? 'Hide' : 'Show'} bookmarks`, action: () => st.togglePanel('bookmarks') },
      { label: `${st.panels.processing ? 'Hide' : 'Show'} processing toolbox`, action: () => st.togglePanel('processing') },
      { label: `${st.panels.history ? 'Hide' : 'Show'} processing history`, action: () => st.togglePanel('history') },
    ],
    Tools: [
      { label: 'Identify features', action: () => st.setTool('identify') },
      { label: 'Measure distance', action: () => st.setTool('measure-line') },
      { label: 'Measure area', action: () => st.setTool('measure-area') },
      { label: 'Select features', action: () => st.setTool('select') },
      { label: 'Point clouds (LAS/LAZ): 3-D view, ground, DTM/DSM', action: () => st.togglePanel('pointclouds', true), testId: 'menu-pc-panel' },
      { sep: true, label: '' },
      { label: 'Coordinate transformation…', action: () => st.openDialog('transform') },
      { label: 'Coordinate display settings…', action: () => st.openDialog('coord-settings') },
    ],
    Drillholes: [
      { label: 'Import drillholes (collar / survey / intervals)…', action: () => st.openDialog('bh-import'), testId: 'menu-bh-import' },
      { label: 'Drillhole panel (holes, logs, validation)', action: () => st.togglePanel('boreholes', true), testId: 'menu-bh-panel' },
      { label: 'Import downhole logs (LAS / DLIS)…', disabled: !Object.values(st.datasets).some((d) => d.kind === 'boreholes'), reason: 'Import a drillhole dataset first', action: () => st.openDialog('las-import', null), testId: 'menu-las-import' },
      { sep: true, label: '' },
      { label: 'New cross-section (draw line on map)', action: () => { st.togglePanel('sections', true); st.setTool('section-line'); }, testId: 'menu-section-new' },
      { label: 'Cross-sections panel', action: () => st.togglePanel('sections', true), testId: 'menu-sections' },
    ],
    Layout: [
      { label: 'New map layout…', action: () => st.openDialog('layout'), testId: 'menu-new-layout' },
      ...st.layouts.map((l) => ({ label: `Open “${l.name}”`, action: () => st.openDialog('layout', { layoutId: l.id }) })),
    ],
    Geology: [
      { label: 'New geological layer…', action: () => st.openDialog('new-geo-layer'), testId: 'menu-new-geo-layer' },
      { label: 'Structural analysis (stereonet, rose)', action: () => st.togglePanel('structural', true), testId: 'menu-structural' },
      { label: 'Orientation converter…', action: () => st.openDialog('orientation'), testId: 'menu-orientation' },
      { sep: true, label: '' },
      { label: '3-D geological model builder…', action: () => st.openDialog('gm-builder', null), testId: 'menu-gm-builder' },
      { label: '3-D models (view, export, recompute)', action: () => st.togglePanel('geomodels', true), testId: 'menu-gm-panel' },
      { sep: true, label: '' },
      { label: 'Schema & QC of active layer…', disabled: act?.kind !== 'vector', reason: 'Select a vector layer', action: () => act && st.openDialog('layer-props', { layerId: act.id, tab: 'geology' }) },
    ],
    Geophysics: [
      { label: 'Import survey points / stations (CSV/XYZ)…', action: () => st.openDialog('import'), testId: 'menu-geo-import' },
      { label: 'Geophysics panel (magnetics, gravity, radiometrics, electromagnetics: metadata, QC, products, gridding)', action: () => st.togglePanel('geophysics', true), testId: 'menu-geo-panel' },
      { label: 'Potential-field operators (processing toolbox)', action: () => st.togglePanel('processing', true) },
      { label: 'Process gamma-ray spectra (NASVD, stripping, K / eU / eTh)…', action: () => st.openDialog('gamma-process', null), testId: 'menu-gamma' },
      { sep: true, label: '' },
      { label: 'Import resistivity / IP line (.ohm/.dat)…', action: () => st.openDialog('ert-import', null), testId: 'menu-ert-import' },
      { label: 'Resistivity / IP panel (QC, pseudosection, inversion)', action: () => st.togglePanel('ert', true), testId: 'menu-ert-panel' },
      { sep: true, label: '' },
      { label: 'Import 2-D seismic line (SEG-Y)…', action: () => st.openDialog('seis-import', null), testId: 'menu-seis-import' },
      { label: 'Seismic panel (section display, spectrum, band-pass/AGC)', action: () => st.togglePanel('seismic', true), testId: 'menu-seis-panel' },
    ],
    Processing: [
      { label: 'Toolbox', action: () => st.togglePanel('processing', true) },
      { label: 'History & provenance', action: () => st.togglePanel('history', true) },
      { sep: true, label: '' },
      { label: 'Raster calculator…', action: () => st.openOperation('raster.calculator'), testId: 'menu-op-calculator' },
      { label: 'Clip raster by polygons…', action: () => st.openOperation('raster.clip'), testId: 'menu-op-clip' },
      { label: 'Resample raster…', action: () => st.openOperation('raster.resample'), testId: 'menu-op-resample' },
      { label: 'Contours…', action: () => st.openOperation('raster.contours'), testId: 'menu-op-contours' },
      { label: 'Zonal statistics…', action: () => st.openOperation('raster.zonal_stats'), testId: 'menu-op-zonal' },
      { label: 'Focal (neighbourhood) statistics…', action: () => st.openOperation('raster.focal_stats'), testId: 'menu-op-focal' },
      { label: 'Polygonise (raster to polygons)…', action: () => st.openOperation('raster.polygonise'), testId: 'menu-op-polygonise' },
      { label: 'Mosaic rasters…', action: () => st.openOperation('raster.mosaic'), testId: 'menu-op-mosaic' },
      { label: 'Histogram matching…', action: () => st.openOperation('raster.histogram_match'), testId: 'menu-op-histmatch' },
      { label: 'Viewshed…', action: () => st.openOperation('raster.viewshed'), testId: 'menu-op-viewshed' },
    ],
    Help: [
      { label: 'Demo tour', action: () => st.togglePanel('tour', true), testId: 'menu-demo-tour', disabled: !isDemoProject(project.name),
        reason: 'The tour belongs to the demo project: open it from the start screen (Demo project).' },
      { label: 'About TerraForge GIS', action: () => st.openDialog('about') },
      { label: 'API documentation (OpenAPI)', action: () => window.open('/api/docs', '_blank') },
    ],
  };

  return (
    <div className="menubar" ref={ref}>
      <span className="brand">TerraForge</span>
      {Object.entries(menus).map(([name, items]) => (
        <div key={name} className="menu">
          <button className={`menu-btn ${open === name ? 'open' : ''}`} onClick={() => setOpen(open === name ? null : name)} onMouseEnter={() => open && setOpen(name)} data-testid={`menu-${name.toLowerCase()}`}>{name}</button>
          {open === name && (
            <div className="menu-drop">
              {items.map((it, i) => it.sep ? <div key={i} className="menu-sep" /> : (
                <button key={it.label} className="menu-item" disabled={it.disabled} title={it.disabled ? it.reason : undefined}
                  data-testid={it.testId} onClick={() => { close(); it.action?.(); }}>
                  <span>{it.label}</span>{it.shortcut && <span className="muted">{it.shortcut}</span>}
                </button>
              ))}
            </div>
          )}
        </div>
      ))}
      <span className="project-title" data-testid="project-title">{project.name}{st.dirty ? ' •' : ''}</span>
      <UserMenu projectId={project.id} />
    </div>
  );
}
