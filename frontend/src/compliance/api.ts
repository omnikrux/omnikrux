import { useRef } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, fail, getJson, patchJson, postEmpty, postJson, putEmpty, putJson } from "../api/http";

export interface Control { id: string; area: string; title: string; guidance: string; iso: string[]; soc2: string[] }
export interface Library {
  frameworks: {
    iso27001: { title: string; items: Record<string, string> };
    soc2: { title: string; categories: Record<string, string>; items: Record<string, { category: string; title: string }> };
  };
  areas: Record<string, string>;
  controls: Control[];
}

export type Fix =
  // link: where the fix is made, when that is another app's screen
  | { kind: "task" | "switch"; steps: string[]; link?: { href: string; label: string } }
  | { kind: "apply"; steps: string[]; label: string; method: "PUT" | "POST"; path: string; body: unknown };
export interface Result {
  check: string; target: string | null; title: string; severity: "blocker" | "warning" | "task";
  status: "pass" | "fail" | "unread"; found: string; fix: Fix; controls: string[]; attest: boolean;
}
export interface Task { id: string; check: string; target: string | null; title: string; owner: string | null; owner_id: string | null; due: string | null; created_at: string; created_by: string; done_at: string | null; done_by: string | null; note: string | null; reminded_at: string | null; version: string }
export interface Risk { id: string; check: string; target: string | null; title: string; reason: string; owner: string; owner_id: string | null; expires: string; created_at: string; created_by: string; ended_at: string | null; ended_by: string | null; active: boolean }
export interface ScanRow { id: string; started_at: string; finished_at: string; started_by: string; unread: string | null; issues: number }
export interface Issue extends Result { task: Task | null; risk: Risk | null }
export interface Process {
  on: boolean | null; scan: ScanRow | null; open_blockers: number; issues: Issue[];
  passed: { check: string; title: string; found: string; controls: string[] }[]; tasks: Task[]; risks: Risk[]; scans: ScanRow[];
  control_tasks?: Task[]; // the open task of each control that was given to someone
}
export interface Evidence extends ScanRow { facts: { unread?: string; settings?: { id: string; title: string; value: unknown }[]; checks?: { id: string; title: string; value: unknown }[]; security?: SecurityRead; secops?: SecopsFact | null }; results: Result[] }

// What Security's evidence read gave the scan (secops/evidence.py): counts and ids only.
export interface SecopsArea { area: string; open: Record<"critical" | "high" | "medium" | "low", number>; overdue: number; last_scan_at: string | null }
export type Unread = "repos" | "clusters" | "identity" | "exposure" | "detections";
export interface SecopsSummary {
  generated_at: string; areas: SecopsArea[]; connections: number; scanned_repos: number; accepted: number;
  connections_stale?: number;
  unread?: Partial<Record<Unread, number>>; // absent in scans kept before it was sent
  siem: { sending: boolean; destinations: number; wazuh_linked: boolean; last_sent_at: string | null } | null;
  detections: { rules_on: number; rules_total: number; last_7_days: { critical: number; high: number }; critical_new_over_7_days: number; falco_clusters: number } | null;
}
export type SecopsFact = SecopsSummary | { error: string };

