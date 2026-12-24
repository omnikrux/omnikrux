import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { deleteEmpty, getJson, patchJson, postJson, putJson } from "../../api/http";
import type { Provider } from "../api";

export type DefType = "vm" | "disk" | "network" | "firewall" | "database" | "bucket" | "dns_zone" | "load_balancer" | "certificate" | "kubernetes";
export type LinkKind = "network" | "firewall" | "target" | "record" | "attach";
export interface Definition {
  key: string; type: DefType; provider: Provider; account_id: string; region: string;
  core: Record<string, unknown>; extras: Record<string, unknown>;
  links: { to: string; kind: LinkKind }[]; adopted_from: string | null;
}
export type EnvStatus = "in_sync" | "drift" | "plan_waiting" | "planning" | "waiting_delete" | "applying" | "failed" | "new" | "changed" | "in_code" | "approval";
export interface Environment {
  id: string; service: string; name: string; protected: boolean; account_ids: string[]; region: string; definitions: Definition[]; version?: string;
  status: EnvStatus; last_apply_at: string | null; plan_id: string | null; secrets: { id: string; key: string; name: string }[];
  problems?: Saved["problems"]; // sent when one environment is read
  snapshots: Snapshot[];
  from_cloud?: boolean; // its code was written from the cloud, so there are no definitions to edit
  stop_managing?: boolean; // every resource was adopted, so removing forgets them and keeps the cloud
  resource_count?: number; needs_you?: number; removable?: boolean;
  code?: Record<string, string>; resources?: CodeResource[]; // sent when one environment is read
  gone?: number; // resources of it that are no longer in the cloud
  vanished?: string[]; all_vanished?: boolean; // definitions its last cloud scan no longer found
  drift?: DriftCheck | null; // the last automatic drift check, null until one ran
}
export interface DriftCheck {
  status: "drifted" | "in_sync" | "failed"; checked_at: string; history_id: string; actor?: string; message: string | null; failures: number;
  found_at?: string; counts?: { added: number; changed: number; removed: number };
}
export interface HistoryRow {
  id: string; kind: "plan" | "apply" | "drift" | "decision" | "move"; actor: string; started_at: string; finished_at: string;
  result: "done" | "failed" | "cancelled"; added: number; changed: number; removed: number; imported?: number; message: string | null;
}
export interface HistoryItem extends HistoryRow { changes: Change[]; output: string[] }
export interface CodeResource { id: string; name: string; type: string; address: string | null; status: string; exception_reason: string | null }
export type SnapshotStatus = "waiting" | "removing" | "removed" | "kept" | "failed" | "left";
export interface Snapshot {
  id: string; name: string | null; source: string; kind: "database" | "disk"; type: string; provider: Provider;
  status: SnapshotStatus; reason: string | null; taken_at: string; remove_after: string; removed_at: string | null;
}
export type Action = "create" | "update" | "replace" | "delete" | "import" | "none";
export interface Change { key: string; action: Action; type?: string; fields: { name: string; before: unknown; after: unknown }[]; note: string | null }
export type PlanStatus = "planning" | "ready" | "applying" | "waiting" | "approval" | "applied" | "failed" | "cancelled";
export interface Approval {
  requested_by: string; requester_reason?: string | null; requested_at: string; expires_at: string; decision: null | "approved" | "rejected" | "withdrawn" | "expired" | "no_access";
  decided_by: string | null; reason: string | null; mine: boolean; can_decide: boolean; break_glass: boolean;
}
export interface Plan {
  id: string; environment_id: string; status: PlanStatus; changes: Change[]; code: Record<string, string>;
  apply_at: string | null; error: { code: string; message: string; key?: string | null; done?: string[] } | null; created_at: string; adopt?: boolean;
  approval?: Approval | null; asks_approval?: boolean;
  edit?: boolean; // from Code mode: applying it saves the code, even with no resource change
}
export interface Saved { version: string; code: Record<string, string>; problems: { key: string | null; field: string | null; message: string }[] }
export interface Drift { key: string; field: string; definition: unknown; live: unknown; missing?: boolean }
export interface AdoptRow { id: string; name: string; type: string; provider: Provider; include: boolean; reason: string | null; pickable: boolean }

