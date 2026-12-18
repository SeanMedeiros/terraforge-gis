import {
  ChevronDown, ChevronRight, Eye, EyeOff, Folder, Grid3x3, Globe, Layers, MapPin, Minus, Pentagon, Plus, Settings2, Table, Trash2,
  ZoomIn, ArrowUp, ArrowDown, Filter,
} from 'lucide-react';
import { useState, type DragEvent } from 'react';
import { api } from '../api/client';
import type { GroupNode, LayerItem } from '../api/types';
import { zoomToDataset } from '../store/projectActions';
import { hexNoHash, symbolDataUrl } from '../map/geoSymbols';
import { useStore } from '../store/store';

function kindIcon(l: LayerItem, gt: string | null | undefined) {
  if (l.kind === 'raster') return <Grid3x3 size={14} />;
  if (l.kind === 'xyz' || l.kind === 'wms' || l.kind === 'mvt') return <Globe size={14} />;
  if ((gt ?? '').includes('Point')) return <MapPin size={14} />;
  if ((gt ?? '').includes('Line')) return <Minus size={14} />;
  return <Pentagon size={14} />;
}

function Swatch({ l }: { l: LayerItem }) {
  if (l.kind !== 'vector' || !l.vectorStyle) return null;
  const s = l.vectorStyle;
  if (s.mode === 'structural' && s.structural) {
    const url = symbolDataUrl(`tf-sym|${s.structural.convention === 'trend/plunge' ? 'lineation' : 'foliation'}|${hexNoHash(s.structural.color)}`);
    return url ? <img className="sym-swatch" src={url} alt="" /> : null;
  }
  if (s.mode === 'fault' && s.fault) {
    return <span className="swatch line" style={{ borderColor: s.fault.color }} />;
  }
  if (s.mode === 'categorized' && s.categories?.length) {
    return <span className="swatch multi">{s.categories.slice(0, 4).map((c, i) => <i key={i} style={{ background: c.color }} />)}</span>;
  }
  if (s.mode === 'graduated' && s.classes?.length) {
    return <span className="swatch multi">{s.classes.slice(0, 4).map((c, i) => <i key={i} style={{ background: c.color }} />)}</span>;
  }
  return <span className="swatch" style={{ background: s.fill, borderColor: s.stroke }} />;
}

