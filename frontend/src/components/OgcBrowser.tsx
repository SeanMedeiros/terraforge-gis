import { Globe, KeyRound, Plus, Search, Star, Trash2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { LayerItem, OgcCredential, OgcKind, OgcLayer, OgcService, StacItem, StacSearchResult, VectorTileLayer } from '../api/types';
import { MVT_PALETTE } from '../map/layerSync';
import { newId, useStore } from '../store/store';
import { Field, Modal } from './ui';

const KIND_LABEL: Record<string, string> = {
  auto: 'Detect automatically', wms: 'OGC WMS', wmts: 'OGC WMTS', wfs: 'OGC WFS', ogcapi: 'OGC API (Features, Tiles, Maps)', stac: 'STAC catalog / API',
};

const credOf = (svc: OgcService) => (typeof svc.extra.credential_id === 'string' ? svc.extra.credential_id : null);

/** Origin (scheme://host:port) as the server normalises it, or null for an invalid address. */
export function originOf(url: string): string | null {
  try {
    const u = new URL(url.trim());
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    const port = u.port || (u.protocol === 'https:' ? '443' : '80');
    return `${u.protocol}//${u.hostname.toLowerCase()}:${port}`;
  } catch { return null; }
}

const AUTH_LABEL: Record<OgcCredential['auth_type'], string> = {
  basic: 'HTTP Basic (user name and password)', bearer: 'Bearer token', header: 'API key in a request header', query: 'API key in a query parameter',
};

const fmtBox = (b: number[] | null | undefined) => (b ? b.map((v) => v.toFixed(3)).join(', ') : '—');
const fmtSize = (n: number | null | undefined) => (n == null ? '' : n > 1e9 ? `${(n / 1e9).toFixed(2)} GB` : n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.ceil(n / 1e3)} kB`);

/** Map-layer spec (from the backend's normalised description) → project layer. */
export function serviceLayerItem(svc: OgcService, layer: OgcLayer, spec: Record<string, unknown> & { kind: 'wms' | 'xyz' | 'mvt'; url: string }, style?: string): LayerItem {
  const attribution = [svc.title, svc.access_constraints && !/^none$/i.test(svc.access_constraints) ? svc.access_constraints : null].filter(Boolean).join(' — ');
  return {
    id: newId(), type: 'layer', kind: spec.kind, name: layer.title || layer.id, visible: true, opacity: 1,
    service: {
      url: spec.url,
      layers: typeof spec.layers === 'string' ? spec.layers : undefined,
      styles: style ?? (typeof spec.styles === 'string' ? spec.styles : undefined),
      format: typeof spec.format === 'string' ? spec.format : undefined,
      version: typeof spec.version === 'string' ? spec.version : undefined,
      minzoom: typeof spec.minzoom === 'number' ? spec.minzoom : undefined,
      maxzoom: typeof spec.maxzoom === 'number' ? spec.maxzoom : undefined,
      tileSize: typeof spec.tileSize === 'number' ? spec.tileSize : undefined,
      bounds: (spec.bounds as number[] | null | undefined) ?? layer.bbox_wgs84,
      attribution: attribution || undefined,
      credential_id: credOf(svc) ?? undefined,
      vector_layers: spec.kind === 'mvt' ? ((spec.vector_layers as VectorTileLayer[] | undefined) ?? []).map((v, k) => ({ ...v, color: MVT_PALETTE[k % MVT_PALETTE.length], visible: true })) : undefined,
      info: spec.kind === 'wms' ? ((spec.info as { url: string; formats: string[] } | undefined) ?? null)
        : svc.kind === 'wmts' ? ((spec.info as { kind: 'wmts'; templates: Record<string, string> } | undefined) ?? null) : undefined,
      origin: { kind: svc.kind, capabilities: svc.url, layer: layer.id, title: svc.title, api: typeof spec.api === 'string' ? spec.api : undefined },
    },
  };
}

export function OgcBrowserDialog({ onClose }: { onClose: () => void }) {
  const st = useStore();
  const [url, setUrl] = useState('');
  const [kind, setKind] = useState<OgcKind>('auto');
  const [svc, setSvc] = useState<OgcService | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [selId, setSelId] = useState<string | null>(null);
  const [creds, setCreds] = useState<OgcCredential[]>([]);
  const [credId, setCredId] = useState<string>('');
  const pid = st.project?.id;
  useEffect(() => { if (pid) api.ogcCredentials(pid).then(setCreds).catch(() => setCreds([])); }, [pid]);

  const connect = async (u = url, k = kind, c = credId) => {
    if (!/^https?:\/\//i.test(u.trim())) { setError('Enter an http:// or https:// address'); return; }
    setBusy(true); setError(null); setSvc(null); setSelId(null);
    try {
      const s = await api.ogcInspect(u.trim(), k, c || null);
      setSvc({ ...s, extra: { ...s.extra, credential_id: c || null } });
      if (s.layers.length === 1) setSelId(s.layers[0].id);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };

  const layers = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return (svc?.layers ?? []).filter((l) => !f || l.id.toLowerCase().includes(f) || l.title.toLowerCase().includes(f) || l.keywords.some((k) => k.toLowerCase().includes(f)));
  }, [svc, filter]);
  const sel = svc?.layers.find((l) => l.id === selId) ?? null;

  return (
    <Modal title="Connect to OGC / STAC service" onClose={onClose} width={980} testId="ogc-dialog">
      <div className="warn-box small">Requests go from TerraForge to the address you enter, and map tiles are loaded by your browser from that server — except tiles of services with a credential and of grids reprojected to Web Mercator, which pass through TerraForge. Your project data is not sent; only the area you choose to download is part of a request. Respect each provider's terms and attribution. Without these services the application works fully offline.</div>
      <div className="ogc-connect">
        <Field label="Service address"><input data-testid="ogc-url" value={url} placeholder="https://example.org/geoserver/wms  ·  https://…/ogcapi  ·  https://…/stac" onChange={(e) => setUrl(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void connect(); }} /></Field>
        <Field label="Type"><select value={kind} onChange={(e) => setKind(e.target.value as OgcKind)}>{Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        <button className="btn primary" data-testid="ogc-connect" disabled={busy} onClick={() => void connect()}><Globe size={14} /> {busy ? 'Connecting…' : 'Connect'}</button>
        <button className="btn" disabled={!svc} title="Keep this connection in the project" onClick={() => { if (svc) { st.saveConnection({ id: '', name: svc.title || url, url: url.trim(), kind: svc.kind, credential_id: credOf(svc) }); st.toast('success', 'Connection saved in the project'); } }}><Star size={14} /> Save</button>
      </div>
      <AuthPicker url={url} creds={creds} credId={credId} onChange={setCredId}
        onCreated={(c) => { setCreds((x) => [...x, c]); setCredId(c.id); }}
        onDeleted={(id) => { setCreds((x) => x.filter((c) => c.id !== id)); if (credId === id) setCredId(''); }} />
      {st.connections.length > 0 && (
        <div className="ogc-saved small">
          <span className="muted">Saved:</span>
          {st.connections.map((c) => (
            <span key={c.id} className="chip">
              <button className="link" onClick={() => { setUrl(c.url); setKind(c.kind); setCredId(c.credential_id ?? ''); void connect(c.url, c.kind, c.credential_id ?? ''); }} title={c.url}>{c.name} <span className="muted">({c.kind.toUpperCase()})</span></button>
              <button className="icon-btn" title="Remove saved connection" onClick={() => st.removeConnection(c.id)}><Trash2 size={12} /></button>
            </span>
          ))}
        </div>
      )}
      {error && <div className="err-box small" data-testid="ogc-error">{error}</div>}
      {svc && (
        <div className="ogc-body">
          <div className="ogc-list">
            <div className="ogc-svc">
              <b>{svc.title || svc.url}</b> <span className="badge">{svc.kind.toUpperCase()}{svc.version ? ` ${svc.version}` : ''}</span>
              {svc.provider && <div className="muted small">{svc.provider}</div>}
              {(svc.access_constraints || svc.fees) && <div className="small">Terms: {[svc.access_constraints, svc.fees && `fees: ${svc.fees}`].filter(Boolean).join(' · ')}</div>}
              {svc.warnings.map((w) => <div key={w} className="small warn">{w}</div>)}
            </div>
            <input placeholder={`Filter ${svc.layers.length} layers…`} value={filter} onChange={(e) => setFilter(e.target.value)} />
            <ul data-testid="ogc-layers">
              {layers.map((l) => (
                <li key={l.id} className={l.id === selId ? 'sel' : ''} onClick={() => setSelId(l.id)} title={l.id}>
                  <span>{l.title}</span>
                  <span className="ogc-tags">
                    {(!!l.add || !!l.extra.tilesets_url) && <i title="Can be shown on the map">map</i>}
                    {(l.add?.kind === 'mvt' || !!l.extra.vector_tilesets_url) && <i title="Vector tiles">vt</i>}
                    {l.imports.some((i) => i.kind !== 'stac-search') && <i title="Features can be imported">data</i>}
                    {l.imports.some((i) => i.kind === 'stac-search') && <i title="STAC collection: search items">items</i>}
                    {!l.add && !l.extra.tilesets_url && !l.extra.vector_tilesets_url && !l.imports.length && <i className="off" title={l.unsupported ?? ''}>n/a</i>}
                  </span>
                </li>
              ))}
              {!layers.length && <li className="muted">No layers{filter ? ' match the filter' : ''}.</li>}
            </ul>
          </div>
          <div className="ogc-detail">
            {sel ? <LayerDetail key={sel.id} svc={svc} layer={sel} onAdded={onClose} /> : svc.kind === 'stac' && svc.extra.search_url ? <StacPanel svc={svc} collection={null} /> : <div className="muted empty">Select a layer.</div>}
          </div>
        </div>
      )}
    </Modal>
  );
}

function LayerDetail({ svc, layer, onAdded }: { svc: OgcService; layer: OgcLayer; onAdded: () => void }) {
  const st = useStore();
  const [style, setStyle] = useState(layer.styles.find((s) => s.default)?.name ?? '');
  const [busy, setBusy] = useState(false);
  const center = (): number[] | null => {
    const b = layer.bbox_wgs84;
    if (b) return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
    const v = st.viewBounds;
    return v ? [(v[0] + v[2]) / 2, (v[1] + v[3]) / 2] : null;
  };
  const addToMap = async (which: 'map' | 'vector' = 'map') => {
    setBusy(true);
    try {
      let spec = which === 'map' ? layer.add : null;
      if (!spec && which === 'map' && typeof layer.extra.tilesets_url === 'string') spec = await api.ogcTiles(layer.extra.tilesets_url, credOf(svc));
      if (!spec && which === 'vector' && typeof layer.extra.vector_tilesets_url === 'string') spec = await api.ogcTiles(layer.extra.vector_tilesets_url, credOf(svc), 'vector', center());
      if (spec?.kind === 'mvt' && !spec.vector_layers) {
        const r = await api.ogcVectorLayers({ url: spec.url, center: center(), minzoom: (spec.minzoom as number | undefined) ?? 0, maxzoom: (spec.maxzoom as number | undefined) ?? 22, credential_id: credOf(svc) });
        spec = { ...spec, vector_layers: r.vector_layers, layers_from: r.layers_from };
      }
      if (!spec) return;
      st.addLayer(serviceLayerItem(svc, layer, spec, svc.kind === 'wms' ? style : undefined));
      st.toast('success', `Added ${layer.title}`);
      onAdded();
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  const feat = layer.imports.find((i) => i.kind === 'wfs' || i.kind === 'ogcapi-features');
  return (
    <div data-testid="ogc-detail">
      <h3 className="ogc-title">{layer.title}</h3>
      <div className="muted small">{layer.id}</div>
      {layer.abstract && <p className="small ogc-abstract">{layer.abstract}</p>}
      <table className="kv small"><tbody>
        <tr><th>Extent (WGS 84)</th><td>{fmtBox(layer.bbox_wgs84)}</td></tr>
        {layer.crs.length > 0 && <tr><th>CRS</th><td>{layer.crs.slice(0, 12).join(', ')}{layer.crs.length > 12 ? ` … (+${layer.crs.length - 12})` : ''}</td></tr>}
        {layer.formats.length > 0 && <tr><th>Formats</th><td>{layer.formats.slice(0, 8).join(', ')}</td></tr>}
        {layer.keywords.length > 0 && <tr><th>Keywords</th><td>{layer.keywords.join(', ')}</td></tr>}
        {typeof layer.extra.license === 'string' && <tr><th>Licence</th><td>{layer.extra.license}</td></tr>}
      </tbody></table>
      {(!!layer.add || !!layer.extra.tilesets_url) && (
        <div className="ogc-action">
          {svc.kind === 'wms' && layer.styles.length > 1 && (
            <Field label="Style"><select value={style} onChange={(e) => setStyle(e.target.value)}><option value="">Server default</option>{layer.styles.map((s) => <option key={s.name ?? ''} value={s.name ?? ''}>{s.title || s.name}</option>)}</select></Field>
          )}
          <button className="btn primary" data-testid="ogc-add" disabled={busy} onClick={() => void addToMap('map')}><Plus size={14} /> Add to map</button>
          <span className="muted small">{layer.add?.kind === 'wms' ? 'WMS GetMap in EPSG:3857' : layer.add?.kind === 'mvt' ? `Vector tiles${typeof layer.add.minzoom === 'number' ? `, zoom ${layer.add.minzoom}–${layer.add.maxzoom}` : ''}, drawn here from the data` : layer.add?.reprojected_from ? `Tile grid in ${String(layer.add.reprojected_from)}: reprojected to Web Mercator by TerraForge (resampled images, for display)` : layer.add ? `Tiles${typeof layer.add.minzoom === 'number' ? `, zoom ${layer.add.minzoom}–${layer.add.maxzoom}` : ''}${typeof layer.add.api === 'string' ? ` (${layer.add.api})` : ''}` : 'OGC API - Tiles (WebMercatorQuad)'}</span>
        </div>
      )}
      {typeof layer.extra.vector_tilesets_url === 'string' && (
        <div className="ogc-action">
          <button className={`btn ${layer.add || layer.extra.tilesets_url ? '' : 'primary'}`} data-testid="ogc-add-vector" disabled={busy} onClick={() => void addToMap('vector')}><Plus size={14} /> Add vector tiles</button>
          <span className="muted small">OGC API - Tiles, Mapbox Vector Tiles (WebMercatorQuad): drawn here from the data, one colour per source layer; identify reads the rendered features.</span>
        </div>
      )}
      {feat && <FeatureImport svc={svc} layer={layer} spec={feat} />}
      {layer.imports.some((i) => i.kind === 'stac-search') && <StacPanel svc={svc} collection={layer.id} />}
      {layer.unsupported && <div className="warn-box small">{layer.unsupported}</div>}
    </div>
  );
}

function useImportedLayer() {
  const st = useStore();
  return (ds: Parameters<typeof st.addDatasetLayer>[0] & { import_warnings?: string[] }) => {
    useStore.setState((s) => ({ datasets: { ...s.datasets, [ds.id]: ds } }));
    st.addDatasetLayer(ds);
    st.toast('success', `Imported ${ds.name}`);
    for (const w of ds.import_warnings ?? []) st.toast('warning', w);
  };
}

function FeatureImport({ svc, layer, spec }: { svc: OgcService; layer: OgcLayer; spec: OgcLayer['imports'][number] }) {
  const st = useStore();
  const imported = useImportedLayer();
  const [maxFeatures, setMaxFeatures] = useState(10000);
  const [inView, setInView] = useState(true);
  const [name, setName] = useState(layer.title);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    if (!st.project) return;
    setBusy(true);
    try {
      const body: Record<string, unknown> = { source: spec.kind, service_url: svc.kind === 'wfs' ? (svc.extra.getfeature_url as string) || svc.url : svc.url, name, max_features: maxFeatures, credential_id: credOf(svc) };
      if (inView && st.viewBounds) body.bbox = st.viewBounds;
      if (spec.kind === 'wfs') Object.assign(body, { version: svc.version, type_name: spec.type_name, crs: spec.crs, format: spec.format, paging: !!spec.paging, page_size: spec.page_size ?? null });
      else body.items_url = spec.items_url;
      imported(await api.ogcImport(st.project.id, body));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="ogc-action col">
      <b className="small">Import features as a project dataset</b>
      <div className="row gap wrap">
        <Field label="Dataset name"><input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Maximum features"><input type="number" min={1} max={1000000} value={maxFeatures} onChange={(e) => setMaxFeatures(Math.max(1, Number(e.target.value) || 1))} /></Field>
        <label className="small row-gap"><input type="checkbox" checked={inView} onChange={(e) => setInView(e.target.checked)} /> Only the current map view</label>
      </div>
      <div className="row gap">
        <button className="btn primary" data-testid="ogc-import" disabled={busy} onClick={() => void run()}>{busy ? 'Downloading…' : 'Download and import'}</button>
        <span className="muted small">{spec.kind === 'wfs' ? `WFS GetFeature · ${spec.format ?? 'GML (server default)'} · ${spec.crs ?? 'default CRS'} · ${spec.paging ? `paged (STARTINDEX/COUNT${spec.page_size ? `, up to ${spec.page_size} per request` : ''})` : 'one request (the server declares no paging)'}` : 'OGC API - Features items (GeoJSON, CRS84), all pages up to the maximum'}</span>
      </div>
    </div>
  );
}

function StacPanel({ svc, collection }: { svc: OgcService; collection: string | null }) {
  const st = useStore();
  const imported = useImportedLayer();
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [inView, setInView] = useState(true);
  const [limit, setLimit] = useState(50);
  const [res, setRes] = useState<StacSearchResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const search = async () => {
    setBusy('search');
    try {
      const methods = (svc.extra.search_methods as string[] | undefined) ?? ['POST'];
      const coll = collection ?? undefined;
      const self = svc.layers.find((l) => l.id === collection)?.extra.self as string | undefined;
      setRes(await api.stacSearch({
        credential_id: credOf(svc),
        url: !svc.extra.search_url && self ? self : svc.url, search_url: svc.extra.search_url ?? null,
        method: methods.includes('POST') ? 'POST' : 'GET', collections: coll ? [coll] : null,
        bbox: inView ? st.viewBounds : null, datetime: dateFrom || dateTo ? `${dateFrom || '..'}/${dateTo || '..'}` : null, limit,
      }));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(null); }
  };
  const importAsset = async (item: StacItem, key: string) => {
    const a = item.assets.find((x) => x.key === key);
    if (!a?.importable || !st.project) return;
    setBusy(`${item.id}/${key}`);
    try {
      imported(await api.ogcImport(st.project.id, {
        credential_id: credOf(svc),
        source: 'stac-asset', service_url: svc.url, asset_href: a.href, asset_key: a.key, asset_kind: a.importable,
        asset_size: a.size, item: { id: item.id, collection: item.collection, datetime: item.datetime, self: item.self },
      }));
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(null); }
  };
  return (
    <div className="ogc-action col" data-testid="stac-panel">
      <b className="small">Search items{collection ? ` in ${collection}` : ''}</b>
      <div className="row gap wrap">
        <Field label="From (date)"><input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></Field>
        <Field label="To (date)"><input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></Field>
        <Field label="Max items"><input type="number" min={1} max={500} value={limit} onChange={(e) => setLimit(Math.min(500, Math.max(1, Number(e.target.value) || 1)))} /></Field>
        <label className="small row-gap"><input type="checkbox" checked={inView} onChange={(e) => setInView(e.target.checked)} /> Current map view</label>
        <button className="btn" data-testid="stac-search" disabled={!!busy} onClick={() => void search()}><Search size={14} /> {busy === 'search' ? 'Searching…' : 'Search'}</button>
      </div>
      {res && (
        <>
          <div className="muted small">{res.items.length} item(s){res.matched != null ? ` of ${res.matched} matching` : ''}{res.more ? '; more are available — narrow the search' : ''}.</div>
          <ul className="stac-items" data-testid="stac-items">
            {res.items.map((it) => (
              <li key={it.id}>
                <div><b>{it.id}</b> <span className="muted small">{it.datetime ?? ''}{typeof it.properties['eo:cloud_cover'] === 'number' ? ` · cloud ${it.properties['eo:cloud_cover']}%` : ''}</span></div>
                <div className="row-gap wrap small">
                  {it.assets.map((a) => (
                    <span key={a.key} className="chip" title={`${a.type ?? 'unknown type'}\n${a.href}`}>
                      {a.title || a.key}{a.size ? ` (${fmtSize(a.size)})` : ''}
                      {a.importable && <button className="link" disabled={!!busy} data-testid={`stac-import-${a.key}`} onClick={() => void importAsset(it, a.key)}>{busy === `${it.id}/${a.key}` ? 'importing…' : `import ${a.importable}`}</button>}
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/** Choose, add or delete the saved credential sent to the service. Secrets are typed here once, sent to the server,
 *  stored there encrypted and never shown again. */
function AuthPicker({ url, creds, credId, onChange, onCreated, onDeleted }: {
  url: string; creds: OgcCredential[]; credId: string; onChange: (id: string) => void;
  onCreated: (c: OgcCredential) => void; onDeleted: (id: string) => void;
}) {
  const st = useStore();
  const origin = originOf(url);
  const usable = creds.filter((c) => !origin || c.origin === origin);
  const [adding, setAdding] = useState(false);
  const [label, setLabel] = useState('');
  const [type, setType] = useState<OgcCredential['auth_type']>('basic');
  const [username, setUsername] = useState('');
  const [name, setName] = useState('');
  const [secret, setSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const selected = creds.find((c) => c.id === credId) ?? null;
  const save = async () => {
    if (!st.project || !origin) return;
    setBusy(true);
    try {
      const c = await api.ogcCreateCredential(st.project.id, { label: label || origin, url, auth_type: type, username: type === 'basic' ? username : null,
        name: type === 'header' || type === 'query' ? name : null, secret });
      onCreated(c);
      setAdding(false); setSecret(''); setLabel(''); setUsername(''); setName('');
      st.toast('success', 'Credential saved (encrypted on the server)');
    } catch (e) { st.toast('error', (e as Error).message); } finally { setBusy(false); }
  };
  if (!st.project) return null;
  return (
    <div className="ogc-auth small" data-testid="ogc-auth">
      <span className="row-gap"><KeyRound size={13} /> Authentication</span>
      <select data-testid="ogc-credential" value={credId} onChange={(e) => { if (e.target.value === '+') setAdding(true); else onChange(e.target.value); }}>
        <option value="">None (public service)</option>
        {usable.map((c) => <option key={c.id} value={c.id}>{c.label} — {AUTH_LABEL[c.auth_type]}{c.username ? ` (${c.username})` : ''}</option>)}
        {selected && !usable.includes(selected) && <option value={selected.id}>{selected.label} — for {selected.origin} (not this address)</option>}
        <option value="+" disabled={!origin}>New credential…</option>
      </select>
      {selected && <button className="icon-btn" title="Delete this credential from the project" onClick={() => {
        if (st.project) api.ogcDeleteCredential(st.project.id, selected.id).then(() => onDeleted(selected.id)).catch((e: Error) => st.toast('error', e.message));
      }}><Trash2 size={12} /></button>}
      {adding && origin && (
        <div className="ogc-auth-form" data-testid="ogc-credential-form">
          <div className="muted">Sent only to <b>{origin}</b>. Stored encrypted on the TerraForge server, never in the project file, and never shown again.</div>
          <div className="row gap wrap">
            <Field label="Name"><input value={label} placeholder={origin} onChange={(e) => setLabel(e.target.value)} /></Field>
            <Field label="Type"><select value={type} onChange={(e) => setType(e.target.value as OgcCredential['auth_type'])}>{Object.entries(AUTH_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            {type === 'basic' && <Field label="User name"><input data-testid="ogc-cred-user" value={username} autoComplete="off" onChange={(e) => setUsername(e.target.value)} /></Field>}
            {(type === 'header' || type === 'query') && <Field label={type === 'header' ? 'Header name' : 'Parameter name'}><input data-testid="ogc-cred-name" value={name} placeholder={type === 'header' ? 'X-API-Key' : 'apikey'} onChange={(e) => setName(e.target.value)} /></Field>}
            <Field label={type === 'basic' ? 'Password' : type === 'bearer' ? 'Token' : 'Key'}><input data-testid="ogc-cred-secret" type="password" autoComplete="new-password" value={secret} onChange={(e) => setSecret(e.target.value)} /></Field>
          </div>
          <div className="row gap">
            <button className="btn primary" data-testid="ogc-cred-save" disabled={busy || !secret || (type === 'basic' && !username) || ((type === 'header' || type === 'query') && !name)} onClick={() => void save()}>Save credential</button>
            <button className="btn" onClick={() => { setAdding(false); setSecret(''); }}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}
