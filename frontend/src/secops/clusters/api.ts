import { useQuery } from "@tanstack/react-query";
import { failure, getJson, postJson } from "../../api/http";
import { KEY, useWrite } from "../api";
import type { Severity } from "../model";
import type { ClusterDetail, ClusterFinding, ClustersView, CisCluster, KyvSuggestion, KyvView, PolicyKind, Source, Topic, TurnOnBody } from "./model";

// The shapes /api/secops/clusters answers with (backend/omnikrux/secops/clusterapi.py), and the mapping into what the screens take.
interface CisApi { state: "read" | "off" | "not_read"; sections: { section: string; pass: number; fail: number }[] }
interface ClusterApi { id: string; name: string; read_at: string | null; error: string | null; cis: CisApi; notes: string[] }
export interface ClustersApi { clusters: ClusterApi[]; no_cluster: string | null; sources: { clusters: number; repos: number; line: string } }
interface FailApi { kind: string; namespace: string; name: string; file: string; line: number | null }
interface PolicyApi {
  name: string; title: string; why: string; state: "on" | "audit" | "pr_open" | "pr_merged" | "off";
  where: { label: string; path?: string }[]; places: { kind: "cluster" | "repo"; failing: FailApi[] }[];
  pr: { number: number | string; url: string } | null;
}
export interface KyvApi { policies: PolicyApi[]; defaults: { repo_id: string | null; folder: string; kind: PolicyKind; note: string; repos: { id: string; full_name: string }[] } }
export interface FindingsApi {
  truncated?: boolean;
  findings: { id: string; check: string; severity: Severity; title: string; repo: { full_name: string } | null; place: string; path: string; line: number | null; fixable: boolean; target: { kind: string; source?: string; cluster?: string } }[];
}
interface FullApi { why: string; steps: string; edits: ClusterDetail["edits"]; fix: { status: string; number: string | number | null; url: string | null } | null }
interface GapApi { platform: string; field: string; need: string }

export const useClusters = () => useQuery({ queryKey: [...KEY, "clusters"], queryFn: () => getJson<ClustersApi>("/api/secops/clusters") });
export const useKyverno = () => useQuery({ queryKey: [...KEY, "kyverno"], queryFn: () => getJson<KyvApi>("/api/secops/clusters/kyverno") });
export const useClusterFindings = () => useQuery({ queryKey: [...KEY, "findings", "clusters"], queryFn: () => getJson<FindingsApi>("/api/secops/findings?area=clusters&status=open") });
export const useClusterGaps = () => useQuery({ queryKey: [...KEY, "not-checked"], queryFn: () => getJson<{ not_checked: GapApi[] }>("/api/secops/not-checked"), select: d => d.not_checked.filter(g => g.platform === "cluster") });
export const useDetail = (id: string | null) => useQuery({ queryKey: [...KEY, "finding", id], enabled: id !== null, queryFn: () => getJson<FullApi>(`/api/secops/findings/${encodeURIComponent(id!)}`) });
export const useTurnOn = () => useWrite((b: { policy: string; repo_id: string; folder: string; mode: "Enforce" | "Audit"; kind: PolicyKind }) => postJson("/api/secops/clusters/kyverno/turn-on", b));

const fail = (repo: string): never => { throw new Error(`The repo ${repo} is not connected any more. Close this and try again.`); };
const TOPIC_IDS = ["gitops", "access", "workloads", "network", "cis", "secrets"];
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "an unknown time");
const pr = (p: { number: string | number | null; url: string | null } | null) => (p?.url ? { number: `#${String(p.number ?? "").replace(/^#/, "")}`, url: p.url } : null);
const CIS_OFF = "CIS benchmark not checked: Trivy Operator's compliance report is off. Turn it on in the Trivy Operator chart (`operator.clusterComplianceEnabled`).";

