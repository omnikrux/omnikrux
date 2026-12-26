import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import type { LogLine, LogSession } from "../../api/types";
import { fieldsOf, levelOf, messageOf, mostlyJson, parseLine, shown, timeOf, type JsonLine } from "./jsonLog";
import { ProviderBadge } from "../territories/ProviderBadge";
import { capsOf, inTerminal, isEditable, pressed } from "../chrome/shortcuts";
import k from "../chrome/key.module.css";
import { LOG_CAPACITY, isMarker, type LogItem } from "./logBuffer";
import { splitMatches, stepMatch, useLogSearch } from "./logSearch";
import { formatTs } from "./logTime";
import { TAIL_LINES, useLogStream, type LogStreamStatus } from "./useLogStream";
import s from "./LogPane.module.css";

/** Row heights; keep in step with `.line` and `.sep` in LogPane.module.css. */
const LINE_HEIGHT = 20;
const MARKER_HEIGHT = 30;
const OVERSCAN = 20;
/** How close to the bottom still counts as at the bottom, in pixels. */
const BOTTOM_SLACK = LINE_HEIGHT / 2;
/** The match rail draws at most this many ticks, however many lines match. */
const RAIL_SLOTS = 240;

const count = (n: number) => n.toLocaleString("en-US");

function downloadUrl(session: LogSession, container: string | null, previous: boolean): string | null {
  if (!session.pod) return null;
  const [cluster, ns, pod] = [session.clusterId, session.namespace, session.pod].map(encodeURIComponent);
  const q = new URLSearchParams();
  if (container) q.set("container", container);
  q.set("previous", String(previous));
  return `/api/clusters/${cluster}/pods/${ns}/${pod}/logs/download?${q.toString()}`;
}

function Toggle({
  label,
  on,
  onChange,
  tone,
  disabled,
  title,
}: {
  label: string;
  on: boolean;
  onChange: (on: boolean) => void;
  tone?: "warn";
  disabled?: boolean;
  title?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      className={`${s.tgl}${tone === "warn" ? ` ${s.warn}` : ""}`}
      onClick={() => onChange(!on)}
      disabled={disabled}
      title={title}
    >
      {label}
    </button>
  );
}

function Highlighted({ text, query, caseSensitive }: { text: string; query: string; caseSensitive: boolean }) {
  if (query === "") return <>{text}</>;
  const parts = splitMatches(text, query, caseSensitive);
  if (parts.length === 1) return <>{text}</>;
  return <>{parts.map((part, i) => (i % 2 === 1 ? <mark key={i}>{part}</mark> : part))}</>;
}

/** The level word, only where a level stands in a line: after up to two date or time tokens, in brackets in any case, or as level=error. */
const TIME_TOKEN = /^\[?\d[\d:./,TZ+-]*\]?$/;
const LEVEL_WORD = /^(\[)?(ERROR|WARN|WARNING|error|warn|warning)(?=\]|\s|$)/;
const LEVEL_EQ = /(^|\s)(level=)(error|warn|warning)(?=\s|$)/i;
export function splitLevel(text: string): { head: string; word: string; rest: string } | null {
  let at = 0;
  for (let n = 0; n <= 2; n++) {
    const m = LEVEL_WORD.exec(text.slice(at));
    if (m) {
      const upper = m[2] === m[2].toUpperCase();
      if (m[1] || upper) {
        const head = text.slice(0, at) + (m[1] ?? "");
        return { head, word: m[2], rest: text.slice(head.length + m[2].length) };
      }
    }
    const token = /^(\S+)\s+/.exec(text.slice(at));
    if (!token || !TIME_TOKEN.test(token[1])) break;
    at += token[0].length;
  }
  const eq = LEVEL_EQ.exec(text);
  if (!eq) return null;
  const head = text.slice(0, eq.index + eq[1].length + eq[2].length);
  return { head, word: eq[3], rest: text.slice(head.length + eq[3].length) };
}

