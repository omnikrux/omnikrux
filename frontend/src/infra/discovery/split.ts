import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getJson, patchJson, postJson } from "../../api/http";

export interface SplitState {
  id: string; name: string; kind: "service" | "foundation"; regions: (string | null)[]; count: number; sure: "sure" | "less_sure";
  reasons: string[]; accepted: boolean; environment_id: string | null;
}
export interface Split {
  status: "none" | "running" | "ready" | "out_of_date" | "failed"; scan_read_at: string | null; made_at: string | null;
  states: SplitState[]; no_clear_home: number; left_out: number; progress?: { done: number; total: number } | null; error?: { code: string; message: string } | null;
}
export interface Member { resource_id: string; name: string; type: string; category: string; why: string | null; sure: SplitState["sure"]; status?: string | null }
export const BUCKETS = { no_clear_home: "No clear home", left_out: "Leave out" } as const;
export type Bucket = keyof typeof BUCKETS;

const BASE = "/api/infra/split";
const enc = encodeURIComponent;

export const useSplit = () => useQuery({
  queryKey: ["infra", "split"], queryFn: () => getJson<Split>(BASE),
  refetchInterval: q => (q.state.data?.status === "running" ? 2_000 : 30_000),
});
/** `made` is in the key, so a new proposal never shows the old one's rows. */
export const useMembers = (id: string, made: string | null, q: string, type: string, count: number) => useInfiniteQuery({
  queryKey: ["infra", "split", "members", id, made, q, type], initialPageParam: 1,
  queryFn: ({ pageParam }) => getJson<Member[]>(`${BASE}/states/${enc(id)}/members?page=${pageParam}${q ? `&q=${enc(q)}` : ""}${type ? `&type=${enc(type)}` : ""}`),
  // No total comes with a page: stop at a short one, or when the state's count is loaded.
  getNextPageParam: (last, all) => (last.length && last.length >= all[0].length && (q || type || all.reduce((n, p) => n + p.length, 0) < count) ? all.length + 1 : undefined),
});

export const propose = () => postJson<unknown>(BASE);
export const rename = (id: string, name: string) => patchJson<unknown>(`${BASE}/states/${enc(id)}`, { name });
export const merge = (state_ids: string[], name: string) => postJson<unknown>(`${BASE}/merge`, { state_ids, name });
export const splitByType = (id: string) => postJson<unknown>(`${BASE}/states/${enc(id)}/split`, { by: "type" });
export const move = (resource_ids: string[], to: string) => postJson<unknown>(`${BASE}/move`, { resource_ids, to });
export const accept = (what: { state_ids: string[] } | { all: true }) => postJson<unknown>(`${BASE}/accept`, what);
