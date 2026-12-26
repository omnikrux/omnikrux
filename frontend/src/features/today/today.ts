// Today reads other apps only through the hub (`/api/hub/across/<topic>`, the X71 contract): an app
// that did not answer is a gap on the coverage line, never "nothing needs you".
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import type { Gap } from "../../design/Coverage";

export type Severity = "critical" | "warning" | "info";
export interface AttentionItem { id: string; severity: Severity; label: string; title: string; detail: string | null; link: string; at: string | null; owner?: { id: string; name: string } | null; can_own?: boolean }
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
  const q = new URLSearchParams({ start: localIso(start), end: localIso(end) });
  return useQuery({
    queryKey: ["hub", "across", "agenda", q.toString()], queryFn: ({ signal }) => getJson<Across<AgendaItem>>(`/api/hub/across/agenda?${q}`, signal),
    refetchInterval: REFRESH_MS, retry: false,
  });
}

/** A task given to a person (the `work` topic, as Calendar's board reads it). */
export interface WorkItem { id: string; app: string; title: string; detail: string | null; due: string | null; state: "open" | "done"; mine: boolean; link: string }
export const useWork = () => useQuery({
  queryKey: ["hub", "across", "work"], queryFn: ({ signal }) => getJson<Across<WorkItem>>("/api/hub/across/work", signal),
  refetchInterval: REFRESH_MS, retry: false,
});

/** The coverage line's gaps: who did not answer, who answered only in part. */
export function gapsOf(apps: AppAnswer<unknown>[]): Gap[] {
  return apps.flatMap((a): Gap[] => a.state === "not_answered" ? [{ name: a.title, kind: "unreachable", why: a.why }]
    : a.state === "failed" ? [{ name: a.title, kind: "failed", why: a.why }]
    : a.partial.length ? [{ name: a.title, kind: "partly", why: a.partial.some((p) => p.why) ? a.partial.map((p) => p.why ? `${p.name}: ${p.why}` : `Could not read ${p.name}.`).join(" ") : `Could not read ${a.partial.map((p) => p.name).join(", ")}.` }]
    : []);
}

const RANK: Record<Severity, number> = { critical: 0, warning: 1, info: 2 };
// A cluster that cannot be reached is only "unreachable": a pod failing now comes before it.
const unreached = (id: string) => Number(id.startsWith("cluster:"));
/** Every answered item but the `setup` ones (they feed Get started), worst first, then what fails now before what is only unreachable, then newest, then by app, so two loads never differ. */
export function attentionRows(apps: AppAnswer<AttentionItem>[]) {
  return apps.flatMap((a) => a.state === "answered" ? a.items.filter((i) => i.id !== "setup").map((i) => ({ ...i, app: a.id, appTitle: a.title })) : [])
    .sort((x, y) => RANK[x.severity] - RANK[y.severity] || unreached(x.id) - unreached(y.id) || (y.at ?? "").localeCompare(x.at ?? "") || x.app.localeCompare(y.app));
}

type Row = ReturnType<typeof attentionRows>[number];
/**
 * Rows by app, each app's worst first. `limit` picks that many in all, taking one from each app in turn
 * (the app with the worst row first), so one app with many findings cannot push the others out.
 */
export function groupByApp(rows: Row[], limit = Infinity): { app: string; appTitle: string; total: number; rows: Row[] }[] {
  const groups = new Map<string, Row[]>();
  for (const r of rows) groups.set(r.app, [...(groups.get(r.app) ?? []), r]); // rows arrive worst first
  const order = [...groups.values()];
  const taken = new Map<string, Row[]>();
  for (let round = 0, n = 0; n < limit && order.some((g) => g.length > round); round++)
    for (const g of order) if (g[round] && n < limit) { taken.set(g[0].app, [...(taken.get(g[0].app) ?? []), g[round]]); n++; }
  return order.filter((g) => taken.has(g[0].app)).map((g) => ({ app: g[0].app, appTitle: g[0].appTitle, total: g.length, rows: taken.get(g[0].app)! }));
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
  const shifts = all.filter((i) => i.kind === "on_call").sort(byStart);
  return {
    // A task is due on a day: it stays all that day. Anything else without an end stays an hour after it starts.
    mine: all.filter((i) => i.kind !== "on_call" && (i.end ? Date.parse(i.end) > t : Date.parse(i.start) >= (i.kind === "task" ? startOfDay(now).getTime() : t - 3_600_000))).sort(byStart),
    onCallNow: shifts.filter((i) => Date.parse(i.start) <= t && (!i.end || Date.parse(i.end) > t)),
    onCallNext: shifts.find((i) => Date.parse(i.start) > t) ?? null,
  };
}

const KIND_WORD = { meeting: "Meeting", task: "Task", window: "Maintenance", on_call: "On call" } as const;
export interface MyRow { key: string; at: string | null; late?: boolean; timed: boolean; title: string; sub: string; link: string | null }
/**
 * My work: what is given to me and past its date, then the next 7 days (what is planned and what
 * falls due, together), then at most 5 due later, then at most 5 given to me with no date.
 */
