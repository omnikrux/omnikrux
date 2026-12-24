import type { Gap } from "../design/Coverage";
import type { ClustersApi } from "./clusters/api";
import type { ExposureApi } from "./exposure/api";
import type { IdentityPlace } from "./identity/api";
import { useRef } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, getJson, patchJson, postJson } from "../api/http";
import type { ConnectionView, Counts, Finding, Found, FindingDetail, RepoScore, ScanView, Severity } from "./model";

// The shapes /api/secops answers with (backend/omnikrux/secops/router.py), and the mapping into what the screens take.
export type Kind = "github" | "gitlab" | "azure";
interface ScanApi { id: string; connection_id: string; state: "running" | "waiting" | "done" | "failed"; finished_at: string | null; resume_at: string | null; repos_total: number; repos_done: number; error: string | null }
export interface ConnApi { id: string; kind: Kind; name: string; base_url: string | null; mode: "all" | "chosen"; chosen: string[]; excluded: string[]; version?: string; scan: ScanApi | null }
interface RepoApi { id: string; connection_id: string; full_name: string; state: string; note: string | null; score: number | null; open: Counts | null; unread?: "never" | "nothing" | "unreadable" | null }
interface FindingApi { due?: string | null; id: string; area?: string; owner?: string | null; names_hidden?: boolean; accept_until?: string | null; closed_at?: string | null; severity: Severity; title: string; repo: { full_name: string; url?: string; default_branch?: string } | null; path: string; line: number | null; place?: string; target?: { image?: string; source?: string; cluster?: string; fix_repo?: string | null; rule?: string; also?: { tool: string; rule: string; severity: Severity } | null; source_url?: string }; status: string; first_seen: string | null; fixable: boolean }
interface FullApi extends FindingApi { owner_id?: string | null; owner_by?: string | null; found?: Found; accept_reason?: string | null; accept_until?: string | null; accepted_by?: string | null; why: string; evidence: string; steps: string; edits: { path: string; old: string; new: string }[]; fix: { id: string; status: string; number: string | null; url: string | null } | null }
interface FixPlan { id: string; can_write: boolean }

export const PLATFORM: Record<Kind, string> = { github: "GitHub", gitlab: "GitLab", azure: "Azure DevOps" };
const READS: Record<Kind, string> = { github: "GitHub Actions, Jenkinsfile, Dockerfile", gitlab: "GitLab CI, Jenkinsfile, Dockerfile", azure: "Azure Pipelines, Jenkinsfile, Dockerfile" };
export const KEY = ["secops"];

export const useConnections = () => useQuery({ queryKey: [...KEY, "connections"], queryFn: () => getJson<{ connections: ConnApi[] }>("/api/secops/connections"), select: d => d.connections, refetchInterval: 4000 });
// Whether Scan now has something to read, and the scan of clusters, images and clouds, which belongs to no connection.
export const useScanState = () => useQuery({ queryKey: [...KEY, "scans"], queryFn: () => getJson<{ can_scan: boolean; live: ScanApi | null }>("/api/secops/scans"), refetchInterval: q => (q.state.data?.live?.state === "running" ? 4000 : 60000) });
// Only Chosen connections need their repo list, to tick from.
export const useConnectionRepos = (conns: ConnApi[]) => useQueries({ queries: conns.map(c => ({ queryKey: [...KEY, "conn-repos", c.id], enabled: c.mode === "chosen", queryFn: () => getJson<{ repos: RepoApi[] }>(`/api/secops/connections/${encodeURIComponent(c.id)}/repos`), select: (d: { repos: RepoApi[] }) => d.repos, refetchInterval: 4000 })) });
// A page that failed to load asks again by itself, so it never sticks on the error.
const retry = (q: { state: { status: string } }) => (q.state.status === "error" ? 8000 : false);
// Only a running scan changes things by itself, so only then do these poll.
export const useRepos = (poll: boolean) => useQuery({ queryKey: [...KEY, "repos"], queryFn: () => getJson<{ repos: RepoApi[] }>("/api/secops/repos"), select: d => d.repos, refetchInterval: q => (poll ? 4000 : retry(q)) });
export const useFindings = (status: string, poll: boolean) => useQuery({ queryKey: [...KEY, "findings", status], queryFn: () => getJson<{ findings: FindingApi[]; truncated: boolean; partial?: unknown[] }>(`/api/secops/findings?status=${status}`), refetchInterval: q => (poll ? 4000 : retry(q)) });
export const useFinding = (id: string) => useQuery({ queryKey: [...KEY, "finding", id], queryFn: () => getJson<FullApi>(`/api/secops/findings/${encodeURIComponent(id)}`), refetchInterval: retry });

