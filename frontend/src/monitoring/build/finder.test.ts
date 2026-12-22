import { describe, expect, it } from "vitest";
import { FINDER_MAX_RESULTS, buildFinderIndex, findPanels } from "./finder";
import { CAT, KIND, bigCatalog, catalog, counter, gauge, streamOf } from "./catalogs.testdata";
import { ERROR_LEVELS, ERROR_TEXT, SKIP_LOKI_QUERY_LOGS } from "./writeQuery";

describe("findPanels", () => {
  it("errors by route finds the 5xx rate by route first", () => {
    const [top] = findPanels(buildFinderIndex(CAT), "errors by route");
    expect(top.title).toBe("HTTP requests errors per second by route");
    expect(top.expr).toBe('sum by (route) (rate(http_requests_total{status=~"5.."}[$__rate_interval]))');
  });

  it("logs words find streams", () => {
    const r = findPanels(buildFinderIndex(CAT), "api logs");
    expect(r[0]).toMatchObject({ title: "Logs from app=api", panelType: "logs", expr: '{app="api"}' });
  });

  it("p99 latency picks the histogram with that quantile", () => {
    const [top] = findPanels(buildFinderIndex(CAT), "p99 latency");
    expect(top.title).toBe("p99 HTTP request duration");
    expect(top.expr.startsWith("histogram_quantile(0.99,")).toBe(true);
  });

  it("synonyms and plurals match", () => {
    expect(findPanels(buildFinderIndex(CAT), "crashes")[0].title).toBe("Pod restarts per second");
  });

  it("words that match nothing find nothing", () => {
    expect(findPanels(buildFinderIndex(CAT), "banana")).toEqual([]);
    expect(findPanels(buildFinderIndex(CAT), "show me the")).toEqual([]);
  });

  it("every typed word must match: nonsense finds nothing (R37)", () => {
    expect(findPanels(buildFinderIndex(CAT), "zzzz no such metric")).toEqual([]);
    expect(findPanels(buildFinderIndex(KIND), "zzzz no such metric")).toEqual([]);
    // One known word among unknown ones is not enough.
    expect(findPanels(buildFinderIndex(CAT), "memory zzzz")).toEqual([]);
  });

  it("memory by namespace finds working-set memory first (R37)", () => {
    const cadvisor = catalog([
      // As cAdvisor writes them: the failure counters' help says "memory", the working set's doesn't.
      { ...counter("container_memory_failures_total", ["namespace", "pod", "failure_type"], 80), help: "Cumulative count of memory allocation failures." },
      { ...counter("container_memory_failcnt", ["namespace", "pod"], 60), help: "Number of memory usage hits limits" },
      counter("container_memory_events_total", ["namespace", "pod"], 50),
      gauge("container_memory_pressure", ["namespace", "pod"], 40),
      gauge("container_memory_cache", ["namespace", "pod"], 30),
      gauge("container_memory_usage_bytes", ["namespace", "pod"], 30),
      { ...gauge("container_memory_working_set_bytes", ["namespace", "pod", "container"], 30), help: "Current working set of the container in bytes" },
      counter("container_cpu_usage_seconds_total", ["namespace", "pod"], 30),
    ]);
    const r = findPanels(buildFinderIndex(cadvisor), "memory by namespace");
    expect(r[0].title).toBe("Memory by namespace");
    expect(r[0].expr).toContain("container_memory_working_set_bytes");
    expect(r.some((c) => c.expr.includes("cpu"))).toBe(false);
  });

  it("a split the metric lacks ranks it lower", () => {
    const r = findPanels(buildFinderIndex(CAT), "errors by route");
    const lines = r.findIndex((c) => c.title === "Error lines from level=error");
    const lastHttp = r.map((c) => c.expr.includes("http_requests_total")).lastIndexOf(true);
    expect(lines).toBeGreaterThan(lastHttp);
  });

  it("keeps the best candidate per query and at most the limit", () => {
    const r = findPanels(buildFinderIndex(CAT), "errors by route");
    expect(new Set(r.map((c) => c.expr)).size).toBe(r.length);
    expect(r.length).toBeLessThanOrEqual(FINDER_MAX_RESULTS);
    expect(findPanels(buildFinderIndex(CAT), "errors by route", 1)).toHaveLength(1);
  });

  it("never offers a name it can't write", () => {
    const odd = catalog([counter("http_requests_total", ["route"]), counter("bad-name_total", ["route"])]);
    const r = findPanels(buildFinderIndex(odd), "requests");
    expect(r.map((c) => c.expr)).toEqual(["sum by (route) (rate(http_requests_total[$__rate_interval]))", "sum(rate(http_requests_total[$__rate_interval]))"]);
  });

  it("writes catalog values with escaping", () => {
    const c = catalog([], [{ name: "app", values: ['a"b'], sourceId: "loki", projectIds: [] }]);
    const top = findPanels(buildFinderIndex(c), "logs app").find((x) => x.title.startsWith("Logs from"))!;
    expect(top.expr).toBe('{app="a\\"b"}');
  });

  it("search's level volume uses the level field", () => {
    const streams = [streamOf("app", ["api"]), streamOf("level", ["error"])];
    const find = (c: ReturnType<typeof catalog>, text: string, title: string) =>
      findPanels(buildFinderIndex(c), text, 20).find((x) => x.title === title)!;
    const read = { ...catalog([], streams), levelField: "detected_level" };
    expect(find(read, "api volume", "Log volume of app=api").expr)
      .toBe('sum by (detected_level) (count_over_time({app="api"}[$__interval]))');
    expect(find(read, "api errors", "Error lines from app=api").expr)
      .toBe(`{app="api"} | detected_level=~"${ERROR_LEVELS}"`);
    // A `level` stream label isn't a level field: no split, and the level words are searched.
    const unread = catalog([], streams);
    expect(find(unread, "api volume", "Log volume of app=api").expr).toBe('sum(count_over_time({app="api"}[$__interval]))');
    expect(find(unread, "api errors", "Error lines from app=api").expr)
      .toBe(`{app="api"} ${SKIP_LOKI_QUERY_LOGS} ${ERROR_TEXT}`);
  });

  it("reads gauges as plain values", () => {
    const c = catalog([gauge("queue_depth", ["name"])]);
    expect(findPanels(buildFinderIndex(c), "queue")[0]).toMatchObject({ title: "Queue depth", expr: "queue_depth" });
  });

  it("matching 5000 metrics stays under 50 ms", () => {
    const index = buildFinderIndex(bigCatalog(5000));
    const texts = ["e", "er", "err", "erro", "errors", "errors by", "errors by route"];
    for (const text of texts) findPanels(index, text); // warm up
    const t0 = performance.now();
    for (const text of texts) findPanels(index, text);
    expect((performance.now() - t0) / texts.length).toBeLessThan(50);
  });
});

