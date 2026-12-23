import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import { useCan } from "../../api/useCan";
import type { Detail, ResourceOut } from "../api";
import type { CodeStatus } from "./parts";

export type OwnStatus = "codable" | "cloud_made" | "elsewhere" | "omnikrux";
export interface Ownership { status: OwnStatus; reason: string | null; parent_id: string | null; environment_id: string | null }
export interface Look { code: string; text: string; tone: "bad" | "warn" }
export const OWN_LABEL: Record<OwnStatus, string> = { codable: "Not in code yet", cloud_made: "Made by the cloud", elsewhere: "Owned elsewhere", omnikrux: "In OmniKrux" };

export interface InventoryType { type: string; label: string; count: number; problems: number; bad?: number; warn?: number; typed: boolean }
export interface Inventory {
  read_at: string | null; scanning: boolean;
  left_out?: Record<string, number>;
  totals: { resources: number; types: number; ownership: Record<OwnStatus, number> };
  categories: { name: string; types: InventoryType[] }[];
}
export type CellValue = string | number | boolean | null | string[];
export interface Row {
  id: string; name: string; native_id: string; region: string | null; account_id: string; state: string | null; tags: Record<string, string>;
  created_at: string | null; ownership: Ownership; looks: Look[]; cells: Record<string, CellValue>; status?: CodeStatus | null;
}
export interface Column { key: string; label: string }
export interface TypeRows { type: string; label: string; category: string; read_at: string | null; columns: Column[]; rows: Row[]; total: number; next: string | null }

export type ScannedResource = ResourceOut["resource"] & {
  ownership?: Ownership; looks?: Look[]; cells?: Record<string, CellValue>;
};
export interface Inspected {
  resource: ScannedResource & { state_id?: string | null; writable?: boolean; expires?: string | null }; detail?: Detail | null; properties?: unknown; properties_read_at?: string | null;
}

export type StepStatus = "waiting" | "reading" | "done" | "denied" | "not_enabled" | "failed";
export interface Scan { running: boolean; started_at: string | null; finished_at: string | null; steps: { service: string; region: string | null; status: StepStatus; count: number | null }[] }
export interface CoverageAccount {
  id: string; name: string; read_at: string | null; tried_at?: string | null; next_scan_at: string | null; regions: { region: string; enabled: boolean }[];
  services: { service: string; region: string | null; status: "read" | "denied" | "not_enabled" | "failed"; count: number | null; action: string | null; message: string | null }[];
}
export interface Coverage { accounts: CoverageAccount[] }
/** Reads that failed or were refused for one account: the one count the home and the banner share. */
export const missedReads = (a?: CoverageAccount) => (a?.services ?? []).filter(s => s.status === "failed" || s.status === "denied").length;
export interface Tile { id: string; native_id?: string; name: string; type: string; kind: string | null; state: string | null; ownership: Ownership; looks: Look[]; grade?: "A" | "B" | "C" | "D" | "F" | null; drift?: number }
export interface Territory { service: string; env: string | null; region: string | null; protected: boolean; grade?: Tile["grade"]; drift?: number; tiles: Tile[] }
export interface MapOut { read_at: string | null; regions: (string | null)[]; territories: Territory[]; fog: { cloud_made: Tile[]; elsewhere: Tile[]; no_service: Tile[] } }

const BASE = "/api/infra";
const query = (p: Record<string, string | number | null | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(p)) if (v !== null && v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
};

/** Every 5 s while a scan runs, else every minute. */
export const useInventory = (account: string, region: string) => useQuery({
  queryKey: ["infra", "inventory", account, region], queryFn: () => getJson<Inventory>(`${BASE}/inventory${query({ account, region })}`),
  refetchInterval: q => (q.state.data?.scanning ? 5_000 : 60_000),
});
export const PAGE = 100;
export const useTypeRows = (type: string, account: string, region: string, q: string, scanning: boolean, sort?: string, dir?: string) => useInfiniteQuery({
  queryKey: ["infra", "type", type, account, region, q, sort, dir], initialPageParam: "",
  queryFn: ({ pageParam }) => getJson<TypeRows>(`${BASE}/inventory/${encodeURIComponent(type)}${query({ account, region, q, cursor: pageParam, limit: PAGE, sort, dir })}`),
  getNextPageParam: p => p.next ?? undefined,
  // The table and its focused header stay mounted while a new sort loads; rows of another search or filter are never kept.
  placeholderData: (prev, prevQuery) => (prevQuery && prevQuery.queryKey.slice(0, 6).join("") === ["infra", "type", type, account, region, q].join("") ? prev : undefined),
  refetchInterval: scanning ? 5_000 : 60_000,
});
/** A type's column names, for an Inspector opened without its table. */
export const useColumns = (type: string | undefined) => useQuery({
  queryKey: ["infra", "columns", type], enabled: !!type, staleTime: Infinity,
  queryFn: () => getJson<TypeRows>(`${BASE}/inventory/${encodeURIComponent(type!)}?limit=1`),
});
export const useInspected = (id: string) => useQuery({ queryKey: ["infra", "resource", id], queryFn: () => getJson<Inspected>(`${BASE}/resources/${encodeURIComponent(id)}`), refetchInterval: 60_000 });
export const useCoverage = (account: string) => useQuery({ queryKey: ["infra", "coverage", account], queryFn: () => getJson<Coverage>(`${BASE}/coverage${query({ account })}`), refetchInterval: 60_000, staleTime: 5_000, enabled: useCan("infra", "viewer") }); // staleTime: the header and the home both ask, so the second one does not ask again
/** The brief: every 2 seconds while a scan runs. */
export const useScan = (account: string) => useQuery({
  queryKey: ["infra", "scan", account], queryFn: () => getJson<Scan>(`${BASE}/scan${query({ account })}`), enabled: useCan("infra", "viewer"),
  refetchInterval: q => (q.state.data?.running ? 2_000 : 15_000),
});
export const useMap = (account: string) => useQuery({ queryKey: ["infra", "map", account], queryFn: () => getJson<MapOut>(`${BASE}/map${query({ account })}`), refetchInterval: 60_000 });