/** Every write refreshes everything Security shows. */
export function useWrite<A>(run: (a: A) => Promise<unknown>, refresh = true) {
  const qc = useQueryClient();
  const flight = useRef<{ key: string; call: Promise<unknown> } | null>(null); // the same press twice in one moment joins the call that is running
  const once = (a: A) => {
    const key = JSON.stringify(a ?? null);
    if (flight.current?.key === key) return flight.current.call;
    const call = run(a).finally(() => { if (flight.current?.call === call) flight.current = null; });
    flight.current = { key, call };
    return call;
  };
  return useMutation({ mutationFn: once, onSettled: refresh ? () => qc.invalidateQueries({ queryKey: KEY }) : undefined });
}
export const useScan = () => useWrite(() => postJson("/api/secops/scans", {}));
export const useAddConnection = () => useWrite((b: { kind: Kind; name: string; base_url?: string; token: string; mode: "all" | "chosen" }) => postJson("/api/secops/connections", b));
export const useChangeConnection = () => useWrite(({ id, ...b }: { id: string; name?: string; token?: string; mode?: "all" | "chosen"; excluded?: string[]; chosen?: string[]; version?: string }) => patchJson(`/api/secops/connections/${encodeURIComponent(id)}`, b));
export const useRemoveConnection = () => useWrite((id: string) => deleteEmpty(`/api/secops/connections/${encodeURIComponent(id)}`));
export const useAccept = () => useWrite(({ id, reason, until }: { id: string; reason: string; until: string }) => postJson(`/api/secops/findings/${encodeURIComponent(id)}/accept`, { reason, until }));
export const useOwner = () => useWrite(({ id, ...body }: { id: string; owner_id?: string | null; due: string | null }) => patchJson(`/api/secops/findings/${encodeURIComponent(id)}`, body));
export const useReopen = () => useWrite((id: string) => postJson(`/api/secops/findings/${encodeURIComponent(id)}/reopen`));
/** Plan, then apply: the plan reads the real files, apply writes the audit record and opens the PR. */
export const useOpenFix = () => useWrite(async (findingId: string) => {
  const plan = await postJson<FixPlan>(`/api/secops/findings/${encodeURIComponent(findingId)}/fixes`);
  if (!plan.can_write) throw new Error("The connection's token cannot open pull requests in this repo. Give it write access to the repo's contents and pull requests, then try again.");
  return postJson(`/api/secops/fixes/${encodeURIComponent(plan.id)}/apply`);
});

const DAY = 864e5;
export function openFor(since: string | null, now: number): string {
  if (!since) return "-";
  const d = Math.floor((now - Date.parse(since)) / DAY);
  return d < 1 ? "Today" : d === 1 ? "1 day" : `${d} days`;
}
/** A live place starts with the cluster's id: show its name. */
export const placeName = (place: string, names: Map<string, string>) => place.replace(/^[^/]+/, x => names.get(x) ?? x);
/** What a finding is about: the repo, the image, or the place in a cluster or cloud. */
export const subject = (f: Pick<FindingApi, "repo" | "path"> & { place?: string; target?: { image?: string } }, names = new Map<string, string>()) =>
  f.repo?.full_name ?? (f.target?.image || placeName(f.place ?? "", names) || (f.path ? "(repo gone)" : ""));
