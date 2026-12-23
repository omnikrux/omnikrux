import { describe, expect, it } from "vitest";
import { ALL_APPS, ALL_BUT_ASSISTANT, APPS, PRESETS, chips, emptyChoice, plan, removalOrder, scopeWords, specs, type GrantRow } from "./model";

const names = { cluster: (id: string) => `name-${id}`, environment: (id: string) => `env-${id}` };
const grant = (id: string, app: string, scope: GrantRow["scope"] = null, role: GrantRow["role"] = "viewer"): GrantRow => ({ id, subject_kind: "group", subject: "eng", role, app, scope });

describe("access model", () => {
  it("merges a role on every app into one chip", () => {
    const held = Object.keys(APPS).map(app => grant(app, app));
    expect(chips(held)).toEqual([{ key: "all-viewer", role: "viewer", app: ALL_APPS, scope: null, ids: Object.keys(APPS) }]);
    expect(chips(held.slice(1))).toHaveLength(8);
  });

  it("offers the Assistant in all apps, and names a role held everywhere else without it", () => {
    expect(specs({ ...emptyChoice(ALL_APPS) }).map(s => s.app)).toContain("assistant");
    expect(PRESETS.filter(p => p.id !== "mail").every(p => p.grants.some(g => g.app === "assistant"))).toBe(true);
    expect(PRESETS.find(p => p.id === "mail")!.grants.map(g => g.role + ":" + g.app)).toEqual(["operator:email", "operator:calendar"]);
    const before = Object.keys(APPS).filter(app => app !== "assistant").map(app => grant(app, app));
    const [chip, ...rest] = chips(before);
    expect(rest).toEqual([]);
    expect(chip).toMatchObject({ app: ALL_BUT_ASSISTANT, ids: before.map(g => g.id) });
    expect(scopeWords(chip.app, null, names)).toBe("all apps except the OmniKrux assistant");
    expect(specs({ ...emptyChoice(ALL_BUT_ASSISTANT) }).map(s => s.app)).toEqual(before.map(g => g.app));
  });

  it("never widens 'only some namespaces' with none picked", () => {
    expect(specs({ ...emptyChoice(), clusters: ["a"], onlySome: true })).toEqual([]);
    expect(specs({ ...emptyChoice(), clusters: ["a"], onlySome: true, namespaces: ["pay"] })).toEqual([{ role: "viewer", app: "kubernetes", cluster: "a", namespace: "pay" }]);
    expect(specs({ ...emptyChoice(), clusters: ["a", "b"], onlySome: true, namespaces: ["pay"] }).map(s => s.namespace)).toEqual([undefined, undefined]);
  });

  it("adds what is new and removes only the edited grant", () => {
    const held = [grant("1", "kubernetes", { cluster: "a" }), grant("2", "monitoring")];
    expect(plan(held, ["1"], [{ role: "viewer", app: "kubernetes", cluster: "b" }])).toEqual({ add: [{ role: "viewer", app: "kubernetes", cluster: "b" }], remove: ["1"] });
    expect(plan(held, ["1"], [{ role: "viewer", app: "kubernetes", cluster: "a" }])).toEqual({ add: [], remove: [] });
    expect(plan(held, [], [{ role: "viewer", app: "monitoring" }])).toEqual({ add: [], remove: [] });
  });

  it("removes the hub's own grant last", () => {
    expect(removalOrder(["h", "k"], [grant("h", "omnikrux"), grant("k", "kubernetes")])).toEqual(["k", "h"]);
  });

  it("says the scope in words", () => {
    expect(scopeWords("kubernetes", { cluster: "a", namespace: "pay" }, names)).toBe("Kubernetes, name-a / pay");
    expect(scopeWords("kubernetes", null, names)).toBe("Kubernetes, all clusters");
    expect(scopeWords("infra", { environment: "e" }, names)).toBe("Cloud, env-e");
  });
});

describe("the invite choices", () => {
  it("say themselves in one short line, and name only installed apps in the full reach", () => {
    expect(PRESETS.every(p => p.words.length <= 60 && !/Kubernetes|Monitoring|Cloud/.test(p.words))).toBe(true);
    const change = PRESETS.find(p => p.id === "change")!;
    expect(change.reach(app => app === "kubernetes" || app === "monitoring")).toContain("Operator in Kubernetes and Monitoring");
    expect(change.reach(app => app === "kubernetes" || app === "monitoring")).not.toContain("Cloud");
    expect(change.reach(() => false)).toContain("Operator where changes are made");
  });
});
