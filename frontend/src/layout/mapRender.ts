import { Map as MapLibreMap, type StyleSpecification } from 'maplibre-gl';
import { installGeoSymbols } from '../map/geoSymbols';
import { mapHolder } from '../map/mapHolder';
import { CSS_PX_MM, zoomForPrintScale } from './geometry';

export interface RenderedMap {
  dataUrl: string;
  bounds: [number, number, number, number];
  /** lon/lat -> frame-relative millimetres */
  toFrameMm: (lon: number, lat: number) => [number, number];
  latTop: number;
  latBottom: number;
  effectiveDpi: number;
  warnings: string[];
  dispose: () => void;
}

function maxRenderbuffer(): number {
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    return gl ? (gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) as number) : 4096;
  } catch {
    return 4096;
  }
}

/** Copy of the live map style without interactive overlays (sketches, measurements, highlights). */
export function printableStyle(): StyleSpecification {
  const m = mapHolder.current;
  if (!m) throw new Error('Map not ready');
  const st = m.getStyle();
  const layers = (st.layers ?? []).filter((l) => !l.id.startsWith('ovl-') && !l.id.endsWith('-selhalo'));
  const sources = Object.fromEntries(Object.entries(st.sources ?? {}).filter(([k]) => !k.startsWith('ovl-')));
  return { ...st, layers, sources };
}

/**
 * Render the map frame offscreen at a given print scale and resolution.
 * 1 CSS pixel corresponds to 0.2646 mm on paper; the canvas pixel ratio provides the requested DPI.
 */
export async function renderMap(opts: {
  style: StyleSpecification; widthMm: number; heightMm: number; dpi: number; center: [number, number]; scale: number; timeoutMs?: number;
  format?: 'png' | 'jpeg';
}): Promise<RenderedMap> {
  const warnings: string[] = [];
  const cssW = Math.round(opts.widthMm / CSS_PX_MM);
  const cssH = Math.round(opts.heightMm / CSS_PX_MM);
  let ratio = opts.dpi / 96;
  const maxRb = maxRenderbuffer();
  if (Math.max(cssW, cssH) * ratio > maxRb) {
    ratio = Math.floor((maxRb / Math.max(cssW, cssH)) * 100) / 100;
    warnings.push(`Requested ${opts.dpi} dpi exceeds the GPU limit (${maxRb}px); map rendered at ${Math.round(ratio * 96)} dpi.`);
  }
  const div = document.createElement('div');
  Object.assign(div.style, { position: 'fixed', left: '-20000px', top: '0', width: `${cssW}px`, height: `${cssH}px` });
  document.body.appendChild(div);
  const map = new MapLibreMap({
    container: div,
    style: opts.style,
    center: opts.center,
    zoom: zoomForPrintScale(opts.center[1], opts.scale),
    bearing: 0,
    pitch: 0,
    interactive: false,
    attributionControl: false,
    pixelRatio: ratio,
    fadeDuration: 0,
    canvasContextAttributes: { preserveDrawingBuffer: true },
  });
  installGeoSymbols(map);
  const dispose = () => { map.remove(); div.remove(); };
  try {
    await new Promise<void>((resolve, reject) => {
      const t = setTimeout(() => reject(new Error('Timed out waiting for map tiles')), opts.timeoutMs ?? 60000);
      map.once('idle', () => { clearTimeout(t); resolve(); });
      map.on('error', (e) => { const err = (e as unknown as { error?: Error }).error; if (err && !String(err.message).includes('Abort')) warnings.push(`Map: ${err.message}`); });
    });
    // JPEG (q=0.95) for PDF: jsPDF embeds it without re-encoding; PNG otherwise (lossless)
    const dataUrl = opts.format === 'jpeg' ? map.getCanvas().toDataURL('image/jpeg', 0.95) : map.getCanvas().toDataURL('image/png');
    const b = map.getBounds();
    return {
      dataUrl,
      bounds: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()],
      toFrameMm: (lon, lat) => {
        const p = map.project([lon, lat]);
        return [p.x * CSS_PX_MM, p.y * CSS_PX_MM];
      },
      latTop: b.getNorth(),
      latBottom: b.getSouth(),
      effectiveDpi: Math.round(ratio * 96),
      warnings,
      dispose,
    };
  } catch (e) {
    dispose();
    throw e;
  }
}
