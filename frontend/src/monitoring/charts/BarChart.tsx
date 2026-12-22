// Bar panel: one bar per series (its last value), horizontal or vertical, each labelled with its
// name and value, so the text says everything the bars show. A panel alert's threshold is a
// dashed rose line across the bars, on the shared scale (which grows to hold it).

import type { ChartSeries } from "../dashboards/runPanel";
import type { PanelSpec } from "../dashboards/schema";
import { seriesColors, thresholdColor } from "./colors";
import type { AlertBand } from "./drawTimeSeries";
import { reduceSeries } from "./reduce";
import { formatValue } from "./units";
import styles from "./Charts.module.css";

type BarPanel = Extract<PanelSpec, { type: "bar" }>;

export interface BarChartProps {
  panel: BarPanel;
  series: ChartSeries[];
  /** A panel alert's threshold: a dashed `--bad` line at it. */
  alert?: AlertBand | null;
}

/** Bars drawn before the rest fold into a count (the biggest first). */
export const BAR_LIMIT = 50;

export default function BarChart({ panel, series, alert = null }: BarChartProps) {
  const o = panel.options;
  if (series.length === 0) return null;
  const all = series.map((s) => ({ s, value: reduceSeries(s.points, "last") }));
  const folded = all.length > BAR_LIMIT;
  const rows = folded ? [...all].sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity)).slice(0, BAR_LIMIT) : all;
  const colors = seriesColors(rows.map((r) => r.s));
  const values = rows.map((r) => r.value).filter((v): v is number => v !== null);
  const limit = alert && Number.isFinite(alert.threshold) ? alert.threshold : null;
  // The threshold is always on the scale: the bars shrink to make room for it.
  const held = limit === null ? values : [...values, limit];
  let lowest = 0;
  let highest = 0;
  for (const v of held) {
    if (v < lowest) lowest = v;
    if (v > highest) highest = v;
  }
  const min = o.min ?? lowest;
  let max = Math.max(highest, min);
  // A share is drawn against the whole: 8.88 % fills under a tenth of the track, never all of it.
  if (o.unit === "percentunit") max = Math.max(max, 1);
  if (max <= min) max = min + 1;
  const frac = (v: number) => Math.min(1, Math.max(0, (v - min) / (max - min)));
  const zero = frac(0);
  const vertical = o.orientation === "vertical";
  const line = limit === null || limit < min ? null : frac(limit) * 100;
  const nameless = rows.every((r) => r.s.name === rows[0].s.name);
  // Every row carries the same single label (phase=Pending, phase=Running): show only its value.
  const labelKeys = new Set(rows.map((r) => /^([^=,{}\s]+)=[^,]*$/.exec(r.s.name)?.[1]));
  const valueOnly = rows.length > 0 && labelKeys.size === 1 && !labelKeys.has(undefined);
  return (
    <ul className={vertical ? styles.barsV : styles.barsH} aria-label={panel.title} data-nameless={nameless || undefined}>
      {rows.map(({ s, value }) => {
        const tone = value === null ? null : thresholdColor(value, o.thresholds);
        // Bars grow from zero, so a negative value points the other way.
        const end = value === null ? zero : frac(value);
        const lo = Math.min(zero, end) * 100;
        const size = Math.abs(end - zero) * 100;
        const text = formatValue(value, o.unit, o.decimals);
        return (
          <li key={s.key} className={styles.barItem} data-tone={tone ?? "none"} style={{ color: tone ? `var(--${tone})` : `var(${colors.get(s.key)})` }}>
            <span className={styles.barName} title={s.name}>{valueOnly ? s.name.slice(s.name.indexOf("=") + 1) : s.name}</span>
            <svg className={styles.bar} viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <rect className={styles.barTrack} x="0" y="0" width="100" height="100" />
              {vertical
                ? <rect className={styles.barFill} x="0" y={100 - lo - size} width="100" height={size} />
                : <rect className={styles.barFill} x={lo} y="0" width={size} height="100" />}
              {line !== null && (vertical
                ? <line className={styles.barAlert} data-alert-line="" x1="0" x2="100" y1={100 - line} y2={100 - line} vectorEffect="non-scaling-stroke" />
                : <line className={styles.barAlert} data-alert-line="" x1={line} x2={line} y1="0" y2="100" vectorEffect="non-scaling-stroke" />)}
            </svg>
            <span className={styles.barValue}>{text}</span>
          </li>
        );
      })}
      {folded ? <li className={styles.tipMore}>and {all.length - BAR_LIMIT} more</li> : null}
    </ul>
  );
}
