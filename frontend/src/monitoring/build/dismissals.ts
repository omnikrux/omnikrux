export const DISMISSED_KEY = "omnikrux.monitoring.recommendations.dismissed";
const MAX_DISMISSED = 500;

/** Kept when storage is blocked or full, so a dismissal still holds until the page is closed. */
let memory: string[] = [];

function load(): string[] {
  let stored: string[] = [];
  try {
    const data: unknown = JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? "[]");
    if (Array.isArray(data)) stored = data.filter((x): x is string => typeof x === "string");
  } catch {
    // unreadable or blocked: only the in-memory list is left
  }
  // What a failed write kept in memory is still dismissed; what another tab wrote is too.
  const have = new Set(stored);
  return [...stored, ...memory.filter((e) => !have.has(e))];
}

/** The keys dismissed in this scope (a dashboard id, or `explore:{project id}`). */
export function readDismissed(scope: string): Set<string> {
  const prefix = `${scope}|`;
  const out = new Set<string>();
  for (const entry of load()) if (entry.startsWith(prefix)) out.add(entry.slice(prefix.length));
  return out;
}

export function dismiss(scope: string, key: string): void {
  const entry = `${scope}|${key}`;
  const next = [...load().filter((e) => e !== entry), entry].slice(-MAX_DISMISSED);
  try {
    localStorage.setItem(DISMISSED_KEY, JSON.stringify(next));
    memory = [];
  } catch {
    memory = next; // storage is blocked or full: the dismissal lives in memory
  }
}
