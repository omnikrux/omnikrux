import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, getJson, patchJson, postJson, putJson } from "../../api/http";
import { KEY, useWrite } from "../api";
import type { Counts, Severity } from "../model";
import type { CodeKind, CodeRow, FixView, Gap, ImageDetail, ImageRow, ImagesView, SearchView, SigDetail, SigningView, SigState, Vuln } from "./model";
import type { RegistryBody, RegistryEdit, RegistryKind } from "./RegistryForm";

// The shapes /api/secops answers with (backend/omnikrux/secops/api.py), and the mapping into what the screens take.
interface SigApi { state: string; signer: string; issuer: string; provenance: string | null; note: string }
interface FindingRef { id: string; status: string; title: string; due: string | null }
interface ImageApi {
  id: string; registry: string; repository: string; source: "running" | "registry" | "both"; tags: string[]; workloads: number;
  counts: Counts; fixable: number; worst: Severity | null; scanned: boolean; pending?: boolean; scanned_at: string | null; signature: SigApi;
  finding: FindingRef | null; proof: { tag: string; fixes: number } | null;
}
interface GapApi { connection_id: string; field: string; need: string }
interface ImagesApi { images: ImageApi[]; registries: number; not_checked: GapApi[]; trivy_db: string | null }
interface VulnApi { id: string; severity: Severity; package: string; installed: string; fixed: string | null; title: string }
interface DetailApi extends ImageApi {
  finding_full: { id: string; title: string; steps: string; edits: { path: string; old: string; new: string }[]; fix: { status: string; number: string | null; url: string | null } | null } | null;
  rows: { id: string; tag: string | null; digest: string | null; current: boolean; workloads: { cluster?: string; namespace?: string; workload?: string; more?: number }[]; signature: SigApi; vulns: VulnApi[] }[];
}
interface CodeApi { total?: number; findings: { id: string; check: string; severity: Severity; title: string; repo: { full_name: string } | null; path: string; line: number | null; fixable: boolean; target: { rule?: string; package?: string } }[]; not_checked: { repo: { full_name: string }; need: string }[] }
interface SearchApi { query: string; matches: { package: string; version: string; purl: string; in: { kind: "image" | "repo"; id: string; tag?: string | null; digest?: string | null; running?: boolean; full_name?: string; workloads?: { cluster?: string; namespace?: string; workload?: string; more?: number }[] } }[]; truncated: boolean }
export interface RegistryApi { id: string; kind: RegistryKind; name: string; base_url: string | null; username: string | null; mode: "all" | "chosen" }
interface SigningApi { version?: string; keys: { name: string; pem: string }[]; identities: { name: string; issuer: string; identity: string }[]; defaults: { issuer: string; identity: string }[] }

export const useImages = () => useQuery({ queryKey: [...KEY, "images"], queryFn: () => getJson<ImagesApi>("/api/secops/images") });
export const useImage = (id: string) => useQuery({ queryKey: [...KEY, "image", id], queryFn: () => getJson<DetailApi>(`/api/secops/images/detail?id=${encodeURIComponent(id)}`) });
export const useCode = () => useQuery({ queryKey: [...KEY, "code"], queryFn: () => getJson<CodeApi>("/api/secops/code") });
export const useSearch = (q: string) => useQuery({ queryKey: [...KEY, "search", q], enabled: q !== "", queryFn: () => getJson<SearchApi>(`/api/secops/search?q=${encodeURIComponent(q)}`) });
export const useRegistries = () => useQuery({ queryKey: [...KEY, "registries"], queryFn: () => getJson<{ registries: RegistryApi[] }>("/api/secops/registries"), select: d => d.registries });
export const useSigning = (enabled: boolean) => useQuery({ queryKey: [...KEY, "signing"], enabled, queryFn: () => getJson<SigningApi>("/api/secops/settings/signing") });

export const useAddRegistry = () => useWrite((b: RegistryBody) => postJson("/api/secops/registries", b));
export const useRemoveRegistry = () => useWrite((id: string) => deleteEmpty(`/api/secops/registries/${encodeURIComponent(id)}`));
export const useChangeRegistry = () => useWrite(({ id, ...b }: RegistryEdit & { id: string }) => patchJson(`/api/secops/registries/${encodeURIComponent(id)}`, b));
export const useSaveSigning = () => useWrite((b: Pick<SigningView, "identities" | "keys"> & { version?: string }) => putJson("/api/secops/settings/signing", b));

const SIG: SigState[] = ["ours_keyless", "ours_key", "other", "unsigned", "not_checked"];
const sigOf = (s: SigApi): SigState => (SIG.includes(s.state as SigState) ? (s.state as SigState) : "not_checked");
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : null);
const GAP: Record<string, string> = { registry: "Registry", image_scan: "Image scan", cluster: "Cluster", trivy_db: "Vulnerability database" };
const gaps = (g: GapApi[]): Gap[] => g.map(x => ({ name: GAP[x.field] ?? x.field, reason: x.need }));
const total = (c: Counts) => c.critical + c.high + c.medium + c.low;

