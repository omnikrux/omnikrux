import { useQuery } from "@tanstack/react-query";
import { fail, getJson } from "../../api/http";
import type { Plan } from "../build/api";

export interface CodeFile { name: string; text: string }
export interface Code { files: CodeFile[]; version: string; editable: boolean; why_not: string | null; updated_at: string | null }
export interface Field {
  name: string; value: unknown; kind: "string" | "number" | "bool" | "list" | "map" | "block";
  editable: boolean; sensitive: boolean; why_not: string | null;
}
export interface Fields { address: string; type: string; resource_id: string | null; version: string; fields: Field[] }
/** What a refusal carries beside its words: `invalid_code` names the file and line. */
export interface Refusal { code?: string; file?: string; line?: number }

const env = (id: string) => `/api/infra/environments/${encodeURIComponent(id)}`;
export const CODE_KEY = ["infra", "code"];

async function post<T>(path: string, body: unknown): Promise<T> {
  const res = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (res.ok) return (await res.json()) as T;
  const refusal: Refusal | undefined = (await res.clone().json().catch(() => null))?.detail;
  return fail(res).catch(err => { throw Object.assign(err as Error, { refusal }); });
}
export const refusalOf = (err: unknown): Refusal => (err as { refusal?: Refusal } | null)?.refusal ?? {};

// Never shown from an old cache: an edit starts from this text and goes back with its version.
const fresh = { staleTime: Infinity, gcTime: 0, refetchOnWindowFocus: false };
export const useCode = (id: string) => useQuery({ queryKey: [...CODE_KEY, id], queryFn: () => getJson<Code>(`${env(id)}/code`), ...fresh });
export const planCode = (id: string, files: CodeFile[], version: string) => post<Plan>(`${env(id)}/code/plan`, { files, version });
const at = (id: string, address: string) => `${env(id)}/resources/${encodeURIComponent(address)}`;
export const useFields = (id: string, address: string) => useQuery({ queryKey: [...CODE_KEY, id, "fields", address], queryFn: () => getJson<Fields>(`${at(id, address)}/fields`), ...fresh });
export const editFields = (id: string, address: string, set: Record<string, unknown>, version: string) => post<Plan>(`${at(id, address)}/edit`, { set, version });

/** Ctrl+S (or Cmd+S) makes the plan instead of saving the page. */
export const saveKey = (plan: () => void) => (e: { ctrlKey: boolean; metaKey: boolean; key: string; preventDefault(): void }) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); plan(); }
};

/** The plan screen lives in Build. */
export const openPlan = (environmentId: string, planId: string) => { location.hash = `#/infra/build/${encodeURIComponent(environmentId)}?plan=${encodeURIComponent(planId)}`; };
