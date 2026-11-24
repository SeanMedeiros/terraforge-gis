import { Marker, type GeoJSONSource, type Map as MLMap } from 'maplibre-gl';
import type { SectionDoc } from '../api/types';

/** Draw section lines (A→A′), their projection corridors and end labels on the map. Returns a cleanup function. */
export function sectionOverlay(map: MLMap, sections: SectionDoc[]): () => void {
  const feats: GeoJSON.Feature[] = [];
  const markers: Marker[] = [];
  for (const s of sections) {
    if (!s.line_wgs84 || s.line_wgs84.length < 2) continue;
    if (s.corridor_wgs84) feats.push({ type: 'Feature', properties: { role: 'corridor', id: s.id }, geometry: { type: 'Polygon', coordinates: s.corridor_wgs84 } });
    feats.push({ type: 'Feature', properties: { role: 'line', id: s.id, name: s.name }, geometry: { type: 'LineString', coordinates: s.line_wgs84 } });
    const a = s.line_wgs84[0];
    const b = s.line_wgs84[s.line_wgs84.length - 1];
    for (const [p, txt] of [[a, 'A'], [b, 'A′']] as const) {
      feats.push({ type: 'Feature', properties: { role: 'end', id: s.id }, geometry: { type: 'Point', coordinates: p } });
      const el = document.createElement('div');
      el.className = 'section-end-label';
      el.textContent = txt === 'A' ? `${txt} · ${s.name}` : txt;
      el.title = `${s.name} (${txt})`;
      markers.push(new Marker({ element: el, anchor: 'bottom-left', offset: [4, -4] }).setLngLat(p as [number, number]).addTo(map));
    }
  }
  (map.getSource('ovl-sections') as GeoJSONSource | undefined)?.setData({ type: 'FeatureCollection', features: feats });
  return () => markers.forEach((m) => m.remove());
}
