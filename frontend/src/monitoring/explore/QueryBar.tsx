// The live query bar (X1): the query in JetBrains Mono, which runs as you type (Enter runs it now,
// Shift+Enter starts a new line), and the meta line under
// it saying how the last run ended. Only that line is a polite live region, and it changes only when
// a run ends; **Running…** shows beside it, outside the live region, and never on each keystroke.

import { clockText } from "../clockText";
import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import { pressed } from "../../features/chrome/shortcuts";
import type { ExploreKind, ExploreRunState, LinesRunState } from "./useExploreRun";
import s from "./ExplorePage.module.css";

/** The field grows with its wrapped text up to this many lines, then scrolls. */
const MAX_LINES = 10;
/** The field's line height when the style can't be read (12.5px JetBrains Mono at 1.55). */
const LINE_FALLBACK = 12.5 * 1.55;
const px = (value: string) => {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : 0;
};

/** Sizes the field to its wrapped text (its `scrollHeight`), up to ten lines; past that it scrolls. */
function fitToText(el: HTMLTextAreaElement) {
  const style = getComputedStyle(el);
  const line = parseFloat(style.lineHeight);
  const max = (Number.isFinite(line) ? line : LINE_FALLBACK) * MAX_LINES + px(style.paddingTop) + px(style.paddingBottom);
  el.style.height = "auto";
  const need = el.scrollHeight;
  el.style.height = `${Math.min(need, max) + px(style.borderTopWidth) + px(style.borderBottomWidth)}px`;
  el.style.overflowY = need > max ? "auto" : "hidden";
}
export const NO_QUERY = "Pick a metric on the left, or type a query.";
/** The same hint on a Loki source: its list holds log streams, and it reads LogQL. */
export const NO_LOG_QUERY = "Pick a log stream on the left, or type a LogQL query.";
/** At narrow widths the list is behind its button (Metrics or Log streams): the hint names it. */
export const NO_QUERY_NARROW = "Pick a metric under Metrics, or type a query.";
export const NO_LOG_QUERY_NARROW = "Pick a log stream under Log streams, or type a LogQL query.";
export const FAILED_TITLE = { unreachable: "Source unreachable", error: "Query error", big: "Query too big" } as const;

interface QueryBarProps {
  expr: string;
  /** PromQL for a Prometheus-compatible source, LogQL for Loki. */
  language: "PromQL" | "LogQL";
  /** An example written from the source's own labels or metrics; none while nothing is loaded. */
  example?: string;
  onChange(expr: string): void;
  /** Enter or Ctrl+Enter: run now. */
  onRun(): void;
  /** Esc: the keyboard leaves the field (to the chart, or the heading). */
  onLeave(): void;
}

