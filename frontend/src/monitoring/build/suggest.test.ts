import { describe, expect, it } from "vitest";
import { browseMetrics } from "../catalog/metrics";
import { appendPanel } from "../dashboards/layout";
import { emptyDashboard, validateDashboard } from "../dashboards/schema";
import type { OwnerKind } from "../dashboards/schema";
import { candidatePanel } from "./candidates";
import { buildFinderIndex, findPanels } from "./finder";
import { MAX_SUGGESTIONS, pickRequestCounter, suggestPanels, suggestionsHeading } from "./suggest";
import { CAT, KIND, catalog, counter, family, gauge, streamOf } from "./catalogs.testdata";
import { ERROR_LEVELS, ERROR_TEXT, SKIPPED_DESCRIPTION, SKIP_LOKI_QUERY_LOGS } from "./writeQuery";

const LOGS_ONLY = (expr: string) => !/\{[^}]*\b(level|detected_level|severity|lvl)\s*=/.test(expr);

describe("suggestPanels", () => {
  it("suggestions appear only when their metrics exist", () => {
    expect(suggestPanels(CAT).map((c) => c.key)).toEqual([
      "requestRate", "errorRate", "latencyP95", "podRestarts", "memoryByPod", "recentLogs", "errorLogs", "logVolume",
    ]);
    expect(suggestPanels(catalog([gauge("up", ["job"])], [])).map((c) => c.key)).toEqual(["targetsDown"]);
    expect(suggestPanels(catalog([]))).toEqual([]);
  });

  it("suggestion queries are exact", () => {
    const s = Object.fromEntries(suggestPanels(CAT).map((c) => [c.key, c.expr]));
    expect(s.requestRate).toBe("sum by (route) (rate(http_requests_total[$__rate_interval]))");
    expect(s.errorRate).toBe(
      '(sum(rate(http_requests_total{status=~"5.."}[$__rate_interval])) or vector(0)) / sum(rate(http_requests_total[$__rate_interval]))',
    );
    expect(s.latencyP95).toBe(
      "histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket[$__rate_interval])))",
    );
    expect(s.podRestarts).toBe("topk(5, sum by (namespace, pod) (increase(kube_pod_container_status_restarts_total[1h])))");
    // CAT's streams name `level`, but no level field was read from its lines: the text is searched.
    expect(s.logVolume).toBe('sum by (app) (count_over_time({app=~".+"}[$__interval]))');
    expect(s.memoryByPod).toBe('topk(10, sum by (namespace, pod) (container_memory_working_set_bytes{container!=""}))');
    expect(s.errorLogs).toBe(`{app=~".+"} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`);
    expect(s.recentLogs).toBe(`{app=~".+"} ${SKIP_LOKI_QUERY_LOGS}`);
  });

  it("error rate draws zero when no request failed", () => {
    const rate = suggestPanels(CAT).find((c) => c.key === "errorRate")!;
    const errors = 'sum(rate(http_requests_total{status=~"5.."}[$__rate_interval]))';
    const all = "sum(rate(http_requests_total[$__rate_interval]))";
    // No 5xx series at all: `or vector(0)` makes the ratio 0 instead of no data.
    expect(rate.expr).toBe(`(${errors} or vector(0)) / ${all}`);
    expect(rate.unit).toBe("percentunit");
    expect(rate.options).toMatchObject({ max: 1 });
  });

  it("the kind cluster's catalog gives the walkthrough's suggestions", () => {
    const s = suggestPanels(KIND);
    expect(s.find((c) => c.key === "requestRate")!.expr)
      .toBe("sum by (handler) (rate(prometheus_http_requests_total[$__rate_interval]))");
    expect(s.find((c) => c.key === "errorRate")!.expr).toContain('code=~"5.."');
    expect(s.find((c) => c.key === "cpuByPod")!.expr).toBe(
      'topk(10, sum by (namespace, pod) (rate(container_cpu_usage_seconds_total{container!=""}[$__rate_interval])))',
    );
    // With Loki the log suggestions take the last three places; without it, Node CPU busy and
    // Targets down are offered.
    expect(s.find((c) => c.key === "targetsDown")).toBeUndefined();
    const promOnly = suggestPanels(catalog(KIND.metrics));
    expect(promOnly.find((c) => c.key === "nodeCpu")).toMatchObject({
      title: "Node CPU busy",
      expr: '1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]))',
    });
    expect(promOnly.find((c) => c.key === "targetsDown")!.expr).toBe("count(up == 0) or vector(0)");
    expect(s.find((c) => c.key === "logVolume")!.expr).toBe('sum by (job) (count_over_time({job=~".+"}[$__interval]))');
    expect(s.length).toBeLessThanOrEqual(MAX_SUGGESTIONS);
  });

  it("node CPU is written with the idle matcher", () => {
    const c = catalog([counter("node_cpu_seconds_total", ["mode", "instance"])]);
    expect(suggestPanels(c)[0].expr).toBe(
      '1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]))',
    );
  });

  it("the Loki label follows the stream label order", () => {
    const volume = (c: ReturnType<typeof catalog>) => suggestPanels(c).find((x) => x.key === "logVolume")!;
    const c = catalog([], [streamOf("job", ["x"]), streamOf("namespace", ["y"]), streamOf("zed", ["z"])]);
    expect(volume(c).expr).toBe('sum by (namespace) (count_over_time({namespace=~".+"}[$__interval]))');
    const only = catalog([], [streamOf("zed", ["z"])]);
    expect(volume(only)).toMatchObject({ title: "Log volume by zed", subtitle: "Loki · by zed" });
  });

  it("the request counter prefers http_requests_total, then most series", () => {
    const pick = (...ms: ReturnType<typeof counter>[]) => pickRequestCounter(browseMetrics(catalog(ms)))?.name ?? null;
    expect(pick(counter("a_requests_total", [], 99), counter("http_requests_total", [], 1))).toBe("http_requests_total");
    expect(pick(counter("x_requests_total", [], 99), counter("web_http_requests_total", [], 1))).toBe("web_http_requests_total");
    expect(pick(counter("a_requests_total", [], 5), counter("b_request_total", [], 7))).toBe("b_request_total");
    expect(pick(counter("a_requests_total", [], 5), counter("b_requests_total", [], 5))).toBe("a_requests_total");
    expect(pick(counter("jobs_total", []))).toBeNull();
  });

  it("the heading names only the sources suggestions come from", () => {
    expect(suggestionsHeading("prod-east", suggestPanels(CAT))).toBe("Suggested for prod-east · from what Prometheus and Loki have");
    expect(suggestionsHeading("p", suggestPanels(catalog([gauge("up", [])])))).toBe("Suggested for p · from what Prometheus has");
    expect(suggestionsHeading("p", suggestPanels(catalog([], [streamOf("a", ["b"])])))).toBe("Suggested for p · from what Loki has");
    // Loki is linked but nothing can be written from it: only Prometheus is named.
    const unreadable = catalog([gauge("up", [])], [streamOf("not-a-label", ["x"])]);
    expect(unreadable.hasLoki).toBe(true);
    expect(suggestionsHeading("p", suggestPanels(unreadable))).toBe("Suggested for p · from what Prometheus has");
    expect(suggestionsHeading("p", [])).toBe("Suggested for p");
  });

  it("log suggestions appear when Loki has streams", () => {
    const every = [
      counter("http_requests_total", ["route", "status"], 40),
      family("http_request_duration_seconds", "histogram", ["route"]),
      counter("kube_pod_container_status_restarts_total", ["namespace", "pod"]),
      counter("container_cpu_usage_seconds_total", ["namespace", "pod", "container"]),
      gauge("container_memory_working_set_bytes", ["namespace", "pod", "container"]),
      counter("node_cpu_seconds_total", ["instance", "mode"]),
      gauge("up", ["job"]),
    ];
    // Every Prometheus rule matches: eight of them, and nothing from Loki.
    expect(suggestPanels(catalog(every)).map((c) => c.key)).toEqual([
      "requestRate", "errorRate", "latencyP95", "podRestarts", "cpuByPod", "memoryByPod", "nodeCpu", "targetsDown",
    ]);
    // With Loki streams: five Prometheus ones, then the three log suggestions.
    const both = suggestPanels(catalog(every, [streamOf("k8s_namespace_name", ["shop"])]));
    expect(both.map((c) => c.key)).toEqual([
      "requestRate", "errorRate", "latencyP95", "podRestarts", "cpuByPod", "recentLogs", "errorLogs", "logVolume",
    ]);
    expect(both).toHaveLength(MAX_SUGGESTIONS);
    // Without a level field the error lines are found by the level words in them.
    expect(both.find((c) => c.key === "errorLogs")).toMatchObject({
      expr: `{k8s_namespace_name=~".+"} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`, sourceType: "loki",
    });
  });

  it("OTel stream labels are picked first", () => {
    const otel = catalog([], [
      streamOf("app", ["a"]), streamOf("k8s_container_name", ["c"]), streamOf("k8s_namespace_name", ["shop"]),
      streamOf("k8s_pod_name", ["p"]), streamOf("level", ["error"]), streamOf("namespace", ["old"]), streamOf("service_name", ["s"]),
    ]);
    const s = Object.fromEntries(suggestPanels({ ...otel, levelField: "detected_level" }).map((c) => [c.key, c]));
    expect(s.logVolume.expr).toBe('sum by (detected_level) (count_over_time({k8s_namespace_name=~".+"}[$__interval]))');
    expect(s.errorLogs.expr).toBe(`{k8s_namespace_name=~".+"} | detected_level=~"${ERROR_LEVELS}"`);
    // The classic set, then the container labels.
    const volume = (c: ReturnType<typeof catalog>) => suggestPanels(c).find((x) => x.key === "logVolume")!.expr;
    const classic = catalog([], [streamOf("container", ["c"]), streamOf("k8s_container_name", ["c"]), streamOf("service_name", ["s"])]);
    expect(volume(classic)).toBe('sum by (service_name) (count_over_time({service_name=~".+"}[$__interval]))');
    const containers = catalog([], [streamOf("container", ["c"]), streamOf("k8s_container_name", ["c"])]);
    expect(volume(containers)).toBe('sum by (k8s_container_name) (count_over_time({k8s_container_name=~".+"}[$__interval]))');
  });

  it("log suggestions use the catalog's level field, never a union label", () => {
    // `level` is a stream label on a few old streams; the lines themselves carry `detected_level`.
    const union = catalog([], [streamOf("k8s_namespace_name", ["shop"]), streamOf("level", ["error", "info"])]);
    const s = Object.fromEntries(suggestPanels({ ...union, levelField: "detected_level" }).map((c) => [c.key, c]));
    expect(s.logVolume).toMatchObject({
      title: "Log volume by level", subtitle: "Loki · k8s_namespace_name by detected_level",
      expr: 'sum by (detected_level) (count_over_time({k8s_namespace_name=~".+"}[$__interval]))',
    });
    expect(s.errorLogs).toMatchObject({
      title: "Error log lines", subtitle: "Loki · detected_level is error, err, fatal, critical or crit",
      expr: '{k8s_namespace_name=~".+"} | detected_level=~"(?i)(error|err|fatal|critical|crit)"', panelType: "logs",
    });
    for (const c of Object.values(s)) expect(LOGS_ONLY(c.expr), c.expr).toBe(true);
    const plain = suggestPanels(union);
    for (const c of plain) expect(LOGS_ONLY(c.expr), c.expr).toBe(true);
  });

  it("without a level field error lines search the level text", () => {
    const union = catalog([], [streamOf("k8s_namespace_name", ["shop"]), streamOf("level", ["error"])]);
    const s = Object.fromEntries(suggestPanels(union).map((c) => [c.key, c]));
    expect(s.errorLogs).toMatchObject({
      title: "Error log lines", subtitle: "Loki · lines whose level reads error, err, fatal, critical or crit",
      expr: `{k8s_namespace_name=~".+"} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`,
    });
    expect(s.logVolume).toMatchObject({
      title: "Log volume by k8s_namespace_name", subtitle: "Loki · by k8s_namespace_name",
      expr: 'sum by (k8s_namespace_name) (count_over_time({k8s_namespace_name=~".+"}[$__interval]))',
    });
  });

  it("recent log lines comes first among the log suggestions", () => {
    const logs = suggestPanels(catalog([], [streamOf("k8s_namespace_name", ["shop"])]));
    expect(logs.map((c) => c.key)).toEqual(["recentLogs", "errorLogs", "logVolume"]);
    expect(logs[0]).toMatchObject({
      title: "Recent log lines", subtitle: "Loki · newest lines by k8s_namespace_name, without Loki's query logs",
      panelType: "logs", sourceType: "loki", expr: `{k8s_namespace_name=~".+"} ${SKIP_LOKI_QUERY_LOGS}`, options: { limit: 200 },
    });
    // The panel it adds says which lines it leaves out, in the ready-made view's words.
    expect(SKIPPED_DESCRIPTION).toBe(
      "The newest lines, without lines that contain query_hash=, query_type=, caller=roundtrip.go or get or create table (Loki's own query logs).",
    );
    expect(candidatePanel(logs[0], "p-1", "project")).toMatchObject({ description: SKIPPED_DESCRIPTION, options: { limit: 200 } });
    expect(candidatePanel(logs[1], "p-1", "project").description).toBe("");
  });
});

