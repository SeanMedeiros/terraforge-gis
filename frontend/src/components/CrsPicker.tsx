import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { CrsSearchItem } from '../api/types';

const COMMON = [
  { code: 'EPSG:4326', name: 'WGS 84 (geographic)' },
  { code: 'EPSG:4674', name: 'SIRGAS 2000 (geographic)' },
  { code: 'EPSG:3857', name: 'WGS 84 / Pseudo-Mercator' },
  { code: 'EPSG:31983', name: 'SIRGAS 2000 / UTM zone 23S' },
  { code: 'EPSG:32723', name: 'WGS 84 / UTM zone 23S' },
];

/** Searchable EPSG picker backed by the PROJ database on the server. */
export function CrsPicker({ value, onChange, testId }: { value: string | null; onChange: (code: string) => void; testId?: string }) {
  const [q, setQ] = useState('');
  const [items, setItems] = useState<CrsSearchItem[]>([]);
  const [info, setInfo] = useState<string>('');

  useEffect(() => {
    if (!q.trim()) { setItems([]); return; }
    const t = setTimeout(() => { api.crsSearch(q).then(setItems).catch(() => setItems([])); }, 200);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    if (!value) { setInfo(''); return; }
    api.crsInfo(value).then((i) => setInfo(`${i.name} · ${i.is_geographic ? 'geographic' : 'projected'} · units: ${i.units ?? '?'}`)).catch(() => setInfo('Unrecognised CRS'));
  }, [value]);

  return (
    <div className="crs-picker" data-testid={testId}>
      <div className="crs-current">
        <strong>{value ?? 'No CRS selected'}</strong>
        <span className="muted">{info}</span>
      </div>
      <input placeholder="Search EPSG code, name or area (e.g. 'sirgas 23s')" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="crs-list">
        {(q.trim() ? items : COMMON).map((i) => (
          <button key={i.code} className={`crs-item ${value === i.code ? 'active' : ''}`} onClick={() => onChange(i.code)} type="button">
            <span className="crs-code">{i.code}</span>
            <span>{i.name}</span>
            {'area' in i && i.area ? <span className="muted crs-area">{String(i.area)}</span> : null}
          </button>
        ))}
        {q.trim() && !items.length && <div className="muted pad">No matches</div>}
      </div>
    </div>
  );
}