export const shown = (f: { check: string }) => TOPIC_IDS.includes((f.check ?? "").split(".")[1]);
export function toFindings(d: FindingsApi, d2: ClustersApi): ClusterFinding[] {
  const names = new Map(d2.clusters.map(c => [c.id, c.name]));
  return d.findings.flatMap(f => {
    if (!shown(f)) return [];
    const topic = f.check.split(".")[1]; // a topic this screen has no tab for is never shown as another
    const live = f.target.source === "live";
    const source: Source = live ? "live" : "repo";
    return [{
      id: f.id, topic: topic as Topic, severity: f.severity, title: f.title, source, fixable: f.fixable,
      place: live ? names.get(f.target.cluster ?? "") ?? f.target.cluster ?? "cluster" : f.repo?.full_name ?? "(repo gone)",
      where: live ? f.place.replace(`${f.target.cluster}/`, "") : // the cluster is named beside it
         `${f.path}${f.line ? `:${f.line}` : ""}`,
    }];
  });
}
export const toDetail = (d: FullApi): ClusterDetail => ({
  why: d.why, steps: d.steps.split("\n").map(x => x.replace(/^\d+[.)]\s*/, "").trim()).filter(Boolean), edits: d.edits,
  pr: d.fix?.status === "open" ? pr(d.fix) : null,
});
/** What an opened row shows: the detail, the reason it could not be read, or nothing yet (still loading). */
export const detailFor = (open: string | null, id: string, q: { data?: FullApi; error: unknown }): ClusterDetail | null =>
  id !== open ? null : q.data ? toDetail(q.data) : q.error ? { why: "", steps: [], edits: [], pr: null, error: failure(q.error) } : null;
const cis = (c: ClusterApi): CisCluster => {
  if (c.cis.state === "read") {
    const sum = (k: "pass" | "fail") => c.cis.sections.reduce((n, x) => n + x[k], 0);
    return { cluster: c.name, state: "read", standard: "CIS Kubernetes benchmark", read: when(c.read_at), pass: sum("pass"), warn: null, fail: sum("fail") };
  }
  if (c.cis.state === "off") return { cluster: c.name, state: "off", note: c.notes.find(n => n.includes("CIS benchmark not checked"))?.replace(/^[^:]+: /, "") ?? CIS_OFF };
  return { cluster: c.name, state: "error", note: c.error ?? "The cluster was not read, so the CIS report was not checked." };
};
export function toKyverno(k: KyvApi, c: ClustersApi, note: string | null): KyvView {
  const items: KyvSuggestion[] = k.policies.map(p => ({
    id: p.name, name: p.title, why: p.why.replaceAll("`", ""), state: p.state === "pr_open" ? "pr" : p.state === "pr_merged" ? "merged" : p.state,
    stateWhere: p.state === "on" || p.state === "audit" ? p.where.map(w => (w.path ? `${w.label}: ${w.path}` : w.label)).join(", ") || null : null,
    pr: pr(p.pr), note: p.places.length ? null : note,
    failing: p.places.length ? p.places.flatMap(pl => pl.failing.map(r => ({ source: pl.kind === "cluster" ? "live" as const : "repo" as const, where: pl.kind === "repo" ? `${r.file}${r.line ? `:${r.line}` : ""}` : [r.namespace, r.kind, r.name].filter(Boolean).join("/") }))) : null,
  }));
  const repos = k.defaults.repos.map(r => r.full_name);
  return {
    items, repos, defaultRepo: k.defaults.repos.find(r => r.id === k.defaults.repo_id)?.full_name ?? repos[0] ?? "", defaultFolder: k.defaults.folder, defaultKind: k.defaults.kind, kindNote: k.defaults.note,
    clusterNote: c.clusters.flatMap(x => x.notes).find(n => /kyverno/i.test(n) && !n.includes("CIS benchmark")) ?? null,
  };
}
export function toClusters(c: ClustersApi, f: ClusterFinding[], k: KyvView, gaps: GapApi[]): ClustersView {
  return {
    clusters: c.no_cluster ? [] : c.clusters.map(x => x.name), sources: c.sources.line, hasRepos: c.sources.repos > 0, findings: f, cis: c.clusters.map(cis),
    gitopsNote: c.clusters.flatMap(x => x.notes).find(n => n.includes("Argo CD and Flux are not installed")) ?? null,
    gaps: gaps.filter(g => g.field === "clusters" || g.field === "kyverno").map(g => ({ name: g.field === "kyverno" ? "Kyverno" : "Cluster", reason: g.need })), kyverno: k,
  };
}
export const kyvGap = (gaps: GapApi[]) => gaps.find(g => g.field === "kyverno")?.need ?? null;
export const turnOnBody = (b: TurnOnBody, item: KyvSuggestion, k: KyvApi) => ({
  policy: item.id, repo_id: k.defaults.repos.find(r => r.full_name === b.repo)?.id ?? fail(b.repo), folder: b.folder, kind: b.kind, mode: b.mode === "enforce" ? "Enforce" as const : "Audit" as const,
});
