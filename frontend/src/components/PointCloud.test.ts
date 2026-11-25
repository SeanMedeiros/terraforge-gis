import { describe, expect, it } from 'vitest';
import { parsePreview } from './PointCloud';

function build(n: number) {
  const buf = new ArrayBuffer(20 + 16 * n);
  const dv = new DataView(buf);
  dv.setUint32(0, n, true); dv.setFloat64(4, 603800.5, true); dv.setFloat64(12, 7796000.25, true);
  let o = 20;
  for (const base of [1, 100, 1000]) for (let i = 0; i < n; i++) { dv.setFloat32(o, base + i, true); o += 4; }
  for (let i = 0; i < n; i++) dv.setUint8(o++, 2 + (i % 2));
  for (let i = 0; i < n; i++) { dv.setUint16(o, 500 + i, true); o += 2; }
  for (let i = 0; i < n; i++) dv.setUint8(o++, 1);
  return buf;
}

describe('point-cloud preview parser', () => {
  it('reads every array, including 16-bit intensities at an odd (unaligned) offset', () => {
    const p = parsePreview(build(3)); // 20 + 12·3 + 3 = 59: Uint16 data start unaligned
    expect(p.n).toBe(3);
    expect([p.ox, p.oy]).toEqual([603800.5, 7796000.25]);
    expect(Array.from(p.x)).toEqual([1, 2, 3]);
    expect(Array.from(p.z)).toEqual([1000, 1001, 1002]);
    expect(Array.from(p.cls)).toEqual([2, 3, 2]);
    expect(Array.from(p.intensity)).toEqual([500, 501, 502]);
    expect(Array.from(p.ret)).toEqual([1, 1, 1]);
  });
});
