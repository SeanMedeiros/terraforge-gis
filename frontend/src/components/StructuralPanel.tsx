import { Compass, Download, Loader2, X } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { StereoDensity, StereonetResult } from '../api/types';
import { SHAPE_FOR_TYPE } from '../map/geoSymbols';
import { PALETTE, flattenLayers, useStore } from '../store/store';
import { bandColor, bandOf, greatCircle, smallCircleNS, type Projection } from '../utils/stereo';
import { Field, fmtNum } from './ui';

type Convention = 'dip_direction/dip' | 'strike_rhr/dip' | 'trend/plunge';
const isLinearType = (t: string) => ['lineation', 'fold_axis'].includes(SHAPE_FOR_TYPE[t] ?? '');

const SZ = 340;
const R = 150;
const C = SZ / 2;
const px = (p: [number, number]) => [C + p[0] * R, C - p[1] * R] as const;
const path = (pts: [number, number][]) => pts.map((p, i) => `${i ? 'L' : 'M'}${px(p)[0].toFixed(2)},${px(p)[1].toFixed(2)}`).join(' ');

export function downloadSvg(svg: SVGSVGElement | null, name: string) {
  if (!svg) return;
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  const blob = new Blob([`<?xml version="1.0" encoding="UTF-8"?>\n${clone.outerHTML}`], { type: 'image/svg+xml' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function densityImage(d: StereoDensity): string | null {
  if (typeof document === 'undefined') return null;
  const n = d.grid.size;
  const cv = document.createElement('canvas');
  cv.width = n; cv.height = n;
  const ctx = cv.getContext('2d');
  if (!ctx) return null;
  const img = ctx.createImageData(n, n);
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      const k = bandOf(d.grid.values[r][c], d.levels);
      const o = ((n - 1 - r) * n + c) * 4; // grid rows go south→north; image rows north→south
      if (k === 0) { img.data[o + 3] = 0; continue; }
      const hex = bandColor(k - 1);
      img.data[o] = parseInt(hex.slice(1, 3), 16); img.data[o + 1] = parseInt(hex.slice(3, 5), 16); img.data[o + 2] = parseInt(hex.slice(5, 7), 16); img.data[o + 3] = 255;
    }
  }
  ctx.putImageData(img, 0, 0);
  return cv.toDataURL('image/png');
}

function DensityLayer({ d }: { d: StereoDensity }) {
  const href = useMemo(() => densityImage(d), [d]);
  const [x0] = px([d.grid.min, d.grid.max]);
  const [, y0] = px([d.grid.min, d.grid.max]);
  const w = (d.grid.max - d.grid.min) * R;
  return (
    <g clipPath="url(#net-clip)" data-testid="stereo-density">
      {href && <image href={href} x={x0} y={y0} width={w} height={w} preserveAspectRatio="none" opacity={0.9} />}
      {d.contours.map((c) => c.paths.map((p, i) => (
        <path key={`${c.level}-${i}`} d={path(p)} fill="none" stroke="#7a3b05" strokeWidth={0.7}><title>{`${fmtNum(c.level, 2)} ${d.units === 'sigma' ? 'σ' : 'MUD'}`}</title></path>
      )))}
    </g>
  );
}

/** The eigenvector that defines the fabric: the principal axis (largest eigenvalue) of a cluster, the pole of a girdle
 * (smallest eigenvalue), by Woodcock's K. Only its confidence region is drawn; the others are long, thin regions
 * along the girdle or across the cluster and are listed in the table. */
function fabricAxis(st: NonNullable<StereonetResult['stats']>): number {
  const K = st.eigen?.K;
  return K === null || K === undefined || K > 1 ? 2 : 0;
}

export function Stereonet({ res, selected, onPick, net, colors, svgRef, showBingham = false }: {
  res: StereonetResult; selected: Set<number>; onPick: (id: number, add: boolean) => void; net: boolean; colors: Record<string, string>;
  svgRef?: React.Ref<SVGSVGElement>; showBingham?: boolean;
}) {
  const kind = res.projection as Projection;
  const grid = useMemo(() => {
    if (!net) return [];
    const out: string[] = [];
    for (let d = 10; d < 90; d += 10) {
      out.push(path(greatCircle(90, d, kind)), path(greatCircle(270, d, kind)), path(smallCircleNS(d, kind)), path(smallCircleNS(180 - d, kind)));
    }
    return out;
  }, [net, kind]);
  const st = res.stats;
  return (
    <svg ref={svgRef} viewBox={`0 0 ${SZ} ${SZ + 18 + (st?.density ? 42 : 0)}`} width="100%" className="stereonet" data-testid="stereonet" fontFamily="Inter, Arial, sans-serif">
      <rect width={SZ} height={SZ + 18 + (st?.density ? 42 : 0)} fill="#fff" />
      <defs><clipPath id="net-clip"><circle cx={C} cy={C} r={R} /></clipPath></defs>
      {st?.density && <DensityLayer d={st.density} />}
      {grid.map((d, i) => <path key={i} d={d} fill="none" stroke="#d6dbdf" strokeWidth={0.6} />)}
      <circle cx={C} cy={C} r={R} fill="none" stroke="#1d2a33" strokeWidth={1.4} />
      <line x1={C} y1={C - R} x2={C} y2={C - R - 8} stroke="#1d2a33" />
      <text x={C} y={C - R - 10} textAnchor="middle" fontSize={11} fontWeight={700}>N</text>
      <line x1={C - 4} y1={C} x2={C + 4} y2={C} stroke="#1d2a33" strokeWidth={0.8} /><line x1={C} y1={C - 4} x2={C} y2={C + 4} stroke="#1d2a33" strokeWidth={0.8} />
      {res.items.map((it) => it.great_circle && <path key={`g${it.id}`} d={path(it.great_circle)} fill="none" stroke={selected.has(it.id) ? '#e8a400' : '#8a98a3'} strokeWidth={selected.has(it.id) ? 1.4 : 0.6} />)}
      {st?.eigen?.girdle && <path d={path(st.eigen.girdle.xy)} fill="none" stroke="#2f6f8f" strokeWidth={1.4} strokeDasharray="5 3" opacity={st.eigen.K === null || st.eigen.K > 1 ? 0.35 : 1}><title>Best-fit great circle of the poles{st.eigen.K === null || st.eigen.K > 1 ? ' — cluster fabric (K>1): girdle and π-axis are poorly constrained' : ''}</title></path>}
      {st?.fisher.cone && <path d={path(st.fisher.cone) + 'Z'} fill="rgba(201,42,42,.12)" stroke="#c92a2a" strokeWidth={1} />}
      {showBingham && st?.bingham?.ellipses.map((el, i) => i === fabricAxis(st) && el.segments?.map((sg, k) => (
        <path key={`bg${i}-${k}`} d={path(sg)} fill="none" stroke="#7048e8" strokeWidth={1.3} data-testid={`stereo-bingham-${i}`}>
          <title>{`Bingham ${Math.round(st.bingham!.confidence * 100)} % region of ${el.axis}: ${fmtNum(el.semi_angles_deg![0], 1)}° × ${fmtNum(el.semi_angles_deg![1], 1)}°`}</title>
        </path>)))}
      {res.items.map((it) => {
        const [x, y] = px(it.xy);
        const sel = selected.has(it.id);
        const label = res.kind === 'poles_to_planes'
          ? `#${it.id} ${it.type ?? ''}\nplane ${fmtNum(it.dip_direction, 1)}/${fmtNum(it.dip, 1)} (dip dir/dip)\npole ${fmtNum(it.trend, 1)}→${fmtNum(it.plunge, 1)}`
          : `#${it.id} ${it.type ?? ''}\nline ${fmtNum(it.trend, 1)}→${fmtNum(it.plunge, 1)} (trend→plunge)`;
        return (
          <circle key={it.id} cx={x} cy={y} r={sel ? 4.6 : 3.2} fill={sel ? '#ffd400' : colors[String(it.type)] ?? '#1d2a33'} stroke={sel ? '#1d2a33' : '#fff'} strokeWidth={sel ? 1.2 : 0.6}
            style={{ cursor: 'pointer' }} onClick={(e) => onPick(it.id, e.shiftKey)} data-testid="stereo-point">
            <title>{label}</title>
          </circle>
        );
      })}
      {st?.eigen?.pi_axis && (() => {
        const [x, y] = px(st.eigen!.xy[2]);
        return <path d={`M${x},${y - 6} L${x + 5.5},${y + 4} L${x - 5.5},${y + 4} Z`} fill="#2f6f8f" opacity={st.eigen!.K === null || st.eigen!.K > 1 ? 0.35 : 1}><title>{`π-axis (best-fit girdle pole) ${fmtNum(st.eigen!.pi_axis!.trend, 1)}→${fmtNum(st.eigen!.pi_axis!.plunge, 1)}`}</title></path>;
      })()}
      {st && (() => {
        const [x, y] = px(st.fisher.xy);
        return <rect x={x - 4.5} y={y - 4.5} width={9} height={9} fill="#c92a2a" stroke="#fff"><title>{`Fisher mean ${fmtNum(st.fisher.mean_trend, 1)}→${fmtNum(st.fisher.mean_plunge, 1)}`}</title></rect>;
      })()}
      {st?.density && (() => {
        const d = st.density;
        const u = d.units === 'sigma' ? 'σ' : 'MUD';
        const w = Math.min(34, (SZ - 12) / Math.max(1, d.levels.length));
        return (
          <g data-testid="stereo-density-legend" fontSize={8.5} fill="#334">
            {d.levels.map((lv, k) => (
              <g key={lv}><rect x={6 + k * w} y={SZ + 20} width={w} height={8} fill={bandColor(k)} stroke="#7a3b05" strokeWidth={0.4} />
                {(d.levels.length <= 10 || k % 2 === 0) && <text x={6 + k * w} y={SZ + 37}>{`≥${fmtNum(lv, 2)}`}</text>}</g>
            ))}
            <text x={6} y={SZ + 51}>{`${d.method === 'kamb' ? 'Kamb' : 'exp. Kamb'}, ${u}; uniform = ${fmtNum(d.expected_uniform, 2)} ${u}; max ${fmtNum(d.max, 3)}`}</text>
          </g>
        );
      })()}
      <text x={6} y={SZ + 12} fontSize={9.5} fill="#556">{`${res.projection === 'equal_area' ? 'Equal-area (Schmidt)' : 'Equal-angle (Wulff)'}, lower hemisphere · ${res.kind === 'poles_to_planes' ? 'poles to planes' : 'lines'} · N=${res.n_plotted}`}</text>
    </svg>
  );
}

export function RoseDiagram({ rose, title, svgRef }: { rose: { edges: number[]; counts: number[]; n: number; bin_size: number }; title: string; svgRef?: React.Ref<SVGSVGElement> }) {
  const S = 260;
  const c = S / 2;
  const rr = 105;
  const max = Math.max(1, ...rose.counts);
  const wedge = (a0: number, a1: number, r: number) => {
    const p = (a: number) => [c + r * Math.sin((a * Math.PI) / 180), c - r * Math.cos((a * Math.PI) / 180)];
    const [x0, y0] = p(a0);
    const [x1, y1] = p(a1);
    return `M${c},${c} L${x0},${y0} A${r},${r} 0 0 1 ${x1},${y1} Z`;
  };
  return (
    <svg ref={svgRef} viewBox={`0 0 ${S} ${S + 16}`} width="100%" data-testid="rose" fontFamily="Inter, Arial, sans-serif">
      <rect width={S} height={S + 16} fill="#fff" />
      {[0.25, 0.5, 0.75, 1].map((f) => <circle key={f} cx={c} cy={c} r={rr * Math.sqrt(f)} fill="none" stroke="#e1e5e8" strokeWidth={0.7} />)}
      {rose.counts.map((n, i) => n > 0 && (
        <path key={i} d={wedge(rose.edges[i], rose.edges[i + 1], rr * Math.sqrt(n / max))} fill="#2f6f8f" fillOpacity={0.75} stroke="#fff" strokeWidth={0.5}>
          <title>{`${rose.edges[i]}–${rose.edges[i + 1]}°: ${n}`}</title>
        </path>
      ))}
      <circle cx={c} cy={c} r={rr} fill="none" stroke="#1d2a33" strokeWidth={1} />
      <text x={c} y={c - rr - 6} textAnchor="middle" fontSize={10} fontWeight={700}>N</text>
      <text x={4} y={S + 11} fontSize={9.5} fill="#556">{`${title} · bin ${rose.bin_size}° · max ${max} · petal radius ∝ √count`}</text>
    </svg>
  );
}

export function StructuralPanel() {
  const st = useStore();
  const pointLayers = flattenLayers(st.layers).filter((l) => l.kind === 'vector' && l.datasetId && (st.datasets[l.datasetId]?.geometry_type ?? '').includes('Point'));
  const act = pointLayers.find((l) => l.id === st.activeLayerId) ?? pointLayers[0];
  const [layerId, setLayerId] = useState<string | undefined>(act?.id);
  const layer = pointLayers.find((l) => l.id === layerId);
  const ds = layer?.datasetId ? st.datasets[layer.datasetId] : undefined;
  const fields = (ds?.metadata.fields ?? []).map((f) => f.name);
  const [conv, setConv] = useState<Convention>('dip_direction/dip');
  const [azF, setAzF] = useState('');
  const [incF, setIncF] = useState('');
  const [typeF, setTypeF] = useState('');
  const [typeVals, setTypeVals] = useState<{ value: string; on: boolean }[]>([]);
  // The type list loads after the field names: plotting before it arrives would send an empty type filter and plot
  // nothing, so Plot waits for it.
  const [typesReady, setTypesReady] = useState(true);
  const [proj, setProj] = useState<Projection>('equal_area');
  const [gc, setGc] = useState(false);
  const [dens, setDens] = useState<'none' | 'kamb' | 'exponential_kamb'>('none');
  const [densU, setDensU] = useState<'sigma' | 'mud'>('sigma');
  const [net, setNet] = useState(true);
  const [selOnly, setSelOnly] = useState(false);
  const [decl, setDecl] = useState(false);
  const [bin, setBin] = useState(10);
  const [roseQ, setRoseQ] = useState<'strike' | 'dip_direction'>('strike');
  const [bing, setBing] = useState(true);
  const [res, setRes] = useState<StereonetResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [hasDecl, setHasDecl] = useState(false);
  const stereoRef = useRef<SVGSVGElement>(null);
  const roseRef = useRef<SVGSVGElement>(null);

  useEffect(() => {
    if (!ds) return;
    setRes(null);
    api.structuralFields(ds.id).then((s) => {
      setHasDecl(!!s.declination);
      setTypeF(s.type_field ?? '');
      if (s.planar.dip_direction && s.planar.dip) { setConv('dip_direction/dip'); setAzF(s.planar.dip_direction); setIncF(s.planar.dip); }
      else if (s.planar.strike_rhr && s.planar.dip) { setConv('strike_rhr/dip'); setAzF(s.planar.strike_rhr); setIncF(s.planar.dip); }
      else if (s.linear.trend && s.linear.plunge) { setConv('trend/plunge'); setAzF(s.linear.trend); setIncF(s.linear.plunge); }
    }).catch(() => undefined);
  }, [ds?.id]);

  useEffect(() => {
    if (!ds || !typeF) { setTypeVals([]); setTypesReady(true); return; }
    let live = true;
    setTypesReady(false);
    api.uniqueValues(ds.id, typeF).then((vals) => {
      if (!live) return;
      const linear = conv === 'trend/plunge';
      setTypeVals(vals.filter((v) => v.value !== null).map((v) => ({ value: String(v.value), on: SHAPE_FOR_TYPE[String(v.value)] ? isLinearType(String(v.value)) === linear : true })));
    }).catch(() => { if (live) setTypeVals([]); }).finally(() => { if (live) setTypesReady(true); });
    return () => { live = false; };
  }, [ds?.id, typeF, conv]);

  const selected = new Set(st.selection && st.selection.layerId === layer?.id ? st.selection.ids : []);
  const colors = Object.fromEntries(typeVals.map((t, i) => [t.value, PALETTE[i % PALETTE.length]]));

  const run = async () => {
    if (!ds || !azF || !incF || !typesReady) return;
    setBusy(true);
    try {
      const r = await api.stereonet(ds.id, {
        convention: conv, azimuth_field: azF, inclination_field: incF, projection: proj, great_circles: gc, rose_bin: bin,
        type_field: typeF || null, types: typeF ? typeVals.filter((t) => t.on).map((t) => t.value) : null,
        ids: selOnly ? [...selected] : null, declination: decl ? 'field' : 'none',
        contours: dens, contour_units: densU,
      });
      setRes(r);
      for (const w of r.warnings) st.toast('warning', w);
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };

  const pick = (id: number, add: boolean) => {
    if (!layer) return;
    const ids = add ? (selected.has(id) ? [...selected].filter((x) => x !== id) : [...selected, id]) : [id];
    st.setSelection(ids.length ? { layerId: layer.id, ids } : null);
  };

  const f = res?.stats?.fisher;
  const e = res?.stats?.eigen;
  const rose = roseQ === 'dip_direction' && res?.rose_dip_direction ? res.rose_dip_direction : res?.rose;
  const azLabel = conv === 'dip_direction/dip' ? 'Dip direction field' : conv === 'strike_rhr/dip' ? 'Strike (RHR) field' : 'Trend field';
  const incLabel = conv === 'trend/plunge' ? 'Plunge field' : 'Dip field';

  return (
    <div className="panel side-panel structural" data-testid="structural-panel">
      <div className="panel-head"><span><Compass size={14} /> Structural analysis</span><button className="icon-btn" onClick={() => st.togglePanel('structural', false)}><X size={14} /></button></div>
      <div className="panel-body">
        {!pointLayers.length && <p className="muted small">Add a point layer with orientation data (e.g. a layer created from the <em>Structural measurement</em> schema).</p>}
        {!!pointLayers.length && (
          <>
            <Field label="Layer"><select value={layerId} onChange={(e) => setLayerId(e.target.value)} data-testid="st-layer">{pointLayers.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select></Field>
            <Field label="Measurement convention" hint="Stated explicitly — never inferred. Strike requires the right-hand rule.">
              <select value={conv} onChange={(e) => setConv(e.target.value as Convention)} data-testid="st-convention">
                <option value="dip_direction/dip">Planes: dip direction / dip</option>
                <option value="strike_rhr/dip">Planes: strike (right-hand rule) / dip</option>
                <option value="trend/plunge">Lines: trend / plunge</option>
              </select>
            </Field>
            <div className="row gap">
              <Field label={azLabel}><select value={azF} onChange={(e) => setAzF(e.target.value)}><option value="">—</option>{fields.map((n) => <option key={n}>{n}</option>)}</select></Field>
              <Field label={incLabel}><select value={incF} onChange={(e) => setIncF(e.target.value)}><option value="">—</option>{fields.map((n) => <option key={n}>{n}</option>)}</select></Field>
            </div>
            <Field label="Type field (optional)"><select value={typeF} onChange={(e) => setTypeF(e.target.value)}><option value="">—</option>{fields.map((n) => <option key={n}>{n}</option>)}</select></Field>
            {!!typeVals.length && (
              <div className="type-chips">
                {typeVals.map((t, i) => (
                  <label key={t.value} className="chip"><input type="checkbox" checked={t.on} onChange={(e) => setTypeVals(typeVals.map((x, j) => (j === i ? { ...x, on: e.target.checked } : x)))} />
                    <i style={{ background: PALETTE[i % PALETTE.length] }} />{t.value}</label>
                ))}
              </div>
            )}
            <div className="row gap wrap">
              <Field label="Projection"><select value={proj} onChange={(e) => setProj(e.target.value as Projection)}><option value="equal_area">Equal-area (Schmidt)</option><option value="equal_angle">Equal-angle (Wulff)</option></select></Field>
              <Field label="Density contours" hint="Kamb (1959) counting cone, or the smoothed exponential Kamb of Vollmer (1995). Random data give 3σ.">
                <select value={dens} onChange={(e) => setDens(e.target.value as typeof dens)} data-testid="st-contours">
                  <option value="none">none</option><option value="exponential_kamb">exponential Kamb</option><option value="kamb">Kamb (counting cone)</option>
                </select>
              </Field>
              {dens !== 'none' && <Field label="Units"><select value={densU} onChange={(e) => setDensU(e.target.value as typeof densU)} data-testid="st-contour-units"><option value="sigma">σ (2σ intervals)</option><option value="mud">multiples of uniform</option></select></Field>}
              <Field label="Rose bin"><select value={bin} onChange={(e) => setBin(Number(e.target.value))}>{[5, 10, 15, 20, 30].map((b) => <option key={b} value={b}>{b}°</option>)}</select></Field>
            </div>
            <div className="checks small">
              <label className="check"><input type="checkbox" checked={net} onChange={(e) => setNet(e.target.checked)} /> net graticule (10°)</label>
              {conv !== 'trend/plunge' && <label className="check"><input type="checkbox" checked={gc} onChange={(e) => setGc(e.target.checked)} /> great circles</label>}
              <label className="check"><input type="checkbox" checked={selOnly} onChange={(e) => setSelOnly(e.target.checked)} /> only features selected on the map ({selected.size})</label>
              {hasDecl && <label className="check"><input type="checkbox" checked={decl} onChange={(e) => setDecl(e.target.checked)} /> apply declination to magnetic-north azimuths</label>}
            </div>
            <button className="btn primary" disabled={!azF || !incF || !typesReady || busy} onClick={run} data-testid="st-run">{busy && <Loader2 size={14} className="spin" />} Plot</button>
          </>
        )}
        {res && (
          <div className="stereo-out">
            {res.n_plotted === 0 ? <div className="warn-box small">No valid orientations to plot.</div> : (
              <>
                <Stereonet res={res} selected={selected} onPick={pick} net={net} colors={colors} svgRef={stereoRef} showBingham={bing} />
                <div className="legend-inline small">
                  <span><i className="lg-sq" /> Fisher mean{f?.alpha95 ? ` + α95 cone` : ''}</span>
                  {e?.pi_axis && <span><i className="lg-tri" /> π-axis / best-fit girdle (dashed)</span>}
                  {res.stats?.bingham && <label className="check"><input type="checkbox" checked={bing} onChange={(ev) => setBing(ev.target.checked)} data-testid="st-bingham" /> <i className="lg-line" style={{ borderColor: '#7048e8' }} /> Bingham 95 % region ({e?.K === null || (e?.K ?? 2) > 1 ? 'mean axis' : 'girdle pole / π-axis'})</label>}
                </div>
                <table className="kv small" data-testid="st-stats"><tbody>
                  <tr><th>N plotted / records</th><td>{res.n_plotted} / {res.n_records}{res.skipped.length ? ` (${res.skipped.length} skipped)` : ''}</td></tr>
                  {f?.mean_plane && <tr><th>Mean plane (dip dir/dip)</th><td className="mono">{fmtNum(f.mean_plane.dip_direction, 1)} / {fmtNum(f.mean_plane.dip, 1)}</td></tr>}
                  {f && <tr><th>{res.kind === 'poles_to_planes' ? 'Mean pole' : 'Mean line'} (trend→plunge)</th><td className="mono">{fmtNum(f.mean_trend, 1)} → {fmtNum(f.mean_plunge, 1)}</td></tr>}
                  {f && <tr><th>R̄ · Fisher κ · α95</th><td className="mono">{fmtNum(f.mean_resultant_length, 3)} · {f.kappa === null ? '∞' : fmtNum(f.kappa, 1)} · {f.alpha95 === null ? '—' : `${fmtNum(f.alpha95, 2)}°`}</td></tr>}
                  {e && <tr><th>Eigenvalues S1 S2 S3</th><td className="mono">{e.eigenvalues.map((v) => v.toFixed(3)).join('  ')}</td></tr>}
                  {res.stats?.density && (() => {
                    const d = res.stats.density;
                    const u = d.units === 'sigma' ? 'σ' : 'MUD';
                    return (<>
                      <tr><th>Density maximum</th><td className="mono" data-testid="st-density-max">{fmtNum(d.max, 3)} {u} at {fmtNum(d.max_trend, 1)} → {fmtNum(d.max_plunge, 1)}</td></tr>
                      <tr><th>{d.method === 'kamb' ? 'Kamb counting cone' : 'Exponential Kamb'}</th><td className="mono">{d.counting_angle_deg !== null ? `half-angle ${fmtNum(d.counting_angle_deg, 2)}° (${fmtNum(d.counting_area_percent, 3)} % of sphere)` : `kernel for N=${d.n}`}; uniform = {fmtNum(d.expected_uniform, 2)} {u}</td></tr>
                    </>);
                  })()}
                  {e && <tr><th>Woodcock K · C</th><td className="mono">{e.K === null ? '∞' : fmtNum(e.K, 2)} · {e.C === null ? '∞' : fmtNum(e.C, 2)} <span className="muted">({e.K === null || e.K > 1 ? 'cluster' : 'girdle'})</span></td></tr>}
                  {e?.pi_axis && <tr><th>π-axis (trend→plunge)</th><td className="mono">{fmtNum(e.pi_axis.trend, 1)} → {fmtNum(e.pi_axis.plunge, 1)}</td></tr>}
                  {res.stats?.bingham && (() => {
                    const b = res.stats.bingham;
                    return (<>
                      <tr><th>Bingham k1 · k2 (k3 = 0)</th><td className="mono" data-testid="st-bingham-k">{fmtNum(b.k[0], 2)} · {fmtNum(b.k[1], 2)}</td></tr>
                      {b.ellipses.map((el, i) => (
                        <tr key={i}><th>{`${Math.round(b.confidence * 100)} % region, ${el.axis} ${fmtNum(b.axes[i][0], 1)}→${fmtNum(b.axes[i][1], 1)}`}</th>
                          <td className="mono">{el.semi_angles_deg ? `${fmtNum(el.semi_angles_deg[0], 1)}° × ${fmtNum(el.semi_angles_deg[1], 1)}°` : <span className="muted">undefined (eigenvalues too close)</span>}</td></tr>
                      ))}
                    </>);
                  })()}
                </tbody></table>
                <div className="row gap">
                  <button className="btn small" onClick={() => downloadSvg(stereoRef.current, 'stereonet.svg')}><Download size={13} /> Stereonet SVG</button>
                  <button className="btn small" onClick={() => {
                    const blob = new Blob([JSON.stringify({ dataset_id: ds?.id, layer: layer?.name, request: { conv, azF, incF, typeF, proj }, result: { ...res, items: undefined } }, null, 2)], { type: 'application/json' });
                    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'stereonet_stats.json'; a.click();
                  }}><Download size={13} /> Statistics JSON</button>
                </div>
                {rose && (
                  <>
                    {conv !== 'trend/plunge' && (
                      <div className="row gap small"><label className="check"><input type="radio" checked={roseQ === 'strike'} onChange={() => setRoseQ('strike')} /> strike (axial)</label>
                        <label className="check"><input type="radio" checked={roseQ === 'dip_direction'} onChange={() => setRoseQ('dip_direction')} /> dip direction</label></div>
                    )}
                    <RoseDiagram rose={rose} svgRef={roseRef} title={conv === 'trend/plunge' ? 'Trend (axial)' : roseQ === 'strike' ? 'Strike (axial, mirrored)' : 'Dip direction'} />
                    <button className="btn small" onClick={() => downloadSvg(roseRef.current, 'rose.svg')}><Download size={13} /> Rose SVG</button>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
