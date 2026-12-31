import { GammaProcessDialog, GammaViewer } from './components/Gamma';
import { CompositeDialog } from './components/Compositing';
import { OgcBrowserDialog } from './components/OgcBrowser';
import { GradeStatsDialog } from './components/GradeStats';
import { VariographyDialog } from './components/Variography';
import { useEffect } from 'react';
import { AttributeTable } from './components/AttributeTable';
import { AuthGate } from './components/Auth';
import {
  AboutDialog, BookmarksPanel, CoordSettings, ExportDialog, FeatureForm, IdentifyPanel, ProjectProps, RecoveryDialog,
  ServiceLayerDialog, TransformTool, ValidateDialog,
} from './components/Dialogs';
import { ImportWizard } from './components/ImportWizard';
import { NewGeoLayerDialog, OrientationConverter } from './components/GeologyDialogs';
import { StructuralPanel } from './components/StructuralPanel';
import { LayoutComposer } from './components/LayoutComposer';
import { BoreholeImportWizard, BoreholesPanel, LogViewer } from './components/Boreholes';
import { LasImportDialog } from './components/WellLogs';
import { HoleEditor } from './components/HoleEditor';
import { UncertaintyDialog } from './components/GeoModelUncertainty';
import { GeophysicsPanel, ProfileViewer } from './components/Geophysics';
import { ErtImportDialog, ErtPanel, ErtViewer } from './components/ERT';
import { Ert3DViewer } from './components/ERT3D';
import { Em1DViewer } from './components/EMModel';
import { EmViewer } from './components/EM';
import { PointCloudPanel, PointCloudViewer } from './components/PointCloud';
import { BlockModelViewer, KrigeDialog } from './components/BlockModel';
import { IndicatorKrigeDialog } from './components/IndicatorKrige';
import { UniformConditioningDialog } from './components/UniformConditioning';
import { IkSupportDialog } from './components/IkSupport';
import { CoKrigeDialog, CoregDialog } from './components/Coregionalisation';
import { BhHistoryDialog, BulkEditDialog } from './components/BulkEdit';
import { GeoModelBuilder, GeoModelPanel, GeoModelViewer } from './components/GeoModel';
import { SeismicImportDialog, SeismicPanel, SeismicViewer } from './components/Seismic';
import { NewSectionDialog, SectionsPanel, SectionViewer, loadSections } from './components/Sections';
import { SectionCompare } from './components/SectionCompare';
import { FenceViewer } from './components/FenceViewer';
import { LayerPanel } from './components/LayerPanel';
import { DemoTour } from './components/DemoTour';
import { isDemoProject } from './utils/demoTour';
import { LayerProperties } from './components/LayerProperties';
import { MenuBar } from './components/MenuBar';
import { HistoryPanel, ProcessingPanel, useJobPoller } from './components/ProcessingPanel';
import { StartScreen } from './components/StartScreen';
import { NorthArrow, StatusBar } from './components/StatusBar';
import { Toolbar } from './components/Toolbar';
import { MapView } from './map/MapView';
import { MapPaneView } from './map/MapPaneView';
import { saveProject, startAutosave } from './store/projectActions';
import { useStore } from './store/store';
import type { IdentifyResult, WmsInfoResult } from './api/types';

