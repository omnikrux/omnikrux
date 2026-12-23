import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, getJson, patchJson, postJson, putJson } from "../../api/http";
import type { ApplyResult, Plan } from "../../api/types";
import { KEY } from "../api";

/** Like Security's useWrite, but keeps the answer's type. */
function useWrite<A, R>(run: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: run, onSettled: () => qc.invalidateQueries({ queryKey: KEY }) });
}

// The shapes /api/secops/siem answers with (backend/omnikrux/secops/siem/api.py and sending).
const P = "/api/secops/siem";
export type Levels = { critical: number; high: number; medium: number; low: number };
export type Status = {
  mode: "none" | "linked" | "found" | "installed" | "installing";
  wazuh: { version: string | null; place: string | null; status: "ok" | "error" | "installing"; error: string | null; last_read: string | null } | null;
  agent_address: string | null; coverage: { machines: number; covered: number; no_agent: number; disconnected: number } | null; read_at: string | null;
  sources: { total: number; reporting: number; silent: number; not_set_up: number; waiting: number } | null;
};
export type Host = {
  key: string; kind: "vm" | "node" | "agent"; name: string; provider: string; place: string; cluster_id: string | null; ips: string[]; os: string | null;
  agent: { id: string; status: string; version: string | null; last_seen: string | null } | null;
  coverage: "covered" | "no_agent" | "disconnected"; alerts_24h: Levels; findings: number; one_click: boolean; why_not: string | null;
};
export type Hosts = { items: Host[]; not_checked: string[]; read_at: string | null; stale: boolean };
export type Alert = { id: string; timestamp: string; level: number; rule_id: string; description: string; agent: string; location: string | null };
export type Source = {
  id: string; group: string; place: string; name: string; state: "reporting" | "silent" | "not_set_up" | "waiting"; last_event: string | null; events_24h: number | null;
  cloud_steps: string[]; cost_note: string | null; login: string[]; block: string; secret_names: string[]; can_add: boolean;
};
export type Sources = { items: Source[]; read_at: string | null; stale: boolean };
export type Link = {
  mode: string; cluster_id: string | null; manager_url: string; manager_user: string; manager_password_set: boolean; indexer_url: string; indexer_user: string;
  indexer_password_set: boolean; ca_pem_set: boolean; agent_address: string | null; enrollment_password_set: boolean;
};
export type LinkBody = {
  manager_url?: string; manager_user?: string; manager_password?: string; indexer_url?: string; indexer_user?: string; indexer_password?: string;
  ca_pem?: string; agent_address?: string; enrollment_password?: string;
};
export type LinkTest = { ok: boolean; manager: { ok: boolean; version: string | null; error: string | null }; indexer: { ok: boolean; error: string | null } };
/** A Wazuh found running in a cluster (names only). */
export type Found = { cluster_id: string; cluster: string; namespace: string; manager_service: string; indexer_service: string };
export type FoundList = { items: Found[]; not_checked: { cluster_id: string; cluster: string; reason: string }[] };
export type FoundBody = { cluster_id: string; namespace: string; manager_password?: string; indexer_password?: string; ca_pem?: string; reason?: string };
/** `linked: false` carries what was found and what is still missing, never a value. */
export type FoundResult = { linked: boolean; problem?: string; missing?: string[]; known?: { cluster: string | null; namespace: string; manager_user: string | null; indexer_user: string | null } };
export type InstallCheck = { ok: boolean; kubernetes_version: string | null; storage_class: string | null; needs: { name: string; need: string; have: string; ok: boolean }[]; existing: { namespace: string; version: string | null } | null };
export type InstallBody = { cluster_id: string; namespace: string; service_type: "ClusterIP" | "NodePort" | "LoadBalancer"; agents_on_nodes: boolean; agent_group: string; enrollment_password?: string };
export type AgentPlan = {
  plan_id: string; approval: "none" | "second_person";
  machines: { id: string; name: string; method: string; command_masked: string }[]; skipped: { id: string; name: string; why_not: string; command: string }[];
};
export type AgentStatus = { status: "ready" | "approval" | "running" | "done" | "failed" | "rejected" | "expired"; machines: { id: string; status: string; message: string | null }[] };
export type Kind = "wazuh" | "splunk" | "elastic" | "sentinel" | "syslog";
export type Destination = {
  id: string; kind: Kind; name: string; enabled: boolean; send: { findings: boolean; audit: boolean }; config: Record<string, string | number | boolean>;
  secret_set: boolean; state: { last_sent_at: string | null; last_error: string | null; queued: number; dropped: number };
};
export type DestinationBody = { kind: Kind; name: string; enabled?: boolean; send: { findings: boolean; audit: boolean }; config: Record<string, unknown>; secret?: Record<string, string> };

