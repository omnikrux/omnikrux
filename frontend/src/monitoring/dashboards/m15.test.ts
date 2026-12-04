// M15: the textbox and custom variables, All values, `M` and `y` in time ranges, the new units,
// and that a dashboard stored before any of it still loads and renders the same queries.
import { describe, expect, it } from "vitest";
import { formatValue } from "../charts/units";
import { interpolate } from "./interpolate";
import { customOptions, emptyDashboard, UNITS, validateDashboard } from "./schema";
import { parseTimeExpr, timeProblem } from "./time";

const B = { stepSeconds: 30, rangeSeconds: 21600 };
const SRC = { type: "prometheus", id: null };

const withVariables = (variables: unknown[]) => ({ ...emptyDashboard("D"), variables });
const probs = (v: ReturnType<typeof validateDashboard>) => (v.ok ? [] : v.problems.map((p) => p.message));

describe("custom list", () => {
  it("reads values, `text : value` pairs and escaped commas", () => {
    expect(customOptions("a, b ,c")).toEqual([{ text: "a", value: "a" }, { text: "b", value: "b" }, { text: "c", value: "c" }]);
    expect(customOptions("Error : err, Warn : wrn")).toEqual([{ text: "Error", value: "err" }, { text: "Warn", value: "wrn" }]);
    expect(customOptions("a\\,b, c")).toEqual([{ text: "a,b", value: "a,b" }, { text: "c", value: "c" }]);
    expect(customOptions(" , ")).toEqual([]);
  });
});

describe("textbox and custom variables in the schema", () => {
  const textbox = { name: "query", label: "Search", type: "textbox", multi: false, includeAll: false, default: [] };
  const custom = { name: "level", label: "Level", type: "custom", query: "info,warn,error", multi: true, includeAll: true, default: "all" };

  it("accepts both, with no source, and keeps allValue and hidden only when set", () => {
    const v = validateDashboard(withVariables([textbox, { ...custom, allValue: ".*", hidden: true }]), "project");
    expect(probs(v)).toEqual([]);
    if (!v.ok) return;
    expect(v.spec.variables[0]).toEqual(textbox);
    expect(v.spec.variables[1]).toMatchObject({ allValue: ".*", hidden: true });
    expect("allValue" in v.spec.variables[0]).toBe(false);
  });

  it("refuses a textbox with a source or a custom list with none", () => {
    expect(validateDashboard(withVariables([{ ...textbox, source: SRC }]), "project").ok).toBe(false);
    expect(validateDashboard(withVariables([{ ...custom, query: "" }]), "project").ok).toBe(false);
  });

  it("refuses a type it doesn't know", () => {
    expect(validateDashboard(withVariables([{ ...textbox, type: "interval" }]), "project").ok).toBe(false);
  });
});

describe("All and empty values", () => {
  it("uses allValue raw, else .+ , else .* when the variable has no values", () => {
    expect(interpolate('{c=~"$c"}', { c: { multi: true, value: "all", allValue: ".*" } }, B)).toBe('{c=~".*"}');
    expect(interpolate('{c=~"$c"}', { c: { multi: true, value: "all" } }, B)).toBe('{c=~".+"}');
    expect(interpolate('{c=~"$c"}', { c: { multi: true, value: "all", noValues: true } }, B)).toBe('{c=~".*"}');
  });

  it("an empty textbox stays empty", () => {
    expect(interpolate('{app="x"} |~ "(?i)$q"', { q: { multi: false, value: [] } }, B)).toBe('{app="x"} |~ "(?i)"');
    expect(interpolate('{app="x"} |~ "(?i)$q"', { q: { multi: false, value: ["a.b"] } }, B)).toBe('{app="x"} |~ "(?i)a.b"');
  });
});

describe("months and years in a time range", () => {
  it("reads M and y", () => {
    expect(parseTimeExpr("now-1M", 100_000_000)).toBe(100_000_000 - 2_592_000);
    expect(parseTimeExpr("now-1y", 100_000_000)).toBe(100_000_000 - 31_536_000);
    expect(timeProblem("now-2M", "From")).toBeNull();
  });
});

describe("the new units", () => {
  it("lists and formats bps, pps, ops, iops, opm and rds", () => {
    for (const u of ["bps", "pps", "ops", "iops", "opm", "rds"]) expect(UNITS).toContain(u);
    expect(formatValue(1500, "bps", null)).toBe("1.5kb/s");
    expect(formatValue(1500, "pps", null)).toBe("1.5k pkt/s");
    expect(formatValue(12, "ops", null)).toBe("12 ops/s");
    expect(formatValue(12, "iops", null)).toBe("12 IOPS");
    expect(formatValue(12, "opm", null)).toBe("12 ops/min");
    expect(formatValue(12, "rds", null)).toBe("12 reads/s");
  });
});

describe("a dashboard stored before M15", () => {
  const old = {
    schemaVersion: 1,
    title: "Old",
    description: "",
    time: { from: "now-1h", to: "now" },
    refresh: null,
    variables: [{ name: "ns", label: "ns", type: "labelValues", source: SRC, labelName: "namespace", match: "", multi: true, includeAll: true, default: "all" }],
    panels: [],
  };

  it("loads unchanged, with no new fields added", () => {
    const v = validateDashboard(old, "project");
    expect(v).toEqual({ ok: true, spec: old });
  });

  it("renders the same query as before", () => {
    expect(interpolate('up{namespace=~"$ns"}', { ns: { multi: true, value: "all" } }, B)).toBe('up{namespace=~".+"}');
  });
});

describe("review fixes", () => {
  it("reads a long run of spaces in a custom list quickly", () => {
    expect(customOptions(" ".repeat(200_000) + "x")).toEqual([{ text: "x", value: "x" }]);
    expect(customOptions("A : a, B : b")).toEqual([{ text: "A", value: "a" }, { text: "B", value: "b" }]);
  });
});
