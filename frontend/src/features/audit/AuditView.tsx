import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, HttpError } from "../../api/http";
import { useMe } from "../../api/session";
import { canDo } from "../../api/useCan";
import type { AuditRecord } from "../../api/types";
import { useClusters } from "../../api/useClusters";
import { useNow } from "../../hooks/useNow";
import { ColumnResizeHandle } from "../tables/ColumnResizeHandle";
import { fitColumnWidth, measureColumn } from "../tables/fitColumn";
import { MAX_COLUMN_WIDTH, useColumnWidths } from "../tables/columnWidths";
import { badgeProvider } from "../territories/ProviderBadge";
import { Status } from "../territories/Status";
import { formatAgo } from "../territories/model";
import { refusal } from "../settings/access/model";
import { ACTION_GROUPS, beforeNow, changeOf, diffKind, messageOf, outcomeOf, sentenceOf, whereOf } from "./labels";
import { auditExportUrl, auditQueryKey, NO_AUDIT_FILTER, useAudit, useAuditChain, type AuditFilters, type ExportFormat } from "./useAudit";
import pc from "../territories/provider.module.css";
import s from "./AuditView.module.css";

const ROW_HEIGHT = 36;
const DETAIL_ESTIMATE = 200;
const OVERSCAN = 12;
const SEARCH_DEBOUNCE_MS = 300;
/** A diff longer than this shows its first lines; a whole-file edit would otherwise fill the page. */
const MAX_DIFF_LINES = 1500;

const COLUMNS = [
  { key: "when", label: "When", base: 120, min: 64 },
  { key: "who", label: "Who", base: 130, min: 48 },
  { key: "what", label: "What happened", base: 280, min: 120, flex: 3 },
  { key: "where", label: "Where", base: 120, min: 64, flex: 0.6 },
  { key: "outcome", label: "Outcome", base: 110, min: 64 },
];
/** Narrow windows start with tighter columns so nothing is cut off before the two-line layout takes over. */
const COMPACT_BASE: Record<string, number> = { when: 96, who: 96, what: 170, where: 84, outcome: 84 };
const NARROW = "(max-width: 1000px)";

type Item = { type: "row"; record: AuditRecord; n: number } | { type: "detail"; record: AuditRecord } | { type: "day"; record: AuditRecord; label: string };

const TIME = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const DAY_LONG = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const FULL = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });
const DAY = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });

/** Apps with no cluster show their own name in Where. */
const APP_NAMES: Record<string, string> = { monitoring: "Monitoring", infra: "Cloud", email: "Email", calendar: "Calendar", compliance: "Compliance", secops: "Security", agents: "Agent terminal", assistant: "OmniKrux assistant", hub: "OmniKrux" };

function localTime(at: string | null, format: Intl.DateTimeFormat): string {
  if (!at) return "—";
  const d = new Date(at);
  return Number.isNaN(d.getTime()) ? "—" : format.format(d);
}

function AuditColumnHeader({ column, previewWidth, commitWidth, getGuideRect }: {
  column: (typeof COLUMNS)[number];
  getGuideRect: () => DOMRect | null;
} & Pick<ReturnType<typeof useColumnWidths>, "previewWidth" | "commitWidth">) {
  const header = useRef<HTMLSpanElement>(null);
  const readWidth = useCallback(() => header.current?.getBoundingClientRect().width ?? column.base, [column.base]);
  return (
    <span ref={header} role="columnheader" aria-label={column.label} className={s.column}>
      <span className={s.heading} data-column-label title={column.label}>{column.label}</span>
      <ColumnResizeHandle
        label={column.label}
        minWidth={column.min}
        maxWidth={MAX_COLUMN_WIDTH}
        readWidth={readWidth}
        onPreview={width => previewWidth(column.key, width)}
        onCommit={width => commitWidth(column.key, width)}
        onFit={() => fitColumnWidth(measureColumn(header.current!), column.min, MAX_COLUMN_WIDTH)}
        guide={getGuideRect}
      />
    </span>
  );
}

