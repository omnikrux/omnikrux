import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import type { AuditChain, AuditPage } from "../../api/types";

export interface AuditFilters {
  /** A cluster id; "" for every cluster. */
  cluster: string;
  /** An action name (`scale`, `port_forward`, ...); "" for every action. */
  action: string;
  /** Matched by the server against cluster, namespace, kind, name, actor, action, message and details. */
  text: string;
  /** An empty value shows all activity. */
  outcome: "" | "failed";
  /** An actor exactly as recorded; "" for everyone. */
  who: string;
  /** The reader's own days (YYYY-MM-DD), both included; "" for no limit. */
  from: string;
  to: string;
}

export const NO_AUDIT_FILTER: AuditFilters = { cluster: "", action: "", text: "", outcome: "", who: "", from: "", to: "" };

export const AUDIT_PAGE_SIZE = 100;
/** The list keeps the newest 20 pages (2000 records) in memory; an invalidation refetches no more than that. */
export const AUDIT_MAX_PAGES = 20;

export function auditQueryKey(filters: AuditFilters) {
  return ["audit", filters.cluster, filters.action, filters.text.trim(), filters.outcome, filters.who, filters.from, filters.to] as const;
}

/** Midnight where the reader is, `after` days past the day; undefined for no (or no whole) date. */
function midnight(day: string, after = 0): string | undefined {
  const d = new Date(`${day}T00:00:00`);
  if (Number.isNaN(d.getTime())) return undefined;
  d.setDate(d.getDate() + after);
  return d.toISOString();
}

function path(filters: AuditFilters, before: number | undefined): string {
  const q = new URLSearchParams();
  if (filters.cluster) q.set("cluster", filters.cluster);
  if (filters.action) q.set("action", filters.action);
  if (filters.text.trim()) q.set("q", filters.text.trim());
  if (filters.outcome) q.set("outcome", filters.outcome);
  if (filters.who) q.set("who", filters.who);
  const since = midnight(filters.from), until = midnight(filters.to, 1);
  if (since) q.set("since", since);
  if (until) q.set("until", until);
  if (before !== undefined) q.set("before", String(before));
  q.set("limit", String(AUDIT_PAGE_SIZE));
  return `/api/audit?${q.toString()}`;
}

/**
 * The audit log, newest first, a page at a time: each older page continues from the previous page's
 * `next_before`. Another filter starts again from the newest (never showing the last filter's rows
 * as this one's). The query key starts with "audit", which a change or a port-forward invalidates.
 */
export function useAudit(filters: AuditFilters) {
  return useInfiniteQuery({
    queryKey: auditQueryKey(filters),
    queryFn: ({ pageParam, signal }) => getJson<AuditPage>(path(filters, pageParam), signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (last, all) => (all.length >= AUDIT_MAX_PAGES ? undefined : last.next_before ?? undefined),
    retry: false,
  });
}

/** The chain check; the hub keeps its answer a few minutes, so this asks no more often than that. */
export function useAuditChain() {
  return useQuery({ queryKey: ["audit", "chain"], queryFn: ({ signal }) => getJson<AuditChain>("/api/audit/chain", signal), refetchInterval: 300_000 });
}

export type ExportFormat = "csv" | "json";

/** Every record started between two dates (both included, UTC), with the chain's verdict and hashes. */
export function auditExportUrl(start: string, end: string, format: ExportFormat): string {
  return `/api/audit/export?${new URLSearchParams({ start, end, format }).toString()}`;
}
