import type { StyleSpecification } from 'maplibre-gl';

/**
 * A printable style restricted to the given project layers, drawn whatever their visibility in the main map
 * (used by the location map). Non-layer style layers (background) are kept; sources nobody uses are dropped.
 */
export function styleForLayers(style: StyleSpecification, layerIds: string[]): StyleSpecification {
  const keep = (id: string) => !id.startsWith('lyr-') || layerIds.some((l) => id.startsWith(`lyr-${l}-`));
  const layers = (style.layers ?? []).filter((l) => keep(l.id)).map((l) =>
    (l.id.startsWith('lyr-') ? { ...l, layout: { ...(l as { layout?: object }).layout, visibility: 'visible' } } : l)) as StyleSpecification['layers'];
  const used = new Set(layers.map((l) => (l as { source?: string }).source).filter(Boolean));
  const sources = Object.fromEntries(Object.entries(style.sources ?? {}).filter(([k]) => used.has(k)));
  return { ...style, layers, sources };
}
