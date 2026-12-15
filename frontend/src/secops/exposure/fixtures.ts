import type { EntryPoint, ExposureApi, FixFirstApi } from "./api";

const loaded = { loaded_at: new Date().toISOString(), kev_date: "2026-12-15", epss_date: "2026-12-15", error: null };
export const fixFirst: FixFirstApi = {
  exploit_data: loaded,
  items: [
    { id: "f1", severity: "critical", title: "Known exploited vulnerability reachable from the internet", repo: null, place: "prod-eu, payments/payments-api", path: "", line: null, fixable: true, rank: 1, why: ["internet_facing", "known_exploited", "epss"], epss: 0.94 },
    { id: "f2", severity: "critical", title: "SSH open to the whole internet", repo: null, place: "AWS prod, sg-0a1", path: "", line: null, fixable: false, rank: 3, why: ["internet_facing", "admin_port"], epss: null },
  ],
};
export const entry = (over: Partial<EntryPoint>): EntryPoint => ({
  id: "e1", address: "payments.acme.io", port: 443, kind: "ingress", reach: "internet", sources: ["repo", "live"], place: { kind: "cluster", id: "c1", name: "prod-eu" },
  repo_file: { repo_id: "r1", path: "k8s/ingress.yaml", line: 12 }, behind: [{ workload: "payments-api", namespace: "payments", image: "ghcr.io/acme/payments-api:4.8.2", image_id: "i1" }],
  worst: { vuln_id: "CVE-2021-44228", severity: "critical", kev: true, epss: 0.94 }, rank: 1, public: null, finding_ids: ["f1"], ...over,
});
export const exposure: ExposureApi = {
  exploit_data: loaded,
  sources: { repos: { read: 3, not_checked: [] }, clusters: [{ id: "c1", name: "prod-eu", read: true, reason: null }], clouds: [{ id: "a1", name: "aws-prod", read: true, reason: null }, { id: "a2", name: "azure-main", read: false, reason: "no access" }] },
  entry_points: [
    entry({ id: "e9", address: "www.acme.io", worst: null, rank: null, behind: [], finding_ids: [] }),
    entry({ id: "e2", address: "0.0.0.0/0", port: 22, kind: "security_group", sources: ["cloud"], place: { kind: "cloud", id: "a1", name: "aws-prod" }, repo_file: null, behind: [], worst: null, rank: 3, finding_ids: [] }),
    entry({}),
  ],
};
