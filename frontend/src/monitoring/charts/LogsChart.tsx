// Logs panel: lines with their local time (and date, when not today), each with a level dot, newest
// first by default, virtualized (wrapped lines are measured). Up and Down move between lines; Enter
// shows a line's labels. The active line is tracked by its key, so a refresh that shifts the list
// keeps focus on the same line. A narrow panel puts time, dot and stream on a line of their own and
// the text, wrapped, under them.

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type RefObject } from "react";
import { defaultRangeExtractor, useVirtualizer, type Range } from "@tanstack/react-virtual";
import { CopyButton } from "../../features/inspector/CopyButton";
import type { ChartLogLine } from "../dashboards/runPanel";
import { lineTag, lineTone as levelTone, TAG_KEYS } from "../explore/logLinks";
import type { PanelSpec } from "../dashboards/schema";
import styles from "./Charts.module.css";

type LogsPanel = Extract<PanelSpec, { type: "logs" }>;

const ROW = 22;
const OVERSCAN = 8;
/** Under this width (px) a row stacks its time over its text. */
const NARROW = 480;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = (n: number, width = 2) => String(n).padStart(width, "0");

/**
 * `HH:MM:SS.mmm` in the browser's time zone, from nanoseconds as text; a line from another day than
 * `now`'s starts with its date (`24 Nov 12:04:48.882`).
 */
export function logTime(ts: string, now = Date.now()): string {
  const ms = ts.length > 6 ? Number(ts.slice(0, -6)) : 0;
  const d = new Date(ms);
  const today = new Date(now);
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
  const sameDay = d.getFullYear() === today.getFullYear() && d.getMonth() === today.getMonth() && d.getDate() === today.getDate();
  return sameDay ? time : `${d.getDate()} ${MONTHS[d.getMonth()]} ${time}`;
}

/** The labels people look for first, then the rest by name. */
const FIRST_LABELS = ["namespace", "k8s_namespace_name", "pod", "k8s_pod_name", "container", "k8s_container_name", "level", "detected_level"];
const rank = (k: string) => { const i = FIRST_LABELS.indexOf(k); return i < 0 ? FIRST_LABELS.length : i; };
const byLabel = ([a]: [string, string], [b]: [string, string]) => rank(a) - rank(b) || a.localeCompare(b);

function byTime(a: ChartLogLine, b: ChartLogLine): number {
  return a.ts.length - b.ts.length || (a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : 0);
}

export type LineTone = "error" | "warn" | "info";

export interface LogsChartProps {
  panel: LogsPanel;
  logs: ChartLogLine[];
  /**
   * Each line's tone, shown as a level column (a dot, the tone as text for screen readers). By
   * default its level label decides, else the words in it.
   */
  lineTone?: (line: ChartLogLine) => LineTone;
  /** Explore: the key that brings the keyboard to the list. */
  listKeyshortcuts?: string;
  /** The list's content height in px (its rows, measured), each time it changes. */
  onContentHeight?: (px: number) => void;
  /** Explore: the opened line's box height in px (0 when none), so the box grows the list's container instead of squeezing the list. */
  onOpenHeight?: (px: number) => void;
  /** Explore: each label value of an opened line is a button that narrows the query (not on a dashboard). */
  onLabel?: (key: string, value: string, mode: "only" | "not") => void;
  /** Explore: why a label button can do nothing (null when it can), so it shows off with the reason. */
  labelWhy?: (key: string, value: string, mode: "only" | "not") => string | null;
  /** Explore: the address of the pod an opened line names (null when it names none). */
  podHref?: (labels: Record<string, string>) => string | null;
}

/** A line that is one JSON object or array, indented; any other line as it is. */
function indented(line: string): string {
  const t = line.trim();
  if (t[0] !== "{" && t[0] !== "[") return line;
  try { return JSON.stringify(JSON.parse(t), null, 2); } catch { return line; }
}

export default function LogsChart({ panel, logs, lineTone = levelTone, listKeyshortcuts, onContentHeight, onOpenHeight, onLabel, labelWhy, podHref }: LogsChartProps) {
  const order = panel.options.order;
  const lines = useMemo(() => {
    const sorted = [...logs].sort(byTime);
    return order === "newest" ? sorted.reverse() : sorted;
  }, [logs, order]);
  if (lines.length === 0) return null;
  // Its own component, so the virtualizer binds to a fresh scroll box after an empty answer.
  return <LogList panel={panel} lines={lines} lineTone={lineTone} listKeyshortcuts={listKeyshortcuts} onContentHeight={onContentHeight} onOpenHeight={onOpenHeight} onLabel={onLabel} labelWhy={labelWhy} podHref={podHref} />;
}

/** Whether the list is narrower than `NARROW`, read on mount and whenever its width changes. */
function useNarrow(ref: RefObject<HTMLDivElement | null>): boolean {
  const [narrow, setNarrow] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => setNarrow(el.clientWidth > 0 && el.clientWidth < NARROW);
    read();
    if (typeof ResizeObserver !== "function") return;
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [ref]);
  return narrow;
}