describe("candidatePanel", () => {
  it("uses the owner's source rule", () => {
    const c = suggestPanels(CAT)[0];
    expect(candidatePanel(c, "p-1", "group").queries[0].source).toEqual({ type: "prometheus", id: null });
    expect(candidatePanel(c, "p-1", "project").queries[0].source).toEqual({ type: "prometheus", id: "prom" });
    const logs = suggestPanels(CAT).find((x) => x.key === "errorLogs")!;
    expect(candidatePanel(logs, "p-1", "project").queries[0].source).toEqual({ type: "loki", id: "loki" });
  });

  it("applies the unit and options by type", () => {
    const by = Object.fromEntries(suggestPanels(CAT).map((c) => [c.key, candidatePanel(c, "p-1", "project")]));
    expect(by.errorRate.options).toMatchObject({ unit: "percentunit", max: 1 });
    expect(by.errorLogs.options).toEqual({ limit: 100, wrap: true, order: "newest" });
    expect(by.requestRate.layout).toBeUndefined();
    const down = candidatePanel(suggestPanels(catalog(KIND.metrics)).find((c) => c.key === "targetsDown")!, "p-1", "project");
    expect(down.options).toMatchObject({ thresholds: [{ value: 1, color: "bad" }] });
  });

  it("every suggestion and candidate is a valid panel", () => {
    const kinds: OwnerKind[] = ["project", "group"];
    const texts = ["errors by route", "api logs", "p99 latency", "crashes", "cpu", "logs", "volume", "requests", "up"];
    for (const cat of [CAT, KIND]) {
      const index = buildFinderIndex(cat);
      const all = [...suggestPanels(cat), ...texts.flatMap((t) => findPanels(index, t, 20))];
      expect(all.length).toBeGreaterThan(7);
      for (const c of all) {
        for (const kind of kinds) {
          const r = validateDashboard(appendPanel(emptyDashboard("t"), candidatePanel(c, "p-1", kind)), kind);
          expect(r.ok, `${c.key} (${kind})`).toBe(true);
        }
      }
    }
  });
});

describe("suggestion legends", () => {
  it("legends name the grouping labels, never the query", () => {
    const s = Object.fromEntries(suggestPanels({ ...catalog([
      counter("http_requests_total", ["route", "status"]),
      family("http_request_duration_seconds", "histogram", ["route"]),
      gauge("container_memory_working_set_bytes", ["namespace", "pod", "container"]),
    ], [streamOf("level", ["error"]), streamOf("app", ["a"])]), levelField: "level" }).map((c) => [c.key, c]));
    expect(s.requestRate.legend).toBe("{{route}}");
    expect(s.errorRate.legend).toBe("Error rate");
    expect(s.latencyP95.legend).toBe("Latency, p95");
    expect(s.memoryByPod.legend).toBe("{{namespace}} {{pod}}");
    expect(s.logVolume.legend).toBe("{{level}}");
    for (const c of Object.values(s)) expect(c.legend).not.toMatch(/rate\(|\{app/);
  });
});
