import { expect, test } from "vitest";
import { emptyWatchState } from "../../api/watchState";
import type { Cluster, ResourceRow, Usage } from "../../api/types";
import type { MetricsLookup } from "../../api/useMetrics";
import { historyHash, sortLines, totals, workloadLines } from "./usageModel";

const cluster = { id: "c1", name: "Dev" } as Cluster;

function row(uid: string, workload: string, columns: Record<string, unknown>): ResourceRow {
  return {
    uid, cluster_id: "c1", kind: "pods", namespace: "shop", name: uid, created_at: null, labels: {},
    columns: { workload, workload_kind: "Deployment", cpu_request_m: 0, cpu_limit_m: null, memory_request_b: 0, memory_limit_b: null, finished: false, ...columns },
  };
}

const rows = [
  row("web-1", "web", { cpu_request_m: 100, cpu_limit_m: 200 }),
  row("web-2", "web", { cpu_request_m: 100, cpu_limit_m: 200 }),
  row("bare-1", "bare", {}),
  row("done", "job", { finished: true, cpu_request_m: 999 }),
];
const watch = {
  ...emptyWatchState(),
  clusters: { c1: { state: "ready" as const, message: null } },
  snapshotReady: new Set(["c1"]),
  rows: { c1: new Map(rows.map((r) => [r.uid, r])) },
};
const used: Record<string, number> = { "shop/web-1": 150, "shop/bare-1": 7 };
const metrics = {
  usage: (_: string, key: string) => ({
    usage: key in used ? ({ cpu_m: used[key], memory_b: 10, at: "2026-12-26T10:00:00Z", stale: false } as Usage) : null,
    why: null,
  }),
} as MetricsLookup;

test("sums requests per workload, and compares only what was measured", () => {
  const { lines, measuredAt } = workloadLines([cluster], watch, metrics);
  const [web, bare] = sortLines(lines, { key: "cpu.requested", descending: true });
  expect([web.name, web.pods, web.measured]).toEqual(["web", 2, 1]);
  expect(web.cpu).toEqual({ requested: 200, used: 150, limit: 400, unlimited: 0, difference: -50 });
  expect(bare.cpu).toEqual({ requested: 0, used: 7, limit: 0, unlimited: 1, difference: null });
  expect(lines).toHaveLength(2);
  expect(totals(lines).cpu).toEqual({ requested: 200, used: 157, limit: 400, unlimited: 1, difference: -50 });
  expect(measuredAt).toBe("2026-12-26T10:00:00Z");
});

test("without a metrics server the requests are still there", () => {
  const { lines } = workloadLines([cluster], watch, null);
  expect(totals(lines).cpu).toMatchObject({ requested: 200, used: null, difference: null });
});

test("the history link matches the pods of the workload only", () => {
  const [web] = workloadLines([cluster], watch, null).lines;
  const expr = new URLSearchParams(historyHash(web, "cpu").split("?")[1]).get("expr");
  expect(expr).toContain('{namespace="shop",pod=~"web-[a-z0-9]+-[a-z0-9]{5}",container!=""}');
});
