// Plain words to candidate panels: "errors by route" finds the 5xx rate split by route. The index
// tokenizes the catalog once, so a keystroke never re-splits thousands of names.
import type { OwnerCatalog } from "../catalog/merge";
import { browseMetrics } from "../catalog/metrics";
import type { BrowseMetric } from "../catalog/metrics";
import type { Candidate } from "./candidates";
import {
  ERROR_LEVELS, ERROR_TEXT, SKIP_LOKI_QUERY_LOGS, STATUS_LABELS, UnwritableQuery, guessUnit, humanTitle, labelFilter,
  legendFor, writeLogQuery, writeMetricQuery, writeVolumeQuery,
} from "./writeQuery";
import { curatedPanels } from "./suggest";

export const FINDER_MAX_RESULTS = 6;

export const STOP_WORDS: ReadonlySet<string> = new Set(
  "a an and the of in on for to with show me my all what is are how many much over last".split(" "),
);

export const SYNONYMS: readonly (readonly string[])[] = [
  ["error", "errors", "err", "fail", "failed", "failing", "failure", "failures", "5xx", "exception", "exceptions"],
  ["latency", "latencies", "duration", "slow", "response"],
  ["request", "requests", "req", "rps", "traffic", "throughput", "calls", "hits"],
  ["restart", "restarts", "restarted", "crash", "crashes", "crashloop"],
  ["cpu", "cores", "processor"],
  ["memory", "mem", "ram", "rss", "working_set"],
  ["disk", "filesystem", "fs", "storage"],
  ["network", "net", "bandwidth", "receive", "transmit", "rx", "tx"],
  ["log", "logs", "line", "lines"],
  ["up", "down", "target", "targets", "health", "healthy", "available"],
  ["full", "free", "avail"],
  ["traffic", "network"],
];

// "by namespace", "per node": the labels a grouping word can be, best first.
/** Splits that can draw hundreds of lines: a new panel asks for the largest ones. */
const TOP_SPLIT = new Set(["pod", "container"]);
const TOP_N = 10;
const SPLIT_ALIASES: Record<string, string[]> = { namespace: ["namespace"], pod: ["pod"], node: ["node", "instance"], container: ["container"] };
// Metric families whose labels are known without the source listing its series (a big cluster's
// catalog has none), so a grouping word still works there.
const FAMILY_LABELS: [string, string[]][] = [
  ["container_", ["namespace", "pod", "container", "instance"]],
  ["kube_", ["namespace", "pod", "container"]],
  ["node_", ["instance"]],
];
/** The metrics people mean by "memory by namespace" or "cpu per node": ahead of their look-alikes. */
const PREFERRED_SPLIT = new Set([
  "container_cpu_usage_seconds_total", "container_memory_working_set_bytes", "kube_pod_container_status_restarts_total",
  "node_cpu_seconds_total", "node_memory_MemAvailable_bytes",
]);

function splitLabel(word: string, m: BrowseMetric): string | null {
  const key = Object.hasOwn(SPLIT_ALIASES, word) ? word : word.replace(/s$/, "");
  const wanted = Object.hasOwn(SPLIT_ALIASES, key) ? SPLIT_ALIASES[key] : [word];
  const have = m.labels.length > 0 ? m.labels : (FAMILY_LABELS.find(([p]) => m.name.startsWith(p))?.[1] ?? []);
  for (const w of wanted) {
    const found = have.find((l) => l.toLowerCase() === w);
    if (found) return found;
  }
  return null;
}

const ERROR_GROUP = SYNONYMS[0];
const LATENCY_GROUP = SYNONYMS[1];
const LOG_GROUP = SYNONYMS[8];
const PERCENTILES: Record<string, number> = { p50: 0.5, p90: 0.9, p95: 0.95, p99: 0.99 };

type Kind = "rate" | "errors" | "quantile" | "value" | "volume" | "lines";
const KIND_RANK: Record<Kind, number> = { rate: 0, errors: 1, quantile: 2, value: 3, volume: 4, lines: 5 };

type Entry = {
  metric: BrowseMetric | null;
  label: string;
  value: string;
  sourceId: string | null;
  labels: string[];
};