// What a scan kept of each cluster's security summary and of the Cloud grade (compliance/security.py).
export type Part<T> = { items: T[]; truncated: boolean; scanned?: number; error?: never } | { error: string } | null;
export interface Vuln { id: string; severity: string; package: string; installed: string; fixed: string | null; published: string | null }
interface Workload { namespace: string; workload: string; container: string | null; updated: string | null }
export interface VulnReport extends Workload { image: string | null; counts: Record<"critical" | "high" | "medium" | "low", number>; top: Vuln[] }
export interface AuditReport extends Workload { failed: { id: string; title: string; severity: string }[] }
export interface SecretReport extends Workload { image: string | null; secrets: { rule: string; title: string; severity: string; target: string }[] }
export interface Tls { namespace: string; name: string; certificate: string | null; subject?: string | null; issuer?: string | null; dns?: string[]; not_after?: string; error?: string }
export interface Managed { namespace: string; name: string; secret: string; ready: boolean; not_after: string | null; dns: string[] }
export interface SecretRow { namespace: string; name: string; type: string; created: string; service_account: string | null }
export type Trivy = { error: string } | { installed: false } | {
  installed: true; newest: string | null;
  vulnerabilities: { reports: number; critical: number; high: number; items: VulnReport[]; truncated: boolean } | { error: string };
  config: Part<AuditReport>; secrets: Part<SecretReport>;
};
export type ClusterRead = { name: string; error: string } | {
  name: string; read_at: string; trivy: Trivy;
  certificates: { tls: Part<Tls>; cert_manager: { installed: false } | { error: string } | { installed: true; items: Managed[]; truncated: boolean } };
  secrets: { count: number; credentials: number; items: SecretRow[]; truncated: boolean } | { error: string } | null;
};
export interface CloudFinding { rule: string; title: string; severity: string; resource: string; type: string; region: string | null; found_at: string }
export interface CloudAccount { id: string; name: string; provider: string; graded_at: string | null; updated_at: string | null; error: string | null; score: number | null; letter: string | null; open: number; findings: CloudFinding[] }
export interface SecurityRead { clusters: Record<string, ClusterRead>; cloud: { accounts: CloudAccount[]; truncated: boolean } | { error: string } | null }

const PROCESS = ["compliance", "process"];
// The library ships with the app: it changes only with a new version.
export const useLibrary = () => useQuery({ queryKey: ["compliance", "controls"], queryFn: () => getJson<Library>("/api/compliance/controls"), staleTime: Infinity });
export interface ScanRunning { started_at: string; done: number; total: number; reading: string[] }
/** What a scan in progress is reading, asked every second while `on`; the cache of an earlier run is not shown. */
export function useScanRunning(on: boolean) {
  const since = useRef(0);
  since.current = on ? since.current || Date.now() : 0;
  const q = useQuery({ queryKey: [...PROCESS, "running"], enabled: on, refetchInterval: 1000, queryFn: () => getJson<ScanRunning | null>("/api/compliance/scans/running") });
  return { data: q.dataUpdatedAt >= since.current ? q.data : undefined };
}
export const useProcess = () => useQuery({ queryKey: PROCESS, queryFn: () => getJson<Process>("/api/compliance/process") });
export const useEvidence = (id: string | undefined) => useQuery({ queryKey: ["compliance", "scan", id], queryFn: () => getJson<Evidence>(`/api/compliance/scans/${encodeURIComponent(id!)}`), staleTime: Infinity, enabled: !!id });

/** A change, then the process read again (a scan answers with the whole process). */
export function useChange<T>(send: (body: T) => Promise<unknown>) {
  const client = useQueryClient();
  // A fast double click on a confirm button must not send the change twice.
  const flying = useRef<Promise<unknown> | null>(null);
  const once = (body: T) => flying.current ?? (flying.current = send(body).finally(() => { flying.current = null; }));
  // onSettled: an apply whose change landed but whose scan failed still refreshes the view.
  return useMutation({ mutationFn: once, onSettled: (answer) => answer && typeof answer === "object" && "issues" in answer ? client.setQueryData(PROCESS, answer) : client.invalidateQueries({ queryKey: PROCESS }) });
}
export const runScan = () => postJson<Process>("/api/compliance/scans");
/** An apply fix calls the hub's own audited API as the signed-in person, then scans again. */
export const applyFix = async (fix: Extract<Fix, { kind: "apply" }>) => { await (fix.method === "PUT" ? putJson(fix.path, fix.body) : postJson(fix.path, fix.body)); return runScan(); };
/** Scans again, then asks the hub to turn compliance mode on for the signed-in Admin. */
export const turnOn = () => postJson<Process>("/api/compliance/on");
export const addTask = (body: { check: string; target: string | null; owner_id: string; due: string | null }) => postJson<Task>("/api/compliance/tasks", body);
export interface TaskView { task: Task; control?: boolean; issue: { status: "pass" | "fail" | "unread"; found: string; fix: Fix; attest: boolean } | null; controls: { id: string; title: string }[] }
export const useTask = (id: string) => useQuery({ queryKey: [...PROCESS, "task", id], queryFn: () => getJson<TaskView>(`/api/compliance/tasks/${encodeURIComponent(id)}`), retry: false });
export const editTask = ({ id, ...body }: { id: string; owner_id?: string | null; due?: string | null; version: string }) => patchJson<Task>(`/api/compliance/tasks/${encodeURIComponent(id)}`, body);
export const attest = ({ id, note }: { id: string; note: string }) => postJson<Task>(`/api/compliance/tasks/${id}/attest`, { note });
export const acceptRisk = (body: { check: string; target: string | null; reason: string; owner_id: string; expires: string }) => postJson<Risk>("/api/compliance/risks", body);
/** "Request from owner": a notice naming the owner and the task, once a day at most. */
export const remindOwner = (id: string) => postJson<Task>(`/api/compliance/tasks/${id}/remind`);
export const endRisk = (id: string) => postJson<Risk>(`/api/compliance/risks/${id}/end`);

