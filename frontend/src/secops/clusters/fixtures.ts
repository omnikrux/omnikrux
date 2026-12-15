import type { ClusterDetail, ClusterFinding, ClustersView, KyvSuggestion } from "./model";

const f = (id: string, over: Partial<ClusterFinding>): ClusterFinding => ({
  id, topic: "gitops", severity: "medium", title: "", source: "repo", place: "acme/platform-gitops", where: "", fixable: false, ...over,
});
export const findings: ClusterFinding[] = [
  f("a", { severity: "high", title: "Argo CD app is OutOfSync for 6 days", source: "live", place: "prod-eu", where: "argocd/Application/payments-api" }),
  f("b", { severity: "high", title: "Auto-sync with prune on a production app", where: "apps/prod-eu/ledger.yaml:18", fixable: true }),
  f("c", { severity: "medium", title: "Revision history is 0, no way back", where: "apps/staging/web.yaml:14", fixable: true }),
  f("d", { topic: "access", severity: "critical", title: "cluster-admin bound to a group of 14 people", source: "live", place: "prod-eu", where: "ClusterRoleBinding/eng-all-admin" }),
  f("e", { topic: "workloads", severity: "critical", title: "Privileged container", source: "live", place: "staging", where: "monitoring/DaemonSet/node-debug" }),
  f("g", { topic: "network", severity: "high", title: "Namespace has no NetworkPolicy", source: "live", place: "prod-eu", where: "payments/Namespace" }),
  f("h", { topic: "cis", severity: "medium", title: "CIS 5.2.5 allowPrivilegeEscalation not blocked", source: "live", place: "prod-eu", where: "cis-1.23 / 5.2.5" }),
  f("i", { topic: "secrets", severity: "high", title: "Certificate expires in 9 days", source: "live", place: "prod-eu", where: "ingress-nginx/Certificate/payments-tls" }),
];
const d = (why: string, over: Partial<ClusterDetail> = {}): ClusterDetail => ({ why, steps: [], edits: [], pr: null, ...over });
const details: Record<string, ClusterDetail> = {
  a: d("Live state differs from Git.", { steps: ["Revert the manual edit.", "Sync the app."] }),
  b: d("A deleted file in Git deletes the live resource.", { edits: [{ path: "apps/prod-eu/ledger.yaml", old: "prune: true", new: "prune: false" }] }),
  c: d("A failed rollout cannot be rolled back.", { pr: { number: "#12", url: "https://github.com/acme/platform-gitops/pull/12" }, edits: [{ path: "apps/staging/web.yaml", old: "revisionHistoryLimit: 0", new: "revisionHistoryLimit: 10" }] }),
  d: d("Every engineer can do anything in prod-eu.", { steps: ["Bind the group to view instead."] }),
  e: d("privileged: true gives the container the node's devices.", { steps: ["Delete the DaemonSet if the debug is over."] }),
  g: d("Any pod can reach payments pods.", { steps: ["Add a default deny policy."] }),
  h: d("4 workloads allow privilege escalation.", { steps: ["Set allowPrivilegeEscalation: false."] }),
  i: d("cert-manager failed to renew.", { steps: ["Check the Ingress challenge path."] }),
};
export const detail = (id: string): ClusterDetail | null => details[id] ?? null;
export const suggestions: KyvSuggestion[] = [
  { id: "disallow-privileged", name: "Disallow privileged containers", why: "Blocks privileged: true.", state: "off", stateWhere: null, pr: null, failing: [{ source: "live", where: "monitoring/DaemonSet/node-debug" }], note: null },
  { id: "disallow-hostpath", name: "Disallow hostPath", why: "Blocks hostPath volumes.", state: "off", stateWhere: null, pr: null, failing: [], note: null },
  { id: "require-digest", name: "Require image digest", why: "Blocks images set by tag.", state: "audit", stateWhere: "acme/platform-gitops: kyverno/require-digest.yaml", pr: null, failing: [{ source: "repo", where: "k8s/prod-eu/web/deployment.yaml:31" }, { source: "live", where: "payments/Deployment/ledger-worker" }], note: null },
  { id: "require-limits", name: "Require requests and limits", why: "Blocks pods with no CPU or memory limit.", state: "pr", stateWhere: null, pr: { number: "#14", url: "https://github.com/acme/platform-gitops/pull/14" }, failing: null, note: "Kyverno CLI is missing in this image." },
];
export const view: ClustersView = {
  clusters: ["prod-eu", "staging"], sources: "Read 2 clusters and 2 repos with Kubernetes files.", hasRepos: true,
  findings, gitopsNote: null, gaps: [{ name: "Cluster dev-1", reason: "The cluster did not answer" }],
  cis: [
    { cluster: "prod-eu", state: "read", standard: "CIS Kubernetes 1.23", read: "today 06:02", pass: 71, warn: 8, fail: 12 },
    { cluster: "staging", state: "off", note: "CIS benchmark not checked: Trivy Operator's compliance report is off. Turn it on in the Trivy Operator chart (`operator.clusterComplianceEnabled`)." },
  ],
  kyverno: { items: suggestions, clusterNote: "Target cluster prod-eu has no Kyverno. A policy takes effect once Kyverno runs there.", repos: ["acme/platform-gitops", "acme/infra-live"], defaultRepo: "acme/platform-gitops", defaultFolder: "kyverno", defaultKind: "ValidatingPolicy", kindNote: "" },
};
export const noCluster: ClustersView = { ...view, clusters: [], sources: "Read 0 clusters and 2 repos with Kubernetes files.", findings: findings.filter(x => x.source === "repo"), cis: [], gaps: [], kyverno: { ...view.kyverno, clusterNote: null } };