export function myWork(planned: ReturnType<typeof agendaParts>["mine"], work: AppAnswer<WorkItem>[], now: Date): MyRow[] {
  const given = work.flatMap((a) => a.state === "answered" ? a.items.filter((i) => i.mine && i.state === "open").map((i) => ({ ...i, appTitle: a.title })) : []);
  const today = startOfDay(now).getTime(), end = addDays(now, 7).getTime();
  const day = (due: string) => new Date(`${due}T00:00:00`).getTime(); // a due date is a day where the person is
  const row = (i: (typeof given)[number], late = false): MyRow => ({
    key: `${i.app}:${i.id}`, at: i.due && `${i.due}T00:00:00`, late, timed: false, title: i.title, link: i.link,
    sub: [late && "Overdue", i.app === "secops" ? "Finding" : "Task", i.appTitle, i.detail].filter(Boolean).join(", "),
  });
  const dated = given.filter((i) => i.due).sort((a, b) => a.due!.localeCompare(b.due!));
  const listed = new Set(given.map((i) => `${i.app}:${i.id}`)); // a Compliance task is in both answers
  const soon = [
    // <= end: a critical finding is due in 7 days by default, and that counts
    ...dated.filter((i) => day(i.due!) >= today && day(i.due!) <= end).map((i) => row(i)),
    ...planned.filter((i) => !listed.has(`${i.app}:${i.id}`)).map((i): MyRow => ({
      key: `${i.app}:${i.id}`, at: i.start, timed: i.kind !== "task", title: i.title, link: i.link,
      sub: [KIND_WORD[i.kind], i.appTitle, i.detail].filter(Boolean).join(", "),
    })),
  ].sort((a, b) => Date.parse(a.at!) - Date.parse(b.at!));
  return [...dated.filter((i) => day(i.due!) < today).map((i) => row(i, true)), ...soon,
    ...dated.filter((i) => day(i.due!) > end).slice(0, 5).map((i) => row(i)), ...given.filter((i) => !i.due).slice(0, 5).map((i) => row(i))];
}

const byStart = (x: { start: string }, y: { start: string }) => Date.parse(x.start) - Date.parse(y.start);
/** The time with the browser's own offset (2026-12-17T00:00:00+02:00), so apps cut days where the person's day starts. */
export function localIso(d: Date): string {
  const p = (n: number) => String(Math.trunc(Math.abs(n))).padStart(2, "0");
  const off = -d.getTimezoneOffset();
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}${off < 0 ? "-" : "+"}${p(off / 60)}:${p(off % 60)}`;
}
export const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
export const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);

/** The page for everybody (`/api/hub/incidents`): only these fields reach it. `state` is the hub's word for Monitoring. */
export interface IncidentLine { id: string; title: string; severity: Severity; state: "nobody" | "taken" | "fixed"; since: string; until: string | null; who: string | null; what: string | null; recovered?: boolean }
export interface IncidentsAnswer { read_at: string; state: "answered" | "not_answered" | "off" | "not_installed"; items: IncidentLine[] }
export const useIncidentLines = () => useQuery({
  queryKey: ["hub", "incidents"], queryFn: ({ signal }) => getJson<IncidentsAnswer>("/api/hub/incidents", signal), refetchInterval: REFRESH_MS, retry: false,
});

/** One sentence for an incident: who has it, how bad, since when, and how it ended. */
export function incidentWords(i: IncidentLine, ago: (iso: string) => string): string {
  if (i.state === "fixed") return `${i.recovered ? "Fixed" : "Closed"}${i.until ? ` ${ago(i.until)}` : ""}${i.what ? `: ${i.what}` : ""}`;
  return `${i.who && i.state === "taken" ? `${i.who} is on it` : "Nobody has it yet"}, ${i.severity}, open since ${ago(i.since)}`;
}

/** "I am on it" from Today: the same route Monitoring uses. A 409 says who has it now and is never retried. */
export function useTakeIncident(onFail?: (id: string, message: string) => void) {
  const client = useQueryClient();
  return useMutation<void, Error, string>({
    mutationFn: async (id) => {
      let res: Response;
      try {
        res = await fetch(`/api/monitoring/incidents/${encodeURIComponent(id)}/take`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ over: null }) });
      } catch { throw new Error("OmniKrux didn't answer. Check that it's running, then try again."); }
      if (res.ok) return;
      const body = await res.json().catch(() => null) as { detail?: { message?: unknown } } | null;
      throw new Error(typeof body?.detail?.message === "string" ? body.detail.message : "The incident couldn't be taken. Try again.");
    },
    onSuccess: (_v, id) => onFail?.(id, ""),
    onError: (err, id) => onFail?.(id, err.message),
    onSettled: () => Promise.all([
      client.invalidateQueries({ queryKey: ["hub", "across"] }), client.invalidateQueries({ queryKey: ["hub", "incidents"] }),
      client.invalidateQueries({ queryKey: ["monitoring", "incidents"] }), client.invalidateQueries({ queryKey: ["audit"] }),
    ]),
  });
}
