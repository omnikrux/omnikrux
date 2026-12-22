// The rail's dots come from the answer Today already reads (same query, no extra request).
import { useAttention } from "../today/today";

export interface RailStatus {
  tone: "critical" | "warning" | "unread";
  /** Critical plus warning items, the number shown beside a name. */
  count: number;
  /** Plain words for the tooltip and the accessible name: "2 critical", "could not be read". */
  text: string;
}

const many = (n: number, word: string) => `${n} ${word}`;

/** The dot an app gets, or none when it was read and nothing needs someone. */
export function statusOf(apps: { id: string; state: string; partial: unknown[]; items: { id: string; severity: string }[] }[] | undefined): Map<string, RailStatus> {
  const out = new Map<string, RailStatus>();
  for (const a of apps ?? []) {
    if (a.state !== "answered") { out.set(a.id, { tone: "unread", count: 0, text: "could not be read" }); continue; }
    const items = a.items.filter((i) => i.id !== "setup");
    const c = items.filter((i) => i.severity === "critical").length, w = items.filter((i) => i.severity === "warning").length;
    const part = a.partial.length ? "partly read" : "";
    if (c || w) out.set(a.id, { tone: c ? "critical" : "warning", count: c + w, text: [c && many(c, "critical"), w && many(w, w === 1 ? "warning" : "warnings"), part].filter(Boolean).join(", ") });
    else if (part) out.set(a.id, { tone: "unread", count: 0, text: part });
  }
  return out;
}

/** Nothing is drawn until the answer arrives, and not at all when it fails: no data is not a clean bill. */
export function useRailStatus(): Map<string, RailStatus> {
  return statusOf(useAttention().data?.apps);
}
