import { useInfiniteQuery, useMutation, useQuery } from "@tanstack/react-query";
import { getJson, postJson } from "../api/http";
import type { CodeStatus } from "./discovery/parts";

export type Provider = "aws" | "azure" | "gcp" | "oci" | "hetzner" | "digitalocean" | "cloudflare" | "proxmox" | "vsphere";
export const PROVIDERS: { id: Provider; label: string; mark: string }[] = [
  { id: "aws", label: "AWS", mark: "AWS" }, { id: "azure", label: "Azure", mark: "AZ" },
  { id: "gcp", label: "Google Cloud", mark: "GC" }, { id: "oci", label: "Oracle", mark: "OC" },
  { id: "hetzner", label: "Hetzner", mark: "HZ" }, { id: "digitalocean", label: "DigitalOcean", mark: "DO" }, { id: "cloudflare", label: "Cloudflare", mark: "CF" },
  { id: "proxmox", label: "Proxmox", mark: "PVE" }, { id: "vsphere", label: "VMware", mark: "VMW" },
];
export const providerOf = (id: string) => PROVIDERS.find(p => p.id === id) ?? { id, label: id, mark: id.slice(0, 2).toUpperCase() };

export interface Problem { code: string; message: string; fix?: string }
export interface Account {
  id: string; provider: Provider; name: string; state: "syncing" | "ok" | "failed" | "never"; phase: string | null;
  updated_at: string | null; tried_at: string | null; current: boolean; resources: number; scopes: number;
  error: Problem | null; notices: { code: string; message: string; link: string | null }[]; problems: string[];
}
export interface Cell { resources: number; providers: Provider[]; regions: [string, number][]; current: boolean }
/** One row of what needs a look, riskiest first; `worst` names its worst thing. */
export interface Attention {
  code: string; count: number; text: string; worst: string | null; resource_id: string | null;
  expires?: string; resources?: number; snapshots?: { name: string; remove_after: string; environment_id: string }[];
}
/** How much of what was found is in code. The six statuses add up to `total`. */
export interface CodeCounts {
  in_code: number; exceptions: number; needs_you: number; cloud_made: number; elsewhere: number; not_yet: number; left_out?: number; total: number; planned_at: string | null;
  /** Not statuses: how many states of the split still wait for the user. */
  states_to_review?: number; states_to_write?: number;
}
export interface Overview {
  accounts: Account[]; has_logins: boolean; code?: CodeCounts;
  totals: { resources: number; services: number; environments: number; by_provider: Record<string, number> };
  grid: { environments: string[]; protected: string[]; services: { name: string; team: string | null; cells: Record<string, Cell> }[] };
  not_grouped: { resources: number; providers: number };
  needs_look: Attention[];
  /** Resources gone in the newest sync that lost any. */
  disappeared?: number;
  changes: { at: string; change: "appeared" | "disappeared" | "state"; resource_id: string | null; name: string; kind: string | null; provider: Provider; account: string; before: string | null; after: string | null }[];
}
export interface Resource {
  id: string; native_id: string; name: string; kind: string | null; type: string; provider: Provider; account_id: string; account: string; scope: string;
  region: string | null; state: string | null; service: string | null; environment: string | null; tags: Record<string, string>; ips: string[]; current: boolean;
  expires?: string | null;
  /** A database's engine and version. */
  engine?: string | null;
  /** Why it is in the list that was asked for. */
  reason?: string;
}
/** A short id that tells rows with the same name apart: the end of the native id, or the scope when that is only the name again. */
export function shortId(r: { native_id: string; name: string; scope: string }) {
  const end = r.native_id.split("/").pop()!;
  return end === r.name ? r.scope : end.length > 24 ? `…${end.slice(-20)}` : end;
}
export interface SearchOut { total: number; groups: { service: string | null; resources: Resource[] }[]; stale_accounts: { id: string; name: string }[] }
export interface Detail {
  fields: { label: string; value: string }[]; sections: { title: string; columns: string[]; rows: string[][] }[];
  fetched_at: string | null; error: { code: string; message: string } | null; rich: boolean;
}
export interface ResourceOut { resource: Resource & { created_at: string | null; first_seen: string; last_seen: string; status?: CodeStatus | null; exception_reason?: string | null; related?: Related[]; ownership?: { environment_id: string | null } }; detail: Detail | null }
export interface Related { id: string; name: string; type: string; relation: "parent" | "child" | "uses" | "used_by" }
export const RELATION: Record<Related["relation"], string> = { parent: "Parent", child: "Part of it", uses: "Uses", used_by: "Used by" };

const BASE = "/api/infra";
const enc = encodeURIComponent;
export const SEARCH_LIMIT = 200;

const getSearch = (q: string, look: string | null) => getJson<SearchOut>(`${BASE}/search?q=${enc(q)}${look ? `&look=${enc(look)}` : ""}&limit=${SEARCH_LIMIT}`);
/** `null` refreshes every account. */
export const refresh = (account_id: string | null) => postJson<{ started: string[]; running: string[] }>(`${BASE}/refresh`, { account_id });

/** Every 5 s while an account syncs or waits for its first scan, else every minute. */
export const useOverview = () => useQuery({
  queryKey: ["infra", "overview"], queryFn: () => getJson<Overview>(`${BASE}/overview`),
  refetchInterval: q => {
    const a = q.state.data?.accounts;
    return a && (!a.length || a.some(x => x.state === "syncing" || x.state === "never")) ? 5_000 : 60_000;
  },
});
export const useSearch = (q: string, look: string | null, enabled: boolean) =>
  useQuery({ queryKey: ["infra", "search", q, look], queryFn: () => getSearch(q, look), enabled, staleTime: 10_000 });
