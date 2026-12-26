// The incident routes (`/api/monitoring/incidents`), their shapes, hooks and changes (X196).
// Every failure is an `IncidentError`: a 409 "taken" carries who has it now, so the screen says so
// and never takes it over by itself.

import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { NETWORK_MESSAGE, UNREADABLE_ANSWER } from "../api/query";

const BASE = "/api/monitoring/incidents";
const enc = encodeURIComponent;

export type Severity = "critical" | "warning" | "info";
export type IncidentState = "nobody" | "taken" | "fixed";
export type EventKind =
  | "fired" | "opened" | "told" | "not_told" | "took" | "note" | "silenced" | "silence_ended" | "ok"
  | "firing_again" | "also_down" | "cant_check" | "severity" | "rule_deleted" | "closed";

/** What failed, frozen when it opened. Null on older incidents and on alert rules. */
export interface Proof { error: string | null; status: number | null; last_ok_at: string | null; failing_since: string | null; tries: number | null; ended_at: string | null }

export interface Incident {
  id: string;
  title: string;
  state: IncidentState;
  severity: Severity;
  opened_at: string;
  taken_by: string | null;
  taken_at: string | null;
  ok_since: string | null;
  closed_at: string | null;
  closed_by: string | null;
  what: string | null;
  rule_id: string | null;
  target_id: string | null;
  project_name: string | null;
  by_hand: boolean;
  /** Where it happens: a "#..." address inside this OmniKrux. */
  link?: string | null;
 
  /** Null when it is not known: by hand, the rule is gone, or it can't be checked. */
  firing: boolean | null;
  proof?: Proof | null;
  /** From when it began failing to when it stopped, or now. */
  down_seconds?: number | null;
}
export interface IncidentEvent { id: number; at: string; kind: EventKind; who: string | null; text: string }
export type IncidentDetail = Incident & {
  events: IncidentEvent[];
  instructions_url?: string | null;
  /** M25: what the public status page says about it; `status_page` says whether the page is set up. */
  on_status_page?: boolean;
  public_text?: string | null;
  status_page?: boolean;
};
export interface StatusPageSetup { title: string | null; checks: { id: string; name: string }[] }
export interface IncidentPage { items: Incident[]; next: string | null; told: "off" | "on" }
export interface IncidentSettings { open_for: "critical" | "warning" | "none"; channel_id: string | null; wait_minutes: number; everybody: boolean }
export interface ChannelChoice { id: string; kind: string; name: string }

export type IncidentErrorCode = "taken" | "closed" | "changed" | "not_found" | "unknown_channel" | "channels_unknown" | "network" | "bad_request";

export class IncidentError extends Error {
  constructor(readonly status: number, readonly code: IncidentErrorCode, message: string, readonly by: string | null = null) {
    super(message);
    this.name = "IncidentError";
  }
}

const isObject = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === "object" && !Array.isArray(x);
const CODES: readonly string[] = ["taken", "closed", "changed", "not_found", "unknown_channel", "channels_unknown"];

async function failureOf(res: Response): Promise<IncidentError> {
  let body: unknown;
  try { body = await res.json(); } catch { return new IncidentError(res.status, "bad_request", UNREADABLE_ANSWER); }
  const detail = isObject(body) ? body.detail : undefined;
  if (isObject(detail) && typeof detail.message === "string") {
    const code = CODES.includes(String(detail.code)) ? (detail.code as IncidentErrorCode) : "bad_request";
    return new IncidentError(res.status, code, detail.message, typeof detail.by === "string" ? detail.by : null);
  }
  if (Array.isArray(detail)) {
    const words = detail.flatMap((d) => (isObject(d) && typeof d.msg === "string" ? [d.msg] : []));
    if (words.length) return new IncidentError(res.status, "bad_request", words.join(" "));
  }
  return new IncidentError(res.status, "bad_request", UNREADABLE_ANSWER);
}

