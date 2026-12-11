import { describe, expect, it } from "vitest";
import { ALL_APPS, APPS, chips, emptyChoice, plan, removalOrder, scopeWords, specs, type GrantRow } from "./model";

const names = { cluster: (id: string) => `name-${id}`, environment: (id: string) => `env-${id}` };
const grant = (id: string, app: string, scope: GrantRow["scope"] = null, role: GrantRow["role"] = "viewer"): GrantRow => ({ id, subject_kind: "group", subject: "eng", role, app, scope });

describe("access model", () => {
  it("merges a role on every app into one chip", () => {
    const held = Object.keys(APPS).map(app => grant(app, app));
    expect(chips(held)).toEqual([{ key: "all-viewer", role: "viewer", app: ALL_APPS, scope: null, ids: Object.keys(APPS) }]);
    expect(chips(held.slice(1))).toHaveLength(5);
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
