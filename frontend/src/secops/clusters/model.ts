import type { Severity } from "../model";
import type { Gap } from "../images/model";

// What the Clusters screens take as props. The API layer maps its answers into these; screens never fetch.
export type Topic = "gitops" | "access" | "workloads" | "network" | "cis" | "secrets";
export const TOPICS: [Topic, string][] = [
  ["gitops", "GitOps"], ["access", "Access"], ["workloads", "Workloads"], ["network", "Network"], ["cis", "CIS benchmark"], ["secrets", "Certs and secrets"],
];
export type Source = "live" | "repo";

export type ClusterFinding = {
  id: string; topic: Topic; severity: Severity; title: string; source: Source;
  place: string; // the cluster name, or the repo
  where: string; // namespace/kind/name, or path:line
  fixable: boolean;
};
/** What a row shows when opened; read from the full finding only then, the list does not carry it. */
export type ClusterDetail = { why: string; steps: string[]; edits: { path: string; old: string; new: string }[]; pr: { number: string; url: string } | null; error?: string };

/** One cluster's CIS report: counts only when the report was read, never zeros when it was not. */
export type CisCluster =
  | { cluster: string; state: "read"; standard: string; read: string; pass: number; warn: number | null; fail: number }
  | { cluster: string; state: "off" | "error"; note: string };

export type KyvResource = { source: Source; where: string };
export type KyvState = "off" | "on" | "audit" | "pr" | "merged";
export type KyvSuggestion = {
  id: string; name: string; why: string; state: KyvState;
  stateWhere: string | null; // where it is on, or the PR link text
  pr: { number: string; url: string } | null;
  failing: KyvResource[] | null; // null: the dry run did not happen
  note: string | null; // why the dry run did not happen
};
export type KyvView = { items: KyvSuggestion[]; clusterNote: string | null; repos: string[]; defaultRepo: string; defaultFolder: string; defaultKind: PolicyKind; kindNote: string };
export type PolicyKind = "ValidatingPolicy" | "ClusterPolicy";
export type TurnOnBody = { repo: string; folder: string; mode: "enforce" | "audit"; kind: PolicyKind };

export type ClustersView = {
  clusters: string[]; // names of connected clusters read
  sources: string; // the sources line, from the server
  hasRepos: boolean;
  findings: ClusterFinding[]; cis: CisCluster[];
  gitopsNote: string | null; // Argo CD or Flux not installed
  gaps: Gap[];
  kyverno: KyvView;
};
