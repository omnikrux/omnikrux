import { useQuery } from "@tanstack/react-query";
import { getJson, postJson } from "../../api/http";
import type { Provider } from "../api";
import type { Plan } from "../build/api";

export type Letter = "A" | "B" | "C" | "D" | "F";
export type Severity = "high" | "medium" | "low";
export type Status = "open" | "dismissed" | "resolved";
export const SEVERITIES: Severity[] = ["high", "medium", "low"];
export const CATEGORIES = ["security", "reliability", "cost", "tidiness"];
export const STATUSES: Status[] = ["open", "dismissed", "resolved"];

export interface Skip { rule: string; title: string; service: string; reason: string }
export interface Score { score: number | null; letter: Letter | null }
export interface Summary extends Score {
  checked: number; not_checked: number; resources?: number;
  /** Only tag rules apply here, so there is no score to give. */
  tags_only?: boolean;
  not_checked_why: Skip[];
  /** Rules that ran but could not read some resources or regions. */
  partly_why?: Skip[];
  counts: Record<Severity, number>;
  categories: (Score & { category: string; open: number })[];
  states: (Score & { environment_id: string; name: string; open: number; tags_only?: boolean })[];
  graded_at: string | null;
}
export interface Finding {
  id: string; rule: string; title: string; why: string; fix: string; category: string; severity: Severity; status: Status;
  resource_id: string; resource_name: string; resource_type: string; provider: Provider; region: string | null;
  environment_id: string | null; environment_name: string | null; environment_service?: string | null;
  found_at: string; dismissed_by: string | null; dismissed_at: string | null; reason: string | null;
  /** The last day it stays aside; after it the finding opens again. */
  dismissed_until?: string | null;
  fixable?: boolean;
  expires?: string | null;
  /** Monthly dollars saved by cleaning this up (public list price); null when no price is known. */
  saves_usd?: number | null;
}
export interface Findings { items: Finding[]; total: number; saving?: { usd: number; unknown: number } }
export interface Filters { environment?: string; resource?: string; category?: string; severity?: string; status?: Status }

const BASE = "/api/infra/grade";
export const GRADE_KEY = ["infra", "grade"];
const query = (f: Filters) => {
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]).toString();
  return q && `?${q}`;
};

/** The grade of everything, one state or one resource. */
export const useGrade = (f: Pick<Filters, "environment" | "resource"> = {}) =>
  useQuery({ queryKey: [...GRADE_KEY, "summary", f], queryFn: () => getJson<Summary>(`${BASE}${query(f)}`), refetchInterval: 60_000 });
export const useFindings = (f: Filters) =>
  useQuery({ queryKey: [...GRADE_KEY, "findings", f], queryFn: () => getJson<Findings>(`${BASE}/findings${query(f)}`), refetchInterval: 60_000 });
export const fix = (id: string) => postJson<{ plan: Plan; environment_id: string }>(`${BASE}/findings/${encodeURIComponent(id)}/fix`, {});
export const dismiss = (id: string, reason: string, until?: string | null) => postJson<Finding>(`${BASE}/findings/${encodeURIComponent(id)}/dismiss`, until ? { reason, until } : { reason });
export const reopen = (id: string) => postJson<Finding>(`${BASE}/findings/${encodeURIComponent(id)}/reopen`, {});