export interface GraphNode {
  id: string; type: string; name: string; resource_id: string | null; column: "outside" | "network" | "blocks" | "running" | "users";
  count: number; external: boolean; drift: number;
}
export interface GraphOut { nodes: GraphNode[]; edges: { from: string; to: string }[]; folded: boolean; notes: string[] }

export interface CostLine { address: string; monthly_usd: number | null; reason: string | null; usage_based: boolean; unit: string | null; note: string | null; link: string | null }
/** A month at list prices: of an environment, or the change a plan makes. */
export interface Cost { monthly_usd: number | null; unpriced: number; reason: string | null; link: string | null; usage_based: boolean; listed_at: string | null; lines?: CostLine[]; of?: number; note?: string | null }
export type EnvironmentCost = Cost & { id: string; service: string; name: string };

const BASE = "/api/infra";
const enc = encodeURIComponent;
export const keepSnapshot = (id: string) => postJson<Snapshot>(`${BASE}/snapshots/${enc(id)}/keep`);
const env = (id: string) => `${BASE}/environments/${enc(id)}`;
const plan = (id: string) => `${BASE}/plans/${enc(id)}`;

export const createEnvironment = (body: { service: string; name: string; account_id: string; region: string }) => postJson<Environment>(`${BASE}/environments`, body);
export const patchEnvironment = (id: string, body: { protected?: boolean; name?: string }) => patchJson<Environment>(env(id), body);
export const removeEnvironment = (id: string) => deleteEmpty(env(id));
/** `version` is the stamp of the list this one was made from: a save from an older one is refused (409 changed). */
export const saveDefinitions = (id: string, definitions: Definition[], version?: string) => putJson<Saved>(`${env(id)}/definitions`, { definitions, version });
export interface ReplicaField { key: string; type: string; path: string; label: string; value: string | number | null; from: string | number | null; options: string[] | null }
export interface ReplicaPreview { fields: ReplicaField[]; not_carried: { key: string; what: string; reason: string }[]; unresolved: string[]; problems?: { message: string }[]; moving?: boolean }
export type Picks = Record<string, Record<string, string | number>>;
export interface Placement { account_id: string; region: string }
export const previewCopy = (id: string, body: Placement & { name: string; overrides: Picks }) => postJson<ReplicaPreview>(`${env(id)}/copy/preview`, body);
export const copyEnvironment = (id: string, body: Placement & { name: string; overrides: Picks }) => postJson<{ environment: Environment; plan: Plan | null; problems: { message: string }[]; not_carried: ReplicaPreview["not_carried"] }>(`${env(id)}/copy`, body);
export const previewRebuild = (id: string, body: Partial<Placement> & { overrides: Picks }) => postJson<ReplicaPreview>(`${env(id)}/rebuild/preview`, body);
export const rebuildEnvironment = (id: string, body: Partial<Placement> & { overrides: Picks }) => postJson<{ environment: Environment; plan: Plan }>(`${env(id)}/rebuild`, body);
export const startPlan = (id: string) => postJson<Plan>(`${env(id)}/plans`);
export const getPlan = (id: string) => getJson<Plan>(plan(id));
export const applyPlan = (id: string, confirm_name?: string, reason?: string) =>
  postJson<Plan>(`${plan(id)}/apply`, { ...(confirm_name !== undefined && { confirm_name }), ...(reason && { reason }) });
export const approvePlan = (id: string, reason?: string) => postJson<Plan>(`${plan(id)}/approve`, reason ? { reason } : {});
export const rejectPlan = (id: string, reason: string) => postJson<Plan>(`${plan(id)}/reject`, { reason });
export const cancelPlan = (id: string) => postJson<Plan>(`${plan(id)}/cancel`);
export const planOutput = (id: string, after: number) => getJson<{ lines: string[]; next: number }>(`${plan(id)}/output?after=${after}`);
export const adoptPreview = (service: string, environment: string) => postJson<{ resources: AdoptRow[] }>(`${BASE}/environments/adopt`, { service, environment, preview: true });
export const adopt = (service: string, environment: string, include: string[]) => postJson<{ environment: Environment; plan: Plan }>(`${BASE}/environments/adopt`, { service, environment, include });
export const chooseDrift = (id: string, key: string, choice: "keep" | "revert") => postJson<{ environment: Environment; plan: Plan | null }>(`${env(id)}/drift/${enc(key)}`, { choice });
export const getHistoryItem = (id: string) => getJson<HistoryItem>(`${BASE}/history/${enc(id)}`);
export const reveal = (id: string, reason?: string) => postJson<{ value: string }>(`${BASE}/secrets/${enc(id)}/reveal`, reason ? { reason } : undefined);

