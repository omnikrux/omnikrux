// Writing queries from catalog names and label values. This file and promql.ts are the only places
// query text is written from them (F16): values always sit inside double quotes through M2's
// escapeQueryString; a metric name or label name that is not a plain identifier is never written.
// The writers refuse by throwing UnwritableQuery (their signatures return text, not null).
import type { OwnerStreamLabel } from "../catalog/merge";
import type { BrowseMetric } from "../catalog/metrics";
import { escapeQueryString } from "../dashboards/interpolate";
import type { Unit } from "../dashboards/schema";
import { quickCheck } from "./promql";

export const SPLIT_LABELS = ["route", "handler", "path", "endpoint", "uri", "method"];
export const STATUS_LABELS = ["status", "code", "status_code", "http_status", "response_code"];
/** Stream labels to select logs by: the OpenTelemetry Collector's first, since a Loki it feeds may hold both styles. */
export const STREAM_LABELS = ["k8s_namespace_name", "namespace", "service_name", "app", "job", "k8s_container_name", "container"];
/** Labels a line's level may be in: read from a line (its tone, chip order), never written into a query. */
export const LEVEL_LABELS = ["level", "detected_level", "severity", "lvl"];

// The log line filters the backend's ready-made views use (dashboards/ready_made.py), word for word.
/**
 * Loki logs a line about each query it runs, which can hold the query's own text: left out. A
 * label read's line (`msg="executing query" type=labels`) has neither query_hash= nor query_type=;
 * it comes from Loki's query frontend, `caller=roundtrip.go`.
 */
export const SKIP_LOKI_QUERY_LOGS = '!~ "query_hash=|query_type=|caller=roundtrip.go|get or create table"';
export const SKIPPED_DESCRIPTION =
  "The newest lines, without lines that contain query_hash=, query_type=, caller=roundtrip.go or get or create table (Loki's own query logs).";
/** The error values of a level field, matched after a `|` (never in a stream selector). */
export const ERROR_LEVELS = "(?i)(error|err|fatal|critical|crit)";
/** Without a level field: the level words in the line (`level=error`, `"level": "error"`). */
export const ERROR_TEXT = '|~ `(?i)\\b(level|lvl|severity)"?\\s*[=:]\\s*"?(error|err|fatal|critical|crit)\\b`';
export const WARN_TEXT = '|~ `(?i)\\b(level|lvl|severity)"?\\s*[=:]\\s*"?(warn|warning)\\b`';

export type Only = Record<string, string>;
/**
 * An extra matcher. For `=` and `!=` the value is plain text. For `=~` and `!~` it is a raw regex
 * (it is only string-escaped here), so a catalog value must go through M2's `escapeRegex` first.
 */
export type Extra = { label: string; op: "=" | "!=" | "=~" | "!~"; value: string };

const METRIC_NAME = /^[A-Za-z_:][A-Za-z0-9_:]*$/;
const LABEL_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;
const OPS = new Set(["=", "!=", "=~", "!~"]);

// Words PromQL reads as syntax, not as a metric name: such a name is written as {__name__="..."}.
const RESERVED = new Set([
  "and", "or", "unless", "by", "without", "on", "ignoring", "group_left", "group_right", "offset", "bool",
  "atan2", "inf", "nan", "sum", "min", "max", "avg", "group", "stddev", "stdvar", "count", "count_values",
  "bottomk", "topk", "quantile", "limitk", "limit_ratio",
]);

export class UnwritableQuery extends Error {}

const metricName = (n: string) => {
  if (!METRIC_NAME.test(n)) throw new UnwritableQuery("That metric name can't be written into a query.");
  return n;
};
const labelName = (n: string) => {
  if (!LABEL_NAME.test(n)) throw new UnwritableQuery("That label name can't be written into a query.");
  return n;
};

function matchers(only: Only, extra: Extra[]): string {
  const all: Extra[] = [
    ...Object.entries(only).map(([label, value]) => ({ label, op: "=" as const, value })),
    ...extra,
  ];
  for (const m of all) {
    labelName(m.label);
    if (!OPS.has(m.op)) throw new UnwritableQuery("That matcher can't be written into a query.");
  }
  all.sort((a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0));
  return all.map((m) => `${m.label}${m.op}"${escapeQueryString(m.value)}"`).join(",");
}

/** `metric` or `metric{a="x",b="y"}`, matchers sorted by label; a reserved word is `{__name__="..."}`. */
export function selectorText(metric: string, only: Only, extra: Extra[] = []): string {
  const body = matchers(only, extra);
  if (RESERVED.has(metricName(metric).toLowerCase())) {
    return `{__name__="${metric}"${body ? `,${body}` : ""}}`;
  }
  return body ? `${metric}{${body}}` : metric;
}

const sumBy = (labels: string[]) => (labels.length ? `sum by (${labels.join(", ")}) ` : "sum");
const rated = (sel: string) => `rate(${sel}[$__rate_interval])`;

