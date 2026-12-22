import { useQuery } from "@tanstack/react-query";
import { deleteEmpty, getJson, postJson } from "../../api/http";
import { KEY, useWrite } from "../api";
import type { Severity } from "../model";

// The shapes /api/secops/fix-first and /api/secops/exposure answer with (backend/omnikrux/secops/exposureapi.py).
export type Why = "internet_facing" | "may_be_reachable" | "known_exploited" | "epss" | "admin_port" | "public_database" | "open_api" | "identity";
export interface ExploitData { loaded_at: string | null; kev_date: string | null; epss_date: string | null; error: string | null }
export interface FixItem {
  id: string; check?: string; severity: Severity; title: string; repo: { full_name: string } | null; place?: string; path: string; line: number | null;
  fixable: boolean; rank: number; why: Why[]; epss: number | null; reason?: string;
  members?: FixItem[]; // equal findings of one cluster, grouped by the server: this row stands for all of them
}
export interface FixFirstApi { items: FixItem[]; exploit_data: ExploitData }
export interface EntryPoint {
  id: string; address: string; port: number | null;
  kind: "ingress" | "load_balancer" | "node_port" | "external_ip" | "security_group" | "database" | "storage" | "kubernetes_api" | "other";
  reach: "internet" | "may_be_reachable"; sources: ("repo" | "live" | "cloud")[];
  place: { kind: "repo" | "cluster" | "cloud"; id: string; name: string };
  repo_file: { repo_id: string; path: string; line: number | null } | null;
  behind: { workload: string; namespace: string; image: string; image_id: string | null }[];
  worst: { vuln_id: string; severity: Severity; kev: boolean; epss: number | null } | null;
  severity?: Severity | null; advice?: { why: string; steps: string } | null;
  rank: number | null; public: { reason: string; by: string; at: string } | null; finding_ids: string[];
}
export interface ExposureApi {
  sources: { repos: { read: number; not_checked: { name: string; reason: string }[] }; clusters: { id: string; name: string; read: boolean; reason: string | null }[]; clouds: { id: string; name: string; read: boolean; reason: string | null }[] };
  exploit_data: ExploitData; entry_points: EntryPoint[];
}

export const useFixFirst = () => useQuery({ queryKey: [...KEY, "fix-first"], queryFn: () => getJson<FixFirstApi>("/api/secops/fix-first") });
export const useExposure = () => useQuery({ queryKey: [...KEY, "exposure"], queryFn: () => getJson<ExposureApi>("/api/secops/exposure") });
export const useMarkPublic = () => useWrite((a: { id: string; reason: string | null }) => {
  const url = `/api/secops/exposure/${encodeURIComponent(a.id)}/public`;
  return a.reason === null ? deleteEmpty(url) : postJson(url, { reason: a.reason });
});

const DAY = 864e5;
/** The Exploit data line of Overview and Exposure. */
export function exploitLine(d: ExploitData, now = Date.now()): { ok: boolean; text: string } {
  if (!d.loaded_at) return { ok: false, text: "Exploit data not loaded yet." };
  const at = new Date(d.loaded_at);
  const days = Math.floor((now - at.getTime()) / DAY);
  if (d.error || days >= 1) return { ok: false, text: `Exploit data not loaded (last load ${days < 1 ? "today" : days === 1 ? "1 day ago" : `${days} days ago`}). Order uses severity only.` };
  return { ok: true, text: `KEV and EPSS loaded today ${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` };
}
