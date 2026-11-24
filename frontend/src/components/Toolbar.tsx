import {
  ArrowLeft, ArrowRight, Bookmark, Cpu, Crosshair, FilePlus2, Hand, History, Info, Magnet, Maximize, MousePointer2, Pencil,
  PencilOff, Redo2, Compass, Mountain, Printer, Drill, Ruler, Save, Spline, SquareDashed, Table, Trash2, Undo2, Check,
} from 'lucide-react';
import type { ReactNode } from 'react';
import { editorHolder, useEditUi } from '../map/editor';
import { extentHistory, useExtentHistory } from '../map/mapHolder';
import { activeLayer, saveProject, startEditing, stopEditing, zoomToFullExtent } from '../store/projectActions';
import { useStore, type Tool } from '../store/store';

function TB({ icon, label, onClick, active, disabled, testId }: { icon: ReactNode; label: string; onClick: () => void; active?: boolean; disabled?: boolean; testId?: string }) {
  return (
    <button className={`tb ${active ? 'active' : ''}`} title={label} aria-label={label} onClick={onClick} disabled={disabled} data-testid={testId}>
      {icon}
    </button>
  );
}

export function Toolbar() {
  const st = useStore();
  const hist = useExtentHistory();
  const eui = useEditUi();
  const act = activeLayer();
  const tool = (t: Tool) => () => st.setTool(st.tool === t ? 'pan' : t);
  const edit = st.edit;
  const editDs = edit ? st.datasets[edit.datasetId] : undefined;

  return (
    <div className="toolbar">
      <TB icon={<Save size={17} />} label="Save project (Ctrl+S)" onClick={saveProject} testId="tb-save" />
      <TB icon={<FilePlus2 size={17} />} label="Add data (Ctrl+I)" onClick={() => st.openDialog('import')} testId="tb-import" />
      <span className="tb-sep" />
      <TB icon={<Hand size={17} />} label="Pan" active={st.tool === 'pan'} onClick={() => st.setTool('pan')} />
      <TB icon={<Maximize size={17} />} label="Zoom to full extent" onClick={zoomToFullExtent} testId="tb-full-extent" />
      <TB icon={<ArrowLeft size={17} />} label="Previous extent" onClick={() => extentHistory.go(-1)} disabled={hist.index <= 0} />
      <TB icon={<ArrowRight size={17} />} label="Next extent" onClick={() => extentHistory.go(1)} disabled={hist.index >= hist.stack.length - 1} />
      <TB icon={<Bookmark size={17} />} label="Bookmarks" active={st.panels.bookmarks} onClick={() => st.togglePanel('bookmarks')} />
      <span className="tb-sep" />
      <TB icon={<Info size={17} />} label="Identify features" active={st.tool === 'identify'} onClick={tool('identify')} testId="tb-identify" />
      <TB icon={<MousePointer2 size={17} />} label="Select features (click, Shift+click to add, drag for box) on the active layer" active={st.tool === 'select'} onClick={tool('select')} testId="tb-select" />
      <TB icon={<Ruler size={17} />} label="Measure distance (geodesic)" active={st.tool === 'measure-line'} onClick={tool('measure-line')} testId="tb-measure-line" />
      <TB icon={<SquareDashed size={17} />} label="Measure area (geodesic)" active={st.tool === 'measure-area'} onClick={tool('measure-area')} testId="tb-measure-area" />
      <TB icon={<Crosshair size={17} />} label="Coordinate transformation" onClick={() => st.openDialog('transform')} />
      <span className="tb-sep" />
      <TB icon={<Table size={17} />} label="Attribute table of active layer" disabled={act?.kind !== 'vector'} onClick={() => act && st.togglePanel('attributes', st.panels.attributes === act.id ? null : act.id)} testId="tb-attributes" />
      <TB icon={<Cpu size={17} />} label="Processing toolbox" active={st.panels.processing} onClick={() => st.togglePanel('processing')} testId="tb-processing" />
      <TB icon={<Drill size={17} />} label="Drillholes (import, logs, validation)" active={st.panels.boreholes} onClick={() => (Object.values(st.datasets).some((d) => d.kind === 'boreholes') ? st.togglePanel('boreholes') : st.openDialog('bh-import'))} testId="tb-boreholes" />
      <TB icon={<Printer size={17} />} label="Map layout composer (PDF / SVG / PNG)" onClick={() => st.openDialog('layout')} testId="tb-layout" />
      <TB icon={<Mountain size={17} />} label="New geological layer" onClick={() => st.openDialog('new-geo-layer')} testId="tb-new-geo" />
      <TB icon={<Compass size={17} />} label="Structural analysis (stereonet, rose diagram)" active={st.panels.structural} onClick={() => st.togglePanel('structural')} testId="tb-structural" />
      <TB icon={<History size={17} />} label="Processing history & provenance" active={st.panels.history} onClick={() => st.togglePanel('history')} testId="tb-history" />
      <span className="tb-sep" />
      {!edit ? (
        <TB icon={<Pencil size={17} />} label="Start editing the active vector layer" disabled={act?.kind !== 'vector'} onClick={() => act && startEditing(act)} testId="tb-start-edit" />
      ) : (
        <>
          <TB icon={<PencilOff size={17} />} label="Stop editing" active onClick={stopEditing} testId="tb-stop-edit" />
          <TB icon={<Spline size={17} />} label={`Add ${editDs?.geometry_type ?? 'feature'} (click vertices, double-click/Enter to finish, Backspace removes last)`} active={edit.mode === 'add'}
            onClick={() => st.setEdit({ ...edit, mode: edit.mode === 'add' ? 'modify' : 'add' })} testId="tb-add-feature" />
          <TB icon={<MousePointer2 size={17} />} label="Modify: click a feature, drag vertices, drag midpoints to insert, Alt+click deletes a vertex" active={edit.mode === 'modify'} onClick={() => st.setEdit({ ...edit, mode: 'modify' })} testId="tb-modify" />
          {edit.mode === 'add' && eui.sketchCount > 0 && <TB icon={<Check size={17} />} label="Finish sketch" onClick={() => editorHolder.current?.finishSketch()} testId="tb-finish" />}
          <TB icon={<Trash2 size={17} />} label="Delete selected feature(s)" onClick={() => editorHolder.current?.deleteSelected()} testId="tb-delete" />
          <TB icon={<Magnet size={17} />} label={`Snapping to vertices ${edit.snapping ? 'on' : 'off'}`} active={edit.snapping} onClick={() => st.setEdit({ ...edit, snapping: !edit.snapping })} />
          <TB icon={<Undo2 size={17} />} label="Undo edit" disabled={!eui.undo.length || eui.busy} onClick={() => editorHolder.current?.undo()} testId="tb-undo" />
          <TB icon={<Redo2 size={17} />} label="Redo edit" disabled={!eui.redo.length || eui.busy} onClick={() => editorHolder.current?.redo()} testId="tb-redo" />
          <span className="edit-badge">Editing: {editDs?.name}</span>
        </>
      )}
    </div>
  );
}
