/**
 * Geological map symbols generated at runtime on a canvas (no sprite or glyph server needed,
 * so the application works offline). Image ids are self-describing and created on demand
 * through MapLibre's `styleimagemissing` event:
 *
 *   tf-sym|<shape>|<rrggbb>        structural point symbol, strike line pointing to image "up",
 *                                  dip tick to the right (east) => rotate by RHR strike
 *   tf-num|<n>|<rrggbb>            dip / plunge value label (with margin, for icon-anchor placement)
 *   tf-dec|<tick|tooth>|<right|left>|<rrggbb>   fault decoration for symbol-placement: line
 *   tf-pat|<pattern>|<rrggbb>      lithological fill pattern tile
 */
import type { Map as MLMap } from 'maplibre-gl';

export const RATIO = 2;
export const PLANAR_SHAPES = ['bedding', 'foliation', 'cleavage', 'joint', 'fault_plane', 'vein', 'plane'] as const;
export const SHAPE_FOR_TYPE: Record<string, string> = {
  bedding: 'bedding', foliation: 'foliation', cleavage: 'cleavage', joint: 'joint', fault_plane: 'fault_plane',
  vein: 'vein', shear_plane: 'plane', axial_plane: 'plane', dyke: 'vein', contact_plane: 'plane',
  lineation: 'lineation', mineral_lineation: 'lineation', stretching_lineation: 'lineation', intersection_lineation: 'lineation',
  slickenline: 'lineation', fold_axis: 'fold_axis',
};
export const PATTERNS = ['none', 'dots', 'sand', 'bricks', 'dashes', 'crosses', 'vees', 'waves', 'diagonal', 'circles', 'grid'];

type Ctx = CanvasRenderingContext2D;

function canvas(w: number, h: number): [HTMLCanvasElement, Ctx] {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  return [c, c.getContext('2d')!];
}