export type FinderIndex = {
  entries: Entry[];
  tokens: Map<string, number[]>;
  tokenList: string[];
  labels: Map<string, number[]>;
  help: Map<string, number[]>;
  /** The field the lines carry their level in (the catalog's, read from the lines); null: none. */
  levelField: string | null;
  /** The curated suggestions this catalog supports, with the words of their titles and metric names. */
  curated: { candidate: Candidate; words: string[] }[];
};

const splitName = (s: string) => s.toLowerCase().split(/[_:]+/).filter(Boolean);
const push = (m: Map<string, number[]>, key: string, i: number) => {
  const list = m.get(key);
  if (list === undefined) m.set(key, [i]);
  else if (list[list.length - 1] !== i) list.push(i);
};

export function buildFinderIndex(catalog: OwnerCatalog): FinderIndex {
  const entries: Entry[] = [];
  const tokens = new Map<string, number[]>();
  const labels = new Map<string, number[]>();
  const help = new Map<string, number[]>();
  for (const m of browseMetrics(catalog)) {
    const i = entries.length;
    entries.push({ metric: m, label: "", value: "", sourceId: m.sourceId, labels: m.labels });
    const parts = splitName(m.name);
    for (const t of parts) push(tokens, t, i);
    // Two-part words too, so a synonym like working_set finds container_memory_working_set_bytes.
    for (let k = 1; k < parts.length; k++) push(tokens, `${parts[k - 1]}_${parts[k]}`, i);
    for (const l of m.labels) push(labels, l.toLowerCase(), i);
    if (m.help) for (const w of m.help.toLowerCase().split(/[^\p{L}\p{N}_]+/u)) if (w) push(help, w, i);
  }
  for (const s of catalog.streams) {
    for (const v of s.values) {
      const i = entries.length;
      entries.push({ metric: null, label: s.name, value: v, sourceId: s.sourceId, labels: [] });
      for (const t of [...splitName(s.name), ...splitName(v), s.name.toLowerCase(), v.toLowerCase()]) push(tokens, t, i);
    }
  }
  const curated = curatedPanels(catalog).map((candidate) => ({
    candidate, words: `${candidate.title} ${candidate.subtitle}`.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean),
  }));
  return { entries, tokens, tokenList: [...tokens.keys()], labels, help, levelField: catalog.levelField, curated };
}

function expand(w: string): Set<string> {
  const out = new Set([w]);
  const stripped = w.length > 1 && w.endsWith("s") ? w.slice(0, -1) : null;
  if (stripped) out.add(stripped);
  for (const g of SYNONYMS) {
    if (g.includes(w) || (stripped !== null && g.includes(stripped))) for (const x of g) out.add(x);
  }
  return out;
}

type Scored = { score: number; kind: Kind; series: number; title: string; entry: Entry; split: string | null };

const statusLabel = (m: BrowseMetric): string | null => STATUS_LABELS.find((l) => m.labels.includes(l)) ?? null;

