import proj4 from 'proj4';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { mapHolder } from '../map/mapHolder';
import { useStore } from '../store/store';
import { formatScale, scaleDenominator, toDMS, zoomForScale } from '../utils/geo';

const defs = new Map<string, { proj4: string | null; geographic: boolean; units: string | null }>();

/** Status bar: cursor coordinates (display CRS), scale, zoom, rotation, project CRS, save state. */
export function StatusBar() {
  const cursor = useStore((s) => s.cursor);
  const view = useStore((s) => s.view);
  const displayCrs = useStore((s) => s.displayCrs);
  const fmt = useStore((s) => s.coordFormat);
  const project = useStore((s) => s.project);
  const dirty = useStore((s) => s.dirty);
  const lastAuto = useStore((s) => s.lastAutosaveAt);
  const openDialog = useStore((s) => s.openDialog);
  const [def, setDef] = useState<{ proj4: string | null; geographic: boolean; units: string | null } | null>(null);
  const [scaleInput, setScaleInput] = useState('');

  useEffect(() => {
    const cached = defs.get(displayCrs);
    if (cached) { setDef(cached); return; }
    api.crsInfo(displayCrs).then((i) => {
      const d = { proj4: i.proj4, geographic: i.is_geographic, units: i.units };
      defs.set(displayCrs, d);
      setDef(d);
    }).catch(() => setDef(null));
  }, [displayCrs]);

  let coordText = '—';
  if (cursor) {
    if (fmt === 'dd') coordText = `${cursor.lat.toFixed(6)}°, ${cursor.lon.toFixed(6)}°`;
    else if (fmt === 'dms') coordText = `${toDMS(cursor.lat, true)} ${toDMS(cursor.lon, false)}`;
    else if (def?.proj4) {
      try {
        const [x, y] = proj4('EPSG:4326', def.proj4, [cursor.lon, cursor.lat]);
        coordText = def.geographic ? `${y.toFixed(6)}, ${x.toFixed(6)}` : `E ${x.toFixed(2)}  N ${y.toFixed(2)} ${def.units === 'metre' ? 'm' : def.units ?? ''}`;
      } catch { coordText = 'out of CRS domain'; }
    } else coordText = 'CRS has no PROJ string';
  }
  const scale = scaleDenominator(view.center[1], view.zoom);

  return (
    <div className="statusbar">
      <span className="sb-item" title="Cursor position. Projected read-out uses proj4js for display only; scientific transformations run on the server with PROJ.">
        <span className="sb-label">{fmt === 'crs' ? displayCrs : 'WGS 84'}</span>
        <span className="mono" data-testid="cursor-coords">{coordText}</span>
      </span>
      <span className="sb-item">
        <span className="sb-label">Scale</span>
        <input className="scale-input mono" data-testid="scale-input" value={scaleInput || formatScale(scale)} onFocus={() => setScaleInput(formatScale(scale))}
          onChange={(e) => setScaleInput(e.target.value)}
          onBlur={() => setScaleInput('')}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return;
            const n = Number(scaleInput.replace(/^1:/, '').replace(/[,\s]/g, ''));
            if (n > 0 && mapHolder.current) mapHolder.current.setZoom(zoomForScale(view.center[1], n));
            (e.target as HTMLInputElement).blur();
          }} />
      </span>
      <span className="sb-item"><span className="sb-label">Zoom</span><span className="mono">{view.zoom.toFixed(2)}</span></span>
      <span className="sb-item"><span className="sb-label">Rotation</span><span className="mono">{view.bearing.toFixed(1)}°</span></span>
      <span className="sb-spacer" />
      <button className="sb-item sb-btn" onClick={() => openDialog('coord-settings')} title="Coordinate display settings">
        <span className="sb-label">Project CRS</span><span className="mono" data-testid="project-crs">{project?.crs}</span>
      </button>
      <span className="sb-item" title="Map rendering uses Web Mercator; data is stored and processed in its native CRS.">
        <span className="sb-label">Render</span><span className="mono">EPSG:3857</span>
      </span>
      <span className="sb-item">{dirty ? <span className="warn-text">Unsaved{lastAuto ? ` · autosaved ${new Date(lastAuto).toLocaleTimeString()}` : ''}</span> : <span className="ok-text">Saved</span>}</span>
    </div>
  );
}

export function NorthArrow() {
  const bearing = useStore((s) => s.view.bearing);
  return (
    <button className="north-arrow" title="North arrow — click to reset rotation" onClick={() => mapHolder.current?.resetNorth()} data-testid="north-arrow">
      <svg viewBox="0 0 40 52" width="34" height="44" style={{ transform: `rotate(${-bearing}deg)` }}>
        <text x="20" y="11" textAnchor="middle" fontSize="11" fontWeight="700" fill="#1d2a33" fontFamily="Inter, sans-serif">N</text>
        <path d="M20 14 L29 46 L20 39 L11 46 Z" fill="#fff" stroke="#1d2a33" strokeWidth="1.4" />
        <path d="M20 14 L20 39 L11 46 Z" fill="#1d2a33" />
      </svg>
    </button>
  );
}