const AuditRow = memo(function AuditRow({
  record,
  now,
  expanded,
  focusable,
  rowIndex,
  onToggle,
}: {
  record: AuditRecord;
  now: Date;
  expanded: boolean;
  focusable: boolean;
  rowIndex: number;
  onToggle: (id: number) => void;
}) {
  const outcome = outcomeOf(record.outcome, record.message);
  const message = messageOf(record);
  const failed = record.outcome === "failed";
  const provider = badgeProvider(record.kind === "cloud-account" && record.provider === "eks" ? "aws" : record.provider);
  const app = APP_NAMES[record.app] ?? null;
  const where = whereOf(record, APP_NAMES);
  const sentence = sentenceOf(record);
  return (
    <div
      role="row"
      aria-rowindex={rowIndex}
      aria-expanded={expanded}
      tabIndex={focusable ? 0 : -1}
      data-id={record.id}
      className={`${s.row} ${app ? s.monitoring : pc[provider]}`}
      onClick={() => onToggle(record.id)}
    >
      <span role="gridcell" className={s.when} title={`${localTime(record.started_at, FULL)}, ${formatAgo(record.started_at, now)}`}>
        {localTime(record.started_at, TIME)}
      </span>
      <span role="gridcell" className={s.cell} title={record.actor}>{whoOf(record.actor)}</span>
      <span role="gridcell" className={`${s.cell} ${s.what}`} title={sentence}>{sentence}</span>
      <span role="gridcell" className={`${s.cell} ${s.where}`} title={where}>{where}</span>
      <span role="gridcell" className={`${s.cell} ${s.outcome}`} title={outcome.label}>
        {failed ? <span className={s.failed}>{outcome.label}</span> : outcome.label === "Succeeded" ? <span className={s.quiet}>Done</span> : <Status label={outcome.label} cls={outcome.cls} />}
        {failed && message && <span className={s.why}>{message}</span>}
      </span>
    </div>
  );
});

/** The name of who did it; how they signed in ("(password)") is in the detail. */
function whoOf(actor: string): string {
  return actor.replace(/\s*\([^)]*\)\s*$/, "") || actor;
}

/** The environment a Cloud record names, if it still exists (records carry its id or "service/name"). */
function BuildLink({ record }: { record: AuditRecord }) {
  const list = useQuery({ queryKey: ["audit", "environments"], queryFn: () => getJson<{ environments: { id: string; service: string; name: string }[] }>("/api/infra/environments") });
  const env = list.data?.environments.find(e => e.id === record.name || e.id === record.details?.environment || `${e.service}/${e.name}` === record.name);
  return env ? <p><a href={`#/infra/build/${encodeURIComponent(env.id)}`}>{`Open ${env.service}/${env.name} in Build`}</a></p> : null;
}

function Detail({ record }: { record: AuditRecord }) {
  const lines = useMemo(() => (record.diff ? record.diff.split("\n") : []), [record.diff]);
  const shown = lines.length > MAX_DIFF_LINES ? lines.slice(0, MAX_DIFF_LINES) : lines;
  const details = record.details && Object.keys(record.details).length > 0 ? JSON.stringify(record.details, null, 2) : null;
  const message = messageOf(record);
  const change = beforeNow(record);
  const how = record.actor !== whoOf(record.actor) ? `Signed in as ${record.actor}. ` : "";
  return (
    <div className={`${s.detail} ${APP_NAMES[record.app] ? s.monitoring : pc[badgeProvider(record.provider)]}`}>
      <p className={s.when2}>
        {how}Started {localTime(record.started_at, FULL)}
        {record.finished_at ? `, finished ${localTime(record.finished_at, FULL)}` : ", not finished"}
        {record.chained ? `. Record ${record.id}.` : `. Record ${record.id}, before the chain: written before tamper evidence started, so the chain check does not cover it.`}
      </p>
      {message && <p className={s.fullMessage}>{message}</p>}
      {change && <p className={s.fullMessage}>{`Before: ${change.before}. Now: ${change.now}.`}</p>}
      {shown.length > 0 ? (
        <div className={s.diff} role="group" aria-label="Change">
          {shown.map((line, i) => (
            <div key={i} className={s.line} data-line={diffKind(line, i)}>{line === "" ? " " : line}</div>
          ))}
          {lines.length > shown.length && (
            <div className={s.cut}>{`Showing the first ${shown.length} of ${lines.length} lines.`}</div>
          )}
        </div>
      ) : change ? null : (
        <p className={s.none}>
          {changeOf(record) ?? (record.app === "monitoring" || record.app === "infra"
            ? "Nothing stored to compare. The details below say what changed."
            : details ? "" : "This record has no diff: it did not change a stored object.")}
        </p>
      )}
      {record.app === "infra" && record.kind === "environment" && <BuildLink record={record} />}
      {details && (
        <details className={s.raw}>
          <summary>Show the raw record</summary>
          <pre className={s.json} aria-label="Details">{details}</pre>
        </details>
      )}
    </div>
  );
}

