import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { textLanguage } from "./languageHold";
import { chipFace, trailWords } from "./Trail";
import { clearTrail, normalizeQuery, pushTrail, readTrail, TRAIL_MAX, TRAIL_PREFIX, TRAIL_SHOWN } from "./trailStore";

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("trail", () => {
  it("the trail keeps twenty, moves repeats to the end and survives blocked storage", () => {
    expect(TRAIL_MAX).toBe(20);
    expect(TRAIL_SHOWN).toBe(8);
    expect(TRAIL_PREFIX).toBe("omnikrux.monitoring.explore.trail.");
    for (let i = 0; i < 25; i++) pushTrail("p1", { expr: `q${i}`, sourceId: "s1", at: i });
    let trail = readTrail("p1");
    expect(trail).toHaveLength(20);
    expect(trail[0].expr).toBe("q5");
    expect(trail[19].expr).toBe("q24");

    // A repeat (same text and source) moves to the end; the same text on another source is the same
    // entry too (Task 8: one chip per text), and the newest keeps its source.
    trail = pushTrail("p1", { expr: "q10", sourceId: "s1", at: 100 });
    expect(trail).toHaveLength(20);
    expect(trail.filter((e) => e.expr === "q10")).toHaveLength(1);
    expect(trail[19]).toEqual({ expr: "q10", sourceId: "s1", at: 100 });
    trail = pushTrail("p1", { expr: "q10", sourceId: "s2", at: 101 });
    expect(trail.filter((e) => e.expr === "q10").map((e) => e.sourceId)).toEqual(["s2"]);
    expect(readTrail("p1")).toEqual(trail);

    // Each project has its own trail.
    expect(readTrail("p2")).toEqual([]);

    // Damaged storage reads as nothing; entries that aren't entries are dropped.
    localStorage.setItem(`${TRAIL_PREFIX}p3`, "{not json");
    expect(readTrail("p3")).toEqual([]);
    localStorage.setItem(`${TRAIL_PREFIX}p4`, JSON.stringify([{ expr: "up", sourceId: "s1", at: 1 }, { expr: 3 }, null, "x"]));
    expect(readTrail("p4")).toEqual([{ expr: "up", sourceId: "s1", at: 1 }]);

    clearTrail("p1");
    expect(readTrail("p1")).toEqual([]);

    // Blocked storage: nothing throws, and a push still answers with the entry.
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("full", "QuotaExceededError"); });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new DOMException("denied", "SecurityError"); });
    expect(readTrail("p1")).toEqual([]);
    expect(pushTrail("p1", { expr: "up", sourceId: "s1", at: 5 })).toEqual([{ expr: "up", sourceId: "s1", at: 5 }]);
    expect(() => clearTrail("p1")).not.toThrow();
  });

  it("the trail keeps each query once", () => {
    pushTrail("p1", { expr: '{job="x"}', sourceId: "l1", at: 1 });
    pushTrail("p1", { expr: '{job="x"} ', sourceId: "l1", at: 2 });
    pushTrail("p1", { expr: 'up', sourceId: "s1", at: 3 });
    pushTrail("p1", { expr: '{job="x"}', sourceId: "l2", at: 4 });
    expect(readTrail("p1")).toEqual([
      { expr: "up", sourceId: "s1", at: 3 },
      { expr: '{job="x"}', sourceId: "l2", at: 4 },
    ]);
    // A trail stored before this rule is read with each query once, the newest copy kept.
    localStorage.setItem(`${TRAIL_PREFIX}p2`, JSON.stringify([
      { expr: "sum(up)", sourceId: "s1", at: 1 },
      { expr: "rate(x[5m])", sourceId: "s1", at: 2 },
      { expr: " sum( up )", sourceId: "s2", at: 3 },
      { expr: "sum(  up )", sourceId: "s3", at: 4 },
    ]));
    expect(readTrail("p2")).toEqual([
      { expr: "sum(up)", sourceId: "s1", at: 1 },
      { expr: "rate(x[5m])", sourceId: "s1", at: 2 },
      { expr: "sum(  up )", sourceId: "s3", at: 4 },
    ]);
  });

  it("queries compare by their text, spacing outside quotes aside", () => {
    expect(normalizeQuery("  sum  by (job)\n\t(rate(x[5m]))  ")).toBe("sum by (job) (rate(x[5m]))");
    expect(normalizeQuery('{app="a  b"}  |=  "x   y"')).toBe('{app="a  b"} |= "x   y"');
    expect(normalizeQuery('{a="q\\"  r"}   x')).toBe('{a="q\\"  r"} x');
    expect(normalizeQuery("`a   b`   c")).toBe("`a   b` c");
    expect(normalizeQuery("sum( up )")).not.toBe(normalizeQuery("sum(up)"));
  });
});

