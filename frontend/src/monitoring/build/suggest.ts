// The panels worth offering first for a project's or group's catalog: each rule appears only when
// what it needs exists. Every query is written through the query writers (F15, F16); a rule whose
// query can't be written is left out.
import type { OwnerCatalog } from "../catalog/merge";
import { browseMetrics } from "../catalog/metrics";
import type { BrowseMetric } from "../catalog/metrics";
import type { Candidate } from "./candidates";
import {
  ERROR_LEVELS, ERROR_TEXT, SKIP_LOKI_QUERY_LOGS, SKIPPED_DESCRIPTION, SPLIT_LABELS, STATUS_LABELS, STREAM_LABELS,
  UnwritableQuery, labelFilter, legendFor, selectorText, writeLogQuery, writeMetricQuery, writeVolumeQuery,
} from "./writeQuery";

export const MAX_SUGGESTIONS = 8;

const REQUEST_NAME = /(^|_)requests?_total$/;
const SPRING_REQUESTS = "http_server_requests_seconds_count";
const byText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

function requestRank(name: string): number {
  if (name === "http_requests_total") return 1;
  if (name.endsWith("http_requests_total") || name.endsWith("http_server_requests_total")) return 2;
  return 3;
}

export function pickRequestCounter(metrics: BrowseMetric[]): BrowseMetric | null {
  const found = metrics.filter(
    (m) =>
      (m.kind === "counter" && REQUEST_NAME.test(m.name)) ||
      (m.name === SPRING_REQUESTS && (m.kind === "counter" || m.kind === "unknown")),
  );
  found.sort((a, b) => requestRank(a.name) - requestRank(b.name) || b.series - a.series || byText(a.name, b.name));
  return found[0] ?? null;
}

/** Names only the tools the offered suggestions come from. */
export function suggestionsHeading(ownerName: string, candidates: Candidate[]): string {
  const prom = candidates.some((c) => c.sourceType === "prometheus");
  const loki = candidates.some((c) => c.sourceType === "loki");
  const from = prom && loki ? "Prometheus and Loki have" : prom ? "Prometheus has" : loki ? "Loki has" : null;
  return from === null ? `Suggested for ${ownerName}` : `Suggested for ${ownerName} · from what ${from}`;
}

type Make = (metrics: Map<string, BrowseMetric>, all: BrowseMetric[], catalog: OwnerCatalog) => Candidate | null;

const prom = { sourceType: "prometheus" as const };
/** The legend names the grouping labels, or the title; a logs panel has none. */
const named = (c: Candidate): Candidate => (c.panelType === "logs" ? c : { ...c, legend: legendFor(c.expr, c.title) });

function lokiLabel(catalog: OwnerCatalog) {
  const writable = catalog.streams.filter((s) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(s.name));
  const label = STREAM_LABELS.find((l) => writable.some((s) => s.name === l));
  return writable.find((s) => s.name === label) ?? writable[0] ?? null;
}

/** Names the tool when the histogram is its own ("Alertmanager latency, p95"), so it isn't read as the app's. */
const TOOLS = ["alertmanager", "prometheus", "loki", "promtail", "grafana", "etcd", "coredns"];
function latencyTitle(metric: string): string {
  const tool = TOOLS.find((t) => metric.startsWith(`${t}_`));
  return tool ? `${tool[0].toUpperCase()}${tool.slice(1)} latency, p95` : "Latency, p95";
}

