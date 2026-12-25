import { expect, it } from "vitest";
import { parseHash, podHash } from "./route";
import { podCpuExpr, podExploreHash } from "./podExplore";

const web = { cluster: "c1", namespace: "payments", name: "web-1", uid: "u-1" };

it("a pod's link opens Explore with its CPU query and the pod, and the address reads back", () => {
  expect(parseHash(podExploreHash(web))).toEqual({ app: "monitoring", tab: "explore", query: {
    expr: 'sum by (cluster, container) (rate(container_cpu_usage_seconds_total{namespace="payments",pod="web-1",container!=""}[5m]))',
    cluster: "c1", namespace: "payments", pod: "web-1", uid: "u-1",
  } });
});

it("the way back opens that pod in its cluster", () => {
  expect(parseHash(podHash(web))).toEqual({ legacyKind: "pods", select: { cluster: "c1", namespace: "payments", name: "web-1", uid: "u-1" } });
});

it("drops an address whose pod part does not read", () => {
  const target = parseHash("#/monitoring/explore?expr=up&cluster=c1&namespace=a%22b&pod=web-1");
  expect(target).toEqual({ app: "monitoring", tab: "explore", query: { expr: "up" } });
});

it("escapes quotes, backslashes and line breaks in the label values", () => {
  const expr = podCpuExpr({ cluster: "c1", namespace: 'a"b', name: "c\\d\ne" });
  expect(expr).toContain('namespace="a\\"b"');
  expect(expr).toContain('pod="c\\\\d\\ne"');
});
