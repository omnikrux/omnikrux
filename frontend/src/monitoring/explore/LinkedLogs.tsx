// Metrics and logs on one timeline (X3): the log lines under Explore's chart. In metrics mode they
// come from the Only chips' labels that Loki has (or a LogQL selector the user writes); in logs mode
// from the query itself, and they are the whole result (no chart). A window chosen on the chart
// narrows them to exactly that window; Show all goes back. Its states are its own: a failure here
// never touches the chart above, and a text that can't run names nothing but its own error.

import { forwardRef, lazy, Suspense, useCallback, useMemo, useState, type Ref } from "react";
import { useEmptyReason } from "../dashboards/emptyReason";
import type { PanelData } from "../dashboards/runPanel";
import { newPanel, type PanelSpec } from "../dashboards/schema";
import type { LabelMode } from "./labelFilter";
import { LINES_LIMIT, countWords, lineTone, windowLabel } from "./logLinks";
// After a text that can't run: `✗ {message} Fix the query to run it again.`
import { FIX_QUERY, type LinesRunState } from "./useExploreRun";
import s from "./LinkedLogs.module.css";

const ChartView = lazy(() => import("../charts"));

/** A log query that ran out of time, said once in the result: the real range and the way on. */
// Only a preset has a name worth repeating ("Last 6 hours"); any other range is "this range". No seconds are named: the limit is the tool's.
export const slowWords = (timeText: string | null) =>
  `Loki did not finish reading ${timeText?.startsWith("Last ") ? timeText.slice(5) : "this range"} in time. Try a shorter range or add a label to the query.`;

export const LINKED_HINT = "Pick values under Only, or write a LogQL selector, to see matching log lines here.";
/** With no chips to pick from (a typed query), the hint points only to the field. */
export const SELECTOR_HINT = "Write a LogQL selector to see matching log lines here.";
export const METRIC_QUERY = "This is a metric query, so there are no lines to list.";
const ROW = 22;
const MAX_LIST = 320;
const WRAP_KEY = "omnikrux.monitoring.explore.wrap";

function readWrap(): boolean {
  try { return localStorage.getItem(WRAP_KEY) === "1"; } catch { return false; }
}
function saveWrap(on: boolean) {
  try { localStorage.setItem(WRAP_KEY, on ? "1" : "0"); } catch { /* not remembered */ }
}

type Range = { start: number; end: number };

export interface LinkedLogsProps {
  mode: "metrics" | "logs";
  /** The Loki source the lines come from. */
  sourceName: string;
  /** Metrics mode: the Logs query field's text and its edits. */
  field?: { value: string; onChange(text: string): void };
  /** Example for the empty Logs query box, from the source's own stream labels. */
  example?: string;
  /** Metrics mode: the Only chips are shown, so the hint can point to them. */
  chips?: boolean;
  /** The whole text that runs (trimmed), named in the info line; `null` when nothing runs. */
  query: string | null;
  /** The text is a LogQL metric query: a chart, no lines. */
  metricQuery: boolean;
  /** The run, and whether it is about the current text, place and range (else it isn't shown). */
  state: LinesRunState;
  current: boolean;
  window: Range | null;
  range: Range;
  onShowAll(): void;
  /** Make the chosen window the time range. */
  onZoom?(): void;
  onRetry(): void;
  /** The next shorter range ("Last 6 hours"), offered when the lines ran out of time. */
  shorter?: { label: string; pick(): void };
  /** An opened line's label value, as a button: only this value, or not this value. */
  onLabel?(key: string, value: string, mode: LabelMode): void;
  /** Why that button does nothing for this label (null when it works). */
  labelWhy?(key: string, value: string, mode: LabelMode): string | null;
  /** The address of the pod an opened line names (null when it names none). */
  podHref?(labels: Record<string, string>): string | null;
  showAllRef: Ref<HTMLButtonElement>;
  headingRef: Ref<HTMLHeadingElement>;
}

