// The trail: the project's last queries as a toolbar of chips. One tab stop (the current query, or
// the newest); ← and → move between them; Enter or a click brings one back with its source. Each
// chip's title names its source; a chip from another source says so on its face, and the page says
// when picking one switched the source (`note`, a polite status beside the chips).

import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { normalizeQuery, type TrailEntry } from "./trailStore";
import s from "./ExplorePage.module.css";

const SHORT = 38;
/** One chip per query: the trail keeps each text once, whatever source it ran on. */
export const trailKey = (e: Pick<TrailEntry, "expr">) => normalizeQuery(e.expr);
const short = (text: string) => (text.length > SHORT ? `${text.slice(0, SHORT)}…` : text);
/** Cut in the middle, so both ends of a long name stay readable. */
const middle = (text: string, max: number) => (text.length > max ? `${text.slice(0, max - 9)}…${text.slice(-8)}` : text);

/**
 * What a chip shows so chips can be told apart: what its chips chose (`metric · namespace=a · by
 * pod`); else its text, from where it first differs from a chip that would read the same.
 */
export function chipFace(entry: Pick<TrailEntry, "expr" | "chips">, others: readonly Pick<TrailEntry, "expr">[] = []): string {
  const c = entry.chips;
  if (c) {
    const parts = [
      ...(c.metric ? [middle(c.metric, 26)] : []),
      ...Object.entries(c.only).filter(([, v]) => v !== "").map(([k, v]) => `${k}=${v}`),
      ...(c.split ? [`by ${c.split}`] : []),
    ];
    if (parts.length > 0) return middle(parts.join(" · "), SHORT + 22);
  }
  const text = entry.expr;
  const face = short(text);
  let shared = 0;
  for (const other of others) {
    if (other.expr === text || short(other.expr) !== face) continue;
    let i = 0;
    while (i < text.length && text[i] === other.expr[i]) i++;
    shared = Math.max(shared, i);
  }
  if (shared === 0) return face;
  // Back to the start of the part that differs (a matcher, an argument), a little at most.
  let from = shared;
  while (from > 0 && shared - from < 24 && !"{(, ".includes(text[from - 1])) from--;
  return `…${short(text.slice(from))}`;
}

/**
 * A chip's words: its (cut) text, plus ` · {source}` when it ran on another source than the one
 * shown; its title is the whole text and its source. A source the project no longer links says so,
 * by the name the trail kept when there is one.
 */
export function trailWords(
  entry: Pick<TrailEntry, "expr" | "chips">, sourceName: string | null, here: boolean, linked = true,
  others: readonly Pick<TrailEntry, "expr">[] = [],
): { text: string; title: string } {
  const named = linked
    ? (sourceName === null ? "" : ` · ${sourceName}`)
    : (sourceName === null ? " · source not linked" : ` · ${sourceName} (not linked)`);
  const face = chipFace(entry, others);
  return { text: here ? face : `${face}${named}`, title: `${entry.expr}${named}` };
}

interface Props {
  /** Oldest first, already cut to the ones shown. */
  entries: TrailEntry[];
  /** The key of the entry equal to the query being shown (its text, on the source shown). */
  currentKey: string;
  /** The source shown, and the names of the project's sources by id. */
  sourceId: string | null;
  sourceNames: Record<string, string>;
  /** What the last pick did that the page didn't show by itself ("Switched to …"); `null` for nothing. */
  note: string | null;
  onPick(entry: TrailEntry): void;
  onClear(): void;
}

export function Trail({ entries, currentKey, sourceId, sourceNames, note, onPick, onClear }: Props) {
  const refs = useRef(new Map<string, HTMLButtonElement>());
  const [cursor, setCursor] = useState<string | null>(null);
  // The chip the keyboard was on when one was picked: picking moves it to the end, so it is
  // focused again where it lands (moving a focused node can drop the keyboard to <body>).
  const keep = useRef<string | null>(null);
  const keys = entries.map(trailKey);
  const stop = (cursor !== null && keys.includes(cursor) ? cursor : null)
    ?? (keys.includes(currentKey) ? currentKey : null)
    ?? keys[keys.length - 1];

  useLayoutEffect(() => {
    const k = keep.current;
    keep.current = null;
    if (k && document.activeElement !== refs.current.get(k)) refs.current.get(k)?.focus();
  });

  if (entries.length === 0) return null;

  const move = (to: number) => {
    const k = keys[Math.max(0, Math.min(keys.length - 1, to))];
    setCursor(k);
    refs.current.get(k)?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "ArrowLeft") move(i - 1);
    else if (e.key === "ArrowRight") move(i + 1);
    else if (e.key === "Home") move(0);
    else if (e.key === "End") move(keys.length - 1);
    else return;
    e.preventDefault();
  };
  const pick = (entry: TrailEntry, fromKeyboard: boolean) => {
    const k = trailKey(entry);
    setCursor(k);
    if (fromKeyboard || document.activeElement === refs.current.get(k)) keep.current = k;
    onPick(entry);
  };

  return (
    <div className={s.trailRow}>
      <span className={s.trailTitle}>Earlier queries</span>
      <div role="toolbar" aria-label="Earlier queries" aria-orientation="horizontal" className={s.trail}>
        {entries.map((entry, i) => {
          const k = keys[i];
          const here = entry.sourceId === sourceId;
          const linked = Object.hasOwn(sourceNames, entry.sourceId);
          const words = trailWords(entry, linked ? sourceNames[entry.sourceId] : (entry.sourceName ?? null), here, linked, entries);
          return (
            <button
              key={k}
              ref={(el) => { if (el) refs.current.set(k, el); else refs.current.delete(k); }}
              type="button"
              className={s.trailChip}
              tabIndex={k === stop ? 0 : -1}
              aria-current={k === currentKey ? "true" : undefined}
              aria-label={here ? entry.expr : words.title}
              title={words.title}
              onFocus={() => setCursor(k)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.repeat) { e.preventDefault(); pick(entry, true); return; }
                onKey(e, i);
              }}
              onClick={(e) => pick(entry, e.detail === 0)}
            >
              {words.text}
            </button>
          );
        })}
      </div>
      <button type="button" className={s.clear} onClick={onClear}>Clear</button>
      <p className={s.trailNote} role="status">{note}</p>
    </div>
  );
}