/** "Chain intact, checked 2m ago" or where it first breaks, from the hub's check of every hash. */
function ChainLine({ now }: { now: Date }) {
  const chain = useAuditChain();
  if (chain.isPending) return <span className={s.chain}>Checking the chain…</span>;
  if (chain.isError) return <span className={s.chain}><Status label="Chain not checked" cls="warn" /><span className={s.checked}>{failure(chain.error)}</span></span>;
  const c = chain.data;
  const checked = `checked ${formatAgo(c.checked_at, now)}`;
  if (c.intact) return <span className={s.chain}><Status label="Chain intact" cls="ok" /><span className={s.checked}>{checked}</span></span>;
  const at = c.broken_at ? `, ${localTime(c.broken_at, DAY)}` : "";
  return <span className={s.chain} title={checked}><Status label={`Chain broken at record ${c.broken_id?.toLocaleString() ?? "unknown"}${at}`} cls="bad" /></span>;
}

/** A date range and a format; the link downloads every record of those days from the hub. */
function ExportPanel({ id }: { id: string }) {
  const client = useQueryClient();
  const today = new Date().toLocaleDateString("en-CA"); // YYYY-MM-DD
  const [start, setStart] = useState(`${today.slice(0, 8)}01`);
  const [end, setEnd] = useState(today);
  const [format, setFormat] = useState<ExportFormat>("csv");
  const ready = start !== "" && end !== "" && start <= end;
  return (
    <div id={id} className={s.exportPanel} role="group" aria-label="Export the audit log">
      <label className={s.field}>
        <span className={s.lbl}>From</span>
        <input type="date" value={start} max={end || undefined} required onChange={(e) => setStart(e.target.value)} />
      </label>
      <label className={s.field}>
        <span className={s.lbl}>To</span>
        <input type="date" value={end} min={start || undefined} required onChange={(e) => setEnd(e.target.value)} />
      </label>
      <label className={s.field}>
        <span className={s.lbl}>Format</span>
        <select value={format} onChange={(e) => setFormat(e.target.value as ExportFormat)}>
          <option value="csv">CSV</option>
          <option value="json">JSON</option>
        </select>
      </label>
      {ready ? (
        <a
          className={`${s.btn} ${s.link}`}
          href={auditExportUrl(start, end, format)}
          download
          // The export is itself a record; show it once the hub has written it.
          onClick={() => setTimeout(() => void client.invalidateQueries({ queryKey: ["audit"] }), 1500)}
        >
          {`Download ${format.toUpperCase()}`}
        </a>
      ) : (
        <button type="button" className={s.btn} disabled>{`Download ${format.toUpperCase()}`}</button>
      )}
      <span className={s.count}>
        {ready
          ? "Every record started on these days (UTC dates), with the chain check and the hashes to verify it offline."
          : "Pick a start date on or before the end date."}
      </span>
    </div>
  );
}

/**
 * The audit log as a full view (`#audit`): every change, shell, debug container, node shell,
 * port-forward and secret reveal OmniKrux made, newest first. The table is virtualized, so
 * thousands of records stay smooth; older ones come a page at a time. A row opens to show what
 * changed (a diff) and its details, exactly as the server recorded them.
 */
export function AuditView(props: { filters: AuditFilters; onFilters: (f: AuditFilters) => void }) {
  const asked = useMe();
  const me = asked.data;
  if (asked.isPending) return null; // the shell has it already; waiting keeps a refused person from reading
  // A failed answer about the person lets the log's own read speak; a known refusal reads nothing.
  if (me?.grants && !canDo(me.grants, "omnikrux", "auditor")) return (
    <div className={s.state} role="alert">{refusal(me.grants, "omnikrux", "auditor")} Ask an administrator for Auditor on OmniKrux.</div>
  );
  return <AuditLog {...props} />;
}

