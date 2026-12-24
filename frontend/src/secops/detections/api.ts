import { keepPreviousData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getJson, postJson, putJson } from "../../api/http";
import type { Plan } from "../../api/types";
import { KEY, useWrite } from "../api";
import type { Severity } from "../model";

// The shapes /api/secops/detections answers with (backend/omnikrux/secops/detections/api.py).
export type DetSource = "omnikrux" | "cloud" | "events" | "falco" | "k8saudit";
export type DetState = "new" | "looked" | "dismissed";
export interface Detection {
  id: string; time: string; rule_id: string; rule_title: string; severity: Severity; source: DetSource;
  actor: string | null; actor_kind: string; state: DetState; finding_id: string | null;
  place: { kind: string; account?: string | null; cluster?: string | null; namespace?: string | null; resource?: string | null };
}
export interface DetFull extends Detection { why: string; check: string; fields: Record<string, unknown> }
export interface Rule {
  id: string; title: string; source: DetSource; severity: Severity; on: boolean; why: string; check: string;
  settings: { night?: { from: string; to: string }; production_only?: boolean; leave_out_trivy?: boolean }; tz: string | null;
}
export interface K8sAudit { enabled: boolean; receiving: boolean; last_event_at: string | null; policy_yaml: string | null; webhook_config_yaml: string | null; apiserver_flags: string[] }
export interface FalcoState { installed: boolean; version: string | null; nodes_total: number; nodes_running: number; last_alert_at: string | null; self_run: boolean }
export interface SourceRow {
  key: string; source: DetSource; place: string; state: string; last_read_at: string | null; error: string | null;
  note?: string; falco?: FalcoState; k8saudit?: K8sAudit;
}
export interface Filters { source: string; rule: string; state: string; severity: string; hours: number }

const base = "/api/secops/detections";
const qs = (f: Filters) => {
  const p = new URLSearchParams();
  if (f.source) p.set("source", f.source);
  if (f.rule) p.set("rule", f.rule);
  if (f.state === "new" || f.state === "looked" || f.state === "dismissed") p.set("state", f.state);
  if (f.severity) p.set("severity", f.severity);
  p.set("since", new Date(Date.now() - f.hours * 3.6e6).toISOString()); // read at each fetch so Refresh slides the window
  return p;
};

/** Newest first, 100 a page; "Not dismissed" is filtered by the screen because the API takes one state. */
export const useDetections = (f: Filters) => useInfiniteQuery({
  queryKey: [...KEY, "detections", f], initialPageParam: "", refetchInterval: 30_000,
  queryFn: ({ pageParam }) => { const p = qs(f); if (pageParam) p.set("cursor", pageParam); return getJson<{ items: Detection[]; cursor: string | null }>(`${base}?${p}`); },
  placeholderData: keepPreviousData,
  getNextPageParam: l => l.cursor ?? undefined,
});
export const useDetection = (id: string) => useQuery({ queryKey: [...KEY, "detection", id], queryFn: () => getJson<DetFull>(`${base}/${encodeURIComponent(id)}`) });
export const useRules = () => useQuery({ queryKey: [...KEY, "detection-rules"], queryFn: () => getJson<Rule[]>(`${base}/rules`) });
export const useSources = () => useQuery({ queryKey: [...KEY, "detection-sources"], refetchInterval: 30_000, queryFn: () => getJson<SourceRow[]>(`${base}/sources`) });
export const useSetState = () => useWrite(({ id, state }: { id: string; state: DetState }) => postJson(`${base}/${encodeURIComponent(id)}/state`, { state }), false); // the caller refreshes once after a whole group
export const useSetRule = () => useWrite(({ id, ...changed }: { id: string; on?: boolean; settings?: Omit<Partial<Rule["settings"]>, "night"> & { night?: { from?: string; to?: string } } }) => putJson(`${base}/rules/${encodeURIComponent(id)}`, changed));
export const planFalco = (cluster: string, k8saudit: boolean) => postJson<Plan>(`${base}/falco/${encodeURIComponent(cluster)}/plan`, { k8saudit });
