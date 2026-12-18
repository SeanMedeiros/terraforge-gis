import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LayerItem } from '../api/types';
import { base64Url, buildLayer } from './layerSync';

const decode = (t: string) => new TextDecoder().decode(Uint8Array.from(atob(t.replace(/-/g, '+').replace(/_/g, '/')), (c) => c.charCodeAt(0)));

describe('authenticated service tiles', () => {
  beforeEach(() => { vi.stubGlobal('location', { origin: 'http://app.local' }); });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('base64url round-trips UTF-8 without padding or URL-unsafe characters', () => {
    const s = 'https://h.example/wms?LAYERS=geologia_é&BBOX={bbox-epsg-3857}?>>';
    const t = base64Url(s);
    expect(t).not.toMatch(/[+/=]/);
    expect(decode(t)).toBe(s);
  });

  it('routes a WMS layer with a credential through the proxy, template encoded', () => {
    const l: LayerItem = { id: 'a', type: 'layer', kind: 'wms', name: 'A', visible: true, opacity: 1,
      service: { url: 'https://h.example/wms?apikey=REDACTED', layers: 'geo', version: '1.3.0', credential_id: 'c1' } };
    const built = buildLayer(l, undefined, 0)!;
    const tiles = (built.source as { tiles: string[] }).tiles;
    expect(tiles).toHaveLength(1);
    const u = new URL(tiles[0].replace('{z}/{x}/{y}', '0/0/0'));
    expect(u.origin + u.pathname).toBe('http://app.local/api/ogc/proxy/c1/0/0/0');
    const tpl = decode(u.searchParams.get('t')!);
    expect(tpl).toContain('BBOX={bbox-epsg-3857}');
    expect(tpl.startsWith('https://h.example/wms?apikey=REDACTED&SERVICE=WMS')).toBe(true);
  });

  it('leaves a public layer untouched', () => {
    const l: LayerItem = { id: 'b', type: 'layer', kind: 'xyz', name: 'B', visible: true, opacity: 1,
      service: { url: 'https://t.example/{z}/{x}/{y}.png' } };
    expect((buildLayer(l, undefined, 0)!.source as { tiles: string[] }).tiles).toEqual(['https://t.example/{z}/{x}/{y}.png']);
  });
});

describe('vector tiles', () => {
  beforeEach(() => { vi.stubGlobal('location', { origin: 'http://app.local' }); });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('draws one style layer per geometry kind of each visible source layer', () => {
    const l: LayerItem = { id: 'v', type: 'layer', kind: 'mvt', name: 'V', visible: true, opacity: 0.5,
      service: { url: 'https://t.example/{z}/{y}/{x}?f=mvt', minzoom: 2, maxzoom: 14, vector_layers: [
        { id: 'faults', geometry: ['line'], fields: [] },
        { id: 'units', geometry: ['polygon'], fields: [], color: '#112233' },
        { id: 'hidden', geometry: ['point'], fields: [], visible: false },
      ] } };
    const b = buildLayer(l, undefined, 0)!;
    expect(b.source).toMatchObject({ type: 'vector', tiles: ['https://t.example/{z}/{y}/{x}?f=mvt'], minzoom: 2, maxzoom: 14 });
    const ids = b.layers.map((x) => x.id);
    expect(ids).toEqual(['lyr-v-mvt0-line', 'lyr-v-mvt1-fill', 'lyr-v-mvt1-outline']);
    const fill = b.layers[1] as { 'source-layer': string; paint: Record<string, unknown> };
    expect(fill['source-layer']).toBe('units');
    expect(fill.paint['fill-color']).toBe('#112233');
    expect(fill.paint['fill-opacity']).toBeCloseTo(0.175);
  });

  it('goes through the proxy with a credential', () => {
    const l: LayerItem = { id: 'v', type: 'layer', kind: 'mvt', name: 'V', visible: true, opacity: 1,
      service: { url: 'https://t.example/{z}/{y}/{x}', credential_id: 'k', vector_layers: [] } };
    const tiles = (buildLayer(l, undefined, 0)!.source as { tiles: string[] }).tiles;
    expect(tiles[0].startsWith('http://app.local/api/ogc/proxy/k/{z}/{x}/{y}?t=')).toBe(true);
  });
});

describe('reprojected WMTS', () => {
  beforeEach(() => { vi.stubGlobal('location', { origin: 'http://app.local' }); });
  afterEach(() => { vi.unstubAllGlobals(); });

  it('is requested from this server, with the credential named but not proxied twice', () => {
    const svc = { url: '/api/ogc/wmts-warp/{z}/{x}/{y}.png?c=https%3A%2F%2Fh%2Fwmts&l=a&m=g' };
    const plain: LayerItem = { id: 'r', type: 'layer', kind: 'xyz', name: 'R', visible: true, opacity: 1, service: svc };
    expect((buildLayer(plain, undefined, 0)!.source as { tiles: string[] }).tiles[0]).toBe(`http://app.local${svc.url}`);
    const auth: LayerItem = { ...plain, service: { ...svc, credential_id: 'k1' } };
    expect((buildLayer(auth, undefined, 0)!.source as { tiles: string[] }).tiles[0]).toBe(`http://app.local${svc.url}&cred=k1`);
  });
});