const Row = memo(function Row({
  item,
  timestamps,
  showPod,
  query,
  caseSensitive,
}: {
  item: LogItem;
  timestamps: boolean;
  showPod: boolean;
  query: string;
  caseSensitive: boolean;
}) {
  if (isMarker(item)) return <span className={s.sepText}>{item.marker}</span>;
  // While a search is on the line is drawn whole, so a match that crosses the level word still shows.
  const level = query === "" ? splitLevel(item.text) : null;
  return (
    <>
      {timestamps && (
        <span className={s.ts} title={item.ts ? `${item.ts} (UTC)` : undefined}>
          {item.ts === null ? "" : formatTs(item.ts)}
        </span>
      )}
      {showPod && <span className={s.pod} title={item.pod}>{item.pod}</span>}
      <span className={s.text}>
        {level ? (
          <>
            <Highlighted text={level.head} query={query} caseSensitive={caseSensitive} />
            <span className={/^err/i.test(level.word) ? s.lvlErr : s.lvlWarn}>
              <Highlighted text={level.word} query={query} caseSensitive={caseSensitive} />
            </span>
            <Highlighted text={level.rest} query={query} caseSensitive={caseSensitive} />
          </>
        ) : (
          <Highlighted text={item.text} query={query} caseSensitive={caseSensitive} />
        )}
      </span>
    </>
  );
});

/** One line in the table: time, level, message and the picked fields; a line that isn't JSON stays one full row. */
const JsonRow = memo(function JsonRow({ item, object, timestamps, showPod, fields, query, caseSensitive, onOpen }: {
  item: LogLine;
  object: JsonLine;
  timestamps: boolean;
  showPod: boolean;
  fields: readonly string[];
  query: string;
  caseSensitive: boolean;
  onOpen: (line: LogLine, from: HTMLElement) => void;
}) {
  const level = levelOf(object);
  const mark = (text: string) => <Highlighted text={text} query={query} caseSensitive={caseSensitive} />;
  return (
    <button type="button" className={s.cells} onClick={(e) => onOpen(item, e.currentTarget)}>
      {timestamps && <span className={s.ts}>{timeOf(object, item.ts)}</span>}
      {showPod && <span className={s.pod} title={item.pod}>{item.pod}</span>}
      <span className={`${s.level}${/^(err|fatal|crit|panic)/i.test(level) ? ` ${s.lvlErr}` : /^warn/i.test(level) ? ` ${s.lvlWarn}` : ""}`}>{mark(level)}</span>
      <span className={`${s.text} ${s.msg}`}>{mark(messageOf(object, item.text))}</span>
      {fields.map((field) => <span key={field} className={`${s.text} ${s.field}`} title={`${field}: ${shown(object[field])}`}>{mark(shown(object[field]))}</span>)}
    </button>
  );
});

function Rail({ matches, firstSeq, total, currentSeq }: {
  matches: readonly number[];
  firstSeq: number;
  total: number;
  currentSeq: number | null;
}) {
  const slots = useMemo(() => {
    const seen = new Set<number>();
    for (const seq of matches) seen.add(Math.floor(((seq - firstSeq) / total) * RAIL_SLOTS));
    return [...seen];
  }, [matches, firstSeq, total]);
  if (total === 0 || matches.length === 0) return null;
  const at = (slot: number) => ({ top: `${(slot / RAIL_SLOTS) * 100}%` });
  return (
    <div className={s.rail} aria-hidden="true">
      {slots.map((slot) => <span key={slot} className={s.hit} style={at(slot)} />)}
      {currentSeq !== null && (
        <span className={`${s.hit} ${s.hitCur}`} style={at(((currentSeq - firstSeq) / total) * RAIL_SLOTS)} />
      )}
    </div>
  );
}

function StatusLine({ status, message, previous, retry, current }: {
  status: LogStreamStatus;
  message: string | null;
  previous: boolean;
  retry: (() => void) | null;
  current: () => void;
}) {
  if (status === "error") {
    return (
      <div className={`${s.foot} ${s.footBad}`} role="alert">
        <span>{message ?? "The log stream failed."}</span>
        {retry && <button type="button" className={s.retry} onClick={retry}>Try again</button>}
        {previous && <button type="button" className={s.retry} onClick={current}>Show the current run</button>}
      </div>
    );
  }
  if (status === "reconnecting") {
    return <div className={`${s.foot} ${s.footWarn}`} role="status">{message}</div>;
  }
  if (status === "ended") {
    const end = previous ? "Previous run: it has ended, nothing to follow." : "The log stream ended.";
    return <div className={s.foot} role="status">{message ? `${end} ${message}` : end}</div>;
  }
  return null;
}