function AuditLog({ filters, onFilters }: { filters: AuditFilters; onFilters: (f: AuditFilters) => void }) {
  const clusters = useClusters();
  // Clusters named only by old records (removed ones) belong in the filter too, under their recorded name.
  const recorded = useQuery({ queryKey: ["audit", "clusters"], queryFn: () => getJson<{ id: string; name: string }[]>("/api/audit/clusters") });
  const clusterOptions = useMemo(() => {
    const live = clusters.data ?? [];
    const gone = (recorded.data ?? []).filter(r => !live.some(c => c.id === r.id)).map(r => ({ id: r.id, name: `${r.name} (removed)` }));
    return [...live.map(c => ({ id: c.id, name: c.name })), ...gone];
  }, [clusters.data, recorded.data]);
  const setFilters = onFilters;
  const actors = useQuery({ queryKey: ["audit", "actors"], queryFn: () => getJson<string[]>("/api/audit/actors"), staleTime: 5 * 60_000 });
  // Two sign-ins of one name are told apart by the whole actor.
  const people = useMemo(() => {
    const known = Array.isArray(actors.data) ? actors.data : [];
    // The chosen person stays in the list even before it loads.
    const all = filters.who && !known.includes(filters.who) ? [...known, filters.who] : known;
    const named = new Map<string, number>();
    for (const a of all) named.set(whoOf(a), (named.get(whoOf(a)) ?? 0) + 1);
    return all.map(a => ({ value: a, label: named.get(whoOf(a))! > 1 ? a : whoOf(a) }));
  }, [actors.data, filters.who]);
  const [typed, setTyped] = useState(filters.text);
  // The text can change from outside (a followed address, Clear filters): the box follows it.
  const [seen, setSeen] = useState(filters.text);
  if (seen !== filters.text) { setSeen(filters.text); setTyped(filters.text); }
  const client = useQueryClient();
  useEffect(() => { void client.resetQueries({queryKey:["audit"]}); }, [client]);
  const query = useAudit(filters);
  const { widths, previewWidth, commitWidth } = useColumnWidths("audit");
  // Narrow windows drop "Who" and tighten the rest, so Outcome and Message are in view.
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(NARROW).matches ?? false);
  useEffect(() => {
    const query = window.matchMedia?.(NARROW);
    if (!query) return;
    const on = () => setNarrow(query.matches);
    query.addEventListener("change", on);
    return () => query.removeEventListener("change", on);
  }, []);
  const tableStyle = useMemo(() => {
    let trackMin = 0;
    const tracks = COLUMNS.map(({ key, base, min, flex }) => {
      const saved = widths.get(key);
      const start = narrow ? Math.min(base, COMPACT_BASE[key] ?? base) : base;
      const width = saved === undefined ? start : Math.max(min, saved);
      trackMin += width;
      return saved === undefined && flex !== undefined ? `minmax(${width}px, ${flex}fr)` : `${width}px`;
    });
    return { "--audit-cols": tracks.join(" "), "--audit-track-min": `${trackMin}px`, "--audit-gap": narrow ? "8px" : "12px", "--audit-count": COLUMNS.length - 1 } as CSSProperties;
  }, [widths, narrow]);
  const now = useNow(60_000);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [focusId, setFocusId] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const getGuideRect = useCallback(() => scrollRef.current?.getBoundingClientRect() ?? null, []);
  const focusPending = useRef(false);
  const [exporting, setExporting] = useState(false);

  function changeOutcome(outcome: AuditFilters["outcome"]) {
    if (outcome === filters.outcome) return;
    const next = { ...filters, text: typed, outcome };
    // Clear the destination before observing it so cached pages cannot flash on return.
    void client.resetQueries({ queryKey: auditQueryKey(next), exact: true });
    focusPending.current = false;
    setFocusId(null);
    setExpanded(null);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
    setFilters(next);
  }

  // The search goes to the server once typing pauses.
  useEffect(() => {
    const t = setTimeout(() => { if (filters.text !== typed) setFilters({ ...filters, text: typed }); }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [typed, filters]);

  const records = useMemo(() => query.data?.pages.flatMap((p) => p.records) ?? [], [query.data]);
  const items = useMemo<Item[]>(() => {
    let day = "";
    return records.flatMap<Item>((record, n) => {
      const d = record.started_at ? new Date(record.started_at) : null;
      const label = d && !Number.isNaN(d.getTime()) ? DAY_LONG.format(d) : "";
      const head: Item[] = label !== day ? [{ type: "day", record, label }] : [];
      day = label;
      return [...head, { type: "row", record, n }, ...(record.id === expanded ? [{ type: "detail", record } as Item] : [])];
    });
  }, [records, expanded]);
  const indexById = useMemo(() => {
    const m = new Map<number, number>();
    items.forEach((it, i) => it.type === "row" && m.set(it.record.id, i));
    return m;
  }, [items]);

  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (i) => (items[i].type === "detail" ? DETAIL_ESTIMATE : ROW_HEIGHT),
    getItemKey: (i) => `${items[i].type}:${items[i].record.id}`,
    overscan: OVERSCAN,
    paddingEnd: 8,
  });

  const toggle = useCallback((id: number) => {
    setExpanded((prev) => (prev === id ? null : id));
    setFocusId(id);
  }, []);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement;
    const id = target.dataset?.id === undefined ? undefined : Number(target.dataset.id);
    if (id === undefined) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggle(id);
      return;
    }
    // With Alt, Ctrl or Cmd the arrows are the page's (Alt+Down goes into the logs).
    if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const at = indexById.get(id);
    if (at === undefined) return;
    let i = at + (e.key === "ArrowDown" ? 1 : -1);
    while (i >= 0 && i < items.length && items[i].type !== "row") i += e.key === "ArrowDown" ? 1 : -1;
    const next = items[i];
    if (next?.type !== "row") return;
    setFocusId(next.record.id);
    focusPending.current = true;
    virtualizer.scrollToIndex(i, { align: "auto" });
  };

  // The arrow keys' target takes focus once the virtualizer has drawn it.
  useLayoutEffect(() => {
    if (!focusPending.current || focusId === null) return;
    const el = scrollRef.current?.querySelector<HTMLElement>(`[data-id="${focusId}"]`);
    if (!el) return;
    focusPending.current = false;
    el.focus({ preventScroll: true });
  });

  const tabId = focusId !== null && indexById.has(focusId) ? focusId : (records[0]?.id ?? null);
  const total = useQuery({ queryKey: ["audit-size"], queryFn: () => getJson<{ records: number }>("/api/audit/size") }).data?.records;
  const filtered = filters.cluster !== "" || filters.action !== "" || filters.text.trim() !== "" || filters.outcome !== "" || filters.who !== "" || filters.from !== "" || filters.to !== "";
  const loading = query.isPending;
  const failed = query.isError ? failure(query.error, "try again") : null;

  let body;
  if (loading) {
    body = <div className={s.state} role="status">Reading the audit log…</div>;
  } else if (query.data === undefined && failed) {
    body = (
      <div className={s.state} role="alert">
        <span className={s.err}>{failed}</span>
        {/* A refusal for lack of a role: retrying cannot help. */}
        {query.error instanceof HttpError && query.error.status === 403 ? <span>Ask an administrator for the Auditor role.</span> : <button type="button" className={s.btn} onClick={() => void query.refetch()} disabled={query.isFetching}>
          Try again
        </button>}
      </div>
    );
  } else if (records.length === 0) {
    body = (
      <div className={s.state}>
        <span>{filtered ? "No records match these filters." : "Nothing has been changed from OmniKrux yet."}</span>
        {filtered && <button type="button" className={s.btn} onClick={() => { setTyped(""); setFilters(NO_AUDIT_FILTER); }}>Clear filters</button>}
      </div>
    );
  } else {
    body = (
      <div ref={scrollRef} className={s.scroll} onKeyDown={onKeyDown}>
        <div role="grid" aria-label="Audit log" aria-rowcount={records.length + 1} className={s.table} style={tableStyle}>
          <div role="rowgroup" className={s.head}>
            <div role="row" aria-rowindex={1} className={`${s.grid} ${s.cols}`}>
              {COLUMNS.map(column => (
                <AuditColumnHeader key={column.key} column={column} previewWidth={previewWidth} commitWidth={commitWidth} getGuideRect={getGuideRect} />
              ))}
            </div>
          </div>
          <div role="rowgroup" className={s.body} style={{ height: virtualizer.getTotalSize() }}>
            {virtualizer.getVirtualItems().map((v) => {
              const it = items[v.index];
              if (it.type === "day") {
                return (
                  <div key={v.key} ref={virtualizer.measureElement} data-index={v.index} role="presentation" className={s.item} style={{ transform: `translateY(${v.start}px)` }}>
                    <div className={s.day}>{it.label}</div>
                  </div>
                );
              }
              if (it.type === "detail") {
                return (
                  <div
                    key={v.key}
                    ref={virtualizer.measureElement}
                    data-index={v.index}
                    role="row"
                    aria-label="Change details"
                    className={s.item}
                    style={{ transform: `translateY(${v.start}px)` }}
                  >
                    <div role="gridcell"><Detail record={it.record} /></div>
                  </div>
                );
              }
              return (
                <div key={v.key} ref={virtualizer.measureElement} data-index={v.index} role="presentation" className={s.item} style={{ transform: `translateY(${v.start}px)` }}>
                  <AuditRow
                    record={it.record}
                    now={now}
                    expanded={it.record.id === expanded}
                    focusable={it.record.id === tabId}
                    rowIndex={it.n + 2}
                    onToggle={toggle}
                  />
                </div>
              );
            })}
          </div>
        </div>
      </div>
    );
  }

  return (
    <section className={s.view} aria-label="Audit log">
      <div className={s.bar}>
        <h1 className={s.title}>Audit log</h1>
        <a href="#/changes" className={s.outside}>What changed, also outside OmniKrux</a>
        <div className={s.modes} role="group" aria-label="Audit outcome">
          <button type="button" className={s.btn} aria-pressed={filters.outcome === ""} onClick={() => changeOutcome("")}>
            All activity
          </button>
          <button type="button" className={s.btn} aria-pressed={filters.outcome === "failed"} onClick={() => changeOutcome("failed")}>
            Failed only
          </button>
        </div>
        <div className={s.proof}>
          <ChainLine now={now} />
          <button type="button" className={s.btn} aria-expanded={exporting} aria-controls="audit-export" onClick={() => setExporting((v) => !v)}>
            Export
          </button>
        </div>
        {exporting && <ExportPanel id="audit-export" />}
        <div className={s.filters}>
          <label className={s.field}>
            <span className={s.lbl}>Who</span>
            <select value={filters.who} onChange={(e) => setFilters({ ...filters, who: e.target.value })}>
              <option value="">Everyone</option>
              {people.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
            </select>
          </label>
          <label className={s.field}>
            <span className={s.lbl}>From</span>
            <input type="date" value={filters.from} max={filters.to || undefined} onChange={(e) => setFilters({ ...filters, from: e.target.value })} />
          </label>
          <label className={s.field}>
            <span className={s.lbl}>To</span>
            <input type="date" value={filters.to} min={filters.from || undefined} onChange={(e) => setFilters({ ...filters, to: e.target.value })} />
          </label>
          <label className={s.field}>
            <span className={s.lbl}>Cluster</span>
            <select value={filters.cluster} onChange={(e) => setFilters({ ...filters, cluster: e.target.value })}>
              <option value="">All clusters</option>
              {clusterOptions.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </label>
          <label className={s.field}>
            <span className={s.lbl}>Action</span>
            <select value={filters.action} onChange={(e) => setFilters({ ...filters, action: e.target.value })}>
              <option value="">All actions</option>
              {ACTION_GROUPS.map((group) => (
                <optgroup key={group.label} label={group.label}>
                  {group.actions.map(([action, label]) => <option key={action} value={action}>{label}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
          <label className={s.field}>
            <span className={s.lbl}>Search</span>
            <input
              type="search"
              className={s.search}
              value={typed}
              placeholder="Name, namespace, message"
              onChange={(e) => setTyped(e.target.value)}
            />
          </label>
        </div>
      </div>
      {body}
      {records.length > 0 && (
        <div className={s.foot}>
          <span className={s.count}>{!filtered && typeof total === "number" && total > records.length ? `${records.length.toLocaleString()} of ${total.toLocaleString()} records` : `${records.length} ${records.length === 1 ? "record" : "records"}`}</span>
          {query.data !== undefined && failed && <span className={s.err} role="alert">{failed}</span>}
          {query.hasNextPage ? (
            <button type="button" className={s.btn} onClick={() => void query.fetchNextPage()} disabled={query.isFetchingNextPage}>
              {query.isFetchingNextPage ? "Loading older…" : "Load older"}
            </button>
          ) : (
            <span className={s.count}>
              {query.data?.pages.at(-1)?.next_before != null ? `Showing the newest ${records.length}. Narrow the filters to see older ones.` : "That is everything recorded."}
            </span>
          )}
        </div>
      )}
    </section>
  );
}
