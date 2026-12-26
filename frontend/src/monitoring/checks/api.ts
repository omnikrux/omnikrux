// The website checks (`/api/monitoring/checks`, M22): their shapes and hooks. A failure is an Error
// whose message is the server's own words, so a form can show it as is.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { NETWORK_MESSAGE, UNREADABLE_ANSWER } from "../api/query";

const BASE = "/api/monitoring/checks";
const enc = encodeURIComponent;

export type CheckState = "new" | "ok" | "failing" | "cert_soon";
export type CheckKind = "web" | "job";
export interface Check {
  id: string;
  kind: CheckKind;
  name: string;
  /** Only scheme and host below Admin. */
  url: string;
  url_hidden: boolean;
  every_minutes: number;
  /** A job: how long OmniKrux waits after the expected call before it tells. */
  grace_minutes: number | null;
  expect_status: number | null;
  expect_text: string | null;
  cert_days: number;
  severity: "critical" | "warning";
  paused: boolean;
  state: CheckState;
  state_since: string | null;
  /** OmniKrux has not looked for longer than two intervals. */
  overdue: boolean;
  last_at: string | null;
  last_ok_at: string | null;
  last_status: number | null;
  last_ms: number | null;
  last_error: string | null;
  cert_ends_at: string | null;
  created_by: string | null;
  instructions_url?: string | null;
  /** The website check this one is reached through (M28). */
  through_id?: string | null;
  /** Who owns the certificate's end date in Calendar; none: it is not kept there. */
  cert_owner_id?: string | null;
  /** Calendar holds the date now, or is still to be told (off, not installed, a new date to move). */
  cert_calendar?: "in" | "waiting" | null;
  through_name?: string | null;
  /** Down, and its failure is written on this check's incident. */
  behind?: string | null;
}
export interface CheckChange { id: number; at: string; state: string; text: string }
export type CheckDetail = Check & { changes: CheckChange[]; incident_id: string | null };
export interface CheckInput {
  kind: CheckKind;
  name: string;
  url?: string;
  every_minutes: number;
  grace_minutes?: number;
  expect_status?: number | null;
  expect_text?: string | null;
  cert_days?: number;
  severity: "critical" | "warning";
  paused: boolean;
  instructions_url?: string | null;
  through_id?: string | null;
  cert_owner_id?: string | null;
}
/** The answer to adding a job or asking for a new address: the only time the address is told. */
export type CheckCreated = CheckDetail & { ping_url: string | null };

const isObject = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === "object" && !Array.isArray(x);

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method,
      ...(body === undefined ? {} : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
      ...(signal ? { signal } : {}),
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new Error(NETWORK_MESSAGE);
  }
  if (!res.ok) throw new Error(await wordsOf(res, UNREADABLE_ANSWER));
  if (res.status === 204) return undefined as T;
  try { return (await res.json()) as T; } catch { throw new Error(UNREADABLE_ANSWER); }
}

/** The server's message, or the first message of a validation error. */
async function wordsOf(res: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await res.clone().json();
    const detail = isObject(body) ? body.detail : undefined;
    if (isObject(detail) && typeof detail.message === "string") return detail.message;
    if (Array.isArray(detail)) {
      const msgs = detail.flatMap((d) => (isObject(d) && typeof d.msg === "string" ? [d.msg] : []));
      if (msgs.length) return msgs.join(" ");
    }
  } catch { /* keep the fallback */ }
  return fallback;
}

const keys = { all: ["monitoring", "checks"] as const, one: (id: string) => ["monitoring", "checks", "one", id] as const };
const REFETCH_MS = 15_000;

export const useChecks = () =>
  useQuery<Check[], Error>({ queryKey: keys.all, queryFn: ({ signal }) => request("GET", "", undefined, signal), refetchInterval: REFETCH_MS, retry: false });
export const useCheck = (id: string | null) =>
  useQuery<CheckDetail, Error>({ queryKey: keys.one(id ?? ""), queryFn: ({ signal }) => request("GET", `/${enc(id ?? "")}`, undefined, signal), enabled: id !== null, refetchInterval: REFETCH_MS, retry: false });

function useChange<V, R>(fn: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation<R, Error, V>({
    mutationFn: fn,
    onSuccess: () => Promise.all([
      client.invalidateQueries({ queryKey: keys.all }),
      client.invalidateQueries({ queryKey: ["monitoring", "incidents"] }),
      client.invalidateQueries({ queryKey: ["audit"] }),
    ]),
  });
}

export const useAddCheck = () => useChange((b: CheckInput) => request<CheckCreated>("POST", "", b));
export const useNewAddress = () => useChange((id: string) => request<CheckCreated>("POST", `/${enc(id)}/address`));
export const useChangeCheck = () => useChange((v: { id: string; body: CheckInput }) => request<CheckDetail>("PUT", `/${enc(v.id)}`, v.body));
// `clear`: the screen already said that the checks reached through this one stand alone after it.
export const useRemoveCheck = () => useChange(({ id, clear }: { id: string; clear: boolean }) => request<unknown>("DELETE", `/${enc(id)}${clear ? "?clear=true" : ""}`));
export const useRunCheck = () => useChange((id: string) => request<CheckDetail>("POST", `/${enc(id)}/run`));

/** One website's month (`GET /checks/uptime`); `percent` is null when nothing was measured. */
export interface Uptime {
  id: string;
  name: string;
  percent: number | null;
  down_seconds: number;
  planned_seconds: number;
  measured_percent: number | null;
  /** The first day counted, when that is inside the month: before it nothing was measured. */
  since: string | null;
  incidents: number;
  longest_seconds: number;
}
export const useUptime = (month: string) =>
  useQuery<Uptime[], Error>({ queryKey: ["monitoring", "checks", "uptime", month], queryFn: ({ signal }) => request("GET", `/uptime?month=${enc(month)}`, undefined, signal), retry: false });

/** The monthly uptime mail (`/checks/report`). */
export interface Report { on: boolean; contact_point_id: string | null; last_sent: string | null; last_error: string | null }
const reportKey = ["monitoring", "checks", "report"] as const;
export const useReport = () => useQuery<Report, Error>({ queryKey: reportKey, queryFn: ({ signal }) => request("GET", "/report", undefined, signal), retry: false });
function useReportChange<V>(fn: (v: V) => Promise<Report>) {
  const client = useQueryClient();
  return useMutation<Report, Error, V>({ mutationFn: fn, onSettled: () => Promise.all([client.invalidateQueries({ queryKey: reportKey }), client.invalidateQueries({ queryKey: ["audit"] })]) });
}
export const usePutReport = () => useReportChange((b: { on: boolean; contact_point_id: string | null }) => request<Report>("PUT", "/report", b));
export const useSendReport = () => useReportChange((_: void) => request<Report>("POST", "/report/send"));

export interface ImportAnswer { added: { id: string; name: string; ping_url: string | null }[]; skipped: number }
export const useImportChecks = () => useChange((checks: CheckInput[]) => request<ImportAnswer>("POST", "/import", { checks }));