export const LinkedLogs = forwardRef<HTMLElement, LinkedLogsProps>(function LinkedLogs(props, ref) {
  const { mode, sourceName, field, example, chips = false, query, metricQuery, state, current, window, range, onShowAll, onZoom, onRetry, shorter, onLabel, labelWhy, podHref, showAllRef, headingRef } = props;
  const [wrap, setWrap] = useState(readWrap);
  // The list is as tall as its rows measure (wrapped, or stacked in a narrow box), up to MAX_LIST.
  const [content, setContent] = useState<number | null>(null);
  const onContentHeight = useCallback((px: number) => setContent(px), []);
  // The opened line's box adds to the container: the list keeps its height.
  const [openPx, setOpenPx] = useState(0);
  const panel = useMemo<PanelSpec>(() => {
    const p = newPanel("logs", "explore:lines", { x: 0, y: 0, w: 12, h: 8 });
    p.title = "Log lines";
    if (p.type === "logs") p.options = { ...p.options, limit: LINES_LIMIT, order: "newest", wrap };
    return p;
  }, [wrap]);
  const lines = current ? state.lines : [];
  const data = useMemo<PanelData>(() => ({
    state: lines.length > 0 ? "ready" : "empty", series: [], logs: lines, problems: [],
    summary: { series: 0, points: 0, tookMs: 0 }, editId: 0,
  }), [lines]);

  // A text that can't run is about itself only: its lines are gone and no query is named.
  const invalid = !metricQuery && current && state.status === "invalid";
  const nothing = metricQuery || query === null || invalid;
  const loading = !nothing && (!current || state.status === "waiting" || state.status === "running");
  const done = !nothing && current && state.status === "done";
  const failed = !nothing && current && state.status === "failed";
  // Empty lines: why, about the request that ran (a chosen window is in it), once the check proves it.
  const none = done && state.lines.length === 0;
  const reason = useEmptyReason(none && state.request ? { sourceType: "loki", request: state.request } : null);

  let said = "";
  if (done) {
    const n = state.lines.length;
    // In Explore's log mode the query bar already says the range and the count; only a full page adds words.
    said = state.window ? windowLabel(state.window, n)
      : mode === "logs" ? (n >= LINES_LIMIT ? countWords(n) : "") : `${state.timeText ?? ""} · ${countWords(n)}`;
  }

  return (
    <section ref={ref} className={s.section} aria-label="Log lines">
      <header className={s.head}>
        <h2 ref={headingRef} className={s.title} tabIndex={-1}>{mode === "metrics" ? "Logs beside this chart" : "Log lines"}</h2>
        {mode === "metrics" && query !== null && !metricQuery && !invalid && (
          <p className={s.info}>Logs from <code className={s.selector} title={query}>{query}</code> · {sourceName}</p>
        )}
        {query !== null && !metricQuery && !invalid && (
          <button type="button" className={s.wrap} aria-pressed={wrap} onClick={() => { saveWrap(!wrap); setWrap(!wrap); }}>
            Wrap lines
          </button>
        )}
      </header>

      {mode === "metrics" && field && (
        <div className={s.fieldRow}>
          <span className={s.lang} aria-hidden="true">LogQL</span>
          <input
            className={s.field}
            type="text"
            aria-label="Logs query"
            aria-description="A LogQL selector. The Only chips fill it in until you write your own."
            spellCheck={false}
            autoCapitalize="off"
            autoComplete="off"
            autoCorrect="off"
            placeholder={example}
            value={field.value}
            onChange={(e) => field.onChange(e.target.value)}
          />
        </div>
      )}

      {metricQuery ? (
        <p className={s.note}>{METRIC_QUERY}</p>
      ) : invalid ? (
        // The text is wrong: fixing it is the way on, so there's no Try again. A log query's meta
        // line already says what is wrong (it speaks for these lines): here only the step.
        mode === "logs"
          ? <p className={s.invalid} data-lines-invalid=""><span className={s.invalidStep}>{FIX_QUERY}</span></p>
          : (
            <p className={s.invalid} data-lines-invalid="">
              <span className={s.invalidMark} aria-hidden="true">✗</span> {state.message} <span className={s.invalidStep}>{FIX_QUERY}</span>
            </p>
          )
      ) : query === null ? (
        mode === "metrics" ? <p className={s.note}>{chips ? LINKED_HINT : SELECTOR_HINT}</p> : null
      ) : (
        <>
          <div className={s.windowRow}>
            <p className={s.windowText} role="status" aria-live="polite">{said}</p>
            {loading && <span className={s.loading}>Loading lines…</span>}
            {window && (
              <button ref={showAllRef} type="button" className={s.showAll} onClick={onShowAll}>
                Show all
              </button>
            )}
            {window && onZoom && (
              <button type="button" className={s.showAll} onClick={onZoom}>
                Zoom to this
              </button>
            )}
          </div>
          {failed && (
            <div className={s.failure} role="group" aria-label="The log lines failed">
              <p className={s.failureReason}>{state.slow && shorter ? slowWords(state.timeText) : state.message}</p>
              {state.slow && shorter && <button type="button" className={s.retry} onClick={shorter.pick}>{shorter.label}</button>}
              <button type="button" className={s.retry} onClick={onRetry}>Try again</button>
            </div>
          )}
          {none && (reason
            ? <p className={`${s.note} ${s.reason}`} data-empty-reason="">{reason}</p>
            : <p className={s.note}>{state.window ? "No log lines in this window." : "No log lines in this time range."}</p>)}
          {done && state.lines.length > 0 && (
            <div className={s.lines} style={{ height: Math.min(MAX_LIST, (content ?? state.lines.length * ROW) + 8) + openPx }}>
              <Suspense fallback={<p className={s.note}>Loading lines…</p>}>
                <ChartView panel={panel} data={data} range={state.window ?? range} animate={false} changeId={0}
                  lineTone={lineTone} listKeyshortcuts="l" onContentHeight={onContentHeight} onOpenHeight={setOpenPx} onLabel={onLabel} labelWhy={labelWhy} podHref={podHref} />
              </Suspense>
            </div>
          )}
        </>
      )}
    </section>
  );
});