// The ISMS core. Every change reads all of it again: one records change can move coverage and tasks.
export interface Field { name: string; label: string; type: "text" | "long" | "date" | "choice" | "person"; required: boolean; choices: string[] }
export interface RecordKind { id: string; title: string; hint: string; controls: string[]; fields: Field[] }
export interface Rec { id: string; kind: string; /** What the record said when it was read; saving sends it back. */ version: string; fields: Record<string, string>; created_at: string; created_by: string; updated_at: string; updated_by: string }
export interface Policy { id: string; /** The text's stamp (`version` is the published number); saving and publishing send it back. */ stamp: string; title: string; controls: string[]; accepted_by_people: boolean; custom: boolean; placeholder?: string | null; draft: string; owner: string | null; owner_id: string | null; review_due: string | null; version: number; published_at: string | null; published_by: string | null; unpublished: boolean; accepted: number | null }
export interface EvidenceFile { id: string; name: string; size: number; sha256: string; controls: string[]; note: string | null; evidence_date: string; added_at: string; added_by: string }
export interface Coverage { controls: Record<string, Record<string, number>> }
export interface MyTasks {
  policies: { id: string; title: string; version: number; body: string; accepted: boolean }[];
  training: { id: string; title: string; link?: string; due?: string; done: boolean }[];
  tasks: { id: string; title: string; due: string | null; check: string; target: string | null }[];
  /** Vendor and policy reviews past their date that are the caller's. */
  late?: { id: string; title: string; due: string; link: string }[];
}

const ISMS = ["compliance", "isms"];
const useIsms = <T,>(key: string[], path: string) => useQuery({ queryKey: [...ISMS, ...key], queryFn: () => getJson<T>(`/api/compliance/${path}`) });
export const useRecordKinds = () => useQuery({ queryKey: ["compliance", "record-kinds"], queryFn: () => getJson<RecordKind[]>("/api/compliance/record-kinds"), staleTime: Infinity });
export const useRecords = (kind: string) => useIsms<Rec[]>(["records", kind], `records/${kind}`);
/** Whom acceptance is counted over: the sign-in directory once read, else who has signed in. */
export interface CountedOver { list: "directory" | "signed_in"; provider: string | null; read_at: string | null; failed_at: string | null; error: string | null; group: string | null; stale: boolean }
export const usePolicies = () => useIsms<{ policies: Policy[]; people: number | null; counted_over: CountedOver | null }>(["policies"], "policies");
export const useEvidenceFiles = () => useIsms<EvidenceFile[]>(["evidence"], "evidence");
export const useCoverage = (period: string) => useIsms<Coverage>(["coverage", period], `coverage?period=${encodeURIComponent(period)}`);
export const useMine = () => useIsms<MyTasks>(["me"], "me");
export function useIsmsChange<T, R = unknown>(send: (body: T) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: send, onSettled: () => client.invalidateQueries({ queryKey: ISMS }) });
}
export const saveRecord = ({ kind, id, fields, version }: { kind: string; id?: string; fields: Record<string, string>; version?: string }) =>
  id ? putJson<Rec>(`/api/compliance/records/${kind}/${id}`, { fields, version }) : postJson<Rec>(`/api/compliance/records/${kind}`, { fields });