export const useResource = (id: string) => useQuery({ queryKey: ["infra", "resource", id], queryFn: () => getJson<ResourceOut>(`${BASE}/resources/${enc(id)}`) });
/** Reads the cloud live, so it can take seconds; never retried by itself. */
export const useDetail = (id: string, enabled: boolean) =>
  useQuery({ queryKey: ["infra", "detail", id], queryFn: () => getJson<Detail>(`${BASE}/resources/${enc(id)}/detail`), enabled, retry: false, staleTime: 0, gcTime: 0 });

/** Common to every live debug read: a calm `note`, the age of the answer shown, and a read that failed (a kept answer may come with it). */
export interface Live { note: string | null; fetched_at: string | null; error: { code: string; message: string } | null }
export interface ChangeEvent { at: string; who: string | null; action: string; source_ip: string | null; raw: unknown; failed: boolean }
export interface ChangesOut extends Live { events: ChangeEvent[]; next: string | null; window: string | null; seen: { at: string; text: string }[] }
export interface HealthOut extends Live { state: string | null; checks: { name: string; status: "ok" | "bad" | "wait" | "unknown"; text: string }[] }
export interface ReachLine { text: string; tone: "info" | "allow" | "deny" | "unsure"; native_id: string | null; resource_id: string | null }
export interface Grant { who: string; can: string; via: string; native_id: string | null; resource_id: string | null; unsure: string | null; deny: boolean }
export interface AccessOut { reach: Live & { lines: ReachLine[] }; act: Live & { grants: Grant[]; total: number; notes: string[] } }
export interface Hop { side: "from" | "route" | "to"; name: string; native_id: string; resource_id: string | null; verdict: "allow" | "deny" | "unsure"; text: string }
export interface PathEnd { id: string; name: string; kind: string | null; provider: Provider }
export interface PathOut extends Live {
  verdict: "reachable" | "blocked" | "unsure" | null; sentence: string; reasons: string[]; hops: Hop[]; a: PathEnd; b: PathEnd; protocol: string; port: number;
}
export interface PathBody { a: string; b: string; port: number; protocol: "tcp" | "udp" }
/** Loose blocks of a service canvas carry their own kind, so any word may come. */
export type BlockKind = "network" | "subnet" | "vm" | "database" | "lb" | "gateway" | "peer" | "other" | (string & {});
export type LineKind = "rule" | "route" | "peering" | "target" | "dns";
export interface CanvasOut extends Live {
  title: string; grouped: boolean; notes: string[];
  /** A sync is running: drawn from the last scan, without routes or rules. */
  syncing?: boolean;
  blocks: { id: string; name: string; kind: BlockKind; parent: string | null; resource_id: string | null }[];
  lines: { a: string; b: string; kind: LineKind; label: string }[];
}
export type CanvasTarget = { resource: string } | { service: string; env: string };

const live = { retry: false, staleTime: 0, gcTime: 0 } as const;
/** Newest first, 50 a time; "Load more" asks for the next cursor. Reads the cloud, so only when the tab opens. */
export const useChanges = (id: string, enabled: boolean) => useInfiniteQuery({
  queryKey: ["infra", "changes", id], enabled, ...live, initialPageParam: "",
  queryFn: ({ pageParam }) => getJson<ChangesOut>(`${BASE}/resources/${enc(id)}/changes${pageParam ? `?cursor=${enc(pageParam)}` : ""}`),
  getNextPageParam: p => p.next ?? undefined,
});
export const useHealth = (id: string, enabled: boolean) => useQuery({ queryKey: ["infra", "health", id], queryFn: () => getJson<HealthOut>(`${BASE}/resources/${enc(id)}/health`), enabled, ...live });
export const useAccess = (id: string, enabled: boolean) => useQuery({ queryKey: ["infra", "access", id], queryFn: () => getJson<AccessOut>(`${BASE}/resources/${enc(id)}/access`), enabled, ...live });
export const useCanvas = (t: CanvasTarget) => useQuery({
  queryKey: ["infra", "canvas", t],
  queryFn: () => getJson<CanvasOut>(`${BASE}/canvas?${"resource" in t ? `resource=${enc(t.resource)}` : `service=${enc(t.service)}&env=${enc(t.env)}`}`), ...live,
});
export const usePath = () => useMutation({ mutationFn: (b: PathBody) => postJson<PathOut>(`${BASE}/paths`, b) });

/** "just now", "5 min ago", "3 h ago", "2 d ago". */
export function ago(iso: string | null, now: Date): string {
  if (!iso) return "never";
  const s = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 5400) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** Calendar days until a certificate ends (UTC), with its tone: danger under 7, warning under 30. */
export function daysLeft(iso: string, now: Date): { text: string; tone: "bad" | "warn" | "ok" } {
  const end = new Date(iso);
  const days = Math.floor(end.getTime() / 86_400_000) - Math.floor(now.getTime() / 86_400_000);
  const text = end <= now ? "expired" : days === 0 ? "expires today" : `${days} ${days === 1 ? "day" : "days"} left`;
  return { text, tone: days < 7 ? "bad" : days < 30 ? "warn" : "ok" };
}
export const shortDay = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