export function findPanels(index: FinderIndex, text: string, limit = FINDER_MAX_RESULTS): Candidate[] {
  const raw = text
    .toLowerCase()
    .split(/[^\p{L}\p{N}_:]+/u)
    .flatMap((w) => w.split("_"))
    .filter((w) => w !== "" && !STOP_WORDS.has(w));
  const content: string[] = [];
  let splitWord: string | null = null;
  let quantile = 0.95;
  let percentile = false;
  for (let i = 0; i < raw.length; i++) {
    const w = raw[i];
    if (w === "by" || w === "per") {
      if (i + 1 < raw.length) { splitWord = raw[i + 1]; i++; }
    } else if (Object.hasOwn(PERCENTILES, w)) {
      quantile = PERCENTILES[w];
      percentile = true;
    } else content.push(w);
  }
  const wants = (group: readonly string[]) => content.some((w) => [...expand(w)].some((x) => group.includes(x)));
  const errorIntent = wants(ERROR_GROUP);
  const latencyIntent = percentile || wants(LATENCY_GROUP);
  const logsIntent = wants(LOG_GROUP);
  const volumeIntent = content.includes("volume") || content.includes("count");

  const points = new Map<number, number>();
  const add = (i: number, n: number) => points.set(i, (points.get(i) ?? 0) + n);
  // Which typed words each entry's name, labels or help hold: every word must be accounted for.
  const hits = new Map<number, Set<number>>();
  const hit = (i: number, j: number) => { const h = hits.get(i); if (h) h.add(j); else hits.set(i, new Set([j])); };
  for (const [j, w] of content.entries()) {
    const four = new Set<number>();
    const twice = new Set<number>();
    for (const x of expand(w)) {
      for (const i of index.tokens.get(x) ?? []) (four.has(i) ? twice : four).add(i);
    }
    for (const i of four) { add(i, 4); hit(i, j); }
    // A name that says it two ways (memory and working_set) is more about it than one that says it once.
    for (const i of twice) add(i, 1);
    const inPrefix = new Set<number>();
    if (w.length >= 3) {
      for (const tok of index.tokenList) {
        if (!tok.startsWith(w)) continue;
        for (const i of index.tokens.get(tok)!) if (!four.has(i)) inPrefix.add(i);
      }
      for (const i of inPrefix) { add(i, 2); hit(i, j); }
    }
    for (const i of index.labels.get(w) ?? []) { add(i, 2); hit(i, j); }
    // Help is a fallback for a word the name lacks: it never lifts a name that already says it.
    for (const i of index.help.get(w) ?? []) {
      if (!four.has(i) && !inPrefix.has(i)) add(i, 1);
      hit(i, j);
    }
  }
  // The split itself counts: "errors by route" finds the metric that has a route, whatever its name.
  if (splitWord !== null) for (const i of index.labels.get(splitWord) ?? []) add(i, 4);
  // A word no name holds still counts where it names the kind of panel: "logs" for a stream's
  // lines, "errors" for 5xx rates and error lines, "latency" for a timing histogram.
  const inGroup = (group: readonly string[]) => (w: string) => [...expand(w)].some((x) => group.includes(x));
  const isLog = inGroup(LOG_GROUP);
  const isError = inGroup(ERROR_GROUP);
  const isLatency = inGroup(LATENCY_GROUP);
  const isVolume = (w: string) => w === "volume" || w === "count";
  const NONE = () => false;
  const accounted = (i: number, kind: Kind, timing: boolean) => {
    const intent = kind === "lines" ? isLog
      : kind === "volume" ? (w: string) => isLog(w) || isVolume(w)
      : kind === "errors" ? (index.entries[i].metric ? isError : (w: string) => isError(w) || isLog(w))
      : kind === "quantile" && timing ? isLatency
      : NONE;
    const h = hits.get(i);
    return content.every((w, j) => h?.has(j) || intent(w));
  };

  // Curated suggestions come first when every typed word is in their title or metric name. A split
  // or a percentile asks for something the curated ones don't say, so they stay out of those.
  const out: Candidate[] = [];
  const seen = new Set<string>();
  if (splitWord === null && !percentile && content.length > 0) {
    const has = (words: string[], w: string) => {
      const plain = w.length > 1 && w.endsWith("s") ? w.slice(0, -1) : w;
      return words.some((t) => t === w || t === plain || (w.length >= 3 && t.startsWith(w)));
    };
    for (const { candidate, words } of index.curated) {
      if (out.length >= limit) break;
      if (content.every((w) => has(words, w)) && !seen.has(candidate.expr)) {
        seen.add(candidate.expr);
        out.push(candidate);
      }
    }
  }

  const scored: Scored[] = [];
  for (const [i, p] of points) {
    if (p <= 0) continue; // no content points: intent bonuses alone never qualify
    const e = index.entries[i];
    const split = splitWord !== null && e.metric ? splitLabel(splitWord, e.metric) : null;
    const preferred = split !== null && PREFERRED_SPLIT.has(e.metric!.name) ? (e.metric!.name.startsWith("node_") ? 5 : 4) : 0;
    const base = p + preferred - (splitWord !== null && split === null ? 3 : 0);
    const by = split === null ? "" : ` by ${split}${TOP_SPLIT.has(split) ? `, top ${TOP_N}` : ""}`;
    const m = e.metric;
    const timing = m !== null && /duration|latency|seconds/.test(m.name);
    const put = (kind: Kind, bonus: number, title: string) => {
      if (accounted(i, kind, timing)) scored.push({ score: base + bonus, kind, series: m?.series ?? 0, title, entry: e, split });
    };
    if (m) {
      const t = humanTitle(m.name);
      if (m.kind === "counter") {
        put("rate", 0, `${t} per second${by}`);
        if (errorIntent && statusLabel(m) !== null) put("errors", 3, `${t} errors per second${by}`);
      } else if (m.kind === "histogram") {
        put("quantile", latencyIntent && timing ? 3 : 0, `p${Math.round(quantile * 100)} ${t}${by}`);
      } else put("value", 0, `${t}${by}`);
    } else {
      const lv = `${e.label}=${e.value}`;
      put("lines", logsIntent ? 3 : 0, `Logs from ${lv}`);
      put("volume", (logsIntent ? 1 : 0) + (volumeIntent ? 3 : 0), `Log volume of ${lv}`);
      if (errorIntent) put("errors", 3, `Error lines from ${lv}`);
    }
  }
  scored.sort(
    (a, b) =>
      Number(b.split !== null) - Number(a.split !== null) ||
      b.score - a.score ||
      KIND_RANK[a.kind] - KIND_RANK[b.kind] ||
      b.series - a.series ||
      (a.title < b.title ? -1 : a.title > b.title ? 1 : 0),
  );
  for (const s of scored) {
    if (out.length >= limit) break;
    let c: Candidate;
    try {
      c = write(index, s, quantile);
      if (c.panelType !== "logs") c = { ...c, legend: legendFor(c.expr, c.title) };
    } catch (err) {
      if (err instanceof UnwritableQuery) continue; // never offer a query that can't be written
      throw err;
    }
    if (seen.has(c.expr)) continue;
    seen.add(c.expr);
    out.push(c);
  }
  return out;
}

