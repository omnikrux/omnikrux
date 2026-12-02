import { describe, expect, it } from "vitest";
import { broadSelector } from "./broadQuery";

describe("a selector without a metric name", () => {
  it("is broad when no metric is named, by name or by an exact __name__", () => {
    for (const text of [
      '{__name__=~"apiserver_request_duration_seconds_bucket|container_.*"}',
      '{job="api"}',
      'sum(rate({__name__=~"a.*"}[5m]))',
      '{__name__!="up"}',
      "{",
      'up + {job="x"}',
      'up{job="a"} or {job="b"}',
      'up or {__name__=~".+"}',
      'up > bool {job="x"}',
    ]) expect(broadSelector(text), text).toBe(true);
  });

  it("is not broad when every selector names its metric", () => {
    for (const text of [
      "up",
      'up{job="api"}',
      'sum(rate(container_cpu_usage_seconds_total {namespace="a"}[5m]))',
      '{__name__="up", job="x"}',
      'up{path="{x}"}',
      'up # {job="x"}',
      'label_replace(up, "a", "{b}", "c", "d")',
      "rate(x[${__rate_interval}])",
      '{"up", job="a"}',
      'up or down{job="b"}',
      "",
    ]) expect(broadSelector(text), text).toBe(false);
  });
});
