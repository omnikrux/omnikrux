// Explore's trail of past queries, per project, in browser storage. Every access is guarded:
// blocked or damaged storage only loses the trail, never breaks the page. A query is kept once: two
// texts that differ only in spacing outside quotes are the same entry, whatever source they ran on,
// and the newest keeps its source.

export const TRAIL_PREFIX = "omnikrux.monitoring.explore.trail.";
export const TRAIL_MAX = 20;
export const TRAIL_SHOWN = 8;
/** The longest text kept, as the tab's view keeps it. */
const MAX_TEXT = 10000;

/**
 * The chips that wrote a query (the builder's metric or stream, split and Only values), and the
 * Logs field's own text if one was typed: picking the entry brings them back with the query.
 */
export type TrailChips = { metric: string | null; stream: boolean; split: string | null; only: Record<string, string>; logs?: string };

/**
 * One kept query. `sourceName` and `sourceType` are the source it ran on, as they were then: a chip
 * can still name it, and its language is known, once the project no longer links that source.
 */
export type TrailEntry = {
  expr: string; sourceId: string; at: number; sourceName?: string; sourceType?: "prometheus" | "loki"; chips?: TrailChips;
};

const shortText = (v: unknown, max = 200): v is string => typeof v === "string" && v.length > 0 && v.length <= max;

/** Stored chips that read as chips; anything else is dropped (the entry is kept without them). */
function readChips(x: unknown): TrailChips | null {
  if (x === null || typeof x !== "object") return null;
  const { metric, stream, split, only, logs } = x as Record<string, unknown>;
  if (!(metric === null || shortText(metric)) || typeof stream !== "boolean" || !(split === null || shortText(split))) return null;
  if (only === null || typeof only !== "object" || Array.isArray(only)) return null;
  const pairs = Object.entries(only as Record<string, unknown>);
  if (pairs.length > 20 || !pairs.every(([k, v]) => shortText(k) && typeof v === "string" && v.length <= 1000)) return null;
  const out: TrailChips = { metric, stream, split, only: Object.fromEntries(pairs) as Record<string, string> };
  if (shortText(logs, MAX_TEXT)) out.logs = logs;
  return out;
}

const entry = (x: unknown): x is TrailEntry => {
  if (x === null || typeof x !== "object") return false;
  const { expr, sourceId, at } = x as Record<string, unknown>;
  return typeof expr === "string" && expr.length > 0 && expr.length <= MAX_TEXT
    && typeof sourceId === "string" && sourceId.length > 0
    && typeof at === "number" && Number.isFinite(at);
};

/** An entry's named fields; a source name or kind that doesn't read as one is dropped. */
function kept(x: TrailEntry): TrailEntry {
  const out: TrailEntry = { expr: x.expr, sourceId: x.sourceId, at: x.at };
  if (typeof x.sourceName === "string" && x.sourceName.length > 0 && x.sourceName.length <= 200) out.sourceName = x.sourceName;
  if (x.sourceType === "prometheus" || x.sourceType === "loki") out.sourceType = x.sourceType;
  const chips = readChips(x.chips);
  if (chips) out.chips = chips;
  return out;
}

/** The text a query is compared by: trimmed, each run of spaces outside quotes one space. */
export function normalizeQuery(expr: string): string {
  const text = expr.trim();
  let out = "";
  let quote: string | null = null;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote !== null) {
      out += c;
      if (quote !== "`" && c === "\\" && i + 1 < text.length) out += text[++i];
      else if (c === quote) quote = null;
    } else if (/\s/.test(c)) {
      if (!out.endsWith(" ")) out += " ";
    } else {
      if (c === '"' || c === "'" || c === "`") quote = c;
      out += c;
    }
  }
  return out;
}

/** Keeps the last of each query, in order: the newest copy (and its source) wins. */
function once(entries: TrailEntry[]): TrailEntry[] {
  const seen = new Set<string>();
  const kept: TrailEntry[] = [];
  for (let i = entries.length - 1; i >= 0; i--) {
    const key = normalizeQuery(entries[i].expr);
    if (seen.has(key)) continue;
    seen.add(key);
    kept.push(entries[i]);
  }
  return kept.reverse();
}

/** The project's trail, oldest first, each query once, at most twenty. Blocked or damaged storage is `[]`. */
export function readTrail(projectId: string): TrailEntry[] {
  try {
    const raw = localStorage.getItem(TRAIL_PREFIX + projectId);
    if (!raw) return [];
    const data: unknown = JSON.parse(raw);
    if (!Array.isArray(data)) return [];
    return once(data.filter(entry).map(kept)).slice(-TRAIL_MAX);
  } catch {
    return [];
  }
}

/** Adds an entry at the end (an equal query, on any source, moves there as this one); the trail as it now is. */
export function pushTrail(projectId: string, item: TrailEntry): TrailEntry[] {
  const key = normalizeQuery(item.expr);
  const next = [...readTrail(projectId).filter((e) => normalizeQuery(e.expr) !== key), kept(item)].slice(-TRAIL_MAX);
  try {
    localStorage.setItem(TRAIL_PREFIX + projectId, JSON.stringify(next));
  } catch {
    // storage is blocked or full: the trail lasts as long as the page
  }
  return next;
}

export function clearTrail(projectId: string): void {
  try {
    localStorage.removeItem(TRAIL_PREFIX + projectId);
  } catch {
    // storage is blocked: nothing was kept
  }
}