/** `extra` matchers join `only` ("=" ones), sorted by label; see `Extra` for regex values. */
export function writeMetricQuery(
  m: BrowseMetric,
  split: string | null,
  only: Only,
  quantile = 0.95,
  extra: Extra[] = [],
): string {
  const by = split === null ? [] : [labelName(split)];
  const sel = (suffix = "") => selectorText(`${metricName(m.name)}${suffix}`, only, extra);
  if (m.kind === "counter") return `${sumBy(by)}(${rated(sel())})`;
  if (m.kind === "histogram") {
    if (!Number.isFinite(quantile)) throw new UnwritableQuery("That quantile can't be written into a query.");
    return `histogram_quantile(${quantile}, ${sumBy([...by, "le"])}(${rated(sel("_bucket"))}))`;
  }
  if (m.kind === "summary") {
    return `${sumBy(by)}(${rated(sel("_sum"))}) / ${sumBy(by)}(${rated(sel("_count"))})`;
  }
  return split === null ? sel() : `sum by (${by[0]}) (${sel()})`;
}

/**
 * A log matcher never has an empty value (it would match everything or be refused by Loki). `extra`
 * narrows the selector (a level matcher, say); it never selects streams on its own.
 */
export function writeLogQuery(only: Only, streams: OwnerStreamLabel[], extra: Extra[] = []): string {
  if (Object.keys(only).length > 0) {
    const kept = Object.fromEntries(Object.entries(only).filter(([, v]) => v !== ""));
    if (Object.keys(kept).length === 0) throw new UnwritableQuery("A log query needs a label value to select by.");
    return `{${matchers(kept, extra)}}`;
  }
  const names = streams.map((s) => s.name).filter((n) => LABEL_NAME.test(n));
  const label = STREAM_LABELS.find((l) => names.includes(l)) ?? names[0];
  if (label === undefined) throw new UnwritableQuery("There is no label to select log streams by.");
  return `{${matchers({}, [{ label, op: "=~", value: ".+" }, ...extra])}}`;
}

/** `| field=~"regex"`: a label filter after the selector (a level field is never a stream matcher). */
export function labelFilter(field: string, regex: string): string {
  return `| ${labelName(field)}=~"${escapeQueryString(regex)}"`;
}

/** Refuses a log query that doesn't balance; a trailing `#` comment ends on its own line. */
export function writeVolumeQuery(logQuery: string, split: string | null): string {
  const by = split === null ? [] : [labelName(split)];
  if (quickCheck(logQuery) !== null) throw new UnwritableQuery("That log query can't be written into a query.");
  const lineEnd = logQuery.includes("#") ? "\n" : "";
  return `${sumBy(by)}(count_over_time(${logQuery}${lineEnd}[$__interval]))`;
}

export function guessUnit(m: BrowseMetric): Unit {
  const n = m.name;
  if (m.kind === "counter") {
    if (n.includes("request")) return "reqps";
    if (n.endsWith("_bytes_total")) return "Bps";
    if (n.endsWith("cpu_seconds_total")) return "cores";
    return "short";
  }
  if ((m.kind === "histogram" || m.kind === "summary") && n.includes("seconds")) return "s";
  if (m.kind === "gauge" && n.endsWith("_bytes")) return "bytes";
  return "short";
}

const KNOWN_TITLES: Record<string, string> = {
  container_cpu_usage_seconds_total: "CPU",
  container_memory_working_set_bytes: "Memory",
  kube_pod_container_status_restarts_total: "Pod restarts",
  node_cpu_seconds_total: "Node CPU",
  node_memory_MemAvailable_bytes: "Node memory available",
  up: "Targets up",
};

// Words a title keeps in their usual case (gRPC is the odd one).
const ACRONYMS: Record<string, string> = {
  cpu: "CPU", io: "IO", http: "HTTP", gc: "GC", tcp: "TCP", udp: "UDP", dns: "DNS", api: "API", grpc: "gRPC",
};

export function humanTitle(name: string): string {
  if (Object.hasOwn(KNOWN_TITLES, name)) return KNOWN_TITLES[name];
  let base = name;
  for (let again = true; again; ) {
    again = false;
    for (const suffix of ["_total", "_seconds", "_bytes", "_bucket"]) {
      if (base.endsWith(suffix) && base.length > suffix.length) { base = base.slice(0, -suffix.length); again = true; }
    }
  }
  const words = base.split("_").filter(Boolean).map((w) => ACRONYMS[w.toLowerCase()] ?? w);
  if (words.length === 0) return name;
  const first = words[0];
  if (!Object.values(ACRONYMS).includes(first)) words[0] = first[0].toUpperCase() + first.slice(1);
  return words.join(" ");
}

/** A selector or a bare rate of one: many series, each with its own labels. */
const MANY_SERIES = /^\s*((rate|irate|increase)\s*\()?\s*([A-Za-z_:][A-Za-z0-9_:]*\s*(\{[^{}]*\})?|\{[^{}]*\})\s*(\[[^\]]*\]\s*\))?\s*$/;

/**
 * What a series is called in the legend: the grouping labels (`by (a, b)` is `{{a}} {{b}}`), or the
 * panel's title when the query makes one series. Many ungrouped series get no template, so their
 * labels name them. Never the query itself. `le` is a bucket, not a series.
 */
export function legendFor(expr: string, title: string): string {
  for (const m of expr.matchAll(/\bby\s*\(([^)]*)\)/g)) {
    const labels = m[1].split(",").map((l) => l.trim()).filter((l) => LABEL_NAME.test(l) && l !== "le");
    if (labels.length > 0) return labels.map((l) => `{{${l}}}`).join(" ");
  }
  return MANY_SERIES.test(expr) ? "" : title;
}
