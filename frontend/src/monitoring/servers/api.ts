// The Servers routes (`/api/monitoring/servers`): the ones that report themselves (M26) and the
// ones a connected Prometheus knows (M27). A failure is an Error whose message is the server's own
// words, with `code` for the few the screen acts on (`hub_old`, `no_public_address`, ...).

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { NETWORK_MESSAGE, UNREADABLE_ANSWER } from "../api/query";

const BASE = "/api/monitoring/servers";
const enc = encodeURIComponent;

export type ServerState = "waiting" | "ok" | "silent";
export interface Limits { silent_minutes: number | null; disk: number | null; memory: number | null; cpu: number | null; temperature: number | null }
export interface Disk { mount: string; used: number | null; total: number | null }
export interface Latest {
  cpu: number | null;
  load: (number | null)[];
  memory: (number | null)[];
  swap: (number | null)[];
  disks: Disk[];
  net: (number | null)[];
  io: (number | null)[];
  temperatures: { name: string; c: number }[];
  failed_services: string[];
}
export interface Facts { program: string | null; host: string | null; os: string | null; kernel: string | null; cores: number | null; boot_at: string | null }
export interface Server {
  id: string;
  name: string;
  state: ServerState;
  state_since: string | null;
  last_at: string | null;
  paused: boolean;
  limits: Limits;
  facts: Partial<Facts>;
  latest: Partial<Latest>;
  created_by: string | null;
  created_at: string;
}
export type ServerDetail = Server & { incidents: Record<string, string> };
/** The answer to adding a server or asking for a new key: the only time the key is told. */
export type ServerCreated = Server & { key: string; commands: string[] };
export interface ServerIn { name: string; limits?: Limits; paused: boolean }

export const COLUMNS = ["cpu", "memory", "swap", "disk", "load1", "rx", "tx", "read", "written", "temperature"] as const;
export type Column = (typeof COLUMNS)[number];
export interface HistoryPoint { at: string; cpu: number | null; memory: number | null; swap: number | null; disk: number | null; load1: number | null; rx: number | null; tx: number | null; read: number | null; written: number | null; temperature: number | null }
export interface History { step: number; points: HistoryPoint[] }

export interface PromServer {
  host: string;
  instance: string;
  job: string;
  up: boolean | null;
  cpu: number | null;
  memory: number | null;
  disk: number | null;
  load1: number | null;
  boot_at: number | null;
  failed_services: number | null;
  dashboard: { id: string; node: string } | null;
  logs: { source_id: string; expr: string } | null;
  grafana: string | null;
}
export interface PromSource { source_id: string; name: string; error: string | null; total: number; servers: PromServer[] }

const isObject = (x: unknown): x is Record<string, unknown> => x !== null && typeof x === "object" && !Array.isArray(x);

export class ServerError extends Error {
  constructor(message: string, readonly code: string | null = null) { super(message); this.name = "ServerError"; }
}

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
    throw new ServerError(NETWORK_MESSAGE);
  }
  if (!res.ok) throw await failureOf(res);
  if (res.status === 204) return undefined as T;
  try { return (await res.json()) as T; } catch { throw new ServerError(UNREADABLE_ANSWER); }
}

async function failureOf(res: Response): Promise<ServerError> {
  try {
    const body: unknown = await res.json();
    const detail = isObject(body) ? body.detail : undefined;
    if (isObject(detail) && typeof detail.message === "string") return new ServerError(detail.message, typeof detail.code === "string" ? detail.code : null);
    if (Array.isArray(detail)) {
      const words = detail.flatMap((d) => (isObject(d) && typeof d.msg === "string" ? [d.msg] : []));
      if (words.length) return new ServerError(words.join(" "));
    }
  } catch { /* keep the fallback */ }
  return new ServerError(UNREADABLE_ANSWER);
}

const keys = {
  all: ["monitoring", "servers"] as const,
  one: (id: string) => ["monitoring", "servers", "one", id] as const,
  history: (id: string, hours: number) => ["monitoring", "servers", "history", id, hours] as const,
  prom: (find: string) => ["monitoring", "servers", "from-sources", find] as const,
};
const REFETCH_MS = 15_000;

export const useServers = () =>
  useQuery<Server[], Error>({ queryKey: keys.all, queryFn: ({ signal }) => request("GET", "", undefined, signal), refetchInterval: REFETCH_MS, retry: false });
export const useServer = (id: string | null) =>
  useQuery<ServerDetail, Error>({ queryKey: keys.one(id ?? ""), queryFn: ({ signal }) => request("GET", `/${enc(id ?? "")}`, undefined, signal), enabled: id !== null, refetchInterval: REFETCH_MS, retry: false });
export const useHistory = (id: string, hours: number) =>
  useQuery<History, Error>({ queryKey: keys.history(id, hours), queryFn: ({ signal }) => request("GET", `/${enc(id)}/history?hours=${hours}`, undefined, signal), refetchInterval: 60_000, retry: false });
/** The servers of each connected Prometheus; searched on the server, which holds them all. */
export const usePromServers = (find: string) =>
  useQuery<{ sources: PromSource[] }, Error>({ queryKey: keys.prom(find), queryFn: ({ signal }) => request("GET", `/from-sources?find=${enc(find)}`, undefined, signal), refetchInterval: 30_000, retry: false, placeholderData: (old) => old });

function useChange<V, R>(fn: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation<R, ServerError, V>({
    mutationFn: fn,
    onSuccess: () => Promise.all([
      client.invalidateQueries({ queryKey: keys.all }),
      client.invalidateQueries({ queryKey: ["audit"] }),
    ]),
  });
}

export const useAddServer = () => useChange((b: ServerIn) => request<ServerCreated>("POST", "", b));
export const useChangeServer = () => useChange((v: { id: string; body: ServerIn }) => request<Server>("PUT", `/${enc(v.id)}`, v.body));
export const useRemoveServer = () => useChange((id: string) => request<unknown>("DELETE", `/${enc(id)}`));
export const useNewKey = () => useChange((id: string) => request<ServerCreated>("POST", `/${enc(id)}/key`));
