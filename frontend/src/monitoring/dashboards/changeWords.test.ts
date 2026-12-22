import { describe, expect, it } from "vitest";
import { changeWords, OTHER_CHANGED } from "./changeWords";
import type { DashboardSpec, PanelSpec, VariableSpec } from "./schema";

const panel = (id: string, title: string, over: Partial<PanelSpec> = {}): PanelSpec =>
  ({ id, title, description: "", type: "stat", layout: { x: 0, y: 0, w: 6, h: 4 }, queries: [], alert: null, options: { calc: "last", sparkline: false }, ...over }) as unknown as PanelSpec;
const variable = (name: string, over: Partial<VariableSpec> = {}): VariableSpec =>
  ({ name, label: name, type: "custom", query: "a,b", multi: false, includeAll: false, default: ["a"], ...over });
const dash = (over: Partial<DashboardSpec> = {}): DashboardSpec =>
  ({ schemaVersion: 1, title: "D", description: "", time: { from: "now-1h", to: "now" }, refresh: null, variables: [], panels: [], ...over });

describe("changeWords", () => {
  it("says nothing for the same dashboard", () => {
    expect(changeWords(dash({ panels: [panel("a", "A")] }), dash({ panels: [panel("a", "A")] }))).toEqual([]);
  });

  it("names every kind of change", () => {
    const before = dash({ panels: [panel("a", "Nodes"), panel("b", "CPU"), panel("c", "Mem"), panel("d", "Disk")], variables: [variable("tier"), variable("old")] });
    const alert = { name: "x" } as unknown as PanelSpec["alert"];
    const after = dash({
      title: "E", description: "d", time: { from: "now-6h", to: "now" }, refresh: "1m",
      variables: [variable("tier", { default: ["b"] }), variable("zone")],
      panels: [
        panel("a", "Nodes", { alert }),
        panel("c", "Mem", { layout: { x: 6, y: 0, w: 6, h: 4 } }),
        panel("d", "Disk", { layout: { x: 0, y: 4, w: 6, h: 4 } }),
        panel("e", "Net"),
      ],
    });
    expect(changeWords(before, after)).toEqual([
      "Title changed", "Description changed", "Time range changed", "Refresh changed",
      "Variable tier: default changed", "Variable zone added", "Variable old removed",
      "Panel Nodes: alert added", "Panel Net added", "Panel CPU removed", "2 panels moved",
    ]);
  });

  it("names queries, renames and alert removal on one panel, and other variable edits", () => {
    const alert = { name: "x" } as unknown as PanelSpec["alert"];
    const before = dash({ panels: [panel("a", "A", { alert })], variables: [variable("v")] });
    const after = dash({
      panels: [panel("a", "B", { alert: null, queries: [{ ref: "A", source: { id: "s", type: "prometheus" }, expr: "up", legend: "", hidden: false }] as never })],
      variables: [variable("v", { multi: true })],
    });
    expect(changeWords(before, after)).toEqual(["Variable v changed", "Panel A: renamed to B, queries changed, alert removed"]);
  });

  it("falls back to other settings for a change it has no words for", () => {
    expect(changeWords(dash({ panels: [panel("a", "A")] }), dash({ panels: [panel("a", "A"), ].reverse(), schemaVersion: 1, ...{ extra: 1 } } as never))).toEqual([OTHER_CHANGED]);
  });
});
