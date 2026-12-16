import { describe, expect, it } from "vitest";
import { toFinding } from "../api";
import { toClusters, toDetail, toFindings, toKyverno, turnOnBody, type ClustersApi, type FindingsApi, type KyvApi } from "./api";

const cl: ClustersApi = {
  clusters: [
    { id: "c1", name: "prod-eu", read_at: "2026-12-01T06:00:00Z", error: null, cis: { state: "read", sections: [{ section: "1.1", pass: 5, fail: 1 }, { section: "1.2", pass: 2, fail: 0 }] }, notes: ["Argo CD and Flux are not installed, so GitOps checks of the cluster did not run."] },
    { id: "c2", name: "staging", read_at: null, error: null, cis: { state: "off", sections: [] }, notes: [] },
  ],
  no_cluster: null, sources: { clusters: 2, repos: 1, line: "Read 2 clusters and 1 repo with Kubernetes files." },
};
const fs: FindingsApi = { findings: [
  { id: "1", check: "clusters.access.admin", severity: "high", title: "t", repo: null, place: "ns/Kind/n", path: "", line: null, fixable: false, target: { kind: "AppProject", source: "live", cluster: "c1" } },
  { id: "2", check: "clusters.gitops.prune", severity: "low", title: "u", repo: { full_name: "acme/g" }, place: "", path: "a.yaml", line: 3, fixable: true, target: { kind: "file" } },
  { id: "3", check: "clusters.other.x", severity: "low", title: "v", repo: null, place: "", path: "", line: null, fixable: false, target: { kind: "Deployment", source: "live" } },
] };
const kv: KyvApi = {
  defaults: { repo_id: "r1", folder: "kyverno", kind: "ValidatingPolicy", note: "", repos: [{ id: "r1", full_name: "acme/g" }] },
  policies: [
    { name: "p1", title: "P1", why: "w", state: "off", where: [], places: [{ kind: "cluster", failing: [{ kind: "Pod", namespace: "ns", name: "x", file: "", line: null }] }, { kind: "repo", failing: [{ kind: "Pod", namespace: "", name: "y", file: "k.yaml", line: 4 }] }], pr: null },
    { name: "p2", title: "P2", why: "w", state: "pr_open", where: [], places: [], pr: { number: 14, url: "https://github.com/acme/g/pull/14" } },
  ],
};

describe("clusters mapping", () => {
  it("maps live and repo findings by place and drops an unknown topic", () => {
    const f = toFindings(fs, cl);
    expect(f.map(x => [x.source, x.place, x.where])).toEqual([["live", "prod-eu", "ns/Kind/n"], ["repo", "acme/g", "a.yaml:3"]]);
  });
  it("sums CIS sections, keeps off as a note with the setting, and never zeros", () => {
    const v = toClusters(cl, [], toKyverno(kv, cl, null), []);
    expect(v.cis[0]).toMatchObject({ state: "read", pass: 7, fail: 1, warn: null });
    expect(v.cis[1]).toMatchObject({ state: "off" });
    expect((v.cis[1] as { note: string }).note).toContain("operator.clusterComplianceEnabled");
    expect(v.gitopsNote).toContain("Argo CD and Flux are not installed");
  });
  it("is empty of clusters when none is connected", () => {
    expect(toClusters({ ...cl, clusters: [], no_cluster: "No cluster connected" }, [], toKyverno(kv, cl, null), []).clusters).toEqual([]);
  });
  it("maps Kyverno: would-fail rows, not tried with the gap note, PR state, and the turn-on body", () => {
    const k = toKyverno(kv, cl, "Kyverno CLI is missing.");
    expect(k.items[0].failing).toEqual([{ source: "live", where: "ns/Pod/x" }, { source: "repo", where: "k.yaml:4" }]);
    expect(k.items[1]).toMatchObject({ state: "pr", failing: null, note: "Kyverno CLI is missing.", pr: { number: "#14" } });
    expect(k.defaultRepo).toBe("acme/g");
    expect(turnOnBody({ repo: "acme/g", folder: "kyverno", mode: "audit", kind: "ClusterPolicy" }, k.items[0], kv)).toEqual({ policy: "p1", repo_id: "r1", folder: "kyverno", kind: "ClusterPolicy", mode: "Audit" });
  });
  it("splits steps and drops a pull request that is not open", () => {
    expect(toDetail({ why: "w", steps: "1. a\n2. b", edits: [], fix: { status: "merged", number: "3", url: "https://x" } })).toMatchObject({ steps: ["a", "b"], pr: null });
  });
});

describe("what a finding is about", () => {
  const f = { id: "f", severity: "high" as const, title: "t", repo: null, path: "", line: null, status: "open", first_seen: null, fixable: false };
  it("names the image, or the cluster instead of its id", () => {
    const names = new Map([["c1", "prod-eu"]]);
    expect(toFinding({ ...f, place: "c1/ns/Kind/n", target: { source: "live" } }, 0, names).repo).toBe("prod-eu/ns/Kind/n");
    expect(toFinding({ ...f, place: "x", target: { image: "ghcr.io/acme/api" } }, 0, names).repo).toBe("ghcr.io/acme/api");
  });
});
