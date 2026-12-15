import type { CodeRow, ImageDetail, ImageRow, SearchView, SigningView } from "./model";

const z = { critical: 0, high: 0, medium: 0, low: 0 };
export const imageRows: ImageRow[] = [
  { id: "a", image: "ghcr.io/acme/payments-api:1.8.3", digest: "sha256:9f2c41ab7d03e6c8b15a", clusters: ["prod-eu-1", "staging"], registry: "GHCR", counts: { critical: 7, high: 19, medium: 31, low: 12 }, fixable: 41, sig: "ours_keyless", provenance: "SLSA build, acme/payments", scanned: "Today 06:14" },
  { id: "b", image: "docker.io/library/nginx:1.23.3", digest: "sha256:0d1f6a2e5c8b934e7f20", clusters: ["prod-eu-1"], registry: "Docker Hub", counts: { critical: 3, high: 14, medium: 22, low: 30 }, fixable: 40, sig: "unsigned", provenance: "None", scanned: "Today 06:16" },
  { id: "c", image: "harbor.acme.io/platform/batch-runner:0.9.2", digest: "sha256:61d9e4b2a07c35f8d1a3", clusters: ["staging"], registry: "Harbor", counts: null, fixable: 0, sig: "ours_key", provenance: "None", scanned: null },
  { id: "d", image: "ghcr.io/acme/web:3.13.0-rc1", digest: "sha256:d02a7c51e9b84f36a0d7", clusters: [], registry: "GHCR", counts: { ...z, high: 2, medium: 8, low: 5 }, fixable: 9, sig: "other", provenance: "None", scanned: "Today 06:18" },
];
export const imageDetail: ImageDetail = {
  ...imageRows[0], vulnTotal: 69, scanner: "Trivy Operator", sbomUrl: "/api/secops/images/sbom?id=a",
  vulns: [
    { id: "CVE-2023-38545", severity: "critical", package: "curl", installed: "8.3.0-r0", fixed: "8.4.0-r0" },
    { id: "CVE-2023-45853", severity: "critical", package: "zlib", installed: "1.2.13-r0", fixed: null },
    { id: "CVE-2023-0286", severity: "high", package: "openssl", installed: "3.0.7-r0", fixed: "3.0.8-r0" },
  ],
  runs: [{ cluster: "prod-eu-1", namespace: "payments", workload: "payments-api" }, { cluster: "staging", namespace: "payments", workload: "payments-api" }],
  signature: { signer: "https://github.com/acme/payments/.github/workflows/release.yml@refs/heads/main", issuer: "https://token.actions.githubusercontent.com", signedAt: "11 Dec 2026, 14:02 UTC", log: "Rekor entry 24296fb24b8ad77a", provenance: "SLSA provenance verified" },
  sigNote: "",
  fix: {
    findingId: "f1", title: "Newer tag payments-api:1.8.4 scanned: fixes 6 of 7 critical", note: "The one critical left has no fixed version yet.", steps: [], pr: null,
    edits: [{ repo: "acme/infra-live", path: "k8s/payments/deployment.yaml", old: "image: ghcr.io/acme/payments-api:1.8.3", new: "image: ghcr.io/acme/payments-api:1.8.4" }],
  },
};
export const noFixDetail: ImageDetail = {
  ...imageDetail, ...imageRows[1], vulns: [], vulnTotal: 0, runs: [], signature: null, sigNote: "No signature and no provenance were found in docker.io.",
  fix: { findingId: "f2", title: "No better tag was proven", note: "None of the 5 newest tags fixes all 3 critical.", edits: [], pr: null, steps: ["Pick nginx 1.27.3 on Debian 12.", "Change the image line, then roll out on staging first."] },
};
export const codeRows: CodeRow[] = [
  { id: "c1", kind: "dependency", severity: "high", title: "Prototype pollution in lodash", repo: "acme/web", path: "package-lock.json", line: null, check: "CVE-2021-23337", fix: "Update to 4.17.21", fixable: true },
  { id: "c2", kind: "secret", severity: "critical", title: "AWS access key in a file", repo: "acme/payments", path: "scripts/seed.sh", line: 14, check: "AKIA****************", fix: "Rotate the key, then remove it from the file", fixable: false },
  { id: "c3", kind: "config", severity: "high", title: "S3 bucket allows public read", repo: "acme/infra-live", path: "terraform/s3.tf", line: 41, check: "aws_s3_bucket_acl.assets", fix: "Set acl to private", fixable: false },
];
export const searchView: SearchView = {
  read: "3 clusters, 3 registries and 3 repos", notChecked: ["Cluster edge-2", "Registry ACR"],
  hits: [
    { kind: "cluster", where: "prod-eu-1 / payments / payments-api", detail: "ghcr.io/acme/payments-api:1.8.3", package: "openssl", version: "3.0.7-r0", imageId: "a" },
    { kind: "registry", where: "Harbor, platform", detail: "harbor.acme.io/platform/batch-runner:0.9.2", package: "openssl", version: "3.0.7-r0", imageId: "c" },
    { kind: "repo", where: "acme/payments", detail: "sbom/api.cdx.json", package: "openssl", version: "3.0.7", imageId: null },
  ],
};
export const signing: SigningView = {
  defaults: [{ issuer: "https://token.actions.githubusercontent.com", identity: "^https://github.com/acme/" }],
  identities: [{ issuer: "https://gitlab.com", identity: "^https://gitlab.com/acme-infra/" }],
  keys: [{ name: "release-key", pem: "-----BEGIN PUBLIC KEY-----\nMFkw...\n-----END PUBLIC KEY-----" }],
};