export interface Suggested { service: string; environment: string; resources: number }
export const useEnvironments = () => useQuery({
  queryKey: ["infra", "environments"], queryFn: () => getJson<{ environments: Environment[]; suggested: Suggested[] }>(`${BASE}/environments`),
  refetchInterval: q => (q.state.data?.environments.some(e => ["applying", "planning", "waiting_delete"].includes(e.status)) ? 5_000 : 60_000),
});
/** Never served from an old cache: the editor starts from these definitions and saves them back. */
export const useEnvironment = (id: string) => useQuery({
  queryKey: ["infra", "environment", id], queryFn: () => getJson<Environment>(env(id)), staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false,
  // The editor keeps its own definitions, so reading again only brings the status up to date.
  refetchInterval: q => (["applying", "planning", "waiting_delete"].includes(q.state.data?.status ?? "") ? 5_000 : false),
});
export const useGraph = (id: string, fold: "auto" | "on" | "off") => useQuery({
  queryKey: ["infra", "environment", id, "graph", fold], queryFn: () => getJson<GraphOut>(`${env(id)}/graph?fold=${fold}`), placeholderData: keepPreviousData, retry: false,
});
/** Asked apart from what they price, so no page waits on a price list. */
export const useCosts = () => useQuery({ queryKey: ["infra", "costs"], queryFn: () => getJson<{ environments: EnvironmentCost[] }>(`${BASE}/costs`), retry: false });
export const useEnvironmentCost = (id: string) => useQuery({ queryKey: ["infra", "environment", id, "cost"], queryFn: () => getJson<{ cost: Cost | null }>(`${env(id)}/cost`), retry: false });
/** Once applied the server no longer knows what ran before, so what was read stays. */
export const usePlanCost = (id: string, status: PlanStatus | undefined) => useQuery({
  queryKey: ["infra", "plan", id, "cost"], queryFn: () => getJson<{ cost: Cost | null }>(`${BASE}/plans/${enc(id)}/cost`), retry: false, staleTime: Infinity,
  enabled: status === "ready" || status === "approval" || status === "waiting" || status === "failed" || status === "cancelled",
});
/** Newest first; refreshed with the environment, so a finished run or check shows up. */
export const useHistory = (id: string) => useQuery({
  queryKey: ["infra", "environment", id, "history"], queryFn: () => getJson<{ items: HistoryRow[] }>(`${env(id)}/history`), refetchInterval: 60_000,
});
/** "1 to add, 2 to change" for a plan or a check, "1 added, 2 changed" once applied; "Nothing to change" when all are 0. */
export function countsText(c: { added: number; changed: number; removed: number; imported?: number }, done = false): string {
  const parts = ([["imported", "to import", "imported"], ["added", "to add", "added"], ["changed", "to change", "changed"], ["removed", "to destroy", "destroyed"]] as const)
    .filter(([k]) => c[k]).map(([k, to, past]) => `${c[k]} ${done ? past : to}`);
  return parts.join(", ") || "Nothing to change";
}
/** For resources an environment holds that the last scan no longer found. */
export const goneText = (n: number) => `${n} ${n === 1 ? "resource no longer exists" : "resources no longer exist"}`;
/** The regions the last scan read for each account. */
export const useAccountRegions = () => useQuery({ queryKey: ["infra", "coverage"], queryFn: () => getJson<{ accounts: { id: string; regions: { region: string; enabled: boolean }[] }[] }>(`${BASE}/coverage`) });
export const useDrift = (id: string, enabled: boolean) => useQuery({
  queryKey: ["infra", "drift", id], queryFn: () => getJson<{ items: Drift[]; checked_at: string | null }>(`${env(id)}/drift`), enabled, gcTime: 0, refetchInterval: 60_000,
});
