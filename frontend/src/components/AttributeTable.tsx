import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Columns3, Crosshair, X, Filter } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import type { FeaturePage } from '../api/types';
import { EditController } from '../map/editor';
import { flattenLayers, useStore } from '../store/store';
import { fmtNum } from './ui';

const PAGE = 100;

export function AttributeTable({ layerId }: { layerId: string }) {
  const st = useStore();
  const layer = flattenLayers(st.layers).find((l) => l.id === layerId);
  const ds = layer?.datasetId ? st.datasets[layer.datasetId] : undefined;
  const [page, setPage] = useState<FeaturePage | null>(null);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<{ field: string; order: 'asc' | 'desc' }>({ field: 'id', order: 'asc' });
  const [selectedOnly, setSelectedOnly] = useState(false);
  const [useFilter, setUseFilter] = useState(true);
  const [editing, setEditing] = useState<{ fid: number; field: string } | null>(null);
  const [newField, setNewField] = useState<{ name: string; type: string } | null>(null);
  const selIds = st.selection?.layerId === layerId ? st.selection.ids : [];
  const canEdit = st.edit?.layerId === layerId;
  const tv = ds ? st.tileVersion[ds.id] ?? 0 : 0;

  const load = useCallback(async () => {
    if (!ds) return;
    const f = useFilter ? layer?.filter : null;
    try {
      const r = await api.features(ds.id, {
        offset, limit: PAGE, sort: sort.field, order: sort.order,
        filter_field: f?.field, filter_op: f?.op, filter_value: f?.value,
        ids: selectedOnly ? (selIds.length ? selIds.join(',') : '-1') : undefined,
      });
      setPage(r);
    } catch (e) { st.toast('error', (e as Error).message); }
  }, [ds?.id, offset, sort, selectedOnly, selIds.join(','), useFilter, layer?.filter, tv]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setOffset(0); }, [layerId, selectedOnly, useFilter, layer?.filter]);

  if (!layer || !ds) return null;
  const fields = page?.fields ?? ds.metadata.fields ?? [];

  const zoomToSel = async (ids: number[]) => {
    if (!ids.length) return;
    const e = await api.extent(ds.id, ids);
    if (e.bounds_wgs84) st.requestJump({ bounds: e.bounds_wgs84 });
  };

  const onRow = (fid: number, ev: React.MouseEvent) => {
    const ids = ev.ctrlKey || ev.metaKey ? (selIds.includes(fid) ? selIds.filter((i) => i !== fid) : [...selIds, fid]) : [fid];
    st.setSelection(ids.length ? { layerId, ids } : null);
  };

  const commitCell = async (fid: number, field: string, value: string) => {
    setEditing(null);
    const row = page?.features.find((f) => f.id === fid);
    if (!row || String(row.properties[field] ?? '') === value) return;
    try {
      const full = await api.feature(ds.id, fid);
      const r = await api.patchFeature(ds.id, fid, { properties: { [field]: value === '' ? null : value } });
      if (full.geometry) EditController.recordAttributeEdit(ds.id, fid, full.geometry, full.properties, r.properties);
      void load();
    } catch (e) { st.toast('error', (e as Error).message); }
  };

  return (
    <div className="attr-table" data-testid="attribute-table">
      <div className="attr-head">
        <strong>{layer.name}</strong>
        <span className="muted small">{page ? `${fmtNum(page.total)} feature(s)${layer.filter && useFilter ? ' (filtered)' : ''}` : '…'} · {selIds.length} selected</span>
        <span className="sb-spacer" />
        {layer.filter && <label className="check small"><input type="checkbox" checked={useFilter} onChange={(e) => setUseFilter(e.target.checked)} /><Filter size={12} /> apply layer filter</label>}
        <label className="check small"><input type="checkbox" checked={selectedOnly} onChange={(e) => setSelectedOnly(e.target.checked)} data-testid="selected-only" /> selected only</label>
        <button className="btn small" disabled={!selIds.length} onClick={() => zoomToSel(selIds)}><Crosshair size={13} /> Zoom to selection</button>
        <button className="btn small" disabled={!selIds.length} onClick={() => st.setSelection(null)}>Clear selection</button>
        {canEdit && <button className="btn small" onClick={() => setNewField({ name: '', type: 'string' })}><Columns3 size={13} /> Add field</button>}
        <button className="icon-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}><ChevronLeft size={15} /></button>
        <span className="small mono">{page ? `${page.total ? offset + 1 : 0}–${Math.min(offset + PAGE, page.total)}` : ''}</span>
        <button className="icon-btn" disabled={!page || offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}><ChevronRight size={15} /></button>
        <button className="icon-btn" onClick={() => st.togglePanel('attributes', null)} title="Close"><X size={15} /></button>
      </div>
      {newField && (
        <div className="row gap pad">
          <input placeholder="field_name" value={newField.name} onChange={(e) => setNewField({ ...newField, name: e.target.value })} />
          <select value={newField.type} onChange={(e) => setNewField({ ...newField, type: e.target.value })}>{['string', 'integer', 'real', 'boolean', 'date'].map((t) => <option key={t}>{t}</option>)}</select>
          <button className="btn small primary" onClick={async () => {
            try { await api.addField(ds.id, newField.name, newField.type); st.upsertDataset(await api.getDataset(ds.id)); setNewField(null); void load(); }
            catch (e) { st.toast('error', (e as Error).message); }
          }}>Add</button>
          <button className="btn small" onClick={() => setNewField(null)}>Cancel</button>
        </div>
      )}
      <div className="attr-scroll">
        <table className="grid">
          <thead>
            <tr>
              {['id', ...fields.map((f) => f.name)].map((name) => (
                <th key={name} onClick={() => setSort({ field: name, order: sort.field === name && sort.order === 'asc' ? 'desc' : 'asc' })} className="sortable">
                  {name}{sort.field === name && (sort.order === 'asc' ? <ArrowUp size={11} /> : <ArrowDown size={11} />)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page?.features.map((f) => (
              <tr key={f.id} className={selIds.includes(f.id) ? 'selected' : ''} onClick={(e) => onRow(f.id, e)} onDoubleClick={() => zoomToSel([f.id])}>
                <td className="mono muted">{f.id}{f.valid === false && <span className="err-text" title="Invalid geometry"> ⚠</span>}</td>
                {fields.map((fd) => (
                  <td key={fd.name} className={fd.type === 'integer' || fd.type === 'real' ? 'num' : ''}
                    onDoubleClick={(e) => { if (canEdit) { e.stopPropagation(); setEditing({ fid: f.id, field: fd.name }); } }}>
                    {editing?.fid === f.id && editing.field === fd.name ? (
                      <input autoFocus defaultValue={f.properties[fd.name] === null || f.properties[fd.name] === undefined ? '' : String(f.properties[fd.name])}
                        onBlur={(e) => commitCell(f.id, fd.name, e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); if (e.key === 'Escape') setEditing(null); }} />
                    ) : fmtNum(f.properties[fd.name], 6)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canEdit && <div className="muted small pad">Double-click a cell to edit. Values are validated against the field type on the server.</div>}
    </div>
  );
}
