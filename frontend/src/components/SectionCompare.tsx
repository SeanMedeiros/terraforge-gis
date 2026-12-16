import { Columns2, FileDown, Loader2, Rows2, Spline, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { SectionData, SectionDoc, SectionTies } from '../api/types';
import { useStore } from '../store/store';
import { compareFrames, ML, MR, padZ, profileAt, VW, type Frame } from '../utils/sectionGeom';
import { SectionSvg, useIntervalColors, useSynthetic, useUnitColors } from './Sections';
import { downloadSvg } from './StructuralPanel';
import { Field, fmtNum } from './ui';

interface Item { doc: SectionDoc; data: SectionData }

const noop = () => undefined;
/** Elevation difference to 0.1 m, without a "-0". */
const dzText = (v: number) => { const r = Math.round(v * 10) / 10; return fmtNum(r === 0 ? 0 : r, 1); };

function Panel({ item, frame, ve, ties, svgRef }: { item: Item; frame: Frame; ve: number; ties: { d: number; label: string; title: string }[]; svgRef: (el: SVGSVGElement | null) => void }) {
  const colors = useIntervalColors(item.data, item.doc.settings);
  const unitColors = useUnitColors(item.data);
  const synthetic = useSynthetic(item.data);
  const ref = useRef<SVGSVGElement | null>(null);
  useEffect(() => { svgRef(ref.current); });
  return (
    <div className="cmp-panel" data-testid={`cmp-panel-${item.doc.name}`}>
      <SectionSvg svgRef={ref} data={item.data} doc={item.doc} frame={frame} ve={ve} colors={colors} unitColors={unitColors} synthetic={synthetic}
        intervalField={item.doc.settings.interval_field ?? null} feats={item.doc.interpretation.features ?? []} sel={null} mode="select"
        sketch={[]} hover={null} onMove={noop} onClick={noop} onDbl={noop} onLeave={noop} onSelect={noop} onHandleDown={noop} onUp={noop} ties={ties} />
    </div>
  );
}

export function SectionCompare({ payload, onClose }: { payload: { ids: string[] }; onClose: () => void }) {
  const st = useStore();
  const [items, setItems] = useState<Item[] | null>(null);
  const [ties, setTies] = useState<SectionTies | null>(null);
  const [ve, setVe] = useState(1);
  const [zAuto, setZAuto] = useState(true);
  const [zMan, setZMan] = useState<[number, number]>([0, 1000]);
  const [layout, setLayout] = useState<'stacked' | 'columns'>('stacked');
  const [tol, setTol] = useState(5);
  const svgs = useRef<(SVGSVGElement | null)[]>([]);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const got = await Promise.all(payload.ids.map(async (id) => {
          const [doc, data] = await Promise.all([api.section(id), api.sectionData(id)]);
          return { doc, data };
        }));
        if (!live) return;
        setItems(got);
        setVe(got[0].doc.display.ve > 0 ? got[0].doc.display.ve : 1);
        const t = await api.sectionTies(got[0].doc.project_id, payload.ids);
        if (live) setTies(t);
      } catch (e) { st.toast('error', (e as Error).message); }
    })();
    return () => { live = false; };
  }, [payload.ids.join(',')]);

  const autoZ: [number, number] | null = useMemo(() => {
    if (!items) return null;
    const z0 = Math.min(...items.map((i) => i.data.auto_z[0]));
    const z1 = Math.max(...items.map((i) => i.data.auto_z[1]));
    const L = Math.max(...items.map((i) => i.data.length));
    return padZ(z0, z1, L, ve, VW - ML - MR, 220) as [number, number];
  }, [items, ve]);
  useEffect(() => { if (autoZ && zAuto) setZMan([Math.floor(autoZ[0]), Math.ceil(autoZ[1])]); }, [autoZ, zAuto]);
  const [z0, z1] = zAuto && autoZ ? autoZ : zMan;

  const frames = useMemo(() => {
    if (!items) return null;
    try { return compareFrames(items.map((i) => ({ length: i.data.length, profiles: i.data.profiles?.length ?? 0 })), z0, z1, ve); } catch { return null; }
  }, [items, z0, z1, ve]);

  const tiesFor = (id: string) => (ties?.ties ?? []).flatMap((t) => (t.a === id ? [{ d: t.d_a, label: `× ${t.b_name}`, title: `${t.b_name} crosses here (chainage ${fmtNum(t.d_a, 1)} m; on ${t.b_name}: ${fmtNum(t.d_b, 1)} m; angle ${fmtNum(t.angle, 1)}°)` }]
    : t.b === id ? [{ d: t.d_b, label: `× ${t.a_name}`, title: `${t.a_name} crosses here (chainage ${fmtNum(t.d_b, 1)} m; on ${t.a_name}: ${fmtNum(t.d_a, 1)} m; angle ${fmtNum(t.angle, 1)}°)` }] : []));
  const byId = new Map((items ?? []).map((i) => [i.doc.id, i]));
  const topoAt = (id: string, d: number) => { const t = byId.get(id)?.data.topography; return t ? profileAt(t.d, t.z, d) : null; };

  const exportSvg = () => {
    const parts = svgs.current.filter((s): s is SVGSVGElement => !!s);
    if (!parts.length) return;
    const NS = 'http://www.w3.org/2000/svg';
    const out = document.createElementNS(NS, 'svg');
    let y = 0;
    for (const s of parts) {
      const c = s.cloneNode(true) as SVGSVGElement;
      c.querySelectorAll('[data-noexport]').forEach((n) => n.remove());
      const h = Number(s.getAttribute('height'));
      c.setAttribute('x', '0'); c.setAttribute('y', String(y)); c.removeAttribute('style');
      out.appendChild(c);
      y += h;
    }
    out.setAttribute('xmlns', NS); out.setAttribute('viewBox', `0 0 ${VW} ${y}`); out.setAttribute('width', String(VW)); out.setAttribute('height', String(y));
    downloadSvg(out, `sections_${(items ?? []).map((i) => i.doc.name).join('_').replace(/[^\w-]+/g, '_')}.svg`);
  };

  return (
    <div className="composer section-viewer" data-testid="section-compare">
      <div className="composer-head">
        <Spline size={16} />
        <strong>Compare sections</strong>
        <span className="small muted">{items ? items.map((i) => i.doc.name).join(' · ') : ''}</span>
        {!items && <Loader2 size={14} className="spin" />}
        <span style={{ flex: 1 }} />
        <button className="btn" onClick={exportSvg} disabled={!frames} data-testid="cmp-export-svg"><FileDown size={14} /> SVG</button>
        <button className="icon-btn" onClick={onClose} title="Close" data-testid="cmp-close"><X size={16} /></button>
      </div>
      <div className="composer-body">
        <div className="composer-form">
          <p className="small muted">All sections are drawn with the same horizontal scale, vertical exaggeration and elevation range, so that they can be compared directly.</p>
          <Field label="Vertical exaggeration (all sections)"><input type="number" min={0.1} max={100} step={0.5} value={ve} onChange={(e) => setVe(Math.max(0.1, +e.target.value || 1))} data-testid="cmp-ve" /></Field>
          <label className="check"><input type="checkbox" checked={zAuto} onChange={(e) => setZAuto(e.target.checked)} data-testid="cmp-z-auto" /> Elevation range from the data</label>
          {!zAuto && (
            <div className="row">
              <Field label="Bottom (m)"><input type="number" value={zMan[0]} onChange={(e) => setZMan([+e.target.value, zMan[1]])} data-testid="cmp-z0" /></Field>
              <Field label="Top (m)"><input type="number" value={zMan[1]} onChange={(e) => setZMan([zMan[0], +e.target.value])} data-testid="cmp-z1" /></Field>
            </div>
          )}
          <div className="row" style={{ gap: 4, margin: '6px 0' }}>
            <button className={`btn small ${layout === 'stacked' ? 'primary' : ''}`} onClick={() => setLayout('stacked')} data-testid="cmp-stacked"><Rows2 size={13} /> One above the other</button>
            <button className={`btn small ${layout === 'columns' ? 'primary' : ''}`} onClick={() => setLayout('columns')} data-testid="cmp-columns"><Columns2 size={13} /> Side by side</button>
          </div>
          {frames && <p className="small muted" data-testid="cmp-scale">{`Common scale: ${fmtNum(1 / frames[0].sx, 2)} m per drawing unit horizontally; V.E. ×${fmtNum(ve, 2)}; elevation ${fmtNum(z0, 0)} to ${fmtNum(z1, 0)} m.`}</p>}

          <h4>Ties (where the lines cross)</h4>
          {!ties && items && <Loader2 size={14} className="spin" />}
          {ties && !ties.ties.length && <p className="small muted" data-testid="cmp-no-ties">These section lines do not cross.</p>}
          <Field label="Flag mis-ties larger than (m)"><input type="number" min={0} step={1} value={tol} onChange={(e) => setTol(Math.max(0, +e.target.value || 0))} data-testid="cmp-tol" /></Field>
          {ties?.ties.map((t, k) => {
            const ta = topoAt(t.a, t.d_a);
            const tb = topoAt(t.b, t.d_b);
            return (
              <div className="box" key={k} data-testid={`cmp-tie-${k}`}>
                <div className="small"><strong>{t.a_name} × {t.b_name}</strong>{` — chainage ${fmtNum(t.d_a, 1)} m on ${t.a_name}, ${fmtNum(t.d_b, 1)} m on ${t.b_name}; angle ${fmtNum(t.angle, 1)}°`}</div>
                <table className="grid small cmp-table" data-testid={`cmp-mistie-${k}`}>
                  <colgroup><col style={{ width: '40%' }} /><col /><col /><col /></colgroup>
                  <thead><tr><th>At the tie</th><th>z {t.a_name} (m)</th><th>z {t.b_name} (m)</th><th>Δz (m)</th></tr></thead>
                  <tbody>
                    <tr><td>Topography (DEM of each section)</td><td>{ta === null ? '—' : fmtNum(ta, 1)}</td><td>{tb === null ? '—' : fmtNum(tb, 1)}</td>
                      <td className={ta !== null && tb !== null && Math.abs(tb - ta) > tol ? 'warn-text' : ''}>{ta === null || tb === null ? '—' : dzText(tb - ta)}</td></tr>
                    {t.misties.map((m) => {
                      const bad = m.dz !== null && Math.abs(m.dz) > tol;
                      return (
                        <tr key={`${m.role}-${m.name}`} className={bad ? 'err-row' : ''} data-testid={`cmp-row-${m.name}`}>
                          <td>{m.name} <span className="muted">({m.role})</span></td>
                          <td>{m.z_a.length ? m.z_a.map((z) => fmtNum(z, 1)).join(', ') : 'not at tie'}</td>
                          <td>{m.z_b.length ? m.z_b.map((z) => fmtNum(z, 1)).join(', ') : 'not at tie'}</td>
                          <td>{m.dz === null ? '—' : `${dzText(m.dz)}${bad ? ' ⚠' : ''}`}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            );
          })}
          {ties && [...ties.warnings, ...ties.notes].map((w, i) => <p key={i} className="small muted">{w}</p>)}
        </div>
        <div className="composer-preview section-canvas">
          {items && frames ? (
            <div className={`cmp-grid ${layout}`} data-testid="cmp-grid">
              {items.map((it, i) => (
                <Panel key={it.doc.id} item={it} frame={frames[i]} ve={ve} ties={tiesFor(it.doc.id)} svgRef={(el) => { svgs.current[i] = el; }} />
              ))}
            </div>
          ) : <Loader2 size={20} className="spin" />}
        </div>
      </div>
    </div>
  );
}
