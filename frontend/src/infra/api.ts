import { useQuery } from "@tanstack/react-query";
import { getJson, postJson } from "../api/http";

export type Provider = "aws" | "azure" | "gcp" | "oci";
export const PROVIDERS: { id: Provider; label: string; mark: string }[] = [
  { id: "aws", label: "AWS", mark: "AW" }, { id: "azure", label: "Azure", mark: "AZ" },
  { id: "gcp", label: "Google Cloud", mark: "GC" }, { id: "oci", label: "Oracle", mark: "OC" },
];
export const providerOf = (id: string) => PROVIDERS.find(p => p.id === id) ?? { id, label: id, mark: id.slice(0, 2).toUpperCase() };

export interface Problem { code: string; message: string; fix?: string }
export interface Account {
  id: string; provider: Provider; name: string; state: "syncing" | "ok" | "failed" | "never"; phase: string | null;
  updated_at: string | null; tried_at: string | null; current: boolean; resources: number; scopes: number;
  error: Problem | null; notices: { code: string; message: string; link: string | null }[]; problems: string[];
}
export interface Cell { resources: number; providers: Provider[]; current: boolean }
export interface Overview {
  accounts: Account[]; has_logins: boolean;
  totals: { resources: number; services: number; environments: number; by_provider: Record<string, number> };
  grid: { environments: string[]; protected: string[]; services: { name: string; team: string | null; cells: Record<string, Cell> }[] };
  not_grouped: { resources: number; providers: number };
  needs_look: { code: string; count: number; text: string }[];
  changes: { at: string; change: "appeared" | "disappeared" | "state"; resource_id: string | null; name: string; kind: string | null; provider: Provider; account: string; before: string | null; after: string | null }[];
}
export interface Resource {
  id: string; name: string; kind: string | null; type: string; provider: Provider; account_id: string; account: string; scope: string;
  region: string | null; state: string | null; service: string | null; environment: string | null; tags: Record<string, string>; ips: string[]; current: boolean;
}
export interface SearchOut { total: number; groups: { service: string | null; resources: Resource[] }[]; stale_accounts: { id: string; name: string }[] }
export interface Detail {
  fields: { label: string; value: string }[]; sections: { title: string; columns: string[]; rows: string[][] }[];
  fetched_at: string | null; error: { code: string; message: string } | null; rich: boolean;
}
export interface ResourceOut { resource: Resource & { native_id: string; created_at: string | null; first_seen: string; last_seen: string }; detail: Detail | null }

const BASE = "/api/infra";
const enc = encodeURIComponent;
export const SEARCH_LIMIT = 200;

const getSearch = (q: string, look: string | null) => getJson<SearchOut>(`${BASE}/search?q=${enc(q)}${look ? `&look=${enc(look)}` : ""}&limit=${SEARCH_LIMIT}`);
/** `null` refreshes every account. */
export const refresh = (account_id: string | null) => postJson<{ started: string[]; running: string[] }>(`${BASE}/refresh`, { account_id });

/** Every 5 s while an account syncs, else every minute. */
export const useOverview = () => useQuery({
  queryKey: ["infra", "overview"], queryFn: () => getJson<Overview>(`${BASE}/overview`),
  refetchInterval: q => (q.state.data?.accounts.some(a => a.state === "syncing") ? 5_000 : 60_000),
});
export const useSearch = (q: string, look: string | null, enabled: boolean) =>
  useQuery({ queryKey: ["infra", "search", q, look], queryFn: () => getSearch(q, look), enabled, staleTime: 10_000 });
export const useResource = (id: string) => useQuery({ queryKey: ["infra", "resource", id], queryFn: () => getJson<ResourceOut>(`${BASE}/resources/${enc(id)}`) });
/** Reads the cloud live, so it can take seconds; never retried by itself. */
export const useDetail = (id: string, enabled: boolean) =>
  useQuery({ queryKey: ["infra", "detail", id], queryFn: () => getJson<Detail>(`${BASE}/resources/${enc(id)}/detail`), enabled, retry: false, staleTime: 0, gcTime: 0 });

/** "just now", "5 min ago", "3 h ago", "2 d ago". */
export function ago(iso: string | null, now: Date): string {
  if (!iso) return "never";
  const s = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (s < 45) return "just now";
  if (s < 5400) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 129600) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
