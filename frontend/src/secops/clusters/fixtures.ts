import type { ClusterFinding, ClustersView, KyvSuggestion } from "./model";

const f = (id: string, over: Partial<ClusterFinding>): ClusterFinding => ({
  id, topic: "gitops", severity: "medium", title: "", source: "repo", place: "acme/platform-gitops", where: "", why: "", steps: [], edits: [], fixable: false, pr: null, ...over,
});
export const findings: ClusterFinding[] = [
  f("a", { severity: "high", title: "Argo CD app is OutOfSync for 6 days", source: "live", place: "prod-eu", where: "argocd/Application/payments-api", why: "Live state differs from Git.", steps: ["Revert the manual edit.", "Sync the app."] }),
  f("b", { severity: "high", title: "Auto-sync with prune on a production app", where: "apps/prod-eu/ledger.yaml:18", why: "A deleted file in Git deletes the live resource.", fixable: true,
    edits: [{ path: "apps/prod-eu/ledger.yaml", old: "prune: true", new: "prune: false" }] }),
  f("c", { severity: "medium", title: "Revision history is 0, no way back", where: "apps/staging/web.yaml:14", why: "A failed rollout cannot be rolled back.", fixable: true, pr: { number: "#12", url: "https://github.com/acme/platform-gitops/pull/12" },
    edits: [{ path: "apps/staging/web.yaml", old: "revisionHistoryLimit: 0", new: "revisionHistoryLimit: 10" }] }),
  f("d", { topic: "access", severity: "critical", title: "cluster-admin bound to a group of 14 people", source: "live", place: "prod-eu", where: "ClusterRoleBinding/eng-all-admin", why: "Every engineer can do anything in prod-eu.", steps: ["Bind the group to view instead."] }),
  f("e", { topic: "workloads", severity: "critical", title: "Privileged container", source: "live", place: "staging", where: "monitoring/DaemonSet/node-debug", why: "privileged: true gives the container the node's devices.", steps: ["Delete the DaemonSet if the debug is over."] }),
  f("g", { topic: "network", severity: "high", title: "Namespace has no NetworkPolicy", source: "live", place: "prod-eu", where: "payments/Namespace", why: "Any pod can reach payments pods.", steps: ["Add a default deny policy."] }),
  f("h", { topic: "cis", severity: "medium", title: "CIS 5.2.5 allowPrivilegeEscalation not blocked", source: "live", place: "prod-eu", where: "cis-1.23 / 5.2.5", why: "4 workloads allow privilege escalation.", steps: ["Set allowPrivilegeEscalation: false."] }),
  f("i", { topic: "secrets", severity: "high", title: "Certificate expires in 9 days", source: "live", place: "prod-eu", where: "ingress-nginx/Certificate/payments-tls", why: "cert-manager failed to renew.", steps: ["Check the Ingress challenge path."] }),
];
export const suggestions: KyvSuggestion[] = [
  { id: "disallow-privileged", name: "Disallow privileged containers", why: "Blocks privileged: true.", state: "off", stateWhere: null, pr: null, failing: [{ source: "live", where: "monitoring/DaemonSet/node-debug" }], note: null },
  { id: "disallow-hostpath", name: "Disallow hostPath", why: "Blocks hostPath volumes.", state: "off", stateWhere: null, pr: null, failing: [], note: null },
  { id: "require-digest", name: "Require image digest", why: "Blocks images set by tag.", state: "audit", stateWhere: "acme/platform-gitops: kyverno/require-digest.yaml", pr: null, failing: [{ source: "repo", where: "k8s/prod-eu/web/deployment.yaml:31" }, { source: "live", where: "payments/Deployment/ledger-worker" }], note: null },
  { id: "require-limits", name: "Require requests and limits", why: "Blocks pods with no CPU or memory limit.", state: "pr", stateWhere: null, pr: { number: "#14", url: "https://github.com/acme/platform-gitops/pull/14" }, failing: null, note: "Kyverno CLI is missing in this image." },
];
export const view: ClustersView = {
  clusters: ["prod-eu", "staging"], clustersRead: "prod-eu, staging read through Kubernetes", reposRead: "2 repos read", hasRepos: true,
  findings, gitopsNote: null, gaps: [{ name: "Cluster dev-1", reason: "The cluster did not answer" }],
  cis: [
    { cluster: "prod-eu", state: "read", standard: "CIS Kubernetes 1.23", read: "today 06:02", pass: 71, warn: 8, fail: 12 },
    { cluster: "staging", state: "off", note: "Trivy Operator's CIS report is off. Set compliance.cron in the Trivy Operator values to turn it on." },
  ],
  kyverno: { items: suggestions, clusterNote: "Target cluster prod-eu has no Kyverno. A policy takes effect once Kyverno runs there.", repos: ["acme/platform-gitops", "acme/infra-live"], defaultRepo: "acme/platform-gitops", defaultFolder: "kyverno" },
};
export const noCluster: ClustersView = { ...view, clusters: [], clustersRead: "No cluster connected", findings: findings.filter(x => x.source === "repo"), cis: [], gaps: [], kyverno: { ...view.kyverno, clusterNote: null } };