async function send(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(path.startsWith("/api/") ? path : `${BASE}${path}`, {
      method,
      ...(body === undefined ? {} : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
      ...(signal ? { signal } : {}),
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new IncidentError(0, "network", NETWORK_MESSAGE);
  }
  if (!res.ok) throw await failureOf(res);
  return res;
}

async function request<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await send(method, path, body, signal);
  try { return (await res.json()) as T; } catch { throw new IncidentError(res.status, "bad_request", UNREADABLE_ANSWER); }
}

export const listIncidents = (state: "open" | "closed", before?: string | null, signal?: AbortSignal) =>
  request<IncidentPage>("GET", `?state=${state}${before ? `&before=${enc(before)}` : ""}`, undefined, signal);
export const getIncident = (id: string, signal?: AbortSignal) => request<IncidentDetail>("GET", `/${enc(id)}`, undefined, signal);
export const openIncident = (body: { title: string; severity: Severity; tell: boolean; link?: string }) => request<IncidentDetail>("POST", "", body);
export const takeIncident = (id: string, over: string | null) => request<IncidentDetail>("POST", `/${enc(id)}/take`, { over });
export const addNote = (id: string, text: string) => request<IncidentDetail>("POST", `/${enc(id)}/notes`, { text });
export const setSeverity = (id: string, severity: Severity) => request<IncidentDetail>("PUT", `/${enc(id)}/severity`, { severity });
export const closeIncident = (id: string, what: string | null) => request<IncidentDetail>("POST", `/${enc(id)}/close`, { what });
export const getSettings = (signal?: AbortSignal) => request<IncidentSettings>("GET", "/settings", undefined, signal);
export const putSettings = (body: IncidentSettings) => request<IncidentSettings>("PUT", "/settings", body);
export const getChannels = (signal?: AbortSignal) => request<{ channels: ChannelChoice[] }>("GET", "/channels", undefined, signal);

export const STATUS_PAGE = "/api/monitoring/status-page";
export const STATUS_FILE = `${STATUS_PAGE}/file`;
export const statusKeys = { all: ["monitoring", "status-page"] as const, setup: ["monitoring", "status-page", "setup"] as const, file: ["monitoring", "status-page", "file"] as const };

export interface PublicBody { show: boolean; text: string; was_show: boolean; was_text: string | null }
export const setPublic = (id: string, body: PublicBody) => request<IncidentDetail>("PUT", `/${enc(id)}/status-page`, body);

export const incidentKeys = {
  all: ["monitoring", "incidents"] as const,
  list: (state: "open" | "closed") => ["monitoring", "incidents", "list", state] as const,
  one: (id: string) => ["monitoring", "incidents", "one", id] as const,
  settings: ["monitoring", "incidents", "settings"] as const,
  channels: ["monitoring", "incidents", "channels"] as const,
};

const REFETCH_MS = 15_000;

/** The first page of one list. Older closed ones are asked for with `listIncidents(..., next)`. */
export const useIncidentList = (state: "open" | "closed") =>
  useQuery<IncidentPage, IncidentError>({
    queryKey: incidentKeys.list(state), queryFn: ({ signal }) => listIncidents(state, null, signal), refetchInterval: REFETCH_MS, retry: false,
  });
export const useIncident = (id: string) =>
  useQuery<IncidentDetail, IncidentError>({
    queryKey: incidentKeys.one(id), queryFn: ({ signal }) => getIncident(id, signal), refetchInterval: REFETCH_MS, retry: false,
  });
export const useIncidentSettings = () =>
  useQuery<IncidentSettings, IncidentError>({ queryKey: incidentKeys.settings, queryFn: ({ signal }) => getSettings(signal), retry: false });
export const useChannelChoices = (enabled: boolean) =>
  useQuery<{ channels: ChannelChoice[] }, IncidentError>({ queryKey: incidentKeys.channels, queryFn: ({ signal }) => getChannels(signal), enabled, retry: false });

/** After a change: the lists, the incident, Today, the page for everybody and the audit log read again. */
export function refreshIncidents(client: QueryClient): Promise<unknown> {
  return Promise.all([
    client.invalidateQueries({ queryKey: incidentKeys.all }),
    client.invalidateQueries({ queryKey: statusKeys.all }),
    client.invalidateQueries({ queryKey: ["hub", "across"] }),
    client.invalidateQueries({ queryKey: ["hub", "incidents"] }),
    client.invalidateQueries({ queryKey: ["audit"] }),
  ]);
}

function useChange<V, R>(fn: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation<R, IncidentError, V>({
    mutationFn: fn,
    onSuccess: (data) => {
      const one = (data as { id?: unknown } | null)?.id;
      if (typeof one === "string" && isObject(data) && "events" in data) client.setQueryData(incidentKeys.one(one), data);
      return refreshIncidents(client);
    },
    // A 409 means what is shown is old: read it again, then the screen says who has it.
    onError: () => { void refreshIncidents(client); },
  });
}

export const useOpenIncident = () => useChange(openIncident);
export const useTake = () => useChange((v: { id: string; over: string | null }) => takeIncident(v.id, v.over));
export const useAddNote = () => useChange((v: { id: string; text: string }) => addNote(v.id, v.text));
export const useSetSeverity = () => useChange((v: { id: string; severity: Severity }) => setSeverity(v.id, v.severity));
export const useClose = () => useChange((v: { id: string; what: string | null }) => closeIncident(v.id, v.what));
export const useSaveSettings = () => useChange(putSettings);
export const useSetPublic = () => useChange(({ id, ...body }: PublicBody & { id: string }) => setPublic(id, body));
export const useStatusPage = () =>
  useQuery<StatusPageSetup, IncidentError>({ queryKey: statusKeys.setup, queryFn: ({ signal }) => request<StatusPageSetup>("GET", STATUS_PAGE, undefined, signal), retry: false });
/** The file exactly as it is handed out, for the preview. */
export const useStatusFile = (enabled: boolean) =>
  useQuery<string, IncidentError>({ queryKey: statusKeys.file, queryFn: async ({ signal }) => (await send("GET", STATUS_FILE, undefined, signal)).text(), enabled, retry: false });
/** null turns the page off. */
export const useSaveStatusPage = () =>
  useChange((body: { title: string; checks: StatusPageSetup["checks"] } | null) => request<StatusPageSetup>(body ? "PUT" : "DELETE", STATUS_PAGE, body ?? undefined));
