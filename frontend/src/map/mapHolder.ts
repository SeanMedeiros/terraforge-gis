import type { Map as MLMap } from 'maplibre-gl';
import { create } from 'zustand';
import type { ViewState } from '../api/types';

export const mapHolder: { current: MLMap | null } = { current: null };

/** Map extent history (back / forward), like the "previous/next extent" tools of desktop GIS. */
interface HistState { stack: ViewState[]; index: number }
export const useExtentHistory = create<HistState>(() => ({ stack: [], index: -1 }));

let navigating = false;

const same = (a: ViewState, b: ViewState) =>
  Math.abs(a.center[0] - b.center[0]) < 1e-9 && Math.abs(a.center[1] - b.center[1]) < 1e-9 && Math.abs(a.zoom - b.zoom) < 1e-6 && a.bearing === b.bearing;

export const extentHistory = {
  push(v: ViewState) {
    if (navigating) { navigating = false; return; }
    const { stack, index } = useExtentHistory.getState();
    if (index >= 0 && same(stack[index], v)) return;
    const next = [...stack.slice(0, index + 1), v].slice(-100);
    useExtentHistory.setState({ stack: next, index: next.length - 1 });
  },
  go(delta: -1 | 1) {
    const { stack, index } = useExtentHistory.getState();
    const j = index + delta;
    if (j < 0 || j >= stack.length || !mapHolder.current) return;
    navigating = true;
    useExtentHistory.setState({ index: j });
    mapHolder.current.jumpTo(stack[j]);
  },
};