const PROMETHEUS_RULES: Make[] = [
  // requestRate
  (_by, all) => {
    const r = pickRequestCounter(all);
    if (!r) return null;
    const counter = { ...r, kind: "counter" as const };
    const s = SPLIT_LABELS.find((l) => r.labels.includes(l)) ?? null;
    return named({
      key: "requestRate", title: "Request rate", subtitle: `${r.name} · counter → per second`, panelType: "timeseries",
      expr: writeMetricQuery(counter, s, {}), ...prom, sourceId: r.sourceId, unit: "reqps",
      legend: s === null ? "" : `{{${s}}}`,
    });
  },
  // errorRate
  (_by, all) => {
    const r = pickRequestCounter(all);
    const t = r && STATUS_LABELS.find((l) => r.labels.includes(l));
    if (!r || !t) return null;
    const counter = { ...r, kind: "counter" as const };
    const errors = writeMetricQuery(counter, null, {}, 0.95, [{ label: t, op: "=~", value: "5.." }]);
    return named({
      key: "errorRate", title: "Error rate", subtitle: `${t}=~"5.." ÷ all requests`, panelType: "timeseries",
      // No failed request writes no 5xx series: `or vector(0)` draws 0 % instead of no data.
      expr: `(${errors} or vector(0)) / ${writeMetricQuery(counter, null, {})}`, ...prom, sourceId: r.sourceId,
      unit: "percentunit", legend: "", options: { max: 1 },
    });
  },
  // latencyP95
  (_by, all) => {
    const hist = all
      .filter((m) => m.kind === "histogram" && m.name.includes("seconds"))
      .sort(
        (a, b) =>
          Number(b.name.includes("http")) - Number(a.name.includes("http")) || b.series - a.series || byText(a.name, b.name),
      )[0];
    if (!hist) return null;
    return named({
      key: "latencyP95", title: latencyTitle(hist.name), subtitle: `${hist.name} · histogram`, panelType: "timeseries",
      expr: writeMetricQuery(hist, null, {}, 0.95), ...prom, sourceId: hist.sourceId, unit: "s", legend: "",
    });
  },
  // podRestarts
  (by) => {
    const m = by.get("kube_pod_container_status_restarts_total");
    if (!m) return null;
    return named({
      key: "podRestarts", title: "Pod restarts, top 5", subtitle: m.name, panelType: "timeseries",
      expr: `topk(5, sum by (namespace, pod) (increase(${selectorText(m.name, {})}[1h])))`,
      ...prom, sourceId: m.sourceId, unit: "short", legend: "{{namespace}}/{{pod}}",
    });
  },
  // cpuByPod
  (by) => {
    const m = by.get("container_cpu_usage_seconds_total");
    if (!m || !m.labels.includes("pod")) return null;
    const sel = selectorText(m.name, {}, [{ label: "container", op: "!=", value: "" }]);
    return named({
      key: "cpuByPod", title: "CPU by pod, top 10", subtitle: m.name, panelType: "timeseries",
      expr: `topk(10, sum by (namespace, pod) (rate(${sel}[$__rate_interval])))`,
      ...prom, sourceId: m.sourceId, unit: "cores", legend: "{{namespace}}/{{pod}}",
    });
  },
  // memoryByPod
  (by) => {
    const m = by.get("container_memory_working_set_bytes");
    if (!m || !m.labels.includes("pod")) return null;
    const sel = selectorText(m.name, {}, [{ label: "container", op: "!=", value: "" }]);
    return named({
      key: "memoryByPod", title: "Memory by pod, top 10", subtitle: m.name, panelType: "timeseries",
      expr: `topk(10, sum by (namespace, pod) (${sel}))`,
      ...prom, sourceId: m.sourceId, unit: "bytes", legend: "{{namespace}}/{{pod}}",
    });
  },
  // nodeCpu
  (by) => {
    const m = by.get("node_cpu_seconds_total");
    if (!m || !m.labels.includes("mode")) return null;
    const sel = selectorText(m.name, { mode: "idle" });
    return named({
      key: "nodeCpu", title: "Node CPU busy", subtitle: m.name, panelType: "timeseries",
      expr: `1 - avg by (instance) (rate(${sel}[$__rate_interval]))`,
      ...prom, sourceId: m.sourceId, unit: "percentunit", legend: "{{instance}}", options: { max: 1 },
    });
  },
  // targetsDown
  (by) => {
    const m = by.get("up");
    if (!m) return null;
    return named({
      key: "targetsDown", title: "Targets down", subtitle: "up", panelType: "stat",
      expr: `count(${selectorText(m.name, {})} == 0) or vector(0)`,
      ...prom, sourceId: m.sourceId, unit: "none", legend: "", options: { thresholds: [{ value: 1, color: "bad" }] },
    });
  },
];