describe("trail chips", () => {
  it("a chip names its source, and says it when the source is another", () => {
    const entry = { expr: "rate(x[5m])", sourceId: "s3", at: 1 };
    expect(trailWords(entry, "Operator Prometheus", true)).toEqual({ text: "rate(x[5m])", title: "rate(x[5m]) · Operator Prometheus" });
    expect(trailWords(entry, "Operator Prometheus", false)).toEqual({ text: "rate(x[5m]) · Operator Prometheus", title: "rate(x[5m]) · Operator Prometheus" });
    // A long text is cut on the chip, never in its title.
    const long = { ...entry, expr: `sum(rate(${"a".repeat(60)}[5m]))` };
    expect(trailWords(long, "P", false).text).toMatch(/^sum\(rate\(a+… · P$/);
    expect(trailWords(long, "P", false).title).toBe(`${long.expr} · P`);
    // A source the project no longer links is named as such, by the name the trail kept if any.
    expect(trailWords(entry, "Old Prometheus", false, false)).toEqual({
      text: "rate(x[5m]) · Old Prometheus (not linked)", title: "rate(x[5m]) · Old Prometheus (not linked)",
    });
    expect(trailWords(entry, null, false, false)).toEqual({ text: "rate(x[5m]) · source not linked", title: "rate(x[5m]) · source not linked" });
  });

  it("the trail keeps the name and kind of the source a query ran on", () => {
    pushTrail("p1", { expr: "up", sourceId: "s1", at: 1, sourceName: "Prom", sourceType: "prometheus" });
    pushTrail("p1", { expr: "{a=\"b\"}", sourceId: "l1", at: 2 });
    expect(readTrail("p1")).toEqual([
      { expr: "up", sourceId: "s1", at: 1, sourceName: "Prom", sourceType: "prometheus" },
      { expr: "{a=\"b\"}", sourceId: "l1", at: 2 },
    ]);
    // A damaged kind is dropped, never trusted.
    localStorage.setItem(TRAIL_PREFIX + "p2", JSON.stringify([{ expr: "up", sourceId: "s1", at: 1, sourceName: 7, sourceType: "alertmanager" }]));
    expect(readTrail("p2")).toEqual([{ expr: "up", sourceId: "s1", at: 1 }]);
  });

  it("a text's language is read from it only when it can't be anything else", () => {
    expect(textLanguage("rate(http_requests_total[5m])")).toBe("PromQL");
    expect(textLanguage("up")).toBe("PromQL");
    expect(textLanguage('{app="api"} |= "error"')).toBe("LogQL");
    expect(textLanguage('sum(rate({app="api"} | json [5m]))')).toBe("LogQL");
    // A bare selector reads in both.
    expect(textLanguage('{app="api"}')).toBeNull();
    expect(textLanguage("")).toBeNull();
  });
});

describe("trail chip faces", () => {
  it("chips that look alike show where they differ, and builder entries say what was chosen", () => {
    const a = { expr: 'sum(rate(container_cpu_usage_seconds_total{namespace="monitoring"}[5m]))' };
    const b = { expr: 'sum(rate(container_cpu_usage_seconds_total{namespace="kube-system"}[5m]))' };
    expect(chipFace(a)).toBe(`${a.expr.slice(0, 38)}…`);
    expect(chipFace(a, [a, b])).toContain('namespace="monitoring"');
    expect(chipFace(b, [a, b])).toContain('namespace="kube-system"');
    expect(chipFace({ ...a, chips: { metric: "container_cpu_usage_seconds_total", stream: false, split: "pod", only: { namespace: "monitoring" } } }))
      .toBe("container_cpu_usa…ds_total · namespace=monitoring · by pod");
  });

  it("stored chips that don't read as chips are dropped, the entry kept", () => {
    localStorage.setItem(`${TRAIL_PREFIX}p1`, JSON.stringify([
      { expr: "up", sourceId: "s1", at: 1, chips: { metric: 5, stream: false, split: null, only: {} } },
      { expr: "down", sourceId: "s1", at: 2, chips: { metric: "down", stream: false, split: null, only: { job: "a" }, logs: '{job="a"}' } },
    ]));
    const [up, down] = readTrail("p1");
    expect(up.chips).toBeUndefined();
    expect(down.chips).toEqual({ metric: "down", stream: false, split: null, only: { job: "a" }, logs: '{job="a"}' });
  });
});