export const deleteRecord = ({ kind, id }: { kind: string; id: string }) => deleteEmpty(`/api/compliance/records/${kind}/${id}`);
/** A deleted audit period's coverage is not asked for again. */
export function useDeleteRecord() {
  const client = useQueryClient();
  return useMutation({ mutationFn: deleteRecord, onSettled: (_d, _e, { id }) => client.invalidateQueries({ queryKey: ISMS, predicate: q => !(q.queryKey[2] === "coverage" && q.queryKey[3] === id) }) });
}
export const deletePolicy = (id: string) => deleteEmpty(`/api/compliance/policies/${encodeURIComponent(id)}`);
/** Without an id, a new company policy. A title and controls go with a company policy only. */
export const savePolicy = ({ id, ...body }: { id?: string; stamp?: string; draft: string; owner_id?: string | null; review_due: string | null; title?: string; controls?: string[] }) =>
  id ? putJson<Policy>(`/api/compliance/policies/${id}`, body) : postJson<Policy>("/api/compliance/policies", body);
export const publishPolicy = ({ id, stamp }: { id: string; stamp: string }) => postJson<Policy>(`/api/compliance/policies/${id}/publish`, { stamp });
export const addEvidence = async (body: FormData) => { const res = await fetch("/api/compliance/evidence", { method: "POST", body }); if (!res.ok) return fail(res); };
export const deleteEvidence = ({ id, reason }: { id: string; reason: string }) => postEmpty(`/api/compliance/evidence/${encodeURIComponent(id)}/delete`, { reason });
/** Where reminders go besides the bell; `known` is false while the hub can't say. */
export const useChannel = () => useIsms<{ known: boolean; channel: string | null }>(["channel"], "me/channel");
export const acceptItem = (body: { item: string; version: number }) => postEmpty("/api/compliance/me/accept", body);

// The Access area (compliance/access.py, reviews.py): who reaches what, as the latest scan read it.
export type Revoke =
  | { kind: "omnikrux"; grant: string } | { kind: "token"; token: string } | { kind: "none" }
  | { kind: "kubernetes"; cluster: string; resource: string; namespace: string | null; name: string; uid?: string | null }
  | { kind: "cloud"; resource: string } | { kind: "idp"; group: string; person: string };
export interface AccessRow {
  /** The grant is gone from OmniKrux but the next scan has not shown it yet. */
  removed?: boolean;
  area: string; key: string; subject: { kind: string; name: string; id?: string }; what: string; revoke: Revoke;
  person: string | null; match: string | null; service: boolean; owner: string | null; flags: string[] | null;
  /** A group grant: how many directory people are in the group. */
  members?: number;
  link?: { reason: string; by: string; at: string };
}
export interface AccessArea { id: string; kind: "omnikrux" | "cluster" | "cloud"; name: string; error: string | null; truncated: boolean; prefix?: string | null; provider?: string; iam?: boolean }
export interface AccessPerson { key: string; name: string; email: string | null; status: "active" | "disabled" | "gone" | "unknown" | "break_glass"; break_glass: boolean; marked: { reason: string; by: string } | null; rows: AccessRow[] }
export interface AccessView {
  read_at: string | null; stale: boolean; areas: AccessArea[]; groups?: AccessRow[]; people: AccessPerson[];
  unmatched: AccessRow[]; services: AccessRow[]; leavers: string[];
  directory: { provider: string | null; read_at: string | null; error: string | null; stale: boolean } | null;
}
export interface Review { id: string; area: string; area_name: string; reviewer: string; started_at: string; started_by: string; closed_at: string | null; cancelled: boolean; items: number; decided: number; removed: number; gone: number }
export interface ReviewItem { key: string; row: AccessRow; decision: "keep" | "remove" | null; reason: string | null; decided_at: string | null; decided_by: string | null; gone_at: string | null;
  /** Who decides an item about the reviewer's own access: the starter's email or "admin"; null is the reviewer. */
  decider: string | null;
  /** In My tasks only: this person decides it. */
  mine?: boolean;
}
export interface Reviews { areas: { id: string; name: string; kind: string; items: number; whole: boolean }[]; reviews: Review[] }