function emptyText(status: LogStreamStatus, previous: boolean, settled: boolean): string | null {
  switch (status) {
    case "connecting":
      return "Connecting to the log stream…";
    case "streaming":
      if (previous) return "Reading the previous run's log…";
      return settled ? "No lines yet. New lines show up here as the container writes them." : "Loading the log…";
    case "ended":
      return previous ? "The previous run wrote no log lines." : "The log is empty.";
    default:
      return null;
  }
}

/** What the pane reads from; when it changes (the follow log moved to another pod), the stream starts over. */
function targetOf(session: LogSession): string {
  return [session.clusterId, session.namespace, session.pod ?? "", session.selector ?? "", session.container ?? ""].join("|");
}

/**
 * A live, searchable log for one session. Lines live in a ring buffer outside React; the pane
 * renders only the rows in view, and only when the buffer's version moves.
 * `active`: whether Ctrl F belongs to this pane (the dock passes it for the focused session).
 * `note`: why the follow log still shows its last pod, announced under the header.
 *
 * Retargeted in place (the follow log moving to another pod), it reads the new pod's container
 * from the start, following, clears the search, and keeps wrap and timestamps (and the focus).
 */
export function LogPane({ session, active = true, visible = true, note = null }: {
  session: LogSession;
  active?: boolean;
  /** False in a hidden dock tab: the buffer keeps filling but the pane does not re-render. */
  visible?: boolean;
  note?: string | null;
}) {
  const [previous, setPrevious] = useState(session.previous ?? false);
  const [container, setContainer] = useState<string | null>(session.container ?? session.containers[0] ?? null);
  const [follow, setFollow] = useState(true);
  const [timestamps, setTimestamps] = useState(true);
  const [wrap, setWrap] = useState(false);
  const [query, setQuery] = useState("");
  const [caseSensitive, setCaseSensitive] = useState(false);
  const [currentSeq, setCurrentSeq] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const [fields, setFields] = useState<readonly string[]>([]);
  /** The fields the picker offers, read when it opens. */
  const [offered, setOffered] = useState<readonly string[]>([]);
  /** The line whose whole object is open, and the row to give focus back to. */
  const [opened, setOpened] = useState<{ line: LogLine; from: HTMLElement } | null>(null);

  const targetKey = targetOf(session);
  const [shownKey, setShownKey] = useState(targetKey);
  if (shownKey !== targetKey) {
    setShownKey(targetKey);
    setContainer(session.container ?? session.containers[0] ?? null);
    setPrevious(session.previous ?? false);
    setFollow(true);
    setCurrentSeq(null);
    setOpened(null);
    setQuery(""); // the old pod's search would show 0 of 0 on the new pod
  }

  const { buffer, status, message, retry, tailFull } = useLogStream({
    cluster: session.clusterId,
    namespace: session.namespace,
    pod: session.pod,
    selector: session.selector,
    container,
    previous,
    follow: !previous, // a previous run has ended: there is nothing to follow
    paused: !visible,
  });
  const version = buffer.version;
  const total = buffer.length;
  const firstSeq = total > 0 ? buffer.get(0)!.seq : 0;
  const matches = useLogSearch(buffer, version, query, caseSensitive);
  const current = currentSeq !== null && currentSeq >= firstSeq ? currentSeq : null;

  const scrollRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const lastTop = useRef(0);
  /**
   * Set while the view was moved for the reader (to a search match): a scroll that lands at the
   * bottom then is the clamp, not the reader, and mustn't turn follow back on. Cleared as soon as
   * the reader scrolls themselves (wheel, touch, pointer or keys on the log).
   */
  const moved = useRef(false);
  const readerScrolls = () => {
    moved.current = false;
  };

  const getItemKey = useCallback((i: number) => buffer.get(i)?.seq ?? -1 - i, [buffer]);
  const estimateSize = useCallback(
    (i: number) => {
      const item = buffer.get(i);
      return item && isMarker(item) ? MARKER_HEIGHT : LINE_HEIGHT;
    },
    [buffer],
  );
  const virtualizer = useVirtualizer({
    count: total,
    getScrollElement: () => scrollRef.current,
    estimateSize,
    getItemKey,
    overscan: OVERSCAN,
    paddingStart: table ? 6 + LINE_HEIGHT : 6, // the table's column names
    paddingEnd: 6,
    // A paused reader keeps their lines in view while older ones leave the top of the buffer.
    anchorTo: "end",
    followOnAppend: follow,
  });

  // Wrapped rows are measured; unwrapped ones are all one height again.
  useEffect(() => {
    virtualizer.measure();
  }, [virtualizer, wrap, timestamps, table, fields]);

  const toBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    lastTop.current = el.scrollTop;
  }, []);

  // Following: the newest line stays in view.
  useLayoutEffect(() => {
    if (follow) toBottom();
  }, [follow, version, wrap, table, toBottom]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const top = el.scrollTop;
    const atBottom = top + el.clientHeight >= el.scrollHeight - BOTTOM_SLACK;
    if (atBottom && !moved.current) setFollow(true);
    else if (top < lastTop.current - 1) setFollow(false); // the reader scrolled up
    lastTop.current = top;
  };

  const jumpToLive = () => {
    moved.current = false;
    setFollow(true);
    toBottom();
  };

  // Another run's lines: the one that was open is not among them.
  useEffect(() => setOpened(null), [container, previous]);

  const openLine = useCallback((line: LogLine, from: HTMLElement) => {
    setFollow(false); // the line being read mustn't run off
    setOpened({ line, from });
  }, []);
  const closeLine = () => {
    opened?.from.focus();
    setOpened(null);
  };
  /** The last lines kept, which is where the picker looks for fields. */
  const recent = () => {
    const out: LogLine[] = [];
    for (let i = Math.max(0, total - 500); i < total; i++) {
      const item = buffer.get(i)!;
      if (!isMarker(item)) out.push(item);
    }
    return out;
  };
  // Offered when most lines in view are JSON objects; once on, it stays on offer while the reader scrolls.
  const offerTable = table || mostlyJson(virtualizer.getVirtualItems().flatMap((v) => {
    const item = buffer.get(v.index);
    return item && !isMarker(item) ? [item] : [];
  }));

  const goToMatch = (dir: 1 | -1) => {
    if (matches.length === 0) return;
    let from = current;
    if (from === null) {
      // Nothing chosen yet: start from what's on screen.
      const shown = virtualizer.getVirtualItems();
      from = dir === 1 ? firstSeq + (shown[0]?.index ?? 0) - 1 : firstSeq + (shown.at(-1)?.index ?? total) + 1;
    }
    const seq = matches[stepMatch(matches, from, dir)];
    setCurrentSeq(seq);
    setFollow(false);
    moved.current = true;
    virtualizer.scrollToIndex(seq - firstSeq, { align: "center" });
  };

  // Ctrl F (Cmd F) searches this log instead of the page; inside a terminal it's the shell's key
  // (readline's forward-char), even with this pane on screen beside it.
  useEffect(() => {
    if (!active) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (inTerminal(e.target)) return;
      if (pressed("searchLogs", e)) {
        e.preventDefault();
        searchRef.current?.focus();
        searchRef.current?.select();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active]);

  const onPaneKey = (e: KeyboardEvent<HTMLElement>) => {
    if (pressed("jumpLive", e) && !isEditable(e.target)) {
      e.preventDefault();
      jumpToLive();
    }
  };

  /**
   * The log's own keys, with no modifier held (Alt+Up leaves the logs): a line or a page up or
   * down, the top (which stops following) and the live end. Left and right are the dock's.
   */
  const onLogKey = (e: KeyboardEvent<HTMLDivElement>) => {
    readerScrolls();
    const el = scrollRef.current;
    if (!el || e.target !== el || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const page = Math.round(el.clientHeight * 0.9);
    const by: Record<string, number> = { ArrowUp: -LINE_HEIGHT, ArrowDown: LINE_HEIGHT, PageUp: -page, PageDown: page };
    if (e.key in by) {
      if (by[e.key] < 0) setFollow(false); // reading back: new lines mustn't pull the view down
      el.scrollTop = Math.max(0, Math.min(el.scrollHeight - el.clientHeight, el.scrollTop + by[e.key]));
    } else if (e.key === "Home") {
      setFollow(false);
      el.scrollTop = 0;
    } else if (e.key === "End") {
      jumpToLive();
    } else {
      return;
    }
    e.preventDefault();
  };

  const onSearchKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (query && !e.shiftKey && !e.nativeEvent.isComposing && pressed("backToTable", e)) {
      e.preventDefault();
      e.stopPropagation();
      if (!e.repeat) changeQuery("");
    } else if (e.key === "Enter") {
      e.preventDefault();
      goToMatch(e.shiftKey ? -1 : 1);
    }
  };

  const changeQuery = (q: string) => {
    setQuery(q);
    setCurrentSeq(null);
  };

  const position = useMemo(() => {
    if (current === null) return 0;
    const i = stepMatch(matches, current - 1, 1); // the first match at or after it
    return matches[i] === current ? i + 1 : 0;
  }, [matches, current]);

  const href = downloadUrl(session, container, previous);
  const target = session.pod ?? `pods matching ${session.selector ?? ""}`;
  // The first lines take a moment: "No lines yet" only after the stream has been open for a while.
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    setSettled(false);
    if (status !== "streaming") return;
    const timer = setTimeout(() => setSettled(true), 2500);
    return () => clearTimeout(timer);
  }, [status, target]);
  const empty = total === 0 ? emptyText(status, previous, settled) : null;
  const showPod = !session.pod;

  let body: ReactNode = null;
  if (total > 0) {
    body = virtualizer.getVirtualItems().map((v) => {
      const item = buffer.get(v.index);
      if (!item) return null;
      const marker = isMarker(item);
      const object = table && !isMarker(item) ? parseLine(item) : null;
      const isCurrent = !marker && item.seq === current;
      return (
        <div
          key={v.key}
          ref={wrap ? virtualizer.measureElement : undefined}
          data-index={v.index}
          data-seq={item.seq}
          data-kind={marker ? "marker" : "line"}
          aria-current={isCurrent ? "true" : undefined}
          className={`${marker ? s.sep : s.line}${isCurrent ? ` ${s.cur}` : ""}`}
          style={{ transform: `translateY(${v.start}px)`, height: wrap ? undefined : v.size }}
        >
          {object && !isMarker(item) ? (
            <JsonRow item={item} object={object} timestamps={timestamps} showPod={showPod} fields={fields}
              query={query} caseSensitive={caseSensitive} onOpen={openLine} />
          ) : (
            <Row item={item} timestamps={timestamps} showPod={showPod} query={query} caseSensitive={caseSensitive} />
          )}
        </div>
      );
    });
  }

  return (
    <section className={s.pane} aria-label={`Logs for ${target}`} onKeyDown={onPaneKey}>
      <div className={s.top}>
      <header className={s.head}>
        <ProviderBadge provider={session.provider} />
        <span className={s.where}>
          <span className={s.path}>{`${session.clusterName} / ${session.namespace} / ${target}`}</span>
          {session.containers.length > 1 ? (
            <select
              aria-label="Container"
              title={container ?? undefined}
              className={s.pick}
              value={container ?? ""}
              onChange={(e) => setContainer(e.target.value)}
            >
              {session.containers.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          ) : (
            container && <span className={s.one}>({container})</span>
          )}
        </span>
      </header>

      <div className={s.bar}>
        <div className={`${s.search}${query ? ` ${s.searching}` : ""}`}>
          <input
            ref={searchRef}
            type="search"
            aria-label="Search logs"
            placeholder="Search logs"
            spellCheck={false}
            value={query}
            onChange={(e) => changeQuery(e.target.value)}
            onKeyDown={onSearchKey}
          />
          {query === "" ? (
            <span className={`${k.k} ${s.k}`} aria-hidden="true">{capsOf("searchLogs")[0]}</span>
          ) : (
            <>
              <span className={s.hits} role="status">{`${count(position)} of ${count(matches.length)}${tailFull ? " in the lines shown" : ""}`}</span>
              <button
                type="button"
                className={s.case}
                aria-pressed={caseSensitive}
                title="Match case"
                aria-label="Match case"
                onClick={() => {
                  setCaseSensitive(!caseSensitive);
                  setCurrentSeq(null);
                }}
              >
                Aa
              </button>
              <span className={s.nav}>
                <button type="button" aria-label="Previous match" disabled={matches.length === 0} onClick={() => goToMatch(-1)}>▲</button>
                <button type="button" aria-label="Next match" disabled={matches.length === 0} onClick={() => goToMatch(1)}>▼</button>
              </span>
            </>
          )}
        </div>
        <Toggle label="Previous" on={previous} onChange={setPrevious} tone="warn" />
        <Toggle label="Follow" on={follow && !previous} onChange={(on) => (on ? jumpToLive() : setFollow(false))}
          disabled={previous} title={previous ? "A previous run has ended: there is nothing to follow." : undefined} />
        <Toggle label="Timestamps (UTC)" on={timestamps} onChange={setTimestamps} />
        <Toggle label="Wrap" on={wrap} onChange={setWrap} />
        {offerTable && <Toggle label="Table" on={table} onChange={(on) => { setTable(on); setOpened(null); }} />}
        {table && (
          <details className={s.fields} onToggle={(e) => e.currentTarget.open && setOffered(fieldsOf(recent()))}
            onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); e.currentTarget.open = false; e.currentTarget.querySelector("summary")?.focus(); } }}>
            <summary className={s.tgl}>{fields.length ? `Fields (${fields.length})` : "Fields"}</summary>
            <div className={s.fieldList} role="group" aria-label="Fields shown as columns">
              {[...new Set([...fields, ...offered])].map((field) => (
                <label key={field}>
                  <input type="checkbox" checked={fields.includes(field)}
                    onChange={(e) => setFields(e.target.checked ? [...fields, field] : fields.filter((f) => f !== field))} />
                  {field}
                </label>
              ))}
              {offered.length === 0 && fields.length === 0 && <span>No other fields</span>}
            </div>
          </details>
        )}
        {href && (
          <a className={s.btn} href={href} download>
            Download
          </a>
        )}
      </div>
      </div>
      {/* Always there (empty, it takes no room), so a new note is announced. */}
      <p className={s.note} role="status">{note}</p>

      {tailFull && buffer.evicted === 0 && (
        <div className={s.notice}>
          {`This log opened at ${session.selector ? "the" : "its"} last ${count(TAIL_LINES)} lines${session.selector ? " of each pod" : ""}. Older lines are not shown.`}
        </div>
      )}

      {buffer.evicted > 0 && (
        <div className={s.notice}>
          {`Showing the last ${count(LOG_CAPACITY)} lines (${count(buffer.dropped)} older lines not kept)`}
        </div>
      )}

      <div className={s.wrapArea}>
        <div
          ref={scrollRef}
          role="log"
          aria-live="off"
          aria-label="Log lines"
          tabIndex={0}
          className={`${s.logs}${wrap ? ` ${s.wrapped}` : ""}`}
          onScroll={onScroll}
          onWheel={readerScrolls}
          onTouchStart={readerScrolls}
          onPointerDown={readerScrolls}
          onKeyDown={onLogKey}
        >
          <div className={s.body} style={{ height: virtualizer.getTotalSize() }}>
            {table && total > 0 && (
              <div className={s.columns} aria-hidden="true">
                {timestamps && <span className={s.ts}>Time (UTC)</span>}
                {showPod && <span className={s.pod}>Pod</span>}
                <span className={s.level}>Level</span>
                <span className={s.msg}>Message</span>
                {fields.map((field) => <span key={field} className={s.field}>{field}</span>)}
              </div>
            )}
            {body}
          </div>
        </div>
        {opened && (
          <div className={s.object} role="dialog" aria-label="Whole line"
            onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); closeLine(); } }}>
            <button type="button" className={s.retry} autoFocus onClick={closeLine}>Close</button>
            <pre tabIndex={0}>{JSON.stringify(parseLine(opened.line), null, 2)}</pre>
          </div>
        )}
        <Rail matches={matches} firstSeq={firstSeq} total={total} currentSeq={current} />
        {empty && <div className={s.empty}>{empty}</div>}
        {!follow && total > 0 && (
          <button type="button" className={s.jump} onClick={jumpToLive}>
            Jump to live<span className={`${k.k} ${s.k}`} aria-hidden="true">{capsOf("jumpLive")[0]}</span>
          </button>
        )}
      </div>

      <StatusLine status={status} message={message} previous={previous} retry={retry} current={() => setPrevious(false)} />
    </section>
  );
}
