// When the first sample comes late in the range, the chart's empty left side needs one muted line
// saying so. A series that merely ended early says nothing: only the earliest start counts.

import type { ChartSeries } from "../dashboards/runPanel";

/** Seconds. */
type Span = { start: number; end: number };

/** "Data starts 22 Dec, 18:00." when no series has a sample before the first quarter of the range; else null. */
export function dataStarts(series: readonly Pick<ChartSeries, "points">[], range: Span): string | null {
  let first = Infinity;
  for (const s of series) {
    for (const [t, v] of s.points) {
      if (v !== null && t >= range.start && t < first) first = t;
    }
  }
  if (!Number.isFinite(first) || first <= range.start + (range.end - range.start) / 4) return null;
  const at = new Date(first * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false });
  return `Data starts ${at}.`;
}
