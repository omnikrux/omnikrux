// The rail's dots come from the answer Today already reads (same query, no extra request).
import { useAttention } from "../today/today";

export interface RailStatus {
  tone: "critical" | "warning" | "unread";
  /** Critical plus warning items, the number shown beside a name. */
  count: number;
  /** Plain words for the tooltip and the accessible name: "2 critical", "could not be read". */
  text: string;
}

/** The dot an app gets, or none when it was read and nothing needs someone. */
export function statusOf(apps: { id: string; state: string; partial: unknown[]; items: { id: string; severity: string }[] }[] | undefined): Map<string, RailStatus> {
  const out = new Map<string, RailStatus>();
  for (const a of apps ?? []) {
    const read = a.state === "answered", items = read ? a.items.filter((i) => i.id !== "setup") : [];
    const c = items.filter((i) => i.severity === "critical").length, w = items.filter((i) => i.severity === "warning").length;
    const text = read ? [c && `${c} critical`, w && `${w} warning${w > 1 ? "s" : ""}`, a.partial.length && "partly read"].filter(Boolean).join(", ") : "could not be read";
    if (text) out.set(a.id, { tone: c ? "critical" : w ? "warning" : "unread", count: c + w, text });
  }
  return out;
}

/** Nothing is drawn until the answer arrives, and not at all when it fails: no data is not a clean bill. */
export function useRailStatus(ids: string[]): Map<string, RailStatus> {
  const q = useAttention();
  // A failed read, also after a good one, says "could not be read" for every app Today reads: old or no dots would look like all fine.
  if (q.isError) return new Map(ids.map((id) => [id, { tone: "unread", count: 0, text: "could not be read" } as RailStatus]));
  return statusOf(q.data?.apps);
}