function Toasts() {
  const toasts = useStore((s) => s.toasts);
  const dismiss = useStore((s) => s.dismissToast);
  return (
    <div className="toasts" aria-live="polite">
      {toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`} onClick={() => dismiss(t.id)} data-testid={`toast-${t.kind}`}>{t.text}</div>)}
    </div>
  );
}

function DialogHost() {
  const dialog = useStore((s) => s.dialog);
  const close = useStore((s) => s.closeDialog);
  if (!dialog) return null;
  const p = dialog.payload as never;
  switch (dialog.kind) {
    case 'import': return <ImportWizard onClose={close} />;
    case 'layer-props': return <LayerProperties layerId={(p as { layerId: string }).layerId} initialTab={(p as { tab?: string }).tab} onClose={close} />;
    case 'feature-form': return <FeatureForm payload={p} onClose={close} />;
    case 'project-props': return <ProjectProps onClose={close} />;
    case 'coord-settings': return <CoordSettings onClose={close} />;
    case 'transform': return <TransformTool onClose={close} />;
    case 'service': return <ServiceLayerDialog onClose={close} />;
    case 'ogc': return <OgcBrowserDialog onClose={close} />;
    case 'export': return <ExportDialog payload={p} onClose={close} />;
    case 'validate': return <ValidateDialog onClose={close} />;
    case 'recovery': return <RecoveryDialog payload={p} onClose={close} />;
    case 'about': return <AboutDialog onClose={close} />;
    case 'new-geo-layer': return <NewGeoLayerDialog onClose={close} />;
    case 'orientation': return <OrientationConverter onClose={close} />;
    case 'layout': return <LayoutComposer payload={p} onClose={close} />;
    case 'bh-import': return <BoreholeImportWizard onClose={close} />;
    case 'bh-log': return <LogViewer payload={p} onClose={close} />;
    case 'las-import': return <LasImportDialog payload={p} onClose={close} />;
    case 'bh-edit': return <HoleEditor payload={p} onClose={close} />;
    case 'bh-composite': return <CompositeDialog payload={p} onClose={close} />;
    case 'bh-stats': return <GradeStatsDialog payload={p} onClose={close} />;
    case 'bh-vario': return <VariographyDialog payload={p} onClose={close} />;
    case 'gm-uncertainty': return <UncertaintyDialog payload={p} onClose={close} />;
    case 'ert-import': return <ErtImportDialog payload={p} onClose={close} />;
    case 'ert-view': return <ErtViewer payload={p} onClose={close} />;
    case 'ert3d-view': return <Ert3DViewer payload={p} onClose={close} />;
    case 'seis-import': return <SeismicImportDialog payload={p} onClose={close} />;
    case 'seis-view': return <SeismicViewer payload={p} onClose={close} />;
    case 'geo-profile': return <ProfileViewer payload={p} onClose={close} />;
    case 'em-view': return <EmViewer payload={p} onClose={close} />;
    case 'em1d-view': return <Em1DViewer payload={p} onClose={close} />;
    case 'gamma-process': return <GammaProcessDialog onClose={close} />;
    case 'gamma-view': return <GammaViewer payload={p} onClose={close} />;
    case 'gm-builder': return <GeoModelBuilder payload={p} onClose={close} />;
    case 'gm-view': return <GeoModelViewer payload={p} onClose={close} />;
    case 'bm-krige': return <KrigeDialog payload={p} onClose={close} />;
    case 'bm-ik': return <IndicatorKrigeDialog payload={p} onClose={close} />;
    case 'bm-uc': return <UniformConditioningDialog payload={p} onClose={close} />;
    case 'bm-iks': return <IkSupportDialog payload={p} onClose={close} />;
    case 'coreg': return <CoregDialog payload={p} onClose={close} />;
    case 'bm-cok': return <CoKrigeDialog payload={p} onClose={close} />;
    case 'bh-bulk': return <BulkEditDialog payload={p} onClose={close} />;
    case 'bh-history': return <BhHistoryDialog payload={p} onClose={close} />;
    case 'bm-view': return <BlockModelViewer payload={p} onClose={close} />;
    case 'pc-view': return <PointCloudViewer payload={p} onClose={close} />;
    case 'section-new': return <NewSectionDialog payload={p} onClose={close} />;
    case 'section-view': return <SectionViewer payload={p} onClose={close} />;
    case 'section-compare': return <SectionCompare payload={p} onClose={close} />;
    case 'fence-view': return <FenceViewer payload={p} onClose={close} />;
    default: return null;
  }
}

function Workspace() {
  const panels = useStore((s) => s.panels);
  const dialog = useStore((s) => s.dialog);
  const mapViews = useStore((s) => s.mapViews);
  const close = useStore((s) => s.closeDialog);
  const runs = useJobPoller();
  const projectId = useStore((s) => s.project?.id);

  // The demo project opens with its guided tour (Help ▸ Demo tour reopens it after closing)
  useEffect(() => {
    if (isDemoProject(useStore.getState().project?.name)) useStore.getState().togglePanel('tour', true);
  }, [projectId]);

  useEffect(() => {
    const unsub = startAutosave();
    void loadSections();
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); void saveProject(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'i') { e.preventDefault(); useStore.getState().openDialog('import'); }
    };
    const beforeUnload = (e: BeforeUnloadEvent) => { if (useStore.getState().dirty) e.preventDefault(); };
    window.addEventListener('keydown', onKey);
    window.addEventListener('beforeunload', beforeUnload);
    return () => { unsub(); window.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', beforeUnload); };
  }, []);

  return (
    <div className="app">
      <MenuBar />
      <Toolbar />
      <div className="main">
        <LayerPanel />
        <div className="center">
          <div className="map-row">
            <div className="map-area">
              <MapView />
              <NorthArrow />
              {dialog?.kind === 'identify' && <IdentifyPanel payload={dialog.payload as { lon: number; lat: number; results: IdentifyResult[]; wms?: WmsInfoResult[] }} onClose={close} />}
            </div>
            {mapViews.map((p) => <MapPaneView key={p.id} pane={p} />)}
          </div>
          {panels.attributes && <AttributeTable layerId={panels.attributes} />}
        </div>
        {(panels.processing || panels.history || panels.bookmarks || panels.structural || panels.boreholes || panels.sections || panels.geophysics || panels.ert || panels.seismic || panels.geomodels || panels.pointclouds || panels.tour) && (
          <div className="right-dock">
            {panels.tour && <DemoTour />}
            {panels.ert && <ErtPanel />}
            {panels.seismic && <SeismicPanel />}
            {panels.geomodels && <GeoModelPanel />}
            {panels.pointclouds && <PointCloudPanel />}
            {panels.geophysics && <GeophysicsPanel />}
            {panels.sections && <SectionsPanel />}
            {panels.boreholes && <BoreholesPanel />}
            {panels.structural && <StructuralPanel />}
            {panels.processing && <ProcessingPanel />}
            {panels.bookmarks && <BookmarksPanel />}
            {panels.history && <HistoryPanel runs={runs} />}
          </div>
        )}
      </div>
      <StatusBar />
      {dialog?.kind !== 'identify' && <DialogHost />}
    </div>
  );
}

export default function App() {
  const project = useStore((s) => s.project);
  return (
    <>
      <AuthGate>{project ? <Workspace key={project.id} /> : <StartScreen />}</AuthGate>
      <Toasts />
    </>
  );
}