const ACCESS = ["compliance", "access"];
export const useAccess = () => useQuery({ queryKey: ACCESS, queryFn: () => getJson<AccessView>("/api/compliance/access") });
export const useReviews = () => useQuery({ queryKey: [...ACCESS, "reviews"], queryFn: () => getJson<Reviews>("/api/compliance/access/reviews") });
export const useReview = (id: string | null) => useQuery({ queryKey: [...ACCESS, "review", id], queryFn: () => getJson<Review & { rows: ReviewItem[] }>(`/api/compliance/access/reviews/${encodeURIComponent(id!)}`), enabled: !!id });
export const useMyReviews = () => useQuery({ queryKey: [...ACCESS, "mine"], queryFn: () => getJson<(Review & { rows: ReviewItem[] })[]>("/api/compliance/me/reviews") });
export const findPeople = (q: string) => getJson<{ key: string; name: string; email: string | null; status: string }[]>(`/api/compliance/access/people?q=${encodeURIComponent(q)}`);
export function useAccessChange<T>(send: (body: T) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: send, onSettled: () => client.invalidateQueries({ queryKey: ACCESS }) });
}
export const linkSubject = (body: { area: string; subject: string; person?: string | null; service?: boolean; owner?: string | null; owner_id?: string | null; reason: string }) => postEmpty("/api/compliance/access/links", body);
export const unlinkSubject = ({ area, subject }: { area: string; subject: string }) => deleteEmpty(`/api/compliance/access/links?area=${encodeURIComponent(area)}&subject=${encodeURIComponent(subject)}`);
export const setPrefix = ({ cluster, prefix }: { cluster: string; prefix: string }) => putEmpty(`/api/compliance/access/prefixes/${encodeURIComponent(cluster)}`, { prefix });
export const startReview = (body: { area: string; reviewer: string }) => postJson<Review>("/api/compliance/access/reviews", body);
export const cancelReview = ({ id, reason }: { id: string; reason: string }) => postEmpty(`/api/compliance/access/reviews/${encodeURIComponent(id)}/cancel`, { reason });
export const decideItem = ({ id, ...body }: { id: string; key: string; decision: "keep" | "remove"; reason: string | null }) => postEmpty(`/api/compliance/me/reviews/${encodeURIComponent(id)}/decide`, body);
/** Removes an OmniKrux grant through the hub's own audited route, as the signed-in person (Admin on OmniKrux). */
export const removeGrant = (id: string) => deleteEmpty(`/api/hub/grants/${encodeURIComponent(id)}`);

// Own frameworks (compliance/frameworks.py): a company's own list of rules, each mapped to controls.
export interface FwItem { id: string; position: number; ref: string; title: string; text: string; controls: string[]; version: string }
export interface FwHead { id: string; title: string; version: string | null; created_at: string; created_by: string; items?: number; mapped?: number }
export interface FwPreview { rows: { ref: string; title: string; text: string; controls: string[] }[]; problems: { row: number; reason: string }[] }
const FW = ["compliance", "frameworks"];
export const useFrameworks = () => useQuery({ queryKey: FW, queryFn: () => getJson<FwHead[]>("/api/compliance/frameworks") });
export const useFramework = (id: string) => useQuery({ queryKey: [...FW, id], queryFn: () => getJson<FwHead & { items: FwItem[] }>(`/api/compliance/frameworks/${encodeURIComponent(id)}`), retry: false });
export function useFwChange<T, R = unknown>(send: (body: T) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({ mutationFn: send, onSettled: () => client.invalidateQueries({ queryKey: FW }) });
}
export const previewFramework = (text: string) => postJson<FwPreview>("/api/compliance/frameworks/preview", { text });
export const saveFramework = (body: { title: string; version?: string; text: string }) => postJson<FwHead>("/api/compliance/frameworks", body);
export const mapFwItem = ({ id, item, ...body }: { id: string; item: string; controls: string[]; version: string }) => putJson<FwItem>(`/api/compliance/frameworks/${encodeURIComponent(id)}/items/${encodeURIComponent(item)}`, body);
export const deleteFramework = (id: string) => deleteEmpty(`/api/compliance/frameworks/${encodeURIComponent(id)}`);
