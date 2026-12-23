import type { Counts, Severity } from "../model";

// What the Images, Code and search screens take as props. The API layer maps its answers into these.
export type SigState = "ours_keyless" | "ours_key" | "other" | "unsigned" | "not_checked";
export const SIGNATURE: Record<SigState, [string, string]> = {
  ours_keyless: ["success", "Signed by our pipeline"],
  ours_key: ["info", "Signed by added key"],
  other: ["warning", "Signed by someone else"],
  unsigned: ["danger", "Unsigned"],
  not_checked: ["plain", "Not checked"],
};

export type ImageRow = {
  id: string; image: string; digest: string; // image: registry/repository:tag
  workloads: number; registry: string; // workloads: how many run it; registry: where it is stored
  counts: Counts | null; fixable: number; // counts null: the scan is still running
  sig: SigState; provenance: string; scanned: string | null;
};
export type Gap = { name: string; reason: string };
export type ImagesView = { rows: ImageRow[]; clustersRead: string; registriesRead: string; gaps: Gap[]; hasSources: boolean; databaseNote: string | null };

export type Vuln = { id: string; severity: Severity; package: string; installed: string; fixed: string | null };
export type FixView = {
  findingId: string | null; title: string; note: string; steps: string[];
  edits: { repo: string; path: string; old: string; new: string }[]; pr: { number: string; url: string } | null;
};
export type SigDetail = { signer: string; issuer: string; provenance: string };
export type ImageDetail = ImageRow & {
  vulnTotal: number; vulns: Vuln[]; runs: { cluster: string; namespace: string; workload: string }[];
  fix: FixView | null; signature: SigDetail | null; sigNote: string; sbomUrl: string; scanner: string;
};

export type CodeKind = "dependency" | "secret" | "config";
export const CODE_KINDS: Record<CodeKind, [string, string]> = { dependency: ["Dependencies", "Lockfiles"], secret: ["Secrets", "Current files, masked"], config: ["Config mistakes", "Terraform, Helm, manifests"] };
export type CodeRow = { id: string; kind: CodeKind; severity: Severity; title: string; repo: string; path: string; line: number | null; check: string; fix: string; fixable: boolean };

export type Hit = { kind: "cluster" | "registry" | "repo"; where: string; detail: string; package: string; version: string; imageId: string | null };
export type SearchView = { hits: Hit[]; notChecked: string[]; read: string };

export type SigningView = {
  /** The list's stamp: sent back with a save so a change made meanwhile is noticed. */
  version?: string;
  defaults: { issuer: string; identity: string }[];
  identities: { name: string; issuer: string; identity: string }[];
  keys: { name: string; pem: string }[];
};
