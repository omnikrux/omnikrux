import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getJson, patchJson, postJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import type { CodeStatus } from "./parts";

export interface SplitState {
  id: string; name: string; kind: "service" | "foundation"; regions: (string | null)[]; count: number; sure: "sure" | "less_sure";
  reasons: string[]; accepted: boolean; gone?: number; environment_id: string | null; account_id?: string; account?: string; environment_name?: string;
}
export interface Split {
  status: "none" | "running" | "ready" | "out_of_date" | "failed"; scan_read_at: string | null; made_at: string | null;
  states: SplitState[]; no_clear_home: number; left_out: number; progress?: { step?: string; done: number; total: number } | null; error?: { code: string; message: string } | null;
}
export interface Member { resource_id: string; name: string; native_id: string; region: string | null; type: string; category: string; why: string | null; sure: SplitState["sure"]; status?: CodeStatus | null; exception_reason?: string | null }
export const BUCKETS = { no_clear_home: "No clear home", left_out: "Leave out" } as const;
export type Bucket = keyof typeof BUCKETS;
/** Everything the members list shows for one state with this search. */
export interface Group { state_id: string; q: string }

const BASE = "/api/infra/split";
const enc = encodeURIComponent;

export const useSplit = () => useQuery({
  queryKey: ["infra", "split"], queryFn: () => getJson<Split>(BASE), enabled: useCan("infra", "viewer"),
  refetchInterval: q => (q.state.data?.status === "running" ? 2_000 : 30_000),
});
/** `made` is in the key, so a new proposal never shows the old one's rows. */
export const useMembers = (id: string, made: string | null, q: string) => useInfiniteQuery({
  queryKey: ["infra", "split", "members", id, made, q], initialPageParam: 1,
  queryFn: ({ pageParam }) => getJson<Member[]>(`${BASE}/states/${enc(id)}/members?page=${pageParam}${q ? `&q=${enc(q)}` : ""}`),
  // 100 a page and no total: a full page means there may be more.
  getNextPageParam: (last, all) => (last.length === 100 ? all.length + 1 : undefined),
});

export const propose = () => postJson<unknown>(BASE);
export const rename = (id: string, name: string) => patchJson<unknown>(`${BASE}/states/${enc(id)}`, { name });
export const merge = (state_ids: string[], name: string) => postJson<unknown>(`${BASE}/merge`, { state_ids, name });
export const splitByType = (id: string) => postJson<unknown>(`${BASE}/states/${enc(id)}/split`, { by: "type" });
export const move = (what: { resource_ids: string[] } | { group: Group }, to: string, new_name?: string) => postJson<unknown>(`${BASE}/move`, { ...what, to, ...(new_name ? { new_name } : {}) });
export const undoAccept = (id: string) => postJson<unknown>(`${BASE}/states/${enc(id)}/undo`);
export const accept = (what: { state_ids: string[] } | { all: true }) => postJson<unknown>(`${BASE}/accept`, what);