// The level field is the one the catalog read from the lines (`levelField`), never a label Loki
// lists for its streams; without one, the level words of the lines are searched.
const LOKI_RULES: Make[] = [
  // recentLogs
  (_by, _all, catalog) => {
    const l = lokiLabel(catalog);
    if (!l) return null;
    return {
      key: "recentLogs", title: "Recent log lines", subtitle: `Loki · newest lines by ${l.name}, without Loki's query logs`,
      panelType: "logs", expr: `${writeLogQuery({}, [l])} ${SKIP_LOKI_QUERY_LOGS}`, sourceType: "loki", sourceId: l.sourceId,
      unit: "none", legend: "", options: { limit: 200 }, description: SKIPPED_DESCRIPTION,
    };
  },
  // errorLogs
  (_by, _all, catalog) => {
    const l = lokiLabel(catalog);
    if (!l) return null;
    const f = catalog.levelField;
    const sel = writeLogQuery({}, [l]);
    return {
      key: "errorLogs", title: "Error log lines",
      subtitle: f ? `Loki · ${f} is error, err, fatal, critical or crit` : "Loki · lines whose level reads error, err, fatal, critical or crit",
      panelType: "logs", expr: f ? `${sel} ${labelFilter(f, ERROR_LEVELS)}` : `${sel} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`,
      sourceType: "loki", sourceId: l.sourceId, unit: "none", legend: "", options: { limit: 100 },
    };
  },
  // logVolume
  (_by, _all, catalog) => {
    const l = lokiLabel(catalog);
    if (!l) return null;
    const f = catalog.levelField;
    return named({
      key: "logVolume", title: f ? "Log volume by level" : `Log volume by ${l.name}`,
      subtitle: f ? `Loki · ${l.name} by ${f}` : `Loki · by ${l.name}`, panelType: "timeseries",
      expr: writeVolumeQuery(writeLogQuery({}, [l]), f ?? l.name), sourceType: "loki", sourceId: l.sourceId, unit: "short",
      legend: "", options: { style: "stacked" },
    });
  },
];

/** Runs each rule; a rule whose query can't be written is left out. */
function run(rules: Make[], byName: Map<string, BrowseMetric>, all: BrowseMetric[], catalog: OwnerCatalog, max: number): Candidate[] {
  const out: Candidate[] = [];
  for (const rule of rules) {
    if (out.length >= max) break;
    try {
      const c = rule(byName, all, catalog);
      if (c) out.push(c);
    } catch (err) {
      if (!(err instanceof UnwritableQuery)) throw err;
    }
  }
  return out;
}

/** Every curated suggestion the catalog supports, with no limit (search lists them for typed words). */
export function curatedPanels(catalog: OwnerCatalog): Candidate[] {
  const all = browseMetrics(catalog);
  const byName = new Map(all.map((m) => [m.name, m]));
  const max = PROMETHEUS_RULES.length + LOKI_RULES.length;
  return [...run(PROMETHEUS_RULES, byName, all, catalog, max), ...run(LOKI_RULES, byName, all, catalog, max)];
}

/**
 * Prometheus suggestions first, then the log ones. With a Loki stream label to select by, the log
 * suggestions keep their places (at most six Prometheus ones, eight in all).
 */
export function suggestPanels(catalog: OwnerCatalog): Candidate[] {
  const all = browseMetrics(catalog);
  const byName = new Map(all.map((m) => [m.name, m]));
  const logs = run(LOKI_RULES, byName, all, catalog, MAX_SUGGESTIONS);
  return [...run(PROMETHEUS_RULES, byName, all, catalog, MAX_SUGGESTIONS - logs.length), ...logs];
}
