// A panel's body: its chart (from the lazy chart chunk) or what it says instead. A run that
// failed shows the failure, never the chart it had before.
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { PanelDataResult, PanelRun } from "../runPanel";
import type { PanelSpec } from "../schema";
import { usePanelEmptyState } from "../emptyReason";
import { LOG_QUERY_IN_CHART, LOGS_NEED_LOKI, logQueryInChart, metricQueryInLogs } from "../logQueries";
import { useZoom } from "../zoom";
import { PANEL_COPY, PanelFailure, PanelLoading, PanelNote, PanelWait } from "./PanelState";

const ChartView = lazy(() => import("../../charts"));

interface Props {
  panel: PanelSpec;
  run: PanelRun;
  result: PanelDataResult;
  /** Its owner or a variable it uses is still loading: nothing it had is current. */
  waiting: boolean;
  /** Rises with each edit of this panel (never in view mode). */
  changeId: number;
  /** Off under reduced motion. Charts only morph and count on edits (a newer `changeId` or `editId`). */
  animate: boolean;
  /** No source of the dashboard answers and the page says why: a failure names only its kind. */
  compact?: boolean;
  /** Its runs can be tried again here (not one held back by a variable: its menu has Try again). */
  retryable?: boolean;
  /** A variable it uses holds a value that is gone: said when the answer is empty. */
  missingNote?: string | null;
}

/** How long an empty panel waits for its reason before the generic words (Q12). */
export const EMPTY_WORDS_DELAY_MS = 800;

/**
 * True while an empty panel holds its words: its answer is empty and the check of why is on its
 * way, for at most `EMPTY_WORDS_DELAY_MS`. It holds on the first empty answer in a row, and again
 * on a refresh when the words shown were a reason (a reason about one window gives way only to
 * the new check, or to the generic words after the wait). Generic words already shown stay while
 * a refresh's check runs, so nothing blanks on each refresh.
 */
function useHeldWords(empty: boolean, pending: boolean, reasonShown: boolean): boolean {
  const streak = useRef<"none" | "holding" | "shown">("none");
  const lastWasReason = useRef(false);
  const [, expired] = useState(0);
  if (!empty) {
    streak.current = "none";
    lastWasReason.current = false;
  } else if (!pending) {
    streak.current = "shown";
    lastWasReason.current = reasonShown;
  } else if (streak.current === "none" || (streak.current === "shown" && lastWasReason.current)) {
    streak.current = "holding";
    lastWasReason.current = false;
  }
  const holding = streak.current === "holding";
  useEffect(() => {
    if (!holding) return;
    const timer = setTimeout(() => {
      streak.current = "shown";
      expired((n) => n + 1);
    }, EMPTY_WORDS_DELAY_MS);
    return () => clearTimeout(timer);
  }, [holding]);
  return holding;
}

export function PanelBody({ panel, run, result, waiting, changeId, animate, compact = false, retryable = true, missingNote = null }: Props) {
  const { data } = result;
  const zoom = useZoom();
  // Before any return (hooks keep their order): why an empty answer was empty, once it is known.
  // A log query in a chart panel answers lines (so it is rarely empty): its note wins over any reason.
  const logsInChart = logQueryInChart(panel);
  const metricsInLogs = metricQueryInLogs(panel);
  // The same words the panel's settings show (one rule: the window hint, then a proved reason).
  const empty = !waiting && data?.state === "empty";
  const settled = !waiting && !result.fetching;
  const { words: reason, pending } = usePanelEmptyState(panel, run, empty, settled, result.stale);
  // While the check of why is on its way the generic words wait a little, so they never flash
  // before the reason. An empty answer from the cache whose read is on its way again counts too:
  // the check is asked once that read settles. Nothing animates, so reduced motion changes nothing.
  const holding = useHeldWords(empty && !logsInChart && !metricsInLogs, (pending || !settled) && reason === null, reason !== null);
  // Waiting on variables, nothing read yet, or the last thing kept is from before this panel had a run.
  if (waiting || data === null || (data.state === "noQuery" && run.requests.length > 0)) {
    return <PanelLoading />;
  }
  // Whatever it answered, a chart cannot draw lines. A failure still says what failed.
  if (logsInChart && data.state !== "unreachable" && data.state !== "error" && data.state !== "noQuery") {
    return <PanelNote text={LOG_QUERY_IN_CHART} />;
  }
  // The other way round: a logs panel can only list lines, and a metric query answers none.
  if (metricsInLogs && data.state !== "unreachable" && data.state !== "error" && data.state !== "noQuery") {
    return <PanelNote text={LOGS_NEED_LOKI} />;
  }
  switch (data.state) {
    case "noQuery":
      return <PanelNote text={PANEL_COPY.noQuery} />;
    case "empty":
      // A reason as soon as it is proved; before it, nothing for a moment, then the generic words
      // (never a "checking" line).
      if (missingNote) return <PanelNote text={missingNote} reason />;
      if (reason) return <PanelNote text={reason} reason />;
      return holding ? <PanelWait /> : <PanelNote text={PANEL_COPY.empty} />;
    case "unreachable":
      return <PanelFailure kind="unreachable" reason={data.problems[0]} onRetry={retryable ? result.refetch : undefined} compact={compact} />;
    case "error":
      return <PanelFailure kind={data.big ? "big" : "error"} reason={data.problems[0]} />;
    default:
      return (
        <Suspense fallback={<PanelLoading />}>
          {/* Refreshes and time changes never animate: only a newer edit count morphs (F28). */}
          {/* Drag across a time graph to zoom the whole dashboard to that zone; a double click zooms out. */}
          <div style={{ display: "contents" }} onDoubleClick={zoom && panel.type === "timeseries" ? zoom.out : undefined}>
            <ChartView panel={panel} data={data} range={run.range} animate={animate} changeId={changeId} step={run.step}
              onSelect={zoom ? (r) => { if (r) zoom.to(r); } : undefined} />
          </div>
        </Suspense>
      );
  }
}
