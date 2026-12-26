import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, getJson, postJson, putJson } from "../../api/http";

export interface Named { name: string; last30: number; month: number }
export interface SpendAccount {
  id: string; name: string; provider: string; running: boolean; updated_at: string | null;
  state: "ok" | "failed" | "setup" | "unavailable" | "waiting";
  message: string | null; fix: string | null;
  currency?: string; last30?: number; month?: number; services?: Named[]; environments?: Named[];
  limit?: Limit | null;
  aws?: { bucket: string | null; prefix: string; region: string | null; version: string };
}
export interface Limit { amount: number; currency: string; percent: number | null; state: "ok" | "near" | "over" | "unknown" | "currency_changed"; version: string }
export interface SpendPage {
  accounts: SpendAccount[]; totals: { currency: string; last30: number; month: number }[];
  since: string; month_start: string; running: boolean; read_at: string;
}

export const SPEND_KEY = ["infra", "spend"];
const BASE = "/api/infra/spend";

/** Polls quickly while a read runs, slowly otherwise. */
export const useSpend = () =>
  useQuery({ queryKey: SPEND_KEY, queryFn: () => getJson<SpendPage>(BASE), refetchInterval: q => (q.state.data?.running ? 3_000 : 60_000) });
/** A finished fresh read, for the choices after a refused save. */
export const readSpend = () => getJson<SpendPage>(BASE);
export const refreshSpend = () => postJson<{ started: string[] }>(`${BASE}/refresh`, {});
export const saveSource = (id: string, body: { bucket: string; prefix: string; region: string; version: string }) => putJson<{ saved: true; version: string }>(`${BASE}/accounts/${encodeURIComponent(id)}/aws`, body);
export const removeSource = (id: string) => deleteEmpty(`${BASE}/accounts/${encodeURIComponent(id)}/aws`);
export const saveLimit = (id: string, body: { amount: number; currency: string; version: string }) => putJson<{ saved: true; version: string }>(`${BASE}/${encodeURIComponent(id)}/limit`, body);
export const removeLimit = (id: string) => deleteEmpty(`${BASE}/${encodeURIComponent(id)}/limit`);
export const useInvalidateSpend = () => { const c = useQueryClient(); return () => c.invalidateQueries({ queryKey: SPEND_KEY }); };

export const money = (n: number, currency: string) => new Intl.NumberFormat("en-US", { style: "currency", currency, minimumFractionDigits: 2 }).format(n);

export interface Move { name: string; now: number; before: number; change: number; state: "up" | "down" | "new" | "stopped" }
export interface ChangeCurrency {
  currency: string; now: number; before: number; services: Move[]; environments: Move[];
  changes: { at: string; who: string; what: string; link: string }[];
}
export interface SpendChange {
  period: "week" | "month"; from: string | null; to: string | null; before_from: string | null; before_to: string | null;
  kept_since: string | null; currencies: ChangeCurrency[]; skipped: { id: string; name: string; message: string }[];
}
/** Why the bill changed: read from days already kept, so it never calls a billing address. */
export const useSpendChange = (period: "week" | "month") =>
  useQuery({ queryKey: [...SPEND_KEY, "change", period], queryFn: () => getJson<SpendChange>(`${BASE}/change?period=${period}`) });
