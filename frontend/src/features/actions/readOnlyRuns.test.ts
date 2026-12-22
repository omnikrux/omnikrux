import { describe, expect, it } from "vitest";
import { readOnlyRuns } from "./codemirrorKit";

const YAML = [
  "kind: Deployment",
  "metadata:",
  "  name: web",
  "  uid: abc",
  "  resourceVersion: '5'",
  "  generation: 1",
  "  creationTimestamp: 'now'",
  "  annotations:",
  "    a: b",
  "    kubectl.kubernetes.io/last-applied-configuration: '{\"x\":1",
  "",
  "      '",
  "    z: y",
  "spec:",
  "  replicas: 1",
  "",
].join("\n");

describe("readOnlyRuns", () => {
  it("finds the server's lines and the whole last-applied scalar, nothing else", () => {
    expect(readOnlyRuns(YAML)).toEqual([
      { from: 4, to: 7 },
      { from: 10, to: 12 },
    ]);
  });
  it("finds nothing in a plain document", () => {
    expect(readOnlyRuns("kind: ConfigMap\nmetadata:\n  name: c\n")).toEqual([]);
  });
  it("leaves a ConfigMap's own data keys alone", () => {
    expect(readOnlyRuns("kind: ConfigMap\nmetadata:\n  name: c\ndata:\n  generation: \"3\"\n  uid: x\n")).toEqual([]);
  });
});