function LogList({ panel, lines, lineTone, listKeyshortcuts, onContentHeight, onOpenHeight, onLabel, labelWhy, podHref }: { panel: LogsPanel; lines: ChartLogLine[] } & Pick<LogsChartProps, "lineTone" | "listKeyshortcuts" | "onContentHeight" | "onOpenHeight" | "onLabel" | "labelWhy" | "podHref">) {
  const { wrap } = panel.options;
  const scrollRef = useRef<HTMLDivElement>(null);
  const narrow = useNarrow(scrollRef);
  // A narrow row wraps its text under the time: its height is measured, as with Wrap lines.
  const measured = wrap || narrow;
  const rowRefs = useRef(new Map<string, HTMLElement>());
  const focusPending = useRef(false);
  const focusWithin = useRef(false);
  const lastIndex = useRef(0);
  const labelsId = useId();
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  // Lines from more than one stream say which one each comes from.
  const tags = useMemo(() => lines.map((l) => {
    const tag = lineTag(l.labels);
    if (tag === null) return null;
    const key = TAG_KEYS.find((k) => l.labels[k] === tag);
    // Cut in the middle: the end of a pod name is what tells its pods apart.
    return { text: tag.length > 18 ? `${tag.slice(0, 7)}…${tag.slice(-10)}` : tag, title: `${key}=${tag}` };
  }), [lines]);
  const showTags = useMemo(() => new Set(tags.filter((t) => t !== null).map((t) => t.title)).size > 1, [tags]);

  const indexByKey = useMemo(() => new Map(lines.map((l, i) => [l.key, i])), [lines]);
  const found = activeKey === null ? undefined : indexByKey.get(activeKey);
  const activeIndex = found ?? Math.min(lastIndex.current, lines.length - 1);
  const activeLine = lines[activeIndex];
  if (found !== undefined) lastIndex.current = found;

  // The active line is always among the mounted ones.
  const rangeExtractor = useCallback(
    (range: Range) => {
      const base = defaultRangeExtractor(range);
      return base.includes(activeIndex) ? base : [...base, activeIndex].sort((a, b) => a - b);
    },
    [activeIndex],
  );
  const virtualizer = useVirtualizer({
    count: lines.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW,
    getItemKey: (i) => lines[i].key,
    overscan: OVERSCAN,
    rangeExtractor,
  });
  // Switching wrap (or the width past `NARROW`) changes every row's height: forget the measured
  // ones (not on the first draw).
  const firstMeasured = useRef(measured);
  useEffect(() => {
    if (firstMeasured.current !== measured) {
      firstMeasured.current = measured;
      virtualizer.measure();
    }
  }, [virtualizer, measured]);
  const total = virtualizer.getTotalSize();
  useEffect(() => { onContentHeight?.(total); }, [onContentHeight, total]);

  // The focused line left the list (it rolled off): focus its neighbour, never the page.
  useLayoutEffect(() => {
    if (activeKey !== null && found === undefined && focusWithin.current) {
      setActiveKey(activeLine.key);
      focusPending.current = true;
    }
  }, [activeKey, found, activeLine]);

  useLayoutEffect(() => {
    if (!focusPending.current) return;
    const el = rowRefs.current.get(activeLine.key);
    if (!el) return;
    focusPending.current = false;
    el.focus({ preventScroll: true });
  });

  const move = (to: number) => {
    const next = Math.max(0, Math.min(lines.length - 1, to));
    setActiveKey(lines[next].key);
    focusPending.current = true;
    virtualizer.scrollToIndex(next, { align: "auto" });
  };
  const page = () => Math.max(1, Math.floor((scrollRef.current?.clientHeight || 320) / ROW) - 1);
  const toggle = (key: string) => setOpen((k) => (k === key ? null : key));
  const closeToLine = () => {
    const el = open === null ? undefined : rowRefs.current.get(open) ?? rowRefs.current.get(activeLine.key);
    setOpen(null);
    el?.focus({ preventScroll: true });
  };
  // A click opens the line, but a drag that selected text in it doesn't.
  const onClick = (line: ChartLogLine) => (e: MouseEvent<HTMLElement>) => {
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && sel.toString() !== "" && (e.currentTarget.contains(sel.anchorNode) || e.currentTarget.contains(sel.focusNode))) return;
    toggle(line.key);
  };
  const onKey = (i: number, line: ChartLogLine) => (e: KeyboardEvent) => {
    switch (e.key) {
      case "ArrowDown": e.preventDefault(); move(i + 1); break;
      case "ArrowUp": e.preventDefault(); move(i - 1); break;
      case "PageDown": e.preventDefault(); move(i + page()); break;
      case "PageUp": e.preventDefault(); move(i - page()); break;
      case "Home": e.preventDefault(); move(0); break;
      case "End": e.preventDefault(); move(lines.length - 1); break;
      case "Enter": e.preventDefault(); toggle(line.key); break;
      case "Escape":
        if (open !== null) {
          e.stopPropagation();
          setOpen(null);
        }
        break;
    }
  };

  const openLine = open === null ? null : lines.find((l) => l.key === open) ?? null;
  const labels = openLine ? Object.entries(openLine.labels).sort(byLabel) : [];
  const openBox = useRef<HTMLDivElement>(null);
  const openKey = openLine?.key ?? null;
  useLayoutEffect(() => {
    if (!onOpenHeight) return;
    const el = openBox.current;
    if (el === null || openKey === null) { onOpenHeight(0); return; }
    const read = () => onOpenHeight(el.offsetHeight + 6);
    read();
    if (typeof ResizeObserver !== "function") return;
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [onOpenHeight, openKey]);

  // Explore only: the box grows under the list, so bring the opened line into the window.
  useEffect(() => {
    if (!onOpenHeight || openKey === null) return;
    const id = requestAnimationFrame(() => openBox.current?.scrollIntoView?.({ block: "nearest" }));
    return () => cancelAnimationFrame(id);
  }, [onOpenHeight, openKey]);

  return (
    <div className={styles.logs}>
      <div
        ref={scrollRef}
        className={styles.logScroll}
        role="list"
        aria-label={panel.title}
        aria-keyshortcuts={listKeyshortcuts}
        onFocus={() => { focusWithin.current = true; }}
        onBlur={(e) => { if (e.target.isConnected) focusWithin.current = false; }}
      >
        <div className={styles.logSpace} style={{ height: total }}>
          {virtualizer.getVirtualItems().map((v) => {
            const line = lines[v.index];
            return (
              <div
                key={v.key}
                role="listitem"
                data-index={v.index}
                ref={(el) => {
                  if (el) rowRefs.current.set(line.key, el);
                  else rowRefs.current.delete(line.key);
                  if (measured) virtualizer.measureElement(el);
                }}
                tabIndex={v.index === activeIndex ? 0 : -1}
                aria-keyshortcuts="Enter"
                aria-describedby={open === line.key ? labelsId : undefined}
                className={wrap ? `${styles.logLine} ${styles.logWrap}` : styles.logLine}
                data-open={open === line.key ? "true" : undefined}
                data-narrow={narrow ? "true" : undefined}
                style={{ transform: `translateY(${v.start}px)`, height: measured ? undefined : ROW }}
                onKeyDown={onKey(v.index, line)}
                onFocus={() => setActiveKey(line.key)}
                onClick={onClick(line)}
              >
                <time className={styles.logTime}>{logTime(line.ts)}</time>
                {lineTone ? <LevelCell tone={lineTone(line)} /> : null}
                {showTags && tags[v.index] ? <span className={styles.logTag} title={tags[v.index]!.title}>{tags[v.index]!.text}</span> : null}
                <span className={styles.logText}>
                  {line.projectName !== null ? <span className={styles.logProject}>{line.projectName} </span> : null}
                  {line.line}
                </span>
              </div>
            );
          })}
        </div>
      </div>
      <div
        id={labelsId}
        ref={openBox}
        data-grow={onOpenHeight ? "true" : undefined}
        className={openLine ? styles.logOpen : undefined}
        onKeyDown={(e) => {
          if (e.key === "Escape" && openLine) {
            e.stopPropagation();
            closeToLine();
          }
        }}
      >
        {/* Only the line itself is announced; the labels beside it are not read out again. */}
        <div role="status" aria-live="polite">
          {openLine ? (
            <div className={styles.logFull}>
              <p className={styles.logFullText}>{indented(openLine.line)}</p>
              <CopyButton text={openLine.line} label="Copy line" className={styles.logCopy} />
            </div>
          ) : null}
        </div>
        {openLine ? (
          <>
            {podHref?.(openLine.labels) && <a className={`${styles.logAct} ${styles.logPod}`} href={podHref(openLine.labels) as string}>Open pod</a>}
            <div className={styles.logLabels}>
              {labels.length === 0
                ? <span className={styles.logValue}>No labels on this line.</span>
                : labels.map(([k, val]) => (
                  <span key={k} className={styles.logLabel}>
                    <span className={styles.logKey}>{k}</span>
                    <span className={styles.logValue}>{val}</span>
                    {onLabel && (
                      <span className={styles.logActs}>
                        {(["only", "not"] as const).map((mode) => {
                          const why = labelWhy?.(k, val, mode) ?? null;
                          return (
                            <button key={mode} type="button" className={styles.logAct} aria-disabled={why ? "true" : undefined}
                              title={why ?? (mode === "only" ? "Only this value" : "Not this value")}
                              aria-label={`${mode === "only" ? "Only" : "Not"} ${k} ${val}${why ? `. ${why}` : ""}`}
                              onClick={() => { if (!why) onLabel(k, val, mode); }}>{mode}</button>
                          );
                        })}
                      </span>
                    )}
                  </span>
                ))}
            </div>
          </>
        ) : null}
      </div>
    </div>
  );
}

/** The level column: a 6 px dot in the tone's colour, and the tone in words for screen readers. */
function LevelCell({ tone }: { tone: LineTone }) {
  return (
    <span className={styles.logLevel} data-tone={tone} title={tone}>
      <span className={styles.logDot} aria-hidden="true" />
      <span className={styles.srOnly}>{tone}</span>
    </span>
  );
}
