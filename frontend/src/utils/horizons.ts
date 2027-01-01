/** Seismic horizon helpers (pure). */

/** Split picks (sorted by trace) into runs of consecutive traces, so gaps are not bridged when drawn; a time jump
 * larger than ``maxJump`` between neighbouring traces (e.g. across a fault) also breaks the run. */
export function runs(traces: number[], times: number[], maxJump = Infinity): { trace: number[]; t: number[] }[] {
  const out: { trace: number[]; t: number[] }[] = [];
  for (let i = 0; i < traces.length; i++) {
    if (!out.length || traces[i] !== traces[i - 1] + 1 || Math.abs(times[i] - times[i - 1]) > maxJump) out.push({ trace: [], t: [] });
    out[out.length - 1].trace.push(traces[i]);
    out[out.length - 1].t.push(times[i]);
  }
  return out;
}

/** Section-plot coordinates → nearest trace (0-based) and time, or null outside the plot. */
export function toTraceTime(x: number, y: number, box: { left: number; top: number; width: number; height: number }, nTraces: number, tmax: number):
  { trace: number; t: number } | null {
  if (x < box.left || x > box.left + box.width || y < box.top || y > box.top + box.height) return null;
  const trace = Math.round(((x - box.left) / box.width) * (nTraces - 1));
  return { trace: Math.min(nTraces - 1, Math.max(0, trace)), t: ((y - box.top) / box.height) * tmax };
}

/** Coverage summary: picked traces and the gaps between first and last pick. */
export function coverage(traces: number[], nTraces: number): { picked: number; gaps: [number, number][] } {
  const gaps: [number, number][] = [];
  for (let i = 1; i < traces.length; i++) if (traces[i] > traces[i - 1] + 1) gaps.push([traces[i - 1] + 1, traces[i] - 1]);
  return { picked: traces.length, gaps: nTraces ? gaps : [] };
}