/** An image with no finished scan (scanned false), or whose report is pending (S3a2), has no counts: never a clean row. */
export const toImageRow = (r: ImageApi): ImageRow => ({
  id: r.id, image: `${r.registry}/${r.repository}`, digest: r.tags.length ? r.tags.join(", ") : "no tag", workloads: r.workloads, registry: r.registry,
  counts: r.scanned && !r.pending ? r.counts : null, fixable: r.fixable, sig: sigOf(r.signature),
  provenance: r.signature.state === "not_checked" ? "Not checked" : r.signature.provenance ?? "None", scanned: r.scanned && !r.pending ? when(r.scanned_at) : null,
});
export function toImages(d: ImagesApi): ImagesView {
  const running = d.images.filter(i => i.source !== "registry").length;
  return {
    rows: d.images.map(toImageRow), hasSources: d.images.length > 0 || d.registries > 0,
    clustersRead: running ? `${running} running ${running === 1 ? "image was" : "images were"} read from the clusters' Trivy Operator reports.` : "No running image was found yet.",
    registriesRead: d.registries ? `${d.registries} ${d.registries === 1 ? "registry" : "registries"} connected.` : "No registry connected.",
    gaps: gaps(d.not_checked), databaseNote: d.trivy_db ? `Vulnerability database from ${when(d.trivy_db)}.` : null,
  };
}
export function toImageDetail(d: DetailApi): ImageDetail {
  const cur = d.rows.find(r => r.current);
  // Every running digest counts, as in the totals; the same CVE in the same package shows once.
  const seen = new Set<string>();
  const vulns: Vuln[] = d.rows.filter(r => r.current).flatMap(r => r.vulns).filter(v => { const k = `${v.id}|${v.package}|${v.installed}`; return !seen.has(k) && !!seen.add(k); })
    .map(v => ({ id: v.id, severity: v.severity, package: v.package, installed: v.installed, fixed: v.fixed }));
  const f = d.finding_full;
  const fix: FixView | null = f && {
    findingId: f.id, title: f.title, steps: f.steps ? [f.steps] : [], edits: f.edits.map(e => ({ repo: "", ...e })),
    note: d.proof ? `Tag ${d.proof.tag} was scanned and has ${d.proof.fixes} fewer critical or high findings.` : "",
    pr: f.fix?.status === "open" && f.fix.url ? { number: f.fix.number ?? "", url: f.fix.url } : null,
  };
  const sig = cur?.signature ?? d.signature;
  const signature: SigDetail | null = sigOf(sig) === "unsigned" || sigOf(sig) === "not_checked" ? null : { signer: sig.signer, issuer: sig.issuer, provenance: sig.provenance ?? "None" };
  return {
    ...toImageRow(d), digest: cur?.digest ? `${cur.tag ?? "no tag"}, ${cur.digest}` : d.tags.join(", "), vulnTotal: total(d.counts), vulns, fix, signature, sigNote: sig.note,
    runs: d.rows.flatMap(r => r.workloads.filter(w => w.cluster).map(w => ({ cluster: w.cluster!, namespace: w.namespace ?? "", workload: w.workload ?? "" }))),
    sbomUrl: `/api/secops/images/sbom?id=${encodeURIComponent(d.id)}`, scanner: "Trivy",
  };
}
const FIXES: Record<CodeKind, string> = { dependency: "Version bump in the lockfile", secret: "Revoke the secret, then remove it", config: "Change the setting" };
export const codeGaps = (d: CodeApi): string[] => d.not_checked.map(g => `${g.repo.full_name}: ${g.need}`);
/** A cut list is not a gap: the page counts gaps against repos, so this line travels apart. */
export const codeCut = (d: CodeApi): string | null =>
  d.total !== undefined && d.total > d.findings.length ? `Showing the first ${d.findings.length.toLocaleString("en-US")} of ${d.total.toLocaleString("en-US")} findings.` : null;
export const toCode = (d: CodeApi): CodeRow[] => d.findings.filter(f => f.check.replace("code.", "") in FIXES).map(f => {
  const kind = f.check.replace("code.", "") as CodeKind;
  return { id: f.id, kind, severity: f.severity, title: f.title, repo: f.repo?.full_name ?? "(repo gone)", path: f.path, line: f.line, check: f.target.rule ?? f.target.package ?? f.check, fix: f.fixable ? FIXES.dependency : kind === "dependency" ? "No fixed version yet" : FIXES[kind], fixable: f.fixable };
});
export function toSearch(d: SearchApi, notChecked: string[]): SearchView {
  return {
    read: "the scanned images and repos", notChecked: d.truncated ? [...notChecked, "matches past the first 1000"] : notChecked,
    hits: d.matches.map(m => m.in.kind === "repo"
      ? { kind: "repo" as const, where: m.in.full_name ?? m.in.id, detail: m.purl, package: m.package, version: m.version, imageId: null }
      : { kind: m.in.running ? "cluster" as const : "registry" as const, where: m.in.running ? runsAt(m.in.workloads ?? []) : "Registry only", detail: `${m.in.id}${m.in.tag ? `:${m.in.tag}` : ""}`, package: m.package, version: m.version, imageId: m.in.id }),
  };
}
/** Three workloads by name, then how many more: a row has to say where, not only that it runs. */
function runsAt(w: NonNullable<SearchApi["matches"][number]["in"]["workloads"]>) {
  const named = w.filter(x => x.cluster).map(x => [x.cluster, x.namespace, x.workload].filter(Boolean).join("/"));
  const more = named.slice(3).length + w.reduce((n, x) => n + (x.more ?? 0), 0);
  return named.length ? `${named.slice(0, 3).join(", ")}${more ? ` and ${more} more` : ""}` : "Runs in a cluster";
}
export const gapNames = (g: GapApi[]) => [...new Set(gaps(g).map(x => x.name))];