/** Inside the repo or cluster: the file and line, or the namespace and workload. */
const spotOf = (f: FindingApi) => (f.path ? (f.line ? `${f.path}:${f.line}` : f.path) : f.target?.image ? "" : (f.place ?? "").split("/").slice(-3).join("/"));
export const toFinding = (f: FindingApi, now: number, names?: Map<string, string>): Finding => ({
  id: f.id, severity: f.severity, title: f.title, repo: subject(f, names), path: f.path, line: f.line,
  status: f.status, openFor: openFor(f.first_seen, now), area: f.area, owner: f.owner ?? null, due: f.due ?? null, namesHidden: !!f.names_hidden,
  spot: spotOf(f), also: f.target?.also ?? null, ends: (f.status === "accepted" ? f.accept_until : f.closed_at) ?? null,
});
/** The file and line where the platform shows them: https only, built from the repo's own address. */
export function sourceUrl(f: Pick<FindingApi, "repo" | "path" | "line">, platform: string): string | null {
  const base = f.repo?.url?.replace(/\/$/, ""), branch = f.repo?.default_branch;
  if (!base || !branch || !f.path || !/^https:\/\//.test(base)) return null;
  const enc = (p: string) => p.split("/").map(encodeURIComponent).join("/");
  if (platform === "GitHub") return `${base}/blob/${enc(branch)}/${enc(f.path)}${f.line ? `#L${f.line}` : ""}`;
  if (platform === "GitLab") return `${base}/-/blob/${enc(branch)}/${enc(f.path)}${f.line ? `#L${f.line}` : ""}`;
  if (platform === "Azure DevOps") return `${base}?path=/${enc(f.path)}&version=GB${encodeURIComponent(branch)}${f.line ? `&line=${f.line}` : ""}`;
  return null;
}
export function toDetail(f: FullApi, platform: string, repoScore: number | null, now: number, names?: Map<string, string>): FindingDetail {
  const fix = f.fix && f.fix.status === "open" && f.fix.url ? { number: f.fix.number ?? "", url: f.fix.url } : null;
  return { ...toFinding(f, now, names), platform, why: f.why, evidence: names ? placeName(f.evidence, names) : f.evidence, edits: f.edits, steps: f.steps, repoScore, fixPr: fix, due: f.due ?? null, sourceUrl: sourceUrl(f, platform),
    accepted: f.status === "accepted" ? { reason: f.accept_reason ?? "", until: f.accept_until ?? "", by: f.accepted_by ?? "" } : null, owner: f.owner ?? null, ownerId: f.owner_id ?? null, ownerBy: f.owner_by ?? null, found: f.found ?? null, namesHidden: !!f.names_hidden };
}
export function toRepo(r: RepoApi, conns: ConnApi[]): RepoScore {
  const c = conns.find(x => x.id === r.connection_id);
  return { id: r.id, name: r.full_name, platform: c ? PLATFORM[c.kind] : "", score: r.score, partly: r.state === "partly", unread: r.unread ?? null, counts: r.open ?? { critical: 0, high: 0, medium: 0, low: 0 } };
}
/** What the Overview's numbers rest on: every repo, connected platform and cluster, and the ones not read. */
interface OtherSources {
  places?: IdentityPlace[]; exposure?: ExposureApi["sources"];
  images?: { connection_id: string; field: string; need: string }[]; down?: Gap[];
}
// Checks OmniKrux never does (the Identity page says so): they do not make a place partly read here.
const BY_DESIGN = new Set(["sso_mfa", "token_use"]);
const full = (p: { read: boolean; not_checked: { check: string }[] }) => p.read && p.not_checked.every(n => BY_DESIGN.has(n.check));
export function overviewSources(repos: RepoApi[], conns: ConnApi[], clusters: ClustersApi["clusters"], other: OtherSources = {}) {
  const { places = [], exposure, images = [], down = [] } = other;
  const gaps: Gap[] = [];
  for (const r of repos) {
    if (r.state === "checked") continue;
    gaps.push({ name: r.full_name, why: r.note, href: "#/secops/repos",
      kind: r.state === "partly" ? "partly" : r.state === "error" ? "failed" : "never" });
  }
  // A platform whose scan failed, or that has no repo yet and never finished one, is a source of its own.
  const platforms = conns.filter(c => c.scan?.state === "failed" || (!c.scan?.finished_at && !repos.some(r => r.connection_id === c.id)));
  for (const c of platforms)
    gaps.push({ name: c.name, why: c.scan?.error, href: "#/secops/connections", kind: c.scan?.state === "failed" ? "failed" : "never" });
  for (const c of clusters) {
    const notes = c.notes?.join(" ");
    if (c.read_at && !c.error && !notes) continue;
    gaps.push({ name: c.name, why: c.error ?? notes, href: "#/secops/clusters", kind: c.error ? "unreachable" : c.read_at ? "partly" : "never" });
  }
  for (const p of places) {
    if (full(p)) continue;
    gaps.push({ name: `Identity, ${p.name}`, why: p.reason ?? p.not_checked.find(n => !BY_DESIGN.has(n.check))?.reason, href: "#/secops/identity", kind: p.read ? "partly" : "failed" });
  }
  const entries = [...(exposure?.clusters ?? []), ...(exposure?.clouds ?? [])];
  for (const e of entries.filter(e => !e.read))
    gaps.push({ name: `Exposure, ${e.name}`, why: e.reason, href: "#/secops/exposure", kind: "failed" });
  for (const g of images)
    gaps.push({ name: `Images, ${conns.find(c => c.id === g.connection_id)?.name ?? clusters.find(c => g.need.startsWith(`${c.name}: `))?.name ?? (g.field === "cluster" ? "running images" : g.field)}`, why: g.need, href: "#/secops/images", kind: "partly" });
  gaps.push(...down);
  // Every unread place above is in the total; places read in full count once.
  const read = places.filter(full).length + entries.filter(e => e.read).length;
  const listed = repos.filter(r => r.state === "checked").length + clusters.filter(c => c.read_at && !c.error && !c.notes?.length).length;
  // Sources with at least one place read: a gap in one of them is "partly read", not "not read".
  const readIn = [repos.some(r => r.state === "checked" || r.state === "partly") && "Code", clusters.some(c => c.read_at && !c.error) && "Clusters", places.some(p => p.read) && "Identity", entries.some(e => e.read) && "Exposure"].filter(Boolean) as string[];
  return { total: gaps.length + read + listed, gaps, read: readIn };
}
export const toConnection = (c: ConnApi, repos: RepoApi[]): ConnectionView => ({
  id: c.id, platform: PLATFORM[c.kind], label: c.name, mode: c.mode, excludes: c.excluded,
  repos: repos.map(r => ({ name: r.full_name, chosen: c.chosen.includes(r.full_name) })), reads: READS[c.kind],
  error: c.scan?.state === "failed" ? c.scan.error ?? "The last scan failed." : null,
});
export function toScan(conns: ConnApi[], repos: number, live?: ScanApi | null): ScanView {
  const all = [...conns.map(c => c.scan), live].filter(Boolean) as ScanApi[];
  const run = all.filter(s => s.state === "running" || s.state === "waiting");
  if (run.length) return { state: "running", done: run.reduce((a, s) => a + s.repos_done, 0), total: run.reduce((a, s) => a + s.repos_total, 0) };
  const last = all.map(s => s.finished_at).filter(Boolean).sort().pop() ?? null;
  const bad = conns.find(c => c.scan?.state === "failed");
  return { state: "idle", last: last && new Date(last).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }), repos,
    failed: bad ? `${bad.name}: ${bad.scan!.error ?? "The last scan failed."}` : live?.state === "failed" ? live.error ?? "The last scan failed." : null };
}

