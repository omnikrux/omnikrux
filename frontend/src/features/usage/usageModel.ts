import { hasCurrentSnapshot, type WatchState } from "../../api/watchState";
import type { Cluster, ResourceRow } from "../../api/types";
import type { MetricsLookup } from "../../api/useMetrics";
import { label } from "../../podExplore";
import { exploreHash } from "../../route";

export interface Amounts {
  /** Sum of the requests; 0 when none is set, null when one can't be read. */
  requested: number | null;
  /** Sum over the measured pods; null when none is measured. */
  used: number | null;
  /** Sum of the limits that are set. */
  limit: number;
  /** Pods with a container that has no limit. */
  unlimited: number;
  /** Requested minus used, over the measured pods that have a request; null when there are none. */
  difference: number | null;
}

export interface Line {
  pods: number;
  measured: number;
  cpu: Amounts;
  memory: Amounts;
}

export interface WorkloadLine extends Line {
  key: string;
  cluster: Cluster;
  namespace: string;
  kind: string;
  name: string;
}

const emptyAmounts = (): Amounts => ({ requested: 0, used: null, limit: 0, unlimited: 0, difference: null });
export const emptyLine = (): Line => ({ pods: 0, measured: 0, cpu: emptyAmounts(), memory: emptyAmounts() });

const add = (a: number | null, b: number | null) => (b === null ? a : (a ?? 0) + b);
const number = (v: unknown) => (typeof v === "number" ? v : null);

function addPod(a: Amounts, request: number | null, limit: number | null, used: number | null) {
  a.requested = a.requested === null || request === null ? null : a.requested + request;
  if (limit === null) a.unlimited += 1;
  else a.limit += limit;
  a.used = add(a.used, used);
  if (used !== null && request) a.difference = add(a.difference, request - used);
}

/** One line per workload, from the pods the watch holds and this moment's usage. Finished pods hold nothing. */
export function workloadLines(clusters: readonly Cluster[], watch: WatchState, metrics: MetricsLookup | null) {
  const lines = new Map<string, WorkloadLine>();
  let measuredAt: string | null = null;
  for (const cluster of clusters) {
    if (!hasCurrentSnapshot(watch, cluster.id)) continue;
    for (const row of watch.rows[cluster.id]?.values() ?? ([] as ResourceRow[])) {
      const c = row.columns;
      if (c.finished === true) continue;
      const namespace = row.namespace ?? "";
      const kind = String(c.workload_kind ?? "Pod");
      const name = String(c.workload ?? row.name);
      const key = JSON.stringify([cluster.id, namespace, kind, name]);
      let line = lines.get(key);
      if (!line) lines.set(key, (line = { ...emptyLine(), key, cluster, namespace, kind, name }));
      const usage = metrics?.usage(cluster.id, `${namespace}/${row.name}`).usage;
      const live = usage && !usage.stale ? usage : null;
      line.pods += 1;
      if (live) {
        line.measured += 1;
        if (!measuredAt || live.at > measuredAt) measuredAt = live.at;
      }
      addPod(line.cpu, number(c.cpu_request_m), number(c.cpu_limit_m), live?.cpu_m ?? null);
      addPod(line.memory, number(c.memory_request_b), number(c.memory_limit_b), live?.memory_b ?? null);
    }
  }
  return { lines: [...lines.values()], measuredAt };
}

export function totals(lines: readonly Line[]): Line {
  const sum = emptyLine();
  for (const line of lines) {
    sum.pods += line.pods;
    sum.measured += line.measured;
    for (const of of ["cpu", "memory"] as const) {
      const a = sum[of];
      const b = line[of];
      a.requested = a.requested === null || b.requested === null ? null : a.requested + b.requested;
      a.used = add(a.used, b.used);
      a.limit += b.limit;
      a.unlimited += b.unlimited;
      a.difference = add(a.difference, b.difference);
    }
  }
  return sum;
}

export type SortKey = "name" | `${"cpu" | "memory"}.${"requested" | "used" | "limit" | "difference"}`;
export interface Sort {
  key: SortKey;
  descending: boolean;
}

/** Lines without a value (no request, no numbers, no limit) stay last in both directions. */
export function sortLines(lines: readonly WorkloadLine[], sort: Sort): WorkloadLine[] {
  const byName = (a: WorkloadLine, b: WorkloadLine) => a.name.localeCompare(b.name) || a.key.localeCompare(b.key);
  if (sort.key === "name") return [...lines].sort((a, b) => (sort.descending ? byName(b, a) : byName(a, b)));
  const [of, field] = sort.key.split(".") as ["cpu" | "memory", "requested" | "used" | "limit" | "difference"];
  const value = (line: WorkloadLine) => {
    const a = line[of];
    if (field === "limit") return a.unlimited ? null : a.limit;
    if (field === "requested") return a.requested || null;
    return a[field];
  };
  return [...lines].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x === null || y === null) return x === y ? byName(a, b) : x === null ? 1 : -1;
    return (sort.descending ? y - x : x - y) || byName(a, b);
  });
}

/** What the pods of one workload are called, as a regular expression for Prometheus. */
function podPattern(kind: string, name: string): string {
  const exact = name.replace(/\./g, "\\.");
  if (kind === "Deployment") return `${exact}-[a-z0-9]+-[a-z0-9]{5}`;
  if (kind === "StatefulSet") return `${exact}-[0-9]+`;
  return kind === "Pod" ? exact : `${exact}-[a-z0-9]{5}`;
}

/** Explore in Monitoring with this workload's history filled in. */
export function historyHash(line: WorkloadLine, of: "cpu" | "memory"): string {
  const selector = `{namespace="${label(line.namespace)}",pod=~"${label(podPattern(line.kind, line.name))}",container!=""}`;
  return exploreHash({
    expr: of === "cpu"
      ? `sum by (cluster, pod, container) (rate(container_cpu_usage_seconds_total${selector}[5m]))`
      : `sum by (cluster, pod, container) (container_memory_working_set_bytes${selector})`,
  });
}