describe("curated suggestions in search", () => {
  it("typing cpu lists the curated CPU suggestions first", () => {
    const r = findPanels(buildFinderIndex(KIND), "cpu");
    expect(r.slice(0, 2).map((c) => c.title)).toEqual(["CPU by pod, top 10", "Node CPU busy"]);
  });

  it("curated suggestions match the metric name too", () => {
    const r = findPanels(buildFinderIndex(KIND), "node_cpu_seconds_total");
    expect(r[0].title).toBe("Node CPU busy");
  });

  it("node cpu seconds is offered as Node CPU busy", () => {
    const r = findPanels(buildFinderIndex(KIND), "node cpu seconds");
    expect(r[0]).toMatchObject({ title: "Node CPU busy", unit: "percentunit" });
    expect(r[0].expr).toBe('1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]))');
    expect(r.filter((c) => /^sum\(rate\(node_cpu_seconds_total/.test(c.expr))).toEqual([]);
  });

  it("without a mode label node cpu seconds is not offered at all", () => {
    const r = findPanels(buildFinderIndex(catalog([counter("node_cpu_seconds_total", ["cpu"])], [])), "node cpu");
    expect(r).toEqual([]);
  });

  it("legends name the grouping labels or the title, never the query", () => {
    for (const c of findPanels(buildFinderIndex(KIND), "cpu requests restarts")) {
      expect(c.legend).not.toContain("rate(");
      expect(c.legend).toBe(c.legend.includes("{{") ? c.legend : c.title);
    }
    const [top] = findPanels(buildFinderIndex(CAT), "requests");
    expect(top.legend).toBe(top.title === "Request rate" ? "{{route}}" : top.title);
  });

  it("disk full finds the node filesystem metric (M20 R18)", () => {
    const node = buildFinderIndex(catalog([gauge("node_filesystem_avail_bytes", ["instance", "mountpoint"], 8)]));
    expect(findPanels(node, "disk full")[0]?.expr).toContain("node_filesystem_avail_bytes");
  });

  it("network metrics keep their series: they carry no container label (M20)", () => {
    const bare = buildFinderIndex(catalog([counter("container_network_receive_bytes_total", [], 0)]));
    expect(findPanels(bare, "network by namespace")[0]?.expr).toBe(
      "sum by (namespace) (rate(container_network_receive_bytes_total[$__rate_interval]))");
  });

  it("by namespace and per node work when the source listed no series (M20 R3)", () => {
    const bare = buildFinderIndex(catalog([
      gauge("container_memory_cache", [], 0), gauge("container_memory_working_set_bytes", [], 0),
      counter("container_cpu_usage_seconds_total", [], 0),
    ]));
    const [memory] = findPanels(bare, "memory by namespace");
    expect(memory.expr).toBe('sum by (namespace) (container_memory_working_set_bytes{container!=""})');
    const [cpu] = findPanels(bare, "cpu per node");
    expect(cpu.expr).toBe('sum by (instance) (rate(container_cpu_usage_seconds_total{container!=""}[$__rate_interval]))');
  });
});