export function LayerPanel() {
  const st = useStore();
  const [drag, setDrag] = useState<string | null>(null);
  const [over, setOver] = useState<{ id: string; pos: 'before' | 'after' | 'into' } | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);

  const onDragOver = (e: DragEvent, id: string, isGroup: boolean) => {
    e.preventDefault();
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const y = (e.clientY - r.top) / r.height;
    setOver({ id, pos: isGroup && y > 0.3 && y < 0.7 ? 'into' : y < 0.5 ? 'before' : 'after' });
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    if (drag && over) st.dropNode(drag, over.id, over.pos);
    setDrag(null); setOver(null);
  };

  const removeLayer = async (l: LayerItem) => {
    const ds = l.datasetId ? st.datasets[l.datasetId] : undefined;
    st.removeLayer(l.id);
    if (ds && confirm(`Layer removed from the map.\n\nAlso permanently delete the dataset "${ds.name}" (database records and stored files)?\nPress Cancel to keep the dataset in the project.`)) {
      try { await api.deleteDataset(ds.id); st.removeDataset(ds.id); st.toast('success', `Dataset "${ds.name}" deleted`); }
      catch (err) { st.toast('error', (err as Error).message); }
    }
  };

  const row = (l: LayerItem, depth: number, groupVisible = true) => {
    const ds = l.datasetId ? st.datasets[l.datasetId] : undefined;
    const active = st.activeLayerId === l.id;
    const cls = ['layer-row', active ? 'active' : '', over?.id === l.id ? `drop-${over.pos}` : '', !groupVisible ? 'dim' : ''].join(' ');
    return (
      <div key={l.id} className={cls} style={{ paddingLeft: 6 + depth * 16 }} draggable
        onDragStart={() => setDrag(l.id)} onDragOver={(e) => onDragOver(e, l.id, false)} onDrop={onDrop} onDragEnd={() => { setDrag(null); setOver(null); }}
        onClick={() => st.setActiveLayer(l.id)} onDoubleClick={() => st.openDialog('layer-props', { layerId: l.id })} data-testid={`layer-${l.name}`}>
        <button className="icon-btn" title={l.visible ? 'Hide' : 'Show'} onClick={(e) => { e.stopPropagation(); st.updateLayer(l.id, { visible: !l.visible }); }} data-testid="toggle-visibility">
          {l.visible ? <Eye size={14} /> : <EyeOff size={14} />}
        </button>
        <span className="layer-icon">{kindIcon(l, ds?.geometry_type)}</span>
        <Swatch l={l} />
        {renaming === l.id ? (
          <input autoFocus className="rename" defaultValue={l.name} onClick={(e) => e.stopPropagation()}
            onBlur={(e) => { st.updateLayer(l.id, { name: e.target.value || l.name }); setRenaming(null); }}
            onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); if (e.key === 'Escape') setRenaming(null); }} />
        ) : (
          <span className="layer-name" title={ds ? `${ds.name} · ${ds.crs.code ?? ds.crs.name} · ${ds.data_status}` : l.service?.url} onDoubleClick={(e) => { e.stopPropagation(); setRenaming(l.id); }}>
            {l.name}
          </span>
        )}
        {l.filter && <span title="Filtered" className="badge"><Filter size={11} /></span>}
        {ds && ds.data_status !== 'raw' && <span className={`status-pill ${ds.data_status}`}>{ds.data_status}</span>}
        {active && (
          <span className="layer-actions">
            {ds && <button className="icon-btn" title="Zoom to layer" onClick={(e) => { e.stopPropagation(); zoomToDataset(ds); }}><ZoomIn size={14} /></button>}
            {l.kind === 'vector' && <button className="icon-btn" title="Attribute table" onClick={(e) => { e.stopPropagation(); st.togglePanel('attributes', l.id); }}><Table size={14} /></button>}
            <button className="icon-btn" title="Properties" onClick={(e) => { e.stopPropagation(); st.openDialog('layer-props', { layerId: l.id }); }} data-testid="layer-props-btn"><Settings2 size={14} /></button>
            <button className="icon-btn" title="Move up" onClick={(e) => { e.stopPropagation(); st.moveNode(l.id, -1); }}><ArrowUp size={14} /></button>
            <button className="icon-btn" title="Move down" onClick={(e) => { e.stopPropagation(); st.moveNode(l.id, 1); }}><ArrowDown size={14} /></button>
            <button className="icon-btn" title="Remove layer" onClick={(e) => { e.stopPropagation(); void removeLayer(l); }} data-testid="remove-layer"><Trash2 size={14} /></button>
          </span>
        )}
      </div>
    );
  };

  const group = (g: GroupNode) => (
    <div key={g.id} className="group">
      <div className={`layer-row group-row ${over?.id === g.id ? `drop-${over.pos}` : ''}`} draggable onDragStart={() => setDrag(g.id)}
        onDragOver={(e) => onDragOver(e, g.id, true)} onDrop={onDrop}>
        <button className="icon-btn" onClick={() => st.updateGroup(g.id, { expanded: !g.expanded })}>{g.expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</button>
        <button className="icon-btn" onClick={() => st.updateGroup(g.id, { visible: !g.visible })}>{g.visible ? <Eye size={14} /> : <EyeOff size={14} />}</button>
        <Folder size={14} />
        {renaming === g.id ? (
          <input autoFocus className="rename" defaultValue={g.name} onBlur={(e) => { st.updateGroup(g.id, { name: e.target.value || g.name }); setRenaming(null); }}
            onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }} />
        ) : <span className="layer-name" onDoubleClick={() => setRenaming(g.id)}>{g.name} <span className="muted">({g.children.length})</span></span>}
        <span className="layer-actions always">
          <button className="icon-btn" title="Move up" onClick={() => st.moveNode(g.id, -1)}><ArrowUp size={14} /></button>
          <button className="icon-btn" title="Move down" onClick={() => st.moveNode(g.id, 1)}><ArrowDown size={14} /></button>
          <button className="icon-btn" title="Remove group (layers move to top level)" onClick={() => {
            useStore.setState((s) => ({ layers: s.layers.flatMap((n) => (n.id === g.id && n.type === 'group' ? n.children : [n])), dirty: true }));
          }}><Trash2 size={14} /></button>
        </span>
      </div>
      {g.expanded && g.children.map((c) => row(c, 1, g.visible))}
    </div>
  );

  return (
    <div className="panel layer-panel">
      <div className="panel-head">
        <span><Layers size={14} /> Layers</span>
        <span>
          <button className="icon-btn" title="Add group" onClick={() => st.addGroup('New group')}><Folder size={14} /></button>
          <button className="icon-btn" title="Add data" onClick={() => st.openDialog('import')} data-testid="layers-add"><Plus size={14} /></button>
        </span>
      </div>
      <div className="layer-tree" data-testid="layer-tree">
        {st.layers.length === 0 && (
          <div className="empty">
            <p>No layers yet.</p>
            <button className="btn" onClick={() => st.openDialog('import')}>Add data…</button>
            <p className="muted small">GeoPackage, Shapefile (.zip), GeoJSON, KML, GPX, FlatGeobuf, CSV/XYZ, GeoTIFF/COG, ASCII grid, NetCDF.</p>
          </div>
        )}
        {st.layers.map((n) => (n.type === 'group' ? group(n) : row(n, 0)))}
      </div>
      <OpacitySlider />
    </div>
  );
}

function OpacitySlider() {
  const st = useStore();
  const l = st.activeLayerId ? (st.layers.flatMap((n) => (n.type === 'group' ? n.children : [n])).find((x) => x.id === st.activeLayerId)) : undefined;
  if (!l) return null;
  return (
    <div className="opacity-row">
      <span className="muted small">Opacity</span>
      <input type="range" min={0} max={1} step={0.05} value={l.opacity} onChange={(e) => st.updateLayer(l.id, { opacity: Number(e.target.value) })} data-testid="opacity" />
      <span className="mono small">{Math.round(l.opacity * 100)}%</span>
    </div>
  );
}