export const QueryBar = forwardRef<HTMLTextAreaElement, QueryBarProps>(function QueryBar({ expr, language, example, onChange, onRun, onLeave }, ref) {
  const field = useRef<HTMLTextAreaElement>(null);
  useImperativeHandle(ref, () => field.current as HTMLTextAreaElement);
  // A long line wraps: the field follows its wrapped height, not its count of line breaks (C16).
  useLayoutEffect(() => { if (field.current) fitToText(field.current); }, [expr]);
  // A narrower or wider field wraps differently: it is fitted again when its width changes.
  useEffect(() => {
    const el = field.current;
    if (!el || typeof ResizeObserver !== "function") return;
    let width = el.clientWidth;
    const watch = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fitToText(el);
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // An input method's Enter picks its text: never a run.
    const composing = e.nativeEvent.isComposing || e.keyCode === 229;
    // Enter runs like Ctrl+Enter; Shift+Enter keeps the field's own new line.
    if (!composing && (pressed("exploreRun", e) || (pressed("exploreEnter", e) && !e.shiftKey))) {
      e.preventDefault();
      if (!e.repeat) onRun();
    } else if (e.key === "Escape" && !e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      onLeave();
    }
  };
  return (
    <div className={s.bar}>
      <span className={s.lang} aria-hidden="true">{language}</span>
      <textarea
        ref={field}
        className={s.input}
        aria-label="Query"
        aria-keyshortcuts="q"
        aria-description={`${language}. Runs as you type; Enter runs it now, Shift+Enter starts a new line.`}
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        autoCorrect="off"
        rows={1}
        value={expr}
        placeholder={example}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
      />
    </div>
  );
});


/** `✓ {n} lines · {time words} · updated {hh:mm:ss}`: what a log query's run found. */
function linesBody(lines: LinesRunState): ReactNode {
  const n = lines.lines.length;
  return (
    <>
      <span className={s.metaOk}>✓ {n} {n === 1 ? "line" : "lines"}</span>
      {lines.timeText && (
        <>
          <span className={s.metaSep}>·</span>
          <span>{lines.timeText}</span>
        </>
      )}
      {lines.at !== null && (
        <>
          <span className={s.metaSep}>·</span>
          <span>updated {clockText(lines.at)}</span>
        </>
      )}
    </>
  );
}

/**
 * The meta line: how the last run ended, kept while the next one waits and runs (dimmed, with
 * Running… beside it). Its time words are the ones that run read, not the picker's current range.
 * A log query has no chart: given `lines`, the line speaks for the log lines' run instead.
 */
/** How long a run took: milliseconds under a second, then seconds with one decimal. */
export const tookWords = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`);

export const NO_SUCH_METRIC = "No metric named {name} in {source} for this project.";

export function MetaLine({ state, expr, lines, missing, language, narrow = false, onCancel }: {
  state: ExploreRunState; expr: string; kind?: ExploreKind; lines?: LinesRunState; missing?: string | null;
  /** The source's language: the empty field's hint names what its list holds. */
  language?: "PromQL" | "LogQL";
  /** The list is behind its button, not on the left. */
  narrow?: boolean;
  /** Stops the run on its way. */
  onCancel?(): void;
}) {
  const NO_QUERY_HINT = language === "LogQL" ? (narrow ? NO_LOG_QUERY_NARROW : NO_LOG_QUERY) : (narrow ? NO_QUERY_NARROW : NO_QUERY);
  let body: ReactNode = null;
  let tone: "bad" | "quiet" = "quiet";
  const running = (lines ?? state).status === "running";
  if (lines) {
    if (lines.shown === "idle") body = expr.trim() === "" ? NO_QUERY_HINT : null;
    else if (lines.shown === "done") body = linesBody(lines);
    else {
      tone = "bad";
      body = lines.slow ? "✗ Stopped before it finished" : `✗ ${lines.message ?? ""}`;
    }
  } else if (state.shown === "idle") {
    // Nothing ran, or an emptied field ended its run: the hint, only while the field is empty too
    // (a query typed or picked since is on its way, never "pick a metric").
    body = (state.expr ?? "").trim() === "" && expr.trim() === "" ? NO_QUERY_HINT : null;
  } else if (state.shown === "done" && state.data) {
    // A chart counts its series (a log query's line is `linesBody`).
    // An empty answer is not a success: no check, no green.
    const count = state.data.series.length;
    const n = `${count} series`;
    body = (
      <>
        <span className={count > 0 ? s.metaOk : undefined}>{count > 0 ? "✓ " : ""}{n} · {tookWords(state.tookMs ?? 0)}</span>
        {state.timeText && (
          <>
            <span className={s.metaSep}>·</span>
            <span>{state.timeText}</span>
          </>
        )}
        {state.at !== null && (
          <>
            <span className={s.metaSep}>·</span>
            <span>updated {clockText(state.at)}</span>
          </>
        )}
      </>
    );
  } else if (state.shown === "invalid") {
    tone = "bad";
    body = state.lastGood ? `✗ ${state.message} · showing the last result` : `✗ ${state.message}`;
  } else if (state.shown === "failed") {
    tone = "bad";
    body = `✗ ${FAILED_TITLE[state.failure ?? "error"]}`;
  }
  if (missing && body !== null && tone === "quiet") {
    body = <>{body}<span className={s.metaSep}>·</span><span>{missing}</span></>;
  }
  return (
    <div className={s.metaRow}>
      {running && <span className={s.running} data-explore-running="">Running…</span>}
      {running && onCancel && <button type="button" className={s.retry} onClick={onCancel}>Cancel</button>}
      <p className={`${s.meta} ${tone === "bad" ? s.metaBad : ""} ${running ? s.metaStale : ""}`} data-explore-meta="" aria-live="polite">
        {body}
      </p>
    </div>
  );
}
