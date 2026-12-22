import { expect, it } from "vitest";
import { parseHash } from "../../route";
import { podExploreHash } from "./exploreLink";

it("a pod's link opens Explore with its CPU query, and the address reads back as that query", () => {
  const target = parseHash(podExploreHash("payments", "web-1"));
  expect(target).toEqual({ app: "monitoring", tab: "explore", query: { expr: 'sum by (cluster, container) (rate(container_cpu_usage_seconds_total{namespace="payments",pod="web-1",container!=""}[5m]))' } });
});

it("escapes quotes, backslashes and line breaks in the label values", () => {
  const hash = podExploreHash('a"b', 'c\\d\ne');
  const expr = (parseHash(hash) as unknown as { query: { expr: string } }).query.expr;
  expect(expr).toContain('namespace="a\\"b"');
  expect(expr).toContain('pod="c\\\\d\\ne"');
});