function drawStructural(ctx: Ctx, shape: string, color: string, S: number) {
  const c = S / 2;
  const L = S * 0.8; // strike line length
  const t = S * 0.36; // tick length
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = 1.8;
  ctx.lineCap = 'round';
  const strike = (dashed = false, width = 1.8) => {
    ctx.save();
    ctx.lineWidth = width;
    if (dashed) ctx.setLineDash([4, 3]);
    ctx.beginPath(); ctx.moveTo(c, c - L / 2); ctx.lineTo(c, c + L / 2); ctx.stroke();
    ctx.restore();
  };
  const tick = (len = t) => { ctx.beginPath(); ctx.moveTo(c, c); ctx.lineTo(c + len, c); ctx.stroke(); };
  switch (shape) {
    case 'horizontal':
      ctx.beginPath(); ctx.arc(c, c, S * 0.22, 0, Math.PI * 2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(c - S * 0.32, c); ctx.lineTo(c + S * 0.32, c); ctx.moveTo(c, c - S * 0.32); ctx.lineTo(c, c + S * 0.32); ctx.stroke();
      break;
    case 'vertical':
      strike(); ctx.beginPath(); ctx.moveTo(c - t * 0.8, c); ctx.lineTo(c + t * 0.8, c); ctx.stroke();
      break;
    case 'bedding': strike(); tick(); break;
    case 'bedding_overturned': {
      // Overturned bedding: dip tick ending in a hook bent back toward the strike line (FGDC-STD-013-2006, section 6)
      strike();
      const r = t * 0.28;
      ctx.beginPath(); ctx.moveTo(c, c); ctx.lineTo(c + t - r, c); ctx.arc(c + t - r, c - r, r, Math.PI / 2, -Math.PI / 2, true); ctx.lineTo(c + t - 2.2 * r, c - 2 * r); ctx.stroke();
      break;
    }
    case 'foliation':
      strike();
      ctx.beginPath(); ctx.moveTo(c, c - t * 0.55); ctx.lineTo(c + t, c); ctx.lineTo(c, c + t * 0.55); ctx.closePath(); ctx.fill();
      break;
    case 'cleavage':
      strike();
      ctx.beginPath(); ctx.moveTo(c, c - t * 0.55); ctx.lineTo(c + t, c); ctx.lineTo(c, c + t * 0.55); ctx.closePath(); ctx.stroke();
      break;
    case 'joint':
      strike(false, 1.3); tick(t * 0.8);
      ctx.beginPath(); ctx.moveTo(c + t * 0.8, c - t * 0.3); ctx.lineTo(c + t * 0.8, c + t * 0.3); ctx.stroke();
      break;
    case 'fault_plane':
      strike(false, 2.6); tick(); ctx.beginPath(); ctx.arc(c + t, c, 2, 0, Math.PI * 2); ctx.fill();
      break;
    case 'vein':
      ctx.save(); ctx.lineWidth = 1.1;
      ctx.beginPath(); ctx.moveTo(c - 2.5, c - L / 2); ctx.lineTo(c - 2.5, c + L / 2); ctx.moveTo(c + 2.5, c - L / 2); ctx.lineTo(c + 2.5, c + L / 2); ctx.stroke();
      ctx.restore(); ctx.beginPath(); ctx.moveTo(c + 2.5, c); ctx.lineTo(c + t + 2, c); ctx.stroke();
      break;
    case 'lineation':
    case 'fold_axis': {
      // arrow points in the trend direction (image up = trend after rotation)
      ctx.beginPath(); ctx.moveTo(c, c + L * 0.45); ctx.lineTo(c, c - L * 0.45); ctx.stroke();
      const head = (y: number) => { ctx.beginPath(); ctx.moveTo(c, y); ctx.lineTo(c - 3.5, y + 6.5); ctx.lineTo(c + 3.5, y + 6.5); ctx.closePath(); ctx.fill(); };
      head(c - L * 0.5);
      if (shape === 'fold_axis') head(c - L * 0.5 + 6.5);
      break;
    }
    default: // generic plane
      strike(); tick(); ctx.beginPath(); ctx.moveTo(c + t, c - 4); ctx.lineTo(c + t, c + 4); ctx.stroke();
  }
}

function drawNumber(ctx: Ctx, text: string, color: string, W: number, H: number) {
  ctx.font = `600 11px Inter, "Segoe UI", Arial, sans-serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineWidth = 3;
  ctx.strokeStyle = 'rgba(255,255,255,0.95)';
  ctx.strokeText(text, W / 2, H / 2);
  ctx.fillStyle = color;
  ctx.fillText(text, W / 2, H / 2);
}

function drawDecoration(ctx: Ctx, kind: string, side: string, color: string, W: number, H: number) {
  // Line runs left->right through the vertical centre; "right" of the direction = +y (down) in image space.
  const cy = H / 2;
  const dir = side === 'left' ? -1 : 1;
  ctx.fillStyle = color;
  ctx.strokeStyle = color;
  ctx.lineWidth = 2.4;
  if (kind === 'tooth') {
    ctx.beginPath(); ctx.moveTo(W / 2 - 5.5, cy); ctx.lineTo(W / 2, cy + dir * 8); ctx.lineTo(W / 2 + 5.5, cy); ctx.closePath(); ctx.fill();
  } else {
    ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.moveTo(W / 2, cy); ctx.lineTo(W / 2, cy + dir * 8); ctx.stroke();
    ctx.beginPath(); ctx.arc(W / 2, cy + dir * 8, 2, 0, Math.PI * 2); ctx.fill();
  }
}

function drawPattern(ctx: Ctx, name: string, color: string, S: number) {
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = 0.9;
  const dot = (x: number, y: number, r: number) => { ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); };
  const line = (x0: number, y0: number, x1: number, y1: number) => { ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); };
  const q = S / 4;
  switch (name) {
    case 'dots': dot(q, q, 1.1); dot(3 * q, 3 * q, 1.1); break;
    case 'sand': dot(q * 0.6, q, 0.8); dot(2.4 * q, 0.6 * q, 0.8); dot(1.5 * q, 2.4 * q, 0.8); dot(3.4 * q, 2.8 * q, 0.8); dot(0.8 * q, 3.4 * q, 0.8); break;
    case 'bricks':
      line(0, S / 2, S, S / 2); line(0, S - 0.8, S, S - 0.8); line(S / 2, 0, S / 2, S / 2); line(1, S / 2, 1, S); break;
    case 'dashes': line(q * 0.5, q, q * 2.5, q); line(q * 2, 3 * q, q * 4, 3 * q); line(0, 3 * q, q * 0.5, 3 * q); break;
    case 'crosses': line(q - 2, q, q + 2, q); line(q, q - 2, q, q + 2); line(3 * q - 2, 3 * q, 3 * q + 2, 3 * q); line(3 * q, 3 * q - 2, 3 * q, 3 * q + 2); break;
    case 'vees': {
      const v = (x: number, y: number) => { ctx.beginPath(); ctx.moveTo(x - 2.5, y - 2); ctx.lineTo(x, y + 2); ctx.lineTo(x + 2.5, y - 2); ctx.stroke(); };
      v(q, q); v(3 * q, 3 * q); break;
    }
    case 'waves': {
      for (const y of [q, 3 * q]) {
        ctx.beginPath();
        for (let x = 0; x <= S; x += 1) { const yy = y + 1.5 * Math.sin((x / S) * Math.PI * 2); if (x === 0) ctx.moveTo(x, yy); else ctx.lineTo(x, yy); }
        ctx.stroke();
      }
      break;
    }
    case 'diagonal': line(0, S, S, 0); line(-S / 2, S / 2, S / 2, -S / 2); line(S / 2, S * 1.5, S * 1.5, S / 2); break;
    case 'circles': ctx.beginPath(); ctx.arc(S / 2, S / 2, q, 0, Math.PI * 2); ctx.stroke(); break;
    case 'grid': line(0, 0.8, S, 0.8); line(0.8, 0, 0.8, S); break;
    default: break; // none: transparent
  }
}

/** Build the image for a `tf-...` id, or null if the id is not ours. */
export function buildImage(id: string): { data: ImageData; pixelRatio: number; sdf?: boolean } | null {
  if (!id.startsWith('tf-')) return null;
  const parts = id.split('|');
  const color = `#${parts[parts.length - 1]}`;
  if (!/^#[0-9a-fA-F]{6}$/.test(color)) return null;
  let W = 0;
  let H = 0;
  let draw: (ctx: Ctx) => void;
  if (parts[0] === 'tf-sym') {
    W = H = 30 * RATIO;
    draw = (ctx) => drawStructural(ctx, parts[1], color, W / RATIO);
  } else if (parts[0] === 'tf-num') {
    W = 46 * RATIO; H = 20 * RATIO;
    draw = (ctx) => drawNumber(ctx, parts[1], color, W / RATIO, H / RATIO);
  } else if (parts[0] === 'tf-dec') {
    W = 16 * RATIO; H = 24 * RATIO;
    draw = (ctx) => drawDecoration(ctx, parts[1], parts[2], color, W / RATIO, H / RATIO);
  } else if (parts[0] === 'tf-pat') {
    W = H = 16 * RATIO;
    draw = (ctx) => drawPattern(ctx, parts[1], color, W / RATIO);
  } else return null;
  const [, ctx] = canvas(W, H);
  ctx.scale(RATIO, RATIO); // drawers work in CSS pixels
  draw(ctx);
  return { data: ctx.getImageData(0, 0, W, H), pixelRatio: RATIO };
}

/** Install the on-demand image generator on a map. */
export function installGeoSymbols(map: MLMap) {
  // MapLibre 6: a resolver (not an event listener) can satisfy the pending image request.
  map.setMissingStyleImageResolver((id: string) => {
    if (map.hasImage(id)) return;
    const img = buildImage(id);
    if (img) map.addImage(id, img.data, { pixelRatio: img.pixelRatio });
  });
}

/** Render a symbol to a data URL (legends, layout composer). */
export function symbolDataUrl(id: string): string | null {
  const img = buildImage(id);
  if (!img) return null;
  const [c, ctx] = canvas(img.data.width, img.data.height);
  ctx.putImageData(img.data, 0, 0);
  return c.toDataURL('image/png');
}

export const hexNoHash = (c: string) => c.replace('#', '').toLowerCase();

/** Swatch image (w x h CSS px) filled with a repeated pattern tile, for legends. */
export function patternSwatchDataUrl(id: string, w: number, h: number): string | null {
  const img = buildImage(id);
  if (!img) return null;
  const [tile, tctx] = canvas(img.data.width, img.data.height);
  tctx.putImageData(img.data, 0, 0);
  const [c, ctx] = canvas(Math.round(w * RATIO), Math.round(h * RATIO));
  const pat = ctx.createPattern(tile, 'repeat');
  if (!pat) return null;
  ctx.fillStyle = pat;
  ctx.fillRect(0, 0, c.width, c.height);
  return c.toDataURL('image/png');
}