const useGet = <T,>(path: string, poll: number | false = false, on = true) => useQuery({ queryKey: [...KEY, "siem", path], queryFn: () => getJson<T>(`${P}${path}`), refetchInterval: poll, enabled: on, retry: false });
export const useStatus = () => useGet<Status>("", 15000);
export const useHosts = (on: boolean) => useGet<Hosts>("/hosts", 30000, on);
export const useSources = (on: boolean) => useGet<Sources>("/sources", 30000, on);
export const useAlerts = (key: string) => useGet<{ items: Alert[] }>(`/hosts/${encodeURIComponent(key)}/alerts`);
export const useLink = (on = true) => useGet<{ link: Link | null }>("/link", false, on);
export const useFound = (on: boolean) => useGet<FoundList>("/found", false, on);
export const useDestinations = () => useGet<{ items: Destination[] }>("/destinations", 20000);

export const useReadNow = () => useWrite(() => postJson<unknown>(`${P}/read`));
export const useTestLink = () => useWrite((b: LinkBody | null) => postJson<LinkTest>(`${P}/link/test`, b ?? undefined));
export const useSaveLink = () => useWrite((b: LinkBody) => putJson<unknown>(`${P}/link`, b));
export const useLinkFound = () => useWrite((b: FoundBody) => postJson<FoundResult>(`${P}/link/found`, b));
export const useUnlink = () => useWrite(() => deleteEmpty(`${P}/link`));
export const useInstallCheck = () => useWrite((cluster_id: string) => postJson<InstallCheck>(`${P}/install/check`, { cluster_id }));
export const useInstallPlan = () => useWrite((b: InstallBody) => postJson<Plan>(`${P}/install/plan`, b));
export const useAgentPlan = () => useWrite((b: { machine_ids: string[]; agent_group: string }) => postJson<AgentPlan>(`${P}/agents/plan`, b));
export const useNodesPlan = () => useWrite((cluster_id: string) => postJson<Plan>(`${P}/agents/nodes/plan`, { cluster_id }));
export const useSourcePlan = () => useWrite((a: { id: string; secrets: Record<string, string> }) => postJson<Plan>(`${P}/sources/${encodeURIComponent(a.id)}/plan`, { secrets: a.secrets }));
export const useApplyPlan = () => useWrite((a: { id: string; body?: { confirm_text?: string; reason?: string } }) => postJson<ApplyResult>(`/api/actions/${encodeURIComponent(a.id)}/apply`, a.body ?? {}));
export const useApplyAgents = () => useWrite((a: { id: string; reason?: string }) => postJson<unknown>(`/api/infra/agents/${encodeURIComponent(a.id)}/apply`, a.reason ? { reason: a.reason } : {}));
export const useAgentStatus = (id: string | null) => useQuery({ queryKey: [...KEY, "agent-plan", id], enabled: id !== null, retry: false, queryFn: () => getJson<AgentStatus>(`/api/infra/agents/${encodeURIComponent(id!)}`), refetchInterval: d => (["done", "failed", "rejected", "expired"].includes(d.state.data?.status ?? "") ? false : 1500) });
export type DestinationChange = Omit<Partial<DestinationBody>, "send"> & { send?: Partial<DestinationBody["send"]> };
export const useAddDest = () => useWrite((b: DestinationBody) => postJson<Destination>(`${P}/destinations`, b));
export const useChangeDest = () => useWrite((a: { id: string; body: DestinationChange }) => patchJson<Destination>(`${P}/destinations/${encodeURIComponent(a.id)}`, a.body));
export const useRemoveDest = () => useWrite((id: string) => deleteEmpty(`${P}/destinations/${encodeURIComponent(id)}`));
export const useTestDest = () => useWrite((id: string) => postJson<{ ok: boolean; error: string | null }>(`${P}/destinations/${encodeURIComponent(id)}/test`));

// shortcut: times show in the browser time zone, and a host shows its latest 20 alerts (the API cap), add a zone setting and paging when asked.
export const clock = (iso: string | null) => (iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "never");
export const ago = (iso: string | null, now = Date.now()) => {
  if (!iso) return "never";
  const m = Math.max(0, Math.round((now - Date.parse(iso)) / 60000));
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`;
};
/** The Cloud plan looks machines up by their own id; a host key is `vm:<account>:<id>`. */
export const machineId = (key: string) => key.split(":").slice(2).join(":");

export const KINDS: Record<Kind, string> = { wazuh: "Wazuh", splunk: "Splunk", elastic: "Elastic", sentinel: "Microsoft Sentinel", syslog: "Syslog" };
