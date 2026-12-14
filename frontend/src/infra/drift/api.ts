import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, getJson, postJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import type { Provider } from "../api";
import type { Plan } from "../build/api";

export interface Rule { id: string; provider: Provider; resource_type: string; field: string; source: "builtin" | "user"; created_by: string | null; created_at: string }
export interface Source { status: "found" | "none" | "unavailable"; who: string | null; how: string | null; at: string | null; action: string | null; reason: string | null; message: string | null }
export interface Decision {
  id: string; environment_id: string; environment_name: string; key: string; resource_type: string; provider: Provider;
  field: string | null; missing: boolean; extra: boolean; sensitive: boolean; code: unknown; cloud: unknown; found_at: string;
  suggestion: "accept" | "put_back" | null; outcome: string; can_accept: boolean; rule: Rule | null; source: Source | null;
}
export interface Decisions { items: Decision[]; total: number; expected: number; environments: { id: string; name: string; count: number }[]; checked_at: string | null }
export type Choice = "accept" | "put_back" | "expect";
export interface Decided { decision: Decision; plan: Plan | null; rule: Rule | null; hidden: number }

const BASE = "/api/infra/drift";
const enc = encodeURIComponent;
export const DECISIONS_KEY = ["infra", "drift-decisions"];
export const RULES_KEY = ["infra", "drift-expected"];

/** The pending decisions, or with `expected` the rows a rule hides; `environment` null means all. */
export function useDecisions(environment: string | null = null, expected = false, enabled = true) {
  const query = [environment && `environment=${enc(environment)}`, expected && "expected=1"].filter(Boolean).join("&");
  return useQuery({
    queryKey: [...DECISIONS_KEY, environment, expected], queryFn: () => getJson<Decisions>(`${BASE}/decisions${query && `?${query}`}`),
    enabled, refetchInterval: 60_000,
  });
}
export const getSource = (id: string) => getJson<Source>(`${BASE}/decisions/${enc(id)}/source`);
/** `together`: the resource's other changes the person confirmed an accept takes along. */
export const decide = (id: string, choice: Choice, together?: string[]) => postJson<Decided>(`${BASE}/decisions/${enc(id)}`, together?.length ? { choice, together } : { choice });
export const useRules = () => useQuery({ queryKey: RULES_KEY, queryFn: () => getJson<{ items: Rule[] }>(`${BASE}/expected`), enabled: useCan("infra", "viewer") });
export const removeRule = (id: string) => deleteEmpty(`${BASE}/expected/${enc(id)}`);
export const addRule = ({ provider, resource_type, field }: Rule) => postJson<Rule>(`${BASE}/expected`, { provider, resource_type, field });
export const restoreRules = () => postJson<{ items: Rule[] }>(`${BASE}/expected/builtin`);
