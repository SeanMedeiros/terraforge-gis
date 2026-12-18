import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LayerItem } from '../api/types';
import { base64Url, buildLayer } from './layerSync';

const decode = (t: string) => Buffer.from(t.replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('utf8');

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
