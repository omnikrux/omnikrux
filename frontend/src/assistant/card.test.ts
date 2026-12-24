import { expect, it } from "vitest";
import { wherein } from "./Card";
import type { Draft } from "./api";

const d = (o: Partial<Draft>) => o as Draft;

it("a named target is said in words and its id is never shown", () => {
  expect(wherein(d({ target: { kind: "project", id: "3f4367b7e7a04bd1b3133c5f237c74b7", name: "M6 walkthrough dev" } })).on).toBe("project M6 walkthrough dev");
});

it("what owns a named target follows a comma", () => {
  expect(wherein(d({ target: { kind: "dashboard", id: "x1", name: "Failed Pods", project: "Payments" } })).on).toBe("dashboard Failed Pods, Payments");
});

it("a target without a name still lists its fields, and a cluster keeps its own wording", () => {
  expect(wherein(d({ target: { owner: "ops", repo: "api" } })).on).toBe("ops / api");
  expect(wherein(d({ cluster: { name: "dev" } as Draft["cluster"], object_kind: "Pod", target: { name: "web", namespace: "demo" } }))).toEqual({ on: "dev", what: "Pod web, namespace demo" });
});