function write(index: FinderIndex, s: Scored, quantile: number): Candidate {
  const e = s.entry;
  const m = e.metric;
  if (m) {
    // Plain CPU seconds by mode add up to the core count: the curated busy share says it right.
    if (m.name === "node_cpu_seconds_total") {
      const busy = index.curated.find((x) => x.candidate.key === "nodeCpu");
      if (!busy) throw new UnwritableQuery("Node CPU can't be written without its mode label.");
      return busy.candidate;
    }
    const from = {
      sourceType: "prometheus" as const,
      sourceId: m.sourceId,
      legend: s.split === null ? "" : `{{${s.split}}}`,
      panelType: "timeseries" as const,
      unit: guessUnit(m),
    };
    const subtitle = `${m.name} · ${m.typeLabel}`;
    if (s.kind === "errors") {
      const t = statusLabel(m)!;
      const expr = writeMetricQuery(m, s.split, {}, 0.95, [{ label: t, op: "=~", value: "5.." }]);
      return { key: `errors:${m.name}`, title: s.title, subtitle: `${subtitle} · ${t}=~"5.."`, expr, ...from };
    }
    // cAdvisor also reports each pod's and namespace's own total: summing those would count twice.
    const inner = s.split !== null && m.name.startsWith("container_") && !m.name.startsWith("container_network_") && (m.labels.length === 0 || m.labels.includes("container"))
      ? [{ label: "container", op: "!=" as const, value: "" }] : [];
    const written = writeMetricQuery(m, s.split, {}, quantile, inner);
    // A pod or container split can draw hundreds of lines: only the largest few.
    const expr = s.split !== null && TOP_SPLIT.has(s.split) ? `topk(${TOP_N}, ${written})` : written;
    return { key: `${s.kind}:${m.name}`, title: s.title, subtitle, expr, ...from };
  }
  const base = { sourceType: "loki" as const, sourceId: e.sourceId, legend: "" };
  const subtitle = `Loki · ${e.label}=${e.value}`;
  const key = `${s.kind}:${e.label}=${e.value}`;
  const sel = writeLogQuery({ [e.label]: e.value }, []);
  if (s.kind === "lines") return { key, title: s.title, subtitle, panelType: "logs", expr: sel, unit: "none", ...base };
  const f = index.levelField;
  if (s.kind === "errors") {
    // The level field when the lines carry one, else the level words in them.
    const expr = f ? `${sel} ${labelFilter(f, ERROR_LEVELS)}` : `${sel} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`;
    return { key, title: s.title, subtitle, panelType: "logs", expr, unit: "none", ...base };
  }
  const level = f !== e.label ? f : null;
  return {
    key, title: s.title, subtitle, panelType: "timeseries", expr: writeVolumeQuery(sel, level), unit: "short", ...base,
  };
}
