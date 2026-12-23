// Drag to zoom on a dashboard: a chart drag asks the page for that time range (all panels follow),
// and a double click asks it to zoom out. Absent while editing (a drag moves tiles there).
import { createContext, useContext } from "react";
import type { TimeSpec } from "./schema";

export interface Zoom {
  /** Show exactly this range (seconds). */
  to(range: { start: number; end: number }): void;
  out(): void;
}

export const ZoomContext = createContext<Zoom | undefined>(undefined);
export const useZoom = () => useContext(ZoomContext);

/** The smallest range a source can show a line of: a zone under this is widened to it. */
export const MIN_ZOOM_SECONDS = 60;

const iso = (seconds: number) => new Date(Math.round(seconds) * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");

/** The range for a dragged zone: an absolute time (so the page stops refreshing), never under the smallest. */
export function zoomedTime(range: { start: number; end: number }): { time: TimeSpec; widened: boolean } {
  const widened = range.end - range.start < MIN_ZOOM_SECONDS;
  const mid = (range.start + range.end) / 2;
  const [a, b] = widened ? [mid - MIN_ZOOM_SECONDS / 2, mid + MIN_ZOOM_SECONDS / 2] : [range.start, range.end];
  return { time: { from: iso(a), to: iso(b) }, widened };
}

/** Twice as long around the same middle; one that would end after now ends at now instead. */
export function zoomedOut(range: { start: number; end: number }, nowSeconds: number): TimeSpec {
  const span = range.end - range.start;
  const mid = (range.start + range.end) / 2;
  const end = mid + span;
  if (end >= nowSeconds) return { from: `now-${Math.round(span * 2)}s`, to: "now" };
  return { from: iso(mid - span), to: iso(end) };
}
