// Today reads other apps only through the hub (`/api/hub/across/<topic>`, the X71 contract): an app
// that did not answer is a gap on the coverage line, never "nothing needs you".
import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import type { Gap } from "../../design/Coverage";

export type Severity = "critical" | "warning" | "info";
export interface AttentionItem { id: string; severity: Severity; label: string; title: string; detail: string | null; link: string; at: string | null }
export interface AgendaItem { id: string; kind: "meeting" | "task" | "on_call" | "window"; title: string; detail: string | null; start: string; end: string | null; link: string | null; shared: boolean }
export interface AppAnswer<T> {
  id: string; title: string; state: "answered" | "not_answered" | "failed"; why: string | null;
  partial: { name: string; why: string | null }[]; items: T[];
}
export interface Across<T> { read_at: string; apps: AppAnswer<T>[] }

const REFRESH_MS = 60_000;
export const useAttention = () => useQuery({
  queryKey: ["hub", "across", "attention"], queryFn: ({ signal }) => getJson<Across<AttentionItem>>("/api/hub/across/attention", signal),
  refetchInterval: REFRESH_MS, retry: false,
});
export function useAgenda(start: Date, end: Date) {
  const q = new URLSearchParams({ start: start.toISOString(), end: end.toISOString() });
  return useQuery({
    queryKey: ["hub", "across", "agenda", q.toString()], queryFn: ({ signal }) => getJson<Across<AgendaItem>>(`/api/hub/across/agenda?${q}`, signal),
    refetchInterval: REFRESH_MS, retry: false,
  });
}

/** The coverage line's gaps: who did not answer, who answered only in part. */
export function gapsOf(apps: AppAnswer<unknown>[]): Gap[] {
  return apps.flatMap((a): Gap[] => a.state === "not_answered" ? [{ name: a.title, kind: "unreachable", why: a.why }]
    : a.state === "failed" ? [{ name: a.title, kind: "failed", why: a.why }]
    : a.partial.length ? [{ name: a.title, kind: "partly", why: `Could not read ${a.partial.map((p) => p.name).join(", ")}.` }]
    : []);
}

const RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };
/** Every answered item but the `setup` ones (they feed Get started), worst first, then newest. */
export function attentionRows(apps: AppAnswer<AttentionItem>[]) {
  return apps.flatMap((a) => a.state === "answered" ? a.items.filter((i) => i.id !== "setup").map((i) => ({ ...i, app: a.id, appTitle: a.title })) : [])
    .sort((x, y) => RANK[x.severity] - RANK[y.severity] || (y.at ?? "").localeCompare(x.at ?? ""));
}

/** Whether an app says it is set up: "absent" when the hub did not ask it (not installed, no access). */
export function setupOf(apps: AppAnswer<AttentionItem>[] | undefined, id: string): "done" | "todo" | "unknown" | "absent" {
  const a = apps?.find((x) => x.id === id);
  if (!a) return apps ? "absent" : "unknown";
  if (a.state !== "answered") return "unknown";
  return a.items.some((i) => i.id === "setup") ? "todo" : "done";
}

/** My work: everything but on call, in time order. On call now: the shifts that hold `now`. */
export function agendaParts(apps: AppAnswer<AgendaItem>[], now: Date) {
  const all = apps.flatMap((a) => a.state === "answered" ? a.items.map((i) => ({ ...i, app: a.id, appTitle: a.title })) : []);
  const t = now.getTime();
  const shifts = all.filter((i) => i.kind === "on_call").sort((x, y) => x.start.localeCompare(y.start));
  return {
    mine: all.filter((i) => i.kind !== "on_call" && (i.end ? Date.parse(i.end) > t : Date.parse(i.start) >= t - 3_600_000)).sort((x, y) => x.start.localeCompare(y.start)),
    onCallNow: shifts.filter((i) => Date.parse(i.start) <= t && (!i.end || Date.parse(i.end) > t)),
    onCallNext: shifts.find((i) => Date.parse(i.start) > t) ?? null,
  };
}

export const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
